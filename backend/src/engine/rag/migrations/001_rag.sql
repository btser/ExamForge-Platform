CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS rag;

CREATE TABLE IF NOT EXISTS rag.book_manifest (
    book_id text PRIMARY KEY, corpus_version text NOT NULL,
    curriculum_sha256 text NOT NULL, document_count integer NOT NULL,
    model_id text NOT NULL, dimensions integer NOT NULL,
    embedding_profile jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS rag.sections (
    book_id text NOT NULL,
    section_id text NOT NULL,

    content text NOT NULL,
    content_sha256 char(64) NOT NULL,

    subject text NOT NULL,
    grade smallint NOT NULL,
    chapter_id text NOT NULL,
    lesson_id text NOT NULL,
    metadata jsonb NOT NULL,

    embedding vector(1024) NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),

    PRIMARY KEY (book_id, section_id)
);

-- Filter metadata
CREATE INDEX IF NOT EXISTS sections_subject_grade_chapter_idx
    ON rag.sections (subject, grade, chapter_id);

CREATE INDEX IF NOT EXISTS sections_book_idx
    ON rag.sections (book_id);

-- Keyword search
-- Chỉ thêm khi corpus tăng lớn
-- CREATE INDEX IF NOT EXISTS sections_embedding_hnsw_idx
--     ON rag.sections
--     USING hnsw (embedding vector_cosine_ops);

CREATE OR REPLACE FUNCTION rag.vector_search(
    query_embedding vector(1024),
    match_count integer DEFAULT 5,
    filter_subject text DEFAULT NULL,
    filter_grade smallint DEFAULT NULL,
    filter_book_id text DEFAULT NULL
)
RETURNS TABLE (
    book_id text,
    section_id text,
    content text,
    metadata jsonb,
    vector_rank bigint,
    cosine_similarity double precision
)
LANGUAGE sql
STABLE
AS $$
    SELECT
        s.book_id,
        s.section_id,
        s.content,
        s.metadata,
        row_number() OVER (ORDER BY s.embedding <=> query_embedding) AS vector_rank,
        1.0 - (s.embedding <=> query_embedding) AS cosine_similarity
    FROM rag.sections AS s
    WHERE NOT (s.subject IN ('Sinh Học', 'Sinh học') AND s.grade IN (10, 12))
      AND (filter_subject IS NULL OR
           CASE s.subject
               WHEN 'Vật lí' THEN 'Vật Lí'
               WHEN 'Hoá học' THEN 'Hóa Học'
               WHEN 'Sinh học' THEN 'Sinh Học'
               ELSE s.subject
           END = filter_subject)
      AND (filter_grade IS NULL OR s.grade = filter_grade)
      AND (filter_book_id IS NULL OR s.book_id = filter_book_id)
    ORDER BY s.embedding <=> query_embedding
    LIMIT GREATEST(match_count, 1);
$$;