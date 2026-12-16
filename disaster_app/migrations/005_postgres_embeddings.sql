ALTER TABLE passages ADD COLUMN IF NOT EXISTS embedding_values real[];
ALTER TABLE passages ADD CONSTRAINT passage_embedding_dimensions
    CHECK (embedding_values IS NULL OR
           (array_ndims(embedding_values) = 1 AND cardinality(embedding_values) = 1024));

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = 'passages' AND column_name = 'embedding'
    ) THEN
        EXECUTE $copy$
            UPDATE passages
            SET embedding_values = string_to_array(trim(both '[]' FROM embedding::text), ',')::real[]
            WHERE embedding_values IS NULL AND embedding IS NOT NULL
        $copy$;
        ALTER TABLE passages ALTER COLUMN embedding DROP NOT NULL;
    END IF;
END $$;
