CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
    id uuid PRIMARY KEY,
    title text NOT NULL,
    hazard text NOT NULL,
    authority text NOT NULL
);
CREATE TABLE IF NOT EXISTS document_versions (
    id uuid PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES documents(id),
    filename text NOT NULL,
    checksum text NOT NULL,
    content_checksum text,
    language text NOT NULL DEFAULT 'unknown',
    published_on date,
    effective_on date,
    state text NOT NULL DEFAULT 'draft'
        CHECK (state IN ('draft','pending_review','approved','superseded','withdrawn','failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, checksum)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_approved_version
    ON document_versions(document_id) WHERE state = 'approved';

CREATE TABLE IF NOT EXISTS ingestion_jobs (
    version_id uuid PRIMARY KEY REFERENCES document_versions(id),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','done','failed')),
    attempts integer NOT NULL DEFAULT 0,
    started_at timestamptz,
    completed_at timestamptz,
    error_code text
);
CREATE TABLE IF NOT EXISTS passages (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version_id uuid NOT NULL REFERENCES document_versions(id),
    page integer,
    section text,
    original_text text NOT NULL,
    search_text text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('text','table')),
    embedding_model text NOT NULL,
    embedding vector(1024) NOT NULL,
    lexical tsvector GENERATED ALWAYS AS (to_tsvector('simple', search_text)) STORED
);
CREATE INDEX IF NOT EXISTS passage_lexical ON passages USING gin (lexical);
CREATE INDEX IF NOT EXISTS passage_version ON passages(version_id);

CREATE TABLE IF NOT EXISTS audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    action text NOT NULL,
    version_id uuid REFERENCES document_versions(id)
);
CREATE TABLE IF NOT EXISTS query_metrics (
    created_at timestamptz NOT NULL DEFAULT now(),
    language text NOT NULL,
    status text NOT NULL,
    latency_ms integer NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    rating smallint NOT NULL CHECK (rating IN (-1, 1))
);
