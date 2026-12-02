from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from rag import runtime
from rag.corpus_contract import corpus_manifest
from rag.embedding import (
    DEFAULT_MODEL,
    DEFAULT_MODEL_CACHE,
    DEFAULT_MAX_SEQ_LENGTH,
    DEFAULT_QUERY_BATCH_SIZE,
)


class RuntimeEmbeddingConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.old_searcher = runtime._searcher
        self.old_key = runtime._searcher_key
        runtime._searcher = None
        runtime._searcher_key = None

    def tearDown(self):
        runtime._searcher = self.old_searcher
        runtime._searcher_key = self.old_key

    def test_default_runtime_config_is_local_cpu_qwen_1024(self):
        fake_searcher = MagicMock()
        fake_searcher.bm25_index.documents = []
        with patch.dict(os.environ, {}, clear=True):
            os.environ["DB_NAME"] = "examforge_test"
            with (
                patch("rag.runtime.database_dsn", return_value="postgresql://examforge_test"),
                patch("rag.runtime.verify_readiness", return_value=corpus_manifest([])),
                patch("rag.search.HybridSearcher", return_value=fake_searcher) as constructor,
            ):
                searcher = runtime.get_searcher()

        self.assertIs(searcher, fake_searcher)
        kwargs = constructor.call_args.kwargs
        self.assertEqual(kwargs["model_name"], DEFAULT_MODEL)
        self.assertEqual(kwargs["device"], "cpu")
        self.assertEqual(kwargs["max_seq_length"], DEFAULT_MAX_SEQ_LENGTH)
        self.assertEqual(kwargs["query_batch_size"], DEFAULT_QUERY_BATCH_SIZE)
        self.assertTrue(kwargs["local_files_only"])
        self.assertIsNone(kwargs["model_revision"])
        self.assertEqual(kwargs["model_cache"], DEFAULT_MODEL_CACHE)

    def test_explicit_runtime_model_settings_are_forwarded_without_download(self):
        fake_searcher = MagicMock()
        fake_searcher.bm25_index.documents = []
        environment = {
            "DB_NAME": "examforge_test",
            "RAG_MODEL": "Qwen/Qwen3-Embedding-0.6B",
            "RAG_DEVICE": "cpu",
            "RAG_MAX_SEQ_LENGTH": "1024",
            "RAG_QUERY_BATCH_SIZE": "3",
            "RAG_MODEL_REVISION": "pinned-commit",
            "RAG_MODEL_CACHE": "C:/fake/hf-cache",
        }
        with patch.dict(os.environ, environment, clear=True):
            with (
                patch("rag.runtime.database_dsn", return_value="postgresql://examforge_test"),
                patch("rag.runtime.verify_readiness", return_value=corpus_manifest([])),
                patch("rag.search.HybridSearcher", return_value=fake_searcher) as constructor,
            ):
                runtime.get_searcher()

        kwargs = constructor.call_args.kwargs
        self.assertEqual(kwargs["model_name"], environment["RAG_MODEL"])
        self.assertEqual(kwargs["max_seq_length"], 1024)
        self.assertEqual(kwargs["query_batch_size"], 3)
        self.assertTrue(kwargs["local_files_only"])
        self.assertEqual(kwargs["model_revision"], "pinned-commit")
        self.assertEqual(kwargs["model_cache"], Path(environment["RAG_MODEL_CACHE"]))

    def test_pipeline_fingerprint_tracks_model_snapshot_index_and_retrieval_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "model"
            model.mkdir()
            (model / "config.json").write_text('{"model_type":"fixture"}', encoding="utf-8")
            weights = model / "model.safetensors"
            weights.write_bytes(b"weights-v1")
            index = root / "bm25"
            index.mkdir()
            manifest = index / "manifest.json"
            manifest.write_text('{"corpus_version":"one"}', encoding="utf-8")
            config = {
                "model_name": str(model), "model_cache": root / "cache", "model_revision": "rev-1",
                "max_seq_length": 2048, "bm25_index": index, "top_k": 5,
                "candidate_k": 10, "rerank": False, "rerank_model": "fixture-reranker",
                "formula_rewrite": False, "method_rewrite": False, "query_batch_size": 1,
            }
            with (
                patch("rag.runtime.database_dsn", return_value="postgresql://fixture"),
                patch("rag.runtime.verify_readiness", return_value={
                    "corpus_version": "one", "curriculum_sha256": "curriculum-sha",
                }),
                patch("rag.runtime.searcher_config", side_effect=lambda: dict(config)),
                patch("rag.runtime.enabled", return_value=False),
            ):
                initial = runtime.pipeline_state()
                config["top_k"] = 7
                changed_retrieval = runtime.pipeline_state()
                config["top_k"] = 5
                manifest.write_text('{"corpus_version":"two"}', encoding="utf-8")
                changed_index = runtime.pipeline_state()
                manifest.write_text('{"corpus_version":"one"}', encoding="utf-8")
                weights.write_bytes(b"weights-v2")
                changed_model = runtime.pipeline_state()

        self.assertTrue(initial["cacheable"])
        self.assertNotEqual(initial["fingerprint"], changed_retrieval["fingerprint"])
        self.assertNotEqual(initial["fingerprint"], changed_index["fingerprint"])
        self.assertNotEqual(initial["fingerprint"], changed_model["fingerprint"])

    def test_missing_local_weight_snapshot_is_not_cacheable_without_loading_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            index = root / "bm25"
            index.mkdir()
            (index / "manifest.json").write_text("{}", encoding="utf-8")
            config = {
                "model_name": str(root / "missing-model"), "model_cache": root / "cache",
                "model_revision": None, "max_seq_length": 2048,
                "bm25_index": index, "top_k": 5,
            }
            with (
                patch("rag.runtime.database_dsn", return_value="postgresql://fixture"),
                patch("rag.runtime.verify_readiness", return_value={
                    "corpus_version": "one", "curriculum_sha256": "curriculum-sha",
                }),
                patch("rag.runtime.searcher_config", return_value=config),
                patch("rag.runtime.enabled", return_value=False),
            ):
                state = runtime.pipeline_state()

        self.assertFalse(state["cacheable"])


if __name__ == "__main__":
    unittest.main()
