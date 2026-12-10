ALTER TABLE query_metrics ADD COLUMN IF NOT EXISTS hazard text;
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS review_notes text;
CREATE INDEX IF NOT EXISTS disaster_jobs_queue ON ingestion_jobs(state, started_at);
CREATE INDEX IF NOT EXISTS disaster_metrics_time ON query_metrics(created_at);

CREATE TABLE IF NOT EXISTS conversations (
    id uuid PRIMARY KEY,
    session_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS disaster_conversation_owner ON conversations(session_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS messages (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    question text NOT NULL,
    response jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS disaster_messages_conversation ON messages(conversation_id,id DESC);
