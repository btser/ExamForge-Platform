"""Ingest embedding-record JSON files into the local pgvector database."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

from sentence_transformers import SentenceTransformer

from .db import PgVectorStore, VECTOR_DIMENSIONS
from .curriculum import canonical_metadata, excluded_metadata
from .embedding import (DEFAULT_MODEL, DEFAULT_MAX_SEQ_LENGTH, DEFAULT_DOCUMENT_BATCH_SIZE,
                        load_embedding_model, encode_documents, embedding_profile)


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_SOURCE_DIR = Path(os.getenv("RAG_CORPUS_DIR", str(REPOSITORY_ROOT / ".runtime" / "rag" / "corpus")))


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_records(source_path: Path) -> tuple[dict, list[dict]]:
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    records = payload.get("embedding_records")
    if not isinstance(records, list) or not records:
        raise ValueError("embedding_records must be a non-empty list")
    records = [{**r, "metadata": canonical_metadata(r["metadata"])}
               for r in records if not excluded_metadata(r["metadata"])]
    return payload, records


def get_source_paths(source: Path | None) -> list[Path]:
    if source is not None:
        if not source.is_file():
            raise ValueError(f"Source JSON file does not exist: {source}")
        return [source]

    source_paths = sorted(DEFAULT_SOURCE_DIR.glob("*.json"))
    if not source_paths:
        raise ValueError(f"No JSON files found in: {DEFAULT_SOURCE_DIR}")
    return source_paths


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--source",
        type=Path,
        help="Ingest only this JSON file; defaults to every JSON file in the configured RAG corpus directory",
    )
    parser.add_argument(
        "--book-id",
        help="Overrides the top-level book_id in the source JSON",
    )
    parser.add_argument(
        "--mode",
        choices=("append", "overwrite"),
        default=None,
        help=(
            "For --source: append (default) keeps existing sections, while "
            "overwrite atomically replaces the selected book. Full-folder ingestion "
            "also defaults to append."
        ),
    )
    parser.add_argument("--model", default=os.getenv("RAG_MODEL", DEFAULT_MODEL))
    parser.add_argument("--device", default=os.getenv("RAG_DEVICE", "cpu"), help="Embedding device; defaults to cpu")
    parser.add_argument("--max-seq-length", type=int, default=int(os.getenv("RAG_MAX_SEQ_LENGTH", str(DEFAULT_MAX_SEQ_LENGTH))))
    parser.add_argument("--batch-size", type=int, default=int(os.getenv("RAG_DOCUMENT_BATCH_SIZE", str(DEFAULT_DOCUMENT_BATCH_SIZE))))
    parser.add_argument("--revision", default=os.getenv("RAG_MODEL_REVISION"))
    parser.add_argument(
        "--dsn",
        default=None,
        help="PostgreSQL DSN; defaults to RAG_DATABASE_URL",
    )
    args = parser.parse_args()

    from .runtime import database_dsn
    args.dsn = database_dsn(args.dsn)

    try:
        source_paths = get_source_paths(args.source)
    except ValueError as error:
        parser.error(str(error))

    if args.book_id and len(source_paths) != 1:
        parser.error("--book-id can only be used together with --source")

    mode = args.mode or "append"
    source_data: list[tuple[Path, list[dict], str]] = []
    for source_path in source_paths:
        payload, records = load_records(source_path)
        book_id = args.book_id or payload.get("book_id")
        if not book_id:
            raise ValueError(
                f"Add top-level book_id to {source_path} or pass --book-id with --source"
            )
        source_data.append((source_path, records, book_id))

    model = load_embedding_model(
        args.model, device=args.device, max_seq_length=args.max_seq_length,
        local_files_only=True, revision=args.revision, model_factory=SentenceTransformer,
    )

    store = PgVectorStore(args.dsn)
    
    entries = []
    total_records = 0
    for source_path, records, book_id in source_data:
        if not records:
            print(f"Skipped excluded curriculum: {source_path.name}")
            continue
        texts = [record["text_for_embedding"] for record in records]
        vectors = encode_documents(
            model, texts, model_name=args.model, batch_size=args.batch_size,
            show_progress_bar=True,
        )
        if vectors.shape != (len(records), VECTOR_DIMENSIONS):
            raise ValueError(
                f"Expected ({len(records)}, {VECTOR_DIMENSIONS}) vectors; got {vectors.shape}"
            )

        for record, vector in zip(records, vectors):
            entries.append((book_id,record,vector.tolist(),sha256_text(record["text_for_embedding"])))
        total_records += len(records)
        print(
            f"Prepared {len(records)} sections from {source_path.name} "
            f"for book_id={book_id}"
        )

    store.ingest_corpus(entries, overwrite=mode == "overwrite", model_id=args.model, embedding_profile=embedding_profile(args.model, revision=args.revision, max_seq_length=args.max_seq_length))
    print(
        f"Ingested {total_records} sections from {len(source_paths)} file(s) "
        f"with mode={mode}"
    )


if __name__ == "__main__":
    main()
