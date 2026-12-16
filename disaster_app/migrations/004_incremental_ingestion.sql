ALTER TABLE documents ADD COLUMN IF NOT EXISTS source_path text;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();
CREATE UNIQUE INDEX IF NOT EXISTS documents_source_path_idx
    ON documents(source_path) WHERE source_path IS NOT NULL;

ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS file_size bigint;
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS source_mtime bigint;
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS passage_count integer NOT NULL DEFAULT 0;
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS ocr_used boolean NOT NULL DEFAULT false;
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS extraction_notes text;
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS quarantine_reason text;

DO $$
DECLARE
    constraint_name text;
BEGIN
    SELECT con.conname INTO constraint_name
    FROM pg_constraint con
    JOIN pg_class rel ON rel.oid = con.conrelid
    WHERE rel.relname = 'ingestion_jobs'
      AND con.contype = 'c'
      AND pg_get_constraintdef(con.oid) LIKE '%state%';
    IF constraint_name IS NOT NULL THEN
        EXECUTE format('ALTER TABLE ingestion_jobs DROP CONSTRAINT %I', constraint_name);
    END IF;
END $$;

ALTER TABLE ingestion_jobs ADD CONSTRAINT ingestion_jobs_state_check
    CHECK (state IN (
        'queued', 'running', 'processing', 'extracting', 'needs_ocr',
        'chunking', 'embedding', 'pending_review', 'completed', 'done', 'failed'
    ));

ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS stage_detail text;
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS worker_id text;
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS heartbeat_at timestamptz;
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS max_attempts integer NOT NULL DEFAULT 3;
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS last_error text;
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS auto_approve boolean NOT NULL DEFAULT false;
