ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS vector_generation uuid;
ALTER TABLE passages ADD COLUMN IF NOT EXISTS vector_point uuid;
ALTER TABLE passages ADD COLUMN IF NOT EXISTS chunker_version text NOT NULL DEFAULT 'legacy-word-window';
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS reindex_requested boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS passage_vector_point ON passages(vector_point);
