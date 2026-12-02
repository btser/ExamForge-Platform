from __future__ import annotations

import copy
import unittest

from rag.corpus_contract import corpus_manifest, verify_manifest
from rag.embedding import embedding_profile


def document(section_id="toan12_ch06_l18_s01", content="Xác suất có điều kiện"):
    return {
        "book_id": "math12_kntt",
        "section_id": section_id,
        "content": content,
        "metadata": {
            "subject": "Toán", "grade": 12,
            "chapter_id": "toan12_ch06", "lesson_id": "toan12_ch06_l18",
        },
    }


class CorpusContractTests(unittest.TestCase):
    def test_manifest_is_order_independent_and_excludes_biology_10(self):
        first = document()
        second = document("toan12_ch06_l19_s01", "Biến cố độc lập")
        bio10 = {
            "book_id": "biology10", "section_id": "bio10_ch01_l01_s01",
            "content": "Excluded", "metadata": {
                "subject": "Sinh Học", "grade": 10,
                "chapter_id": "sinhhoc10_ch01", "lesson_id": "sinhhoc10_ch01_l01",
            },
        }
        a = corpus_manifest([first, second, bio10], "model-v1", 1024)
        b = corpus_manifest([bio10, second, first], "model-v1", 1024)
        self.assertEqual(a, b)
        self.assertEqual(a["document_count"], 2)
        self.assertEqual(a["model_id"], "model-v1")

    def test_duplicate_identity_and_bad_content_checksum_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Duplicate corpus section identity"):
            corpus_manifest([document(), document()])
        tampered = document()
        tampered["content_sha256"] = "not-the-content-hash"
        with self.assertRaisesRegex(ValueError, "checksum"):
            corpus_manifest([tampered])

    def test_matching_lexical_vector_and_per_book_manifests_verify(self):
        docs = [document(), document("toan12_ch06_l19_s01", "Biến cố độc lập")]
        lexical_manifest = corpus_manifest(docs)
        book_manifest = corpus_manifest(docs, "embedding-v1", 1024)
        vector_books = [{"book_id": "math12_kntt", **book_manifest}]
        verified = verify_manifest(
            docs, lexical_manifest, copy.deepcopy(docs), vector_books, "embedding-v1",
        )
        self.assertEqual(verified["corpus_version"], lexical_manifest["corpus_version"])

    def test_changed_vector_rows_fail_before_retrieval(self):
        lexical_docs = [document()]
        lexical_manifest = corpus_manifest(lexical_docs)
        changed_vectors = [document(content="Changed after indexing")]
        vector_books = [{
            "book_id": "math12_kntt",
            **corpus_manifest(changed_vectors, "embedding-v1", 1024),
        }]
        with self.assertRaisesRegex(RuntimeError, "corpus or curriculum version mismatch"):
            verify_manifest(lexical_docs, lexical_manifest, changed_vectors, vector_books, "embedding-v1")

    def test_wrong_book_model_manifest_is_rejected(self):
        docs = [document()]
        lexical_manifest = corpus_manifest(docs)
        wrong_book = {"book_id": "math12_kntt", **corpus_manifest(docs, "other-model", 1024)}
        with self.assertRaisesRegex(RuntimeError, "model or book manifest mismatch"):
            verify_manifest(docs, lexical_manifest, docs, [wrong_book], "embedding-v1")

    def test_expected_embedding_profile_rejects_unprofiled_legacy_book(self):
        docs = [document()]
        lexical_manifest = corpus_manifest(docs)
        legacy_book = {"book_id": "math12_kntt", **corpus_manifest(docs, "embedding-v1", 1024)}
        profile = embedding_profile()
        with self.assertRaisesRegex(RuntimeError, "embedding profile mismatch"):
            verify_manifest(docs, lexical_manifest, docs, [legacy_book], "embedding-v1", profile)

    def test_matching_embedding_profile_is_accepted(self):
        docs = [document()]
        lexical_manifest = corpus_manifest(docs)
        profile = embedding_profile()
        book = {
            "book_id": "math12_kntt",
            **corpus_manifest(docs, "Qwen/Qwen3-Embedding-0.6B", 1024),
            "embedding_profile": profile,
        }
        verified = verify_manifest(
            docs, lexical_manifest, docs, [book], "Qwen/Qwen3-Embedding-0.6B", profile,
        )
        self.assertEqual(verified["document_count"], 1)


if __name__ == "__main__":
    unittest.main()
