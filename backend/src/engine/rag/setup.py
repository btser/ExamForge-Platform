"""Explicit provisioning commands; importing this module performs no setup."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import re
from pathlib import Path

from .embedding import DEFAULT_MODEL, DEFAULT_MODEL_CACHE

ROOT = Path(__file__).resolve().parents[4]


def download_model(model_id, cache_dir: Path, revision=None):
    """Download only when explicitly requested, into the ignored model cache."""
    local = Path(model_id).expanduser()
    if local.is_dir():
        return str(local.resolve())
    from huggingface_hub import snapshot_download

    return snapshot_download(
        repo_id=model_id,
        revision=revision or "main",
        cache_dir=str(cache_dir),
        allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model", "*.tiktoken"],
    )


def apply_migrations():
    """Apply additive RAG migrations in the configured ExamForge DB only."""
    from .db import PgVectorStore
    from .runtime import database_dsn

    with PgVectorStore(database_dsn()).connect() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(72841322)")
        for migration in sorted((Path(__file__).parent / "migrations").glob("*.sql")):
            connection.execute(migration.read_text(encoding="utf-8"))
        connection.commit()


def _model_cached(model_id, cache_dir, revision):
    local = Path(model_id).expanduser()

    def resolve(filename):
        if local.is_dir():
            candidate = local / filename
            return str(candidate) if candidate.is_file() else None
        from huggingface_hub import try_to_load_from_cache

        found = try_to_load_from_cache(
            model_id, filename, revision=revision or "main", cache_dir=str(cache_dir),
        )
        return found if isinstance(found, str) else None

    if not resolve("config.json"):
        return False
    if resolve("model.safetensors"):
        return True
    index = resolve("model.safetensors.index.json")
    if index:
        shards = set(json.loads(Path(index).read_text(encoding="utf-8"))["weight_map"].values())
        return bool(shards) and all(resolve(shard) for shard in shards)
    return False


def check_environment(model_id, cache_dir: Path, revision=None, check_db=False):
    """Default checks are local-only and never download or mutate a database."""
    dependencies = {}
    for package in ("sentence-transformers", "transformers", "huggingface-hub", "pgvector", "psycopg"):
        try:
            dependencies[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            dependencies[package] = None
    cached = _model_cached(model_id, cache_dir, revision) if dependencies["huggingface-hub"] or Path(model_id).is_dir() else False
    compatible = True
    for package, minimum, maximum in (("transformers", (4, 51), (5, 0)),
                                       ("sentence-transformers", (3, 4), (6, 0)),
                                       ("huggingface-hub", (0, 30), (1, 0))):
        numbers = re.match(r"^(\d+)\.(\d+)", dependencies[package] or "")
        compatible = compatible and bool(numbers) and minimum <= tuple(map(int, numbers.groups())) < maximum
    database = {"configured": bool(os.getenv("DB_NAME")), "checked": False}
    if check_db:
        from .db import PgVectorStore
        from .runtime import database_dsn

        with PgVectorStore(database_dsn()).connect() as connection:
            connection.execute("SET TRANSACTION READ ONLY")
            available = connection.execute(
                "SELECT default_version FROM pg_available_extensions WHERE name = 'vector'",
            ).fetchone()
            installed = connection.execute(
                "SELECT extversion FROM pg_extension WHERE extname = 'vector'",
            ).fetchone()
        database.update(
            checked=True, pgvector_available=bool(available),
            pgvector_installed=bool(installed),
            pgvector_version=installed["extversion"] if installed else None,
        )
    return {
        "dependencies": dependencies,
        "versions_compatible": bool(compatible),
        "model": {"id": model_id, "revision": revision, "cache_dir": str(cache_dir), "cached": cached},
        "database": database,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Local dependency/cache checks (default)")
    parser.add_argument("--check-db", action="store_true", help="Read-only connection and pgvector checks")
    parser.add_argument("--download-model", action="store_true", help="Explicitly download model files")
    parser.add_argument("--migrate", action="store_true", help="Explicitly apply additive SQL in the existing DB")
    parser.add_argument("--model", default=None)
    parser.add_argument("--revision", default=None)
    parser.add_argument("--cache-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    from dotenv import load_dotenv

    load_dotenv(ROOT / "api" / ".env", override=False)
    model_id = args.model or os.getenv("RAG_MODEL") or DEFAULT_MODEL
    revision = args.revision or os.getenv("RAG_MODEL_REVISION") or None
    cache_dir = (args.cache_dir or Path(os.getenv("RAG_MODEL_CACHE") or DEFAULT_MODEL_CACHE)).expanduser().resolve()
    actions = []
    try:
        if args.download_model:
            snapshot = download_model(model_id, cache_dir, revision)
            actions.append({"action": "download_model", "snapshot": snapshot})
        if args.migrate:
            apply_migrations()
            actions.append({"action": "migrate", "status": "completed"})
        report = check_environment(model_id, cache_dir, revision, check_db=args.check_db)
        report["actions"] = actions
        print(json.dumps(report, ensure_ascii=False, indent=2))
        dependencies_ok = all(report["dependencies"].values()) and report.get("versions_compatible", True)
        model_ok = report["model"]["cached"]
        database_ok = not args.check_db or report["database"].get("pgvector_installed", False)
        return 0 if dependencies_ok and model_ok and database_ok else 1
    except Exception as error:
        # Driver/hub errors can contain connection credentials or access tokens.
        print(json.dumps({"error": type(error).__name__, "actions": actions,
                          "message": "Setup failed; check dependencies, model access and database configuration."}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
