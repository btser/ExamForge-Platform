# ai-engine/rag/db.py
from __future__ import annotations

import json
import math
import os
import threading
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, Sequence

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.types.json import Jsonb
from psycopg.rows import dict_row

from .curriculum import canonical_metadata, canonical_subject
from .corpus_contract import corpus_manifest

VECTOR_DIMENSIONS = 1024


@dataclass(frozen=True)
class PoolSettings:
    min_size: int = 1
    max_size: int = 4
    timeout: float = 30.0
    connect_timeout: int = 10

    def __post_init__(self):
        if not isinstance(self.min_size,int) or isinstance(self.min_size,bool) or self.min_size < 0:
            raise ValueError('RAG_DB_POOL_MIN_SIZE must be a nonnegative integer')
        if not isinstance(self.max_size,int) or isinstance(self.max_size,bool) or self.max_size < 1:
            raise ValueError('RAG_DB_POOL_MAX_SIZE must be a positive integer')
        if self.min_size > self.max_size:
            raise ValueError('RAG_DB_POOL_MIN_SIZE must not exceed RAG_DB_POOL_MAX_SIZE')
        for value,name in ((self.timeout,'RAG_DB_POOL_TIMEOUT'),(self.connect_timeout,'RAG_DB_CONNECT_TIMEOUT')):
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be finite and greater than zero')

    @classmethod
    def from_environment(cls):
        try:
            return cls(min_size=int(os.getenv('RAG_DB_POOL_MIN_SIZE','1')),
                       max_size=int(os.getenv('RAG_DB_POOL_MAX_SIZE','4')),
                       timeout=float(os.getenv('RAG_DB_POOL_TIMEOUT','30')),
                       connect_timeout=float(os.getenv('RAG_DB_CONNECT_TIMEOUT','10')))
        except (ValueError,OverflowError) as error:
            raise ValueError(f'Invalid RAG database pool settings: {error}') from error


_pool_lock = threading.RLock()
_pool_enabled = False
_pool_shutdown = False
_pool_settings = None
_pool = None
_pool_dsn = None


def enable_database_pool(settings=None):
    """Enable lazy API pooling without opening a database connection."""
    global _pool_enabled, _pool_settings, _pool_shutdown
    settings = settings or PoolSettings.from_environment()
    if not isinstance(settings,PoolSettings):
        raise TypeError('settings must be PoolSettings')
    with _pool_lock:
        if _pool_enabled and _pool_settings != settings:
            raise RuntimeError('Close the RAG database pool before changing its settings')
        _pool_settings = settings
        _pool_shutdown = False
        _pool_enabled = True


def _create_database_pool(dsn,settings):
    # Optional dependency is imported only for an explicitly enabled first use.
    from psycopg_pool import ConnectionPool
    pool = ConnectionPool(
        conninfo=dsn, min_size=settings.min_size, max_size=settings.max_size,
        timeout=settings.timeout, reconnect_timeout=settings.timeout,
        kwargs={'row_factory':dict_row,'connect_timeout':math.ceil(settings.connect_timeout)},
        check=ConnectionPool.check_connection, open=False,
        name='examforge-rag',
    )
    try:
        pool.open(wait=False)
    except BaseException:
        pool.close()
        raise
    return pool


def _database_pool(dsn):
    global _pool, _pool_dsn
    with _pool_lock:
        if _pool_shutdown:
            raise RuntimeError('RAG database pool is shut down; explicitly start it before opening another connection')
        if not _pool_enabled:
            return None
        if _pool is not None and _pool_dsn != dsn:
            raise RuntimeError('RAG API pool already uses another DSN; close it before changing database settings')
        if _pool is None:
            # Publish only a successfully opened pool so failed creation can retry.
            candidate = _create_database_pool(dsn,_pool_settings)
            _pool = candidate
            _pool_dsn = dsn
        return _pool, _pool_settings.timeout


def close_database_pool():
    """Close worker resources and fence API checkouts until explicitly re-enabled.

    Re-enabling after shutdown creates a fresh lazy pool. Checked-out connections
    follow psycopg_pool's close-on-return behavior. This does not wait for an
    entire classification batch to finish.
    """
    global _pool, _pool_dsn, _pool_enabled, _pool_settings, _pool_shutdown
    with _pool_lock:
        pool = _pool
        settings = _pool_settings
        _pool_shutdown = _pool_shutdown or _pool_enabled or pool is not None
        _pool = None
        _pool_dsn = None
        _pool_enabled = False
        _pool_settings = None
        if pool is not None:
            pool.close(timeout=settings.timeout)


SCHEMA_SQL = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS rag;

CREATE TABLE IF NOT EXISTS rag.book_manifest (
    book_id text PRIMARY KEY, corpus_version text NOT NULL,
    curriculum_sha256 text NOT NULL, document_count integer NOT NULL,
    model_id text NOT NULL, dimensions integer NOT NULL,
    embedding_profile jsonb NOT NULL DEFAULT '{{}}'::jsonb
);

