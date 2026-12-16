import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit

import httpx
from psycopg import Error as DatabaseError
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from rackroom_integration.rackroom import GatewayError

from .budget import remaining
from .corpus import infer_hazard
from .ingestion import FORMATS, ReviewRequired, blocks, checksum, chunks, validate
from .language import ALIASES, language, normalize
from .chunking import CHUNKER_VERSION, token_counter

logger = logging.getLogger(__name__)

ACTIVE_JOB_STATES = ("running", "processing", "extracting", "needs_ocr", "chunking", "embedding")
TERMINAL_JOB_STATES = ("done", "completed", "failed")


class Store:
    def __init__(self, settings):
        self.settings = settings
        self.kb_epoch = 0
        self.pool = ConnectionPool(
            settings.dsn, min_size=0, max_size=8, timeout=5, open=True,
            kwargs={"row_factory": dict_row, "connect_timeout": 5,
                    "options": "-c statement_timeout=8000"},
        )

    def _dir(self, attr, fallback_sub):
        val = getattr(self.settings, attr, None)
        if val is not None:
            return Path(val)
        return Path(self.settings.storage) / fallback_sub

    def ensure_directories(self):
        Path(self.settings.storage).mkdir(parents=True, exist_ok=True, mode=0o700)
        for attr, sub in (
            ("incoming_path", "incoming"),
            ("originals_path", "originals"),
            ("processed_path", "processed"),
            ("quarantine_path", "quarantine"),
            ("archive_path", "archive"),
        ):
            self._dir(attr, sub).mkdir(parents=True, exist_ok=True, mode=0o700)

    def blob_path(self, version_id):
        originals = self._dir("originals_path", "originals") / str(version_id)
        if originals.is_file():
            return originals
        return Path(self.settings.storage) / str(version_id)

    def migrate(self):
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
               published_on=None, effective_on=None, *, source_path=None,
               file_size=None, source_mtime=None, auto_approve=False):
        validate(filename, content)
        if len(content) > self.settings.max_upload:
            raise ValueError("Upload exceeds configured limit")
        digest = checksum(content)
        version_id = uuid4()
        self.ensure_directories()
        source = self._dir("originals_path", "originals") / str(version_id)
        source.write_bytes(content)
        try:
            with self.pool.connection() as conn:
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (digest,))
                if source_path and document_id is None:
                    existing_doc = conn.execute(
                        "SELECT id FROM documents WHERE source_path=%s", (source_path,),
                    ).fetchone()
                    if existing_doc:
                        document_id = existing_doc["id"]
                existing = conn.execute(
                    """SELECT id FROM document_versions
                       WHERE checksum=%s AND (%s::uuid IS NULL OR document_id=%s)
                       AND state NOT IN ('withdrawn', 'superseded')
                       ORDER BY created_at DESC LIMIT 1""", (digest, document_id, document_id),
                ).fetchone()
                if existing:
                    source.unlink()
                    return existing["id"]
                if document_id is None:
                    document_id = uuid4()
                    conn.execute(
                        "INSERT INTO documents(id,title,hazard,authority,source_path) VALUES (%s,%s,%s,%s,%s)",
                        (document_id, title, hazard, authority, source_path),
                    )
                conn.execute(
                    """INSERT INTO document_versions
                       (id,document_id,filename,checksum,published_on,effective_on,file_size,source_mtime)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (version_id, document_id, filename, digest, published_on, effective_on, file_size, source_mtime),
                )
                conn.execute(
                    "INSERT INTO ingestion_jobs(version_id,auto_approve) VALUES (%s,%s)",
                    (version_id, bool(auto_approve)),
                )
        except Exception:
            # Retain the private blob for reconciliation if commit outcome is uncertain.
            raise
        return version_id

    def quarantine(self, filename, content, reason, source_path=None):
        self.ensure_directories()
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name)[:100] or "invalid_file"
        target = self._dir("quarantine_path", "quarantine") / f"{uuid4()}_{safe_name}"
        target.write_bytes(content)
        logger.warning("Quarantined file=%s reason=%s target=%s", source_path or filename, reason, target)
        with self.pool.connection() as conn:
            conn.execute("INSERT INTO audit_events(action,version_id) VALUES (%s,NULL)",
                         (f"quarantined:{reason}:{safe_name}",))
        return target

    def reconcile_incoming(self, incoming_dir=None, authority=None, auto_approve=None, settle_seconds=0.35):
        self.ensure_directories()
        root = Path(incoming_dir).resolve() if incoming_dir else self._dir("incoming_path", "incoming")
        if not root.is_dir():
            return {"scanned": 0, "queued": 0, "updated": 0, "skipped": 0, "quarantined": 0}
        issuer = (authority or getattr(self.settings, "default_authority", "Chhattisgarh SDMA")).strip()
        trusted = bool(getattr(self.settings, "auto_publish_trusted", False) if auto_approve is None else auto_approve)
        summary = {"scanned": 0, "queued": 0, "updated": 0, "skipped": 0, "quarantined": 0}
        candidates = [
            p for p in sorted(root.rglob("*"))
            if p.is_file() and not p.is_symlink() and p.suffix.lower() in FORMATS
        ]
        for path in candidates:
            summary["scanned"] += 1
            try:
                stat1 = path.stat()
                if settle_seconds > 0:
                    time.sleep(min(settle_seconds, 0.5))
                    stat2 = path.stat()
                    if stat1.st_size != stat2.st_size or stat1.st_mtime_ns != stat2.st_mtime_ns:
                        summary["skipped"] += 1
                        continue
                content = path.read_bytes()
            except OSError:
                summary["skipped"] += 1
                continue

            rel_path = path.relative_to(root).as_posix()
            digest = checksum(content)
            with self.pool.connection() as conn:
                existing_doc = conn.execute("SELECT id FROM documents WHERE source_path=%s", (rel_path,)).fetchone()
                same_checksum = conn.execute(
                    """SELECT v.id, v.state FROM document_versions v
                       LEFT JOIN documents d ON d.id=v.document_id
                       WHERE v.checksum=%s AND (d.source_path=%s OR v.state IN ('draft','pending_review','approved'))
                       LIMIT 1""",
                    (digest, rel_path),
                ).fetchone()
                if same_checksum:
                    summary["skipped"] += 1
                    continue

            parent_part = path.parent.name.casefold().replace("_", "-") if path.parent != root else ""
            hazard = parent_part if parent_part in ALIASES else (infer_hazard(path.name) or "general")
            title = path.stem.replace("_", " ").strip()[:250] or path.name[:250]
            try:
                self.upload(
                    path.name, content, title, hazard, issuer,
                    source_path=rel_path, file_size=stat1.st_size,
                    source_mtime=int(stat1.st_mtime), auto_approve=trusted,
                )
                if existing_doc:
                    summary["updated"] += 1
                else:
                    summary["queued"] += 1
            except ValueError as err:
                self.quarantine(path.name, content, type(err).__name__, source_path=rel_path)
                summary["quarantined"] += 1
        return summary

    def claim(self, worker_id="worker-1"):
        with self.pool.connection() as conn:
            return conn.execute(
                """WITH next AS (
                       SELECT version_id FROM ingestion_jobs WHERE state='queued'
                       ORDER BY version_id LIMIT 1 FOR UPDATE SKIP LOCKED
                   ) UPDATE ingestion_jobs j SET state='processing', attempts=attempts+1,
                       worker_id=%s, heartbeat_at=now(), started_at=now(), updated_at=now(),
                       completed_at=NULL, error_code=NULL, stage_detail='claimed'
                   FROM next, document_versions v
                   WHERE j.version_id=next.version_id AND v.id=j.version_id
                   RETURNING j.version_id,j.attempts,j.max_attempts,j.reindex_requested,
                             j.auto_approve,v.filename,v.document_id""",
                (worker_id,),
            ).fetchone()

    def _set_job_stage(self, version, attempts, stage, detail=None):
        with self.pool.connection() as conn:
            conn.execute(
                """UPDATE ingestion_jobs SET state=%s, stage_detail=%s, heartbeat_at=now(), updated_at=now()
                   WHERE version_id=%s AND attempts=%s""",
                (stage, detail, version, attempts),
            )

    def _write_processed_artifact(self, version, job, extracted, ocr_used, detected_lang):
        self.ensure_directories()
        target = self._dir("processed_path", "processed") / f"{version}.json"
        payload = {
            "version_id": str(version),
            "document_id": str(job["document_id"]),
            "filename": job["filename"],
            "language": detected_lang,
            "ocr_used": ocr_used,
            "passage_count": len(extracted),
            "processed_at": datetime.now(timezone.utc).isoformat(),
            "sections": list(dict.fromkeys(b.section for b in extracted if b.section))[:50],
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _write_archive_artifact(self, conn, version_id, reason):
        self.ensure_directories()
        row = conn.execute(
            """SELECT v.id,v.document_id,v.filename,v.checksum,v.language,v.passage_count,d.title,d.hazard,d.authority
               FROM document_versions v JOIN documents d ON d.id=v.document_id WHERE v.id=%s""",
            (version_id,),
        ).fetchone()
        if not row:
            return
        target = self._dir("archive_path", "archive") / f"{version_id}.json"
        payload = {
            "version_id": str(row["id"]),
            "document_id": str(row["document_id"]),
            "title": row["title"],
            "hazard": row["hazard"],
            "authority": row["authority"],
            "filename": row["filename"],
            "checksum": row["checksum"],
            "language": row["language"],
            "passage_count": row["passage_count"],
            "archived_reason": reason,
            "archived_at": datetime.now(timezone.utc).isoformat(),
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def process(self, job, provider, worker_id="worker-1"):
        version = job["version_id"]
        attempts = job["attempts"]
        max_attempts = job.get("max_attempts", 3)
        ocr_used = False
        try:
            endpoint = urlsplit(self.settings.embedding_url)
            if endpoint.scheme != "https" and endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}:
                raise ReviewRequired("protected_inference_required")
            raw = self.blob_path(version).read_bytes()
            if not self.settings.tokenizer_path and not self.settings.development:
                raise ReviewRequired("tokenizer_unconfigured")
            self._set_job_stage(version, attempts, "extracting", "Extracting text and tables")

            def on_ocr(page_no):
                nonlocal ocr_used
                ocr_used = True
                self._set_job_stage(version, attempts, "needs_ocr", f"OCR page {page_no}")

            raw_blocks = list(blocks(job["filename"], raw, self.settings.ocr_command, on_ocr=on_ocr))
            self._set_job_stage(version, attempts, "chunking", f"Chunking {len(raw_blocks)} blocks")
            count = token_counter(self.settings.tokenizer_path)
            chunker_version = CHUNKER_VERSION if self.settings.tokenizer_path else CHUNKER_VERSION + "-dev-byte-budget"
            extracted = list(chunks(raw_blocks, count))
            if not extracted or len(extracted) > 10_000:
                raise ReviewRequired("invalid_passage_count")
            digest = checksum("\n".join(normalize(block.text) for block in extracted).encode())
            searchable = [normalize(" ".join(filter(None, [
                job["filename"], block.section, f"Page {block.page}" if block.page else None, block.text,
            ]))) for block in extracted]

            self._set_job_stage(version, attempts, "embedding", f"Embedding {len(searchable)} passages")
            vectors = []
            for start in range(0, len(searchable), 32):
                vectors.extend(provider.embed(searchable[start:start + 32]))
                self._set_job_stage(version, attempts, "embedding", f"Embedded {len(vectors)}/{len(searchable)}")
            if len(vectors) != len(extracted) or any(len(v) != 1024 for v in vectors):
                raise ValueError("Invalid embedding dimensions")
            detected_lang = language(" ".join(searchable)[:10000])
            self._write_processed_artifact(version, job, extracted, ocr_used, detected_lang)

            with self.pool.connection() as conn:
                active = conn.execute(
                    """SELECT 1 FROM ingestion_jobs WHERE version_id=%s
                       AND state IN ('running','processing','extracting','needs_ocr','chunking','embedding')
                       AND attempts=%s FOR UPDATE""",
                    (version, attempts),
                ).fetchone()
                if not active:
                    return
                version_row = conn.execute(
                    "SELECT state,document_id FROM document_versions WHERE id=%s FOR UPDATE", (version,),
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
                with conn.cursor() as cursor:
                    cursor.executemany(
                        """INSERT INTO passages(version_id,page,section,original_text,search_text,kind,embedding_model,chunker_version,embedding_values)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::real[])""",
                        [(version, block.page, block.section, block.text, text, block.kind,
                          self.settings.embedding_identity, chunker_version,
                          vector)
                         for block, text, vector in zip(extracted, searchable, vectors, strict=True)],
                    )
                auto_approve = bool(job.get("auto_approve"))
                if job["reindex_requested"] or auto_approve:
                    if auto_approve and not job["reindex_requested"]:
                        superseded = conn.execute(
                            """UPDATE document_versions SET state='superseded'
                               WHERE document_id=%s AND state='approved' AND id<>%s RETURNING id""",
                            (version_row["document_id"], version),
                        ).fetchall()
                        for old_row in superseded:
                            self._write_archive_artifact(conn, old_row["id"], "superseded")
                    target_version_state = "approved"
                    self.kb_epoch += 1
                else:
                    target_version_state = "pending_review"
                conn.execute(
                    """UPDATE document_versions SET state=%s,content_checksum=%s,language=%s,
                       passage_count=%s,ocr_used=%s WHERE id=%s""",
                    (target_version_state, digest, detected_lang, len(extracted), ocr_used, version),
                )
                conn.execute(
                    """UPDATE ingestion_jobs SET state='completed',stage_detail=%s,heartbeat_at=now(),
                       updated_at=now(),completed_at=now(),last_error=NULL WHERE version_id=%s""",
                    (f"Indexed {len(extracted)} passages ({target_version_state})", version),
                )
        except Exception as error:
            reason = str(error) if isinstance(error, ReviewRequired) else type(error).__name__
            retryable_gateway = isinstance(error, GatewayError) and (
                getattr(error, "status", None) in {None, 429} or (getattr(error, "status", 0) or 0) >= 500
            )
            retryable = retryable_gateway or (
                not isinstance(error, (ReviewRequired, ValueError, RuntimeError))
                and isinstance(error, (httpx.HTTPError, OSError, TimeoutError, DatabaseError))
            )
            with self.pool.connection() as conn:
                if retryable and attempts < max_attempts:
                    conn.execute(
                        """UPDATE ingestion_jobs SET state='queued',error_code=%s,last_error=%s,
                           stage_detail=%s,worker_id=NULL,updated_at=now()
                           WHERE version_id=%s AND attempts=%s""",
                        (reason, reason, f"Queued for retry ({attempts}/{max_attempts})", version, attempts),
                    )
                    return
                failed = conn.execute(
                    """UPDATE ingestion_jobs SET state='failed',error_code=%s,last_error=%s,
                       stage_detail='failed',heartbeat_at=now(),updated_at=now(),completed_at=now()
                       WHERE version_id=%s AND state IN ('running','processing','extracting','needs_ocr','chunking','embedding')
                       AND attempts=%s RETURNING version_id""",
                    (reason, reason, version, attempts),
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
                if not job or job["state"] not in {"done", "completed", "failed"}:
                    return False
            row = conn.execute(
                """SELECT state,(effective_on IS NULL OR effective_on<=current_date) AS effective
                   FROM document_versions WHERE id=%s FOR UPDATE""", (version,),
            ).fetchone()
            state = row["state"]
            if action == "reindex" and state == "approved":
                conn.execute("""UPDATE ingestion_jobs SET state='queued',reindex_requested=true,
                                stage_detail='reindex queued',attempts=0,updated_at=now()
                                WHERE version_id=%s""", (version,))
                target = "approved"
            elif action == "approve" and state == "pending_review" and row["effective"]:
                superseded = conn.execute("""UPDATE document_versions SET state='superseded'
                                WHERE document_id=%s AND state='approved' RETURNING id""", (owner["id"],)).fetchall()
                for old_row in superseded:
                    self._write_archive_artifact(conn, old_row["id"], "superseded")
                target = "approved"
                self.kb_epoch += 1
            elif (action == "withdraw" and state in {"approved", "pending_review"}
                  or action == "reject" and state == "pending_review"):
                self._write_archive_artifact(conn, version, action)
                target = "withdrawn"
                self.kb_epoch += 1
            elif action == "retry" and state == "failed":
                conn.execute("""UPDATE ingestion_jobs SET state='queued',attempts=0,error_code=NULL,
                                last_error=NULL,stage_detail='manual retry queued',updated_at=now()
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

    def recover(self, stale_seconds=60, recover_interrupted=False):
        with self.pool.connection() as conn:
            condition = (
                "state IN ('running','processing','extracting','needs_ocr','chunking','embedding')"
                if recover_interrupted
                else "state IN ('running','processing','extracting','needs_ocr','chunking','embedding') "
                     "AND COALESCE(heartbeat_at, started_at, now() - interval '1 hour') < now() - make_interval(secs => %s)"
            )
            params = () if recover_interrupted else (stale_seconds,)
            rows = conn.execute(
                f"""SELECT version_id, attempts, max_attempts, reindex_requested
                    FROM ingestion_jobs WHERE {condition} FOR UPDATE""",
                params,
            ).fetchall()
            recovered = 0
            failed = 0
            for row in rows:
                vid = row["version_id"]
                if row["attempts"] < row["max_attempts"]:
                    conn.execute(
                        """UPDATE ingestion_jobs SET state='queued', worker_id=NULL,
                           last_error='worker_interrupted', stage_detail='recovered after restart',
                           updated_at=now() WHERE version_id=%s""",
                        (vid,),
                    )
                    recovered += 1
                else:
                    conn.execute(
                        """UPDATE ingestion_jobs SET state='failed', error_code='worker_interrupted',
                           last_error='max_attempts_exceeded', stage_detail='failed',
                           completed_at=now(), updated_at=now() WHERE version_id=%s""",
                        (vid,),
                    )
                    if not row["reindex_requested"]:
                        conn.execute("UPDATE document_versions SET state='failed' WHERE id=%s", (vid,))
                    failed += 1
            return {"requeued": recovered, "failed": failed}

    def retry_failed(self, version_id=None):
        with self.pool.connection() as conn:
            if version_id is not None:
                rows = conn.execute(
                    """UPDATE ingestion_jobs SET state='queued', attempts=0, error_code=NULL,
                       last_error=NULL, stage_detail='manual retry queued', updated_at=now()
                       WHERE version_id=%s AND state='failed' RETURNING version_id""",
                    (version_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """UPDATE ingestion_jobs SET state='queued', attempts=0, error_code=NULL,
                       last_error=NULL, stage_detail='manual retry queued', updated_at=now()
                       WHERE state='failed' RETURNING version_id"""
                ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE document_versions SET state='draft' WHERE id=%s AND state='failed'",
                    (row["version_id"],),
                )
                conn.execute("INSERT INTO audit_events(action,version_id) VALUES ('retry',%s)", (row["version_id"],))
            return len(rows)

    def ingestion_status(self):
        with self.pool.connection() as conn:
            jobs = conn.execute("SELECT state, count(*) AS count FROM ingestion_jobs GROUP BY state ORDER BY state").fetchall()
            versions = conn.execute("SELECT state, count(*) AS count FROM document_versions GROUP BY state ORDER BY state").fetchall()
            passages = conn.execute("SELECT count(*) AS count FROM passages").fetchone()["count"]
            recent = conn.execute(
                """SELECT d.title, d.hazard, v.id AS version_id, v.filename, v.state AS version_state,
                          v.passage_count, v.ocr_used, j.state AS job_state, j.stage_detail,
                          j.attempts, j.max_attempts, j.error_code, j.updated_at
                   FROM ingestion_jobs j
                   JOIN document_versions v ON v.id=j.version_id
                   JOIN documents d ON d.id=v.document_id
                   ORDER BY j.updated_at DESC NULLS LAST, v.created_at DESC LIMIT 50"""
            ).fetchall()
        return {"jobs": jobs, "versions": versions, "passages": passages, "recent": recent}

    def candidates(self, query, vector, hazard=None, document_id=None, include_pending=False):
        with self.pool.connection(timeout=remaining(5)) as conn:
            def execute(sql, params):
                timeout_ms = max(1, int(remaining(8) * 1000))
                conn.execute("SELECT set_config('statement_timeout', %s, true)", (str(timeout_ms),))
                return conn.execute(sql, params)

            hazard_scope = ["lightning", "thunderstorm"] if hazard == "lightning" else [hazard]
            args = (self.settings.embedding_identity, hazard, hazard_scope, document_id, document_id)
            state_clause = "v.state IN ('approved','pending_review')" if include_pending else "v.state='approved'"
            select = f"""SELECT p.id,p.page,p.section,p.original_text,p.kind,v.id AS version_id,
                               d.id AS document_id,d.title,d.authority,d.hazard,v.published_on,v.effective_on
                        FROM passages p JOIN document_versions v ON v.id=p.version_id
                        JOIN documents d ON d.id=v.document_id
                        WHERE {state_clause} AND (v.effective_on IS NULL OR v.effective_on<=current_date)
                        AND p.embedding_model=%s AND (%s::text IS NULL OR d.hazard=ANY(%s::text[]))
                        AND (%s::uuid IS NULL OR d.id=%s)"""
            dense = execute(
                select + """ AND p.embedding_values IS NOT NULL
                    ORDER BY (SELECT sum(a::double precision * b) /
                                     NULLIF(sqrt(sum(a::double precision * a)), 0)
                              FROM unnest(p.embedding_values, %s::real[]) AS pair(a,b))
                    DESC NULLS LAST, p.id LIMIT 20""", (*args, vector),
            ).fetchall()
            terms = [token.strip(".,?!:;।()[]\"'") for token in query.split()]
            terms = list(dict.fromkeys(term for term in terms if len(term) >= 2))[:12]
            lexical_query = " OR ".join(f'"{term.replace(chr(34), "")}"' for term in terms)
            lexical = execute(
                select + """ AND p.lexical @@ websearch_to_tsquery('simple',%s)
                            ORDER BY ts_rank_cd(p.lexical,websearch_to_tsquery('simple',%s)) DESC,p.id LIMIT 20""",
                (*args, lexical_query, lexical_query),
            ).fetchall()
            exact = []
            identifiers = re.findall(r"(?<!\w)(?:[A-Za-z]+[-/]\d[\w/-]*|\d{2,}[-/]\d[\w/-]*)(?!\w)", query)[:8]
            if identifiers:
                patterns = ["%" + item.replace("_", r"\_") + "%" for item in identifiers]
                exact = execute(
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
        extra = (",v.review_notes,v.passage_count,v.ocr_used,v.created_at,"
                 "j.stage_detail,j.attempts,j.max_attempts,d.source_path") if admin else ""
        with self.pool.connection() as conn:
            return conn.execute(
                """SELECT d.id AS document_id,d.title,d.hazard,d.authority,v.id,v.state,v.filename,
                          v.language,j.state AS job_state,j.error_code"""
                + extra + """ FROM document_versions v JOIN documents d ON d.id=v.document_id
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
