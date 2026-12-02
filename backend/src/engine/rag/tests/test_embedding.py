from __future__ import annotations

import unittest
from unittest.mock import patch
from unittest.mock import MagicMock

import numpy as np

from rag import embedding
from rag.db import VECTOR_DIMENSIONS as DATABASE_VECTOR_DIMENSIONS


class EmbeddingPolicyTests(unittest.TestCase):
    def test_defaults_match_qwen_cpu_1024_profile(self):
        self.assertEqual(embedding.DEFAULT_MODEL, "Qwen/Qwen3-Embedding-0.6B")
        self.assertEqual(embedding.VECTOR_DIMENSIONS, 1024)
        self.assertEqual(DATABASE_VECTOR_DIMENSIONS, embedding.VECTOR_DIMENSIONS)
        self.assertEqual(embedding.DEFAULT_MAX_SEQ_LENGTH, 2048)
        self.assertEqual(embedding.DEFAULT_QUERY_BATCH_SIZE, 1)
        profile = embedding.embedding_profile()
        self.assertEqual(profile["model_id"], embedding.DEFAULT_MODEL)
        self.assertEqual(profile["dimensions"], 1024)
        self.assertEqual(profile["query_prompt_policy"], "exam-curriculum-v1")
        self.assertEqual(profile["document_prompt_policy"], "plain-v1")

    def test_loader_uses_cpu_cache_and_qwen_safe_tokenizer_without_downloading(self):
        model = MagicMock()
        factory = MagicMock(return_value=model)
        with patch.dict("os.environ", {}, clear=True):
            loaded = embedding.load_embedding_model(model_factory=factory)
        self.assertIs(loaded, model)
        factory.assert_called_once_with(
            "Qwen/Qwen3-Embedding-0.6B",
            device="cpu", local_files_only=True, trust_remote_code=False,
            cache_folder=str(embedding.DEFAULT_MODEL_CACHE),
            tokenizer_kwargs={"padding_side": "left"},
        )
        self.assertEqual(model.max_seq_length, 2048)

    def test_revision_and_sequence_length_are_forwarded(self):
        model = MagicMock()
        factory = MagicMock(return_value=model)
        embedding.load_embedding_model(
            "Qwen/Qwen3-Embedding-0.6B", device="cpu", max_seq_length=1536,
            revision="immutable-commit", model_factory=factory,
            cache_folder="C:/model-cache",
        )
        self.assertEqual(factory.call_args.kwargs["revision"], "immutable-commit")
        self.assertEqual(factory.call_args.kwargs["cache_folder"], "C:/model-cache")
        self.assertEqual(factory.call_args.kwargs["local_files_only"], True)
        self.assertEqual(model.max_seq_length, 1536)
        with self.assertRaisesRegex(ValueError, "max_seq_length"):
            embedding.load_embedding_model(max_seq_length=0, model_factory=factory)

    def test_qwen_prompt_is_applied_to_queries_only(self):
        model = MagicMock()
        model.encode.return_value = np.zeros((1, 1024), dtype=np.float32)
        query = "Câu hỏi về xác suất có điều kiện"
        embedding.encode_queries(model, [query])
        call = model.encode.call_args
        self.assertEqual(call.args[0], [query])
        self.assertIn("Instruct: ", call.kwargs["prompt"])
        self.assertIn("\nQuery: ", call.kwargs["prompt"])
        self.assertTrue(call.kwargs["normalize_embeddings"])
        self.assertTrue(call.kwargs["convert_to_numpy"])
        self.assertEqual(call.kwargs["batch_size"], 1)

        document = "Bài học trình bày xác suất có điều kiện."
        embedding.encode_documents(model, [document])
        document_call = model.encode.call_args
        self.assertEqual(document_call.args[0], [document])
        self.assertEqual(document_call.kwargs["prompt"], "")
        self.assertTrue(document_call.kwargs["normalize_embeddings"])
        self.assertEqual(document_call.kwargs["batch_size"], 2)

    def test_non_qwen_model_uses_plain_queries_and_documents(self):
        model = MagicMock()
        model.encode.return_value = np.zeros((1, 1024), dtype=np.float32)
        legacy = "AITeamVN/Vietnamese_Embedding"
        embedding.encode_queries(model, ["query"], model_name=legacy)
        self.assertEqual(model.encode.call_args.kwargs["prompt"], "")
        profile = embedding.embedding_profile(legacy)
        self.assertEqual(profile["query_prompt_policy"], "plain-v1")
        embedding.encode_documents(model, ["document"], model_name=legacy)
        self.assertEqual(model.encode.call_args.kwargs["prompt"], "")

    def test_embedding_width_mismatch_is_rejected(self):
        model = MagicMock()
        model.encode.return_value = np.zeros((1, 768), dtype=np.float32)
        with self.assertRaisesRegex(ValueError, r"Expected \(1, 1024\)"):
            embedding.encode_queries(model, ["query"])
        with self.assertRaisesRegex(ValueError, r"Expected \(1, 1024\)"):
            embedding.encode_documents(model, ["document"])

    def test_empty_batch_has_fixed_1024_width_without_calling_model(self):
        model = MagicMock()
        result = embedding.encode_documents(model, [])
        self.assertEqual(result.shape, (0, 1024))
        model.encode.assert_not_called()


if __name__ == "__main__":
    unittest.main()