ALTER TABLE rag.book_manifest ADD COLUMN IF NOT EXISTS embedding_profile jsonb NOT NULL DEFAULT '{{}}'::jsonb;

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

    embedding vector({VECTOR_DIMENSIONS}) NOT NULL,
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
    query_embedding vector({VECTOR_DIMENSIONS}),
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
"""


@dataclass
class PgVectorStore:
    dsn: str

    def connect(self):
        pooled = _database_pool(self.dsn)
        if pooled is None:
            return psycopg.connect(self.dsn, row_factory=dict_row)
        pool, timeout = pooled
        return pool.connection(timeout=timeout)

    def initialize(self, *, admin: bool = False) -> None:
        if not admin:
            raise RuntimeError("Schema migration requires explicit administrator invocation")
        with self.connect() as connection:
            connection.execute(SCHEMA_SQL)
            register_vector(connection)
            connection.commit()

    def upsert_section(
        self,
        book_id: str,
        record: dict[str, Any],
        embedding: list[float],
        content_sha256: str,
        connection=None,
    ) -> None:
        if len(embedding) != VECTOR_DIMENSIONS:
            raise ValueError('Invalid embedding dimensions')
        metadata = canonical_metadata(record["metadata"])

        owns_connection = connection is None
        with (self.connect() if owns_connection else nullcontext(connection)) as connection:
            register_vector(connection)

            connection.execute(
                """
                INSERT INTO rag.sections (
                    book_id, section_id, content, content_sha256,
                    subject, grade, chapter_id, lesson_id, metadata, embedding
                )
                VALUES (
                    %(book_id)s, %(section_id)s, %(content)s, %(content_sha256)s,
                    %(subject)s, %(grade)s, %(chapter_id)s, %(lesson_id)s,
                    %(metadata)s, %(embedding)s
                )
                ON CONFLICT (book_id, section_id) DO UPDATE SET
                    content = EXCLUDED.content,
                    content_sha256 = EXCLUDED.content_sha256,
                    subject = EXCLUDED.subject,
                    grade = EXCLUDED.grade,
                    chapter_id = EXCLUDED.chapter_id,
                    lesson_id = EXCLUDED.lesson_id,
                    metadata = EXCLUDED.metadata,
                    embedding = EXCLUDED.embedding,
                    updated_at = now()
                """,
                {
                    "book_id": book_id,
                    "section_id": record["id"],
                    "content": record["text_for_embedding"],
                    "content_sha256": content_sha256,
                    "subject": metadata["subject"],
                    "grade": metadata["grade"],
                    "chapter_id": metadata["chapter_id"],
                    "lesson_id": metadata["lesson_id"],
                    "metadata": Jsonb(metadata),
                    "embedding": Vector(embedding),
                },
            )
            if owns_connection:
                connection.commit()

    def ingest_corpus(self, entries, *, overwrite=False, model_id, embedding_profile=None):
        """Publish all selected books and their manifests in one transaction."""
        books = sorted({entry[0] for entry in entries})
        with self.connect() as connection:
            register_vector(connection)
            connection.execute("SELECT pg_advisory_xact_lock(72841321)")
            if not overwrite:
                for book in books:
                    previous = connection.execute("SELECT model_id,dimensions,embedding_profile FROM rag.book_manifest WHERE book_id = %s", (book,)).fetchone()
                    count = connection.execute("SELECT count(*) AS count FROM rag.sections WHERE book_id = %s", (book,)).fetchone()['count']
                    if count and (not previous or previous['model_id'] != model_id or previous['dimensions'] != VECTOR_DIMENSIONS or (embedding_profile is not None and previous.get('embedding_profile') != embedding_profile)):
                        raise ValueError('Append requires a matching registered embedding model; use explicit overwrite')
            if overwrite:
                for book in books:
                    connection.execute("DELETE FROM rag.sections WHERE book_id = %s", (book,))
            for book, record, embedding, checksum in entries:
                self.upsert_section(book, record, embedding, checksum, connection=connection)
            for book in books:
                rows = connection.execute("SELECT book_id, section_id, content, content_sha256, metadata FROM rag.sections WHERE book_id = %s", (book,)).fetchall()
                manifest = corpus_manifest(rows, model_id)
                connection.execute("""INSERT INTO rag.book_manifest (book_id,corpus_version,curriculum_sha256,document_count,model_id,dimensions,embedding_profile)
                    VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (book_id) DO UPDATE SET
                    corpus_version=EXCLUDED.corpus_version,curriculum_sha256=EXCLUDED.curriculum_sha256,
                    document_count=EXCLUDED.document_count,model_id=EXCLUDED.model_id,dimensions=EXCLUDED.dimensions,embedding_profile=EXCLUDED.embedding_profile""",
                    (book, manifest['corpus_version'],manifest['curriculum_sha256'],manifest['document_count'],model_id,manifest['dimensions'],Jsonb(embedding_profile or {})))
            connection.commit()

    def read_corpus(self):
        with self.connect() as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            rows = connection.execute("SELECT book_id,section_id,content,content_sha256,metadata FROM rag.sections").fetchall()
            books = connection.execute("SELECT * FROM rag.book_manifest").fetchall()
        return list(rows), list(books)

    def delete_book_sections(self, book_id: str) -> int:
        with self.connect() as connection:
            result = connection.execute(
                "DELETE FROM rag.sections WHERE book_id = %(book_id)s",
                {"book_id": book_id},
            )
            connection.commit()
        return result.rowcount

    def vector_search(
        self,
        query_embedding: Sequence[float],
        match_count: int = 5,
        subject: str | None = None,
        grade: int | None = None,
        book_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if len(query_embedding) != VECTOR_DIMENSIONS:
            raise ValueError(
                f"Expected {VECTOR_DIMENSIONS} embedding dimensions, "
                f"got {len(query_embedding)}"
            )
        with self.connect() as connection:
            register_vector(connection)
            rows = connection.execute(
                """
                SELECT * FROM rag.vector_search(
                    %(query_embedding)s::vector,
                    %(match_count)s::integer,
                    %(subject)s::text,
                    %(grade)s::smallint,
                    %(book_id)s::text
                )
                """,
                {
                    "query_embedding": Vector(query_embedding),
                    "match_count": match_count,
                    "subject": canonical_subject(subject) if subject is not None else None,
                    "grade": grade,
                    "book_id": book_id,
                },
            ).fetchall()
        return list(rows)
