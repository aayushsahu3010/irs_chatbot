import json
import re
from pathlib import Path
from uuid import uuid4

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .ingestion import ReviewRequired, blocks, checksum, chunks, validate
from .language import language, normalize


class Store:
    def __init__(self, settings):
        self.settings = settings
        self.pool = ConnectionPool(
            settings.dsn, min_size=0, max_size=8, timeout=5,
            kwargs={"row_factory": dict_row, "connect_timeout": 5,
                    "options": "-c statement_timeout=8000"},
        )

    def migrate(self):
        with self.pool.connection() as conn:
            conn.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))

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
                   RETURNING j.version_id,j.attempts,v.filename,v.document_id"""
            ).fetchone()

    def process(self, job, provider):
        version = job["version_id"]
        try:
            raw = (self.settings.storage / str(version)).read_bytes()
            extracted = list(chunks(blocks(job["filename"], raw, self.settings.ocr_command)))
            if not extracted or len(extracted) > 10_000:
                raise ReviewRequired("invalid_passage_count")
            searchable = [normalize(block.text) for block in extracted]
            digest = checksum("\n".join(searchable).encode())
            vectors = []
            for start in range(0, len(searchable), 32):
                vectors.extend(provider.embed(searchable[start:start + 32]))
            if len(vectors) != len(extracted) or any(len(v) != 1024 for v in vectors):
                raise ValueError("Invalid embedding dimensions")
            with self.pool.connection() as conn:
                active = conn.execute(
                    """SELECT 1 FROM ingestion_jobs WHERE version_id=%s
                       AND state='running' AND attempts=%s FOR UPDATE""",
                    (version, job["attempts"]),
                ).fetchone()
                if not active:
                    return
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (digest,))
                duplicate = conn.execute(
                    "SELECT 1 FROM document_versions WHERE content_checksum=%s AND id<>%s AND state IN ('approved','pending_review')",
                    (digest, version),
                ).fetchone()
                if duplicate:
                    raise ReviewRequired("duplicate_normalized_content")
                with conn.cursor() as cursor:
                    cursor.executemany(
                        """INSERT INTO passages(version_id,page,section,original_text,search_text,kind,embedding_model,embedding)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s::vector)""",
                        [(version, block.page, block.section, block.text, text, block.kind,
                          self.settings.embedding_identity, json.dumps(vector))
                         for block, text, vector in zip(extracted, searchable, vectors, strict=True)],
                    )
                conn.execute(
                    "UPDATE document_versions SET state='pending_review',content_checksum=%s,language=%s WHERE id=%s",
                    (digest, language(" ".join(searchable)[:10000]), version),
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
                if failed:
                    conn.execute("UPDATE document_versions SET state='failed' WHERE id=%s", (version,))

    def transition(self, version, action):
        with self.pool.connection() as conn:
            owner = conn.execute(
                """SELECT d.id FROM documents d JOIN document_versions v ON v.document_id=d.id
                   WHERE v.id=%s FOR UPDATE OF d""", (version,),
            ).fetchone()
            if not owner:
                return False
            row = conn.execute(
                """SELECT state,(effective_on IS NULL OR effective_on<=current_date) AS effective
                   FROM document_versions WHERE id=%s FOR UPDATE""", (version,),
            ).fetchone()
            state = row["state"]
            if action == "approve" and state == "pending_review" and row["effective"]:
                conn.execute("""UPDATE document_versions SET state='superseded'
                                WHERE document_id=%s AND state='approved'""", (owner["id"],))
                target = "approved"
            elif action == "withdraw" and state in {"approved", "pending_review"}:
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

    def recover(self):
        with self.pool.connection() as conn:
            conn.execute(
                """WITH expired AS (
                       UPDATE ingestion_jobs SET state='failed',error_code='worker_interrupted'
                       WHERE state='running' AND started_at < now() - interval '2 hours'
                       RETURNING version_id
                   ) UPDATE document_versions SET state='failed' WHERE id IN (SELECT version_id FROM expired)"""
            )

    def candidates(self, query, vector, hazard=None, document_id=None):
        with self.pool.connection() as conn:
            args = (self.settings.embedding_identity, hazard, hazard, document_id, document_id)
            select = """SELECT p.id,p.page,p.section,p.original_text,p.kind,v.id AS version_id,
                               d.id AS document_id,d.title,d.authority,d.hazard,v.published_on,v.effective_on
                        FROM passages p JOIN document_versions v ON v.id=p.version_id
                        JOIN documents d ON d.id=v.document_id
                        WHERE v.state='approved' AND (v.effective_on IS NULL OR v.effective_on<=current_date)
                        AND p.embedding_model=%s AND (%s::text IS NULL OR d.hazard=%s)
                        AND (%s::uuid IS NULL OR d.id=%s)"""
            dense = conn.execute(select + " ORDER BY p.embedding <=> %s::vector, p.id LIMIT 20",
                                 (*args, json.dumps(vector))).fetchall()
            lexical = conn.execute(
                select + """ AND p.lexical @@ websearch_to_tsquery('simple',%s)
                            ORDER BY ts_rank_cd(p.lexical,websearch_to_tsquery('simple',%s)) DESC,p.id LIMIT 20""",
                (*args, query, query),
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
        with self.pool.connection() as conn:
            return conn.execute(
                """SELECT d.id AS document_id,d.title,d.hazard,d.authority,v.id,v.state,v.filename,
                          v.language,j.state AS job_state,j.error_code
                   FROM document_versions v JOIN documents d ON d.id=v.document_id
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
