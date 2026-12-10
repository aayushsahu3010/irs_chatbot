import json
import re
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .ingestion import ReviewRequired, blocks, checksum, chunks, validate
from .language import language, normalize
from .chunking import CHUNKER_VERSION, token_counter
from .vector_store import QdrantIndex


class Store:
    def __init__(self, settings):
        self.settings = settings
        self.vectors = QdrantIndex(settings.qdrant_url, settings.qdrant_collection,
                                   settings.qdrant_key) if settings.qdrant_url else None
        self.pool = ConnectionPool(
            settings.dsn, min_size=0, max_size=8, timeout=5, open=True,
            kwargs={"row_factory": dict_row, "connect_timeout": 5,
                    "options": "-c statement_timeout=8000"},
        )

    def migrate(self):
        if self.vectors:
            self.vectors.initialize()
        with self.pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('disaster-chatbot-migrations'))")
            conn.execute("""CREATE TABLE IF NOT EXISTS disaster_schema_migrations (
                            version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())""")
            root = Path(__file__).parent
            migrations = [("001_bootstrap", root / "schema.sql")]
            migrations.extend((path.stem, path) for path in sorted((root / "migrations").glob("*.sql")))
            for version, path in migrations:
                if not conn.execute("SELECT 1 FROM disaster_schema_migrations WHERE version=%s",
                                    (version,)).fetchone():
                    conn.execute(path.read_text(encoding="utf-8"))
                    conn.execute("INSERT INTO disaster_schema_migrations(version) VALUES (%s)", (version,))
            if self.vectors:
                if conn.execute("""SELECT 1 FROM information_schema.columns
                                  WHERE table_schema=current_schema() AND table_name='passages'
                                  AND column_name='embedding'""").fetchone():
                    conn.execute("ALTER TABLE passages ALTER COLUMN embedding DROP NOT NULL")
            else:
                conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
                conn.execute("ALTER TABLE passages ADD COLUMN IF NOT EXISTS embedding vector(1024)")

    def conversations(self, session_id):
        with self.pool.connection() as conn:
            return conn.execute(
                """SELECT c.id,c.updated_at,(SELECT question FROM messages WHERE conversation_id=c.id
                   ORDER BY id LIMIT 1) AS title FROM conversations c
                   WHERE c.session_id=%s ORDER BY c.updated_at DESC LIMIT 50""", (session_id,)
            ).fetchall()

    def new_conversation(self, session_id):
        identifier = uuid4()
        with self.pool.connection() as conn:
            conn.execute("INSERT INTO conversations(id,session_id) VALUES (%s,%s)", (identifier, session_id))
        return identifier

    def history(self, session_id, identifier):
        with self.pool.connection() as conn:
            if not conn.execute("SELECT 1 FROM conversations WHERE id=%s AND session_id=%s",
                                (identifier, session_id)).fetchone():
                return None
            rows = conn.execute(
                """SELECT m.question,m.response FROM messages m
                   JOIN conversations c ON c.id=m.conversation_id WHERE c.id=%s AND c.session_id=%s
                   ORDER BY m.id DESC LIMIT 30""", (identifier, session_id),
            ).fetchall()
        return rows[::-1]

    def save_message(self, session_id, identifier, question, response):
        with self.pool.connection() as conn:
            updated = conn.execute(
                "UPDATE conversations SET updated_at=now() WHERE id=%s AND session_id=%s RETURNING id",
                (identifier, session_id),
            ).fetchone()
            if not updated:
                return False
            conn.execute("INSERT INTO messages(conversation_id,question,response) VALUES (%s,%s,%s::jsonb)",
                         (identifier, question, json.dumps(response, default=str, ensure_ascii=False)))
            return True

    def delete_conversation(self, session_id, identifier):
        with self.pool.connection() as conn:
            return bool(conn.execute("DELETE FROM conversations WHERE id=%s AND session_id=%s RETURNING id",
                                     (identifier, session_id)).fetchone())

    def retention(self):
        with self.pool.connection() as conn:
            conn.execute("DELETE FROM conversations WHERE updated_at < now() - %s * interval '1 day'",
                         (self.settings.conversation_days,))

    def upload(self, filename, content, title, hazard, authority, document_id=None,
               published_on=None, effective_on=None):
        validate(filename, content)
        if len(content) > self.settings.max_upload:
            raise ValueError("Upload exceeds configured limit")
        digest = checksum(content)
        version_id = uuid4()
        self.settings.storage.mkdir(parents=True, exist_ok=True, mode=0o700)
        source = self.settings.storage / str(version_id)
        source.write_bytes(content)
        try:
            with self.pool.connection() as conn:
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (digest,))
                existing = conn.execute(
                    """SELECT id FROM document_versions
                       WHERE checksum=%s AND (%s::uuid IS NULL OR document_id=%s)
                       ORDER BY created_at DESC LIMIT 1""", (digest, document_id, document_id),
                ).fetchone()
                if existing:
                    source.unlink()
                    return existing["id"]
                if document_id is None:
                    document_id = uuid4()
                    conn.execute("INSERT INTO documents VALUES (%s,%s,%s,%s)",
                                 (document_id, title, hazard, authority))
                conn.execute(
                    """INSERT INTO document_versions
                       (id,document_id,filename,checksum,published_on,effective_on)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (version_id, document_id, filename, digest, published_on, effective_on),
                )
                conn.execute("INSERT INTO ingestion_jobs(version_id) VALUES (%s)", (version_id,))
        except Exception:
            # Retain the private blob for reconciliation if commit outcome is uncertain.
            raise
        return version_id

    def claim(self):
        with self.pool.connection() as conn:
            return conn.execute(
                """WITH next AS (
                       SELECT version_id FROM ingestion_jobs WHERE state='queued'
                       ORDER BY version_id LIMIT 1 FOR UPDATE SKIP LOCKED
                   ) UPDATE ingestion_jobs j SET state='running', attempts=attempts+1,
                       started_at=now(),completed_at=NULL,error_code=NULL
                   FROM next, document_versions v
                   WHERE j.version_id=next.version_id AND v.id=j.version_id
                   RETURNING j.version_id,j.attempts,j.reindex_requested,v.filename,v.document_id"""
            ).fetchone()

    def process(self, job, provider):
        version = job["version_id"]
        try:
            endpoint = urlsplit(self.settings.gateway.base_url)
            if endpoint.scheme != "https" and endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}:
                raise ReviewRequired("protected_inference_required")
            raw = (self.settings.storage / str(version)).read_bytes()
            if not self.settings.tokenizer_path and not self.settings.development:
                raise ReviewRequired("tokenizer_unconfigured")
            count = token_counter(self.settings.tokenizer_path)
            chunker_version = CHUNKER_VERSION if self.settings.tokenizer_path else CHUNKER_VERSION + "-dev-byte-budget"
            extracted = list(chunks(blocks(job["filename"], raw, self.settings.ocr_command), count))
            if not extracted or len(extracted) > 10_000:
                raise ReviewRequired("invalid_passage_count")
            digest = checksum("\n".join(normalize(block.text) for block in extracted).encode())
            searchable = [normalize(" ".join(filter(None, [
                job["filename"], block.section, f"Page {block.page}" if block.page else None, block.text,
            ]))) for block in extracted]
            vectors = []
            for start in range(0, len(searchable), 32):
                vectors.extend(provider.embed(searchable[start:start + 32]))
            if len(vectors) != len(extracted) or any(len(v) != 1024 for v in vectors):
                raise ValueError("Invalid embedding dimensions")
            generation = uuid4() if self.vectors else None
            point_ids = [uuid4() for _ in extracted] if self.vectors else [None] * len(extracted)
            if self.vectors:
                self.vectors.upsert(generation, list(zip(point_ids, vectors, strict=True)))
            with self.pool.connection() as conn:
                active = conn.execute(
                    """SELECT 1 FROM ingestion_jobs WHERE version_id=%s
                       AND state='running' AND attempts=%s FOR UPDATE""",
                    (version, job["attempts"]),
                ).fetchone()
                if not active:
                    return
                version_row = conn.execute(
                    "SELECT state FROM document_versions WHERE id=%s FOR UPDATE", (version,),
                ).fetchone()
                if job["reindex_requested"] and version_row["state"] != "approved":
                    raise ReviewRequired("reindex_source_no_longer_approved")
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (digest,))
                duplicate = conn.execute(
                    "SELECT 1 FROM document_versions WHERE content_checksum=%s AND id<>%s AND state IN ('approved','pending_review')",
                    (digest, version),
                ).fetchone()
                if duplicate:
                    raise ReviewRequired("duplicate_normalized_content")
                if job["reindex_requested"]:
                    conn.execute("DELETE FROM passages WHERE version_id=%s", (version,))
                index_column, parameter = ("vector_point", "%s") if self.vectors else ("embedding", "%s::vector")
                with conn.cursor() as cursor:
                    cursor.executemany(
                        f"""INSERT INTO passages(version_id,page,section,original_text,search_text,kind,embedding_model,chunker_version,{index_column})
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,{parameter})""",
                        [(version, block.page, block.section, block.text, text, block.kind,
                          self.settings.embedding_identity, chunker_version,
                          point_id if self.vectors else json.dumps(vector))
                         for block, text, vector, point_id in zip(extracted, searchable, vectors, point_ids, strict=True)],
                    )
                conn.execute(
                    """UPDATE document_versions SET state=%s,content_checksum=%s,language=%s,
                       vector_generation=%s WHERE id=%s""",
                    ("approved" if job["reindex_requested"] else "pending_review",
                     digest, language(" ".join(searchable)[:10000]), generation, version),
                )
                conn.execute("UPDATE ingestion_jobs SET state='done',completed_at=now() WHERE version_id=%s", (version,))
        except Exception as error:
            reason = str(error) if isinstance(error, ReviewRequired) else type(error).__name__
            with self.pool.connection() as conn:
                failed = conn.execute(
                    """UPDATE ingestion_jobs SET state='failed',error_code=%s,completed_at=now()
                       WHERE version_id=%s AND state='running' AND attempts=%s RETURNING version_id""",
                    (reason, version, job["attempts"]),
                ).fetchone()
                if failed and not job["reindex_requested"]:
                    conn.execute("UPDATE document_versions SET state='failed' WHERE id=%s", (version,))

    def transition(self, version, action):
        with self.pool.connection() as conn:
            owner = conn.execute(
                """SELECT d.id FROM documents d JOIN document_versions v ON v.document_id=d.id
                   WHERE v.id=%s FOR UPDATE OF d""", (version,),
            ).fetchone()
            if not owner:
                return False
            if action == "reindex":
                job = conn.execute("SELECT state FROM ingestion_jobs WHERE version_id=%s FOR UPDATE",
                                   (version,)).fetchone()
                if not job or job["state"] not in {"done", "failed"}:
                    return False
            row = conn.execute(
                """SELECT state,(effective_on IS NULL OR effective_on<=current_date) AS effective
                   FROM document_versions WHERE id=%s FOR UPDATE""", (version,),
            ).fetchone()
            state = row["state"]
            if action == "reindex" and state == "approved":
                conn.execute("""UPDATE ingestion_jobs SET state='queued',reindex_requested=true
                                WHERE version_id=%s""", (version,))
                target = "approved"
            elif action == "approve" and state == "pending_review" and row["effective"]:
                conn.execute("""UPDATE document_versions SET state='superseded'
                                WHERE document_id=%s AND state='approved'""", (owner["id"],))
                target = "approved"
            elif (action == "withdraw" and state in {"approved", "pending_review"}
                  or action == "reject" and state == "pending_review"):
                target = "withdrawn"
            elif action == "retry" and state == "failed":
                conn.execute("""UPDATE ingestion_jobs SET state='queued'
                                WHERE version_id=%s AND state='failed'""", (version,))
                target = "draft"
            else:
                return False
            conn.execute("UPDATE document_versions SET state=%s WHERE id=%s", (target, version))
            conn.execute("INSERT INTO audit_events(action,version_id) VALUES (%s,%s)", (action, version))
            return True

    def edit_metadata(self, version, title, hazard, authority, notes):
        with self.pool.connection() as conn:
            owner = conn.execute(
                """SELECT d.id FROM documents d JOIN document_versions v ON d.id=v.document_id
                   WHERE v.id=%s FOR UPDATE OF d""", (version,),
            ).fetchone()
            if not owner:
                return False
            existing = conn.execute(
                """SELECT state FROM document_versions WHERE document_id=%s
                   AND (id=%s OR state='approved') FOR UPDATE""", (owner["id"], version),
            ).fetchall()
            if len(existing) != 1 or existing[0]["state"] not in {"draft", "pending_review", "failed"}:
                return False
            conn.execute("UPDATE documents SET title=%s,hazard=%s,authority=%s WHERE id=%s",
                         (title, hazard, authority, owner["id"]))
            conn.execute("UPDATE document_versions SET review_notes=%s WHERE id=%s", (notes, version))
            conn.execute("INSERT INTO audit_events(action,version_id) VALUES ('metadata_edit',%s)", (version,))
            return True

    def recover(self):
        with self.pool.connection() as conn:
            conn.execute(
                """WITH expired AS (
                       UPDATE ingestion_jobs SET state='failed',error_code='worker_interrupted'
                       WHERE state='running' AND started_at < now() - interval '2 hours'
                       RETURNING version_id,reindex_requested
                   ) UPDATE document_versions SET state='failed' WHERE id IN
                       (SELECT version_id FROM expired WHERE NOT reindex_requested)"""
            )

    def candidates(self, query, vector, hazard=None, document_id=None):
        with self.pool.connection() as conn:
            args = (self.settings.embedding_identity, hazard, hazard, document_id, document_id)
            select = """SELECT p.id,p.page,p.section,p.original_text,p.kind,p.vector_point,v.id AS version_id,
                               d.id AS document_id,d.title,d.authority,d.hazard,v.published_on,v.effective_on
                        FROM passages p JOIN document_versions v ON v.id=p.version_id
                        JOIN documents d ON d.id=v.document_id
                        WHERE v.state='approved' AND (v.effective_on IS NULL OR v.effective_on<=current_date)
                        AND p.embedding_model=%s AND (%s::text IS NULL OR d.hazard=%s)
                        AND (%s::uuid IS NULL OR d.id=%s)"""
            select += " AND p.vector_point IS NOT NULL" if self.vectors else " AND p.embedding IS NOT NULL"
            if self.vectors:
                generations = conn.execute(
                    """SELECT v.vector_generation FROM document_versions v JOIN documents d ON d.id=v.document_id
                       WHERE v.state='approved' AND (v.effective_on IS NULL OR v.effective_on<=current_date)
                       AND v.vector_generation IS NOT NULL AND (%s::text IS NULL OR d.hazard=%s)
                       AND (%s::uuid IS NULL OR d.id=%s)
                       AND EXISTS (SELECT 1 FROM passages p WHERE p.version_id=v.id AND p.embedding_model=%s)""",
                    (hazard, hazard, document_id, document_id, self.settings.embedding_identity),
                ).fetchall()
                ids = self.vectors.search(vector, [row["vector_generation"] for row in generations])
                hits = conn.execute(select + " AND p.vector_point=ANY(%s::uuid[])",
                                    (*args, ids)).fetchall() if ids else []
                ranks = {key: rank for rank, key in enumerate(ids)}
                dense = sorted(hits, key=lambda row: ranks[str(row["vector_point"])])
            else:
                dense = conn.execute(select + " ORDER BY p.embedding <=> %s::vector, p.id LIMIT 20",
                                     (*args, json.dumps(vector))).fetchall()
            terms = [token.strip(".,?!:;।()[]\"'") for token in query.split()]
            terms = list(dict.fromkeys(term for term in terms if len(term) >= 2))[:12]
            lexical_query = " OR ".join(f'"{term.replace(chr(34), "")}"' for term in terms)
            lexical = conn.execute(
                select + """ AND p.lexical @@ websearch_to_tsquery('simple',%s)
                            ORDER BY ts_rank_cd(p.lexical,websearch_to_tsquery('simple',%s)) DESC,p.id LIMIT 20""",
                (*args, lexical_query, lexical_query),
            ).fetchall()
            exact = []
            identifiers = re.findall(r"(?<!\w)(?:[A-Za-z]+[-/]\d[\w/-]*|\d{2,}[-/]\d[\w/-]*)(?!\w)", query)[:8]
            if identifiers:
                patterns = ["%" + item.replace("_", r"\_") + "%" for item in identifiers]
                exact = conn.execute(
                    select + " AND p.search_text ILIKE ANY(%s) ORDER BY p.id LIMIT 12",
                    (*args, patterns),
                ).fetchall()
            return dense, lexical, exact

    def review(self, version):
        with self.pool.connection() as conn:
            return conn.execute(
                """SELECT page,section,original_text,kind FROM passages
                   WHERE version_id=%s ORDER BY id LIMIT 100""", (version,),
            ).fetchall()

    def catalog(self, admin=False):
        where = "" if admin else "WHERE v.state='approved' AND (v.effective_on IS NULL OR v.effective_on<=current_date)"
        notes = ",v.review_notes" if admin else ""
        with self.pool.connection() as conn:
            return conn.execute(
                """SELECT d.id AS document_id,d.title,d.hazard,d.authority,v.id,v.state,v.filename,
                          v.language,j.state AS job_state,j.error_code"""
                + notes + """ FROM document_versions v JOIN documents d ON d.id=v.document_id
                   LEFT JOIN ingestion_jobs j ON j.version_id=v.id """
                + where + " ORDER BY v.created_at DESC LIMIT 500"
            ).fetchall()

    def source(self, version, admin=False):
        with self.pool.connection() as conn:
            return conn.execute(
                """SELECT filename FROM document_versions WHERE id=%s AND
                   (%s OR (state='approved' AND (effective_on IS NULL OR effective_on<=current_date)))""",
                (version, admin),
            ).fetchone()
