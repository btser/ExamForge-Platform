-- Additive upgrade for a database initialized before embedding profiles.
ALTER TABLE rag.book_manifest
    ADD COLUMN IF NOT EXISTS embedding_profile jsonb NOT NULL DEFAULT '{}'::jsonb;
