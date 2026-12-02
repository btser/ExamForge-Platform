from __future__ import annotations

import threading
from pathlib import Path
import unittest
from unittest.mock import patch

from rag import runtime


class RuntimeScopeTests(unittest.TestCase):
    def setUp(self):
        self.searcher = type("FakeSearcher", (), {})()
        self.searcher.subject = "stale-subject"
        self.searcher.grade = 12
        self.searcher.book_id = "stale-book"
        self.searcher._prepared_rewrites = {"old-query": object()}
        self.searcher.bm25_index = type("FakeIndex", (), {"index_dir": Path("fake-index")})()
        self.searcher.model_name = "fake-model"
        self.searcher._corpus_version = "stable-corpus"

    def _patch_scope_readiness(self, version="stable-corpus"):
        self.enterContext(patch("rag.runtime.database_dsn", return_value="postgresql://test"))
        self.enterContext(patch(
            "rag.runtime.verify_readiness",
            return_value={"corpus_version": version},
        ))

    def test_scope_sets_and_clears_filters_even_when_job_fails(self):
        self._patch_scope_readiness()
        with patch("rag.runtime.get_searcher", return_value=self.searcher):
            with self.assertRaisesRegex(RuntimeError, "classification failed"):
                with runtime.job_scope("Toán", 10) as scoped:
                    self.assertIs(scoped, self.searcher)
                    self.assertEqual(scoped.subject, "Toán")
                    self.assertEqual(scoped.grade, 10)
                    self.assertIsNone(scoped.book_id)
                    scoped._prepared_rewrites["current-query"] = object()
                    raise RuntimeError("classification failed")

        self.assertIsNone(self.searcher.subject)
        self.assertIsNone(self.searcher.grade)
        self.assertIsNone(self.searcher.book_id)
        self.assertEqual(self.searcher._prepared_rewrites, {})

    def test_next_job_gets_its_own_scope_after_failed_job(self):
        self._patch_scope_readiness()
        seen = []
        with patch("rag.runtime.get_searcher", return_value=self.searcher):
            try:
                with runtime.job_scope("Toán", 10):
                    raise RuntimeError("fail first")
            except RuntimeError:
                pass
            with runtime.job_scope("Vật Lí", 11) as scoped:
                seen.append((scoped.subject, scoped.grade, scoped.book_id))

        self.assertEqual(seen, [("Vật Lí", 11, None)])
        self.assertIsNone(self.searcher.subject)
        self.assertIsNone(self.searcher.grade)
        self.assertIsNone(self.searcher.book_id)

    def test_corpus_change_after_job_is_rejected_and_scope_is_cleared(self):
        self._patch_scope_readiness("changed-corpus")
        with patch("rag.runtime.get_searcher", return_value=self.searcher):
            with self.assertRaises(runtime.CorpusChangedError):
                with runtime.job_scope("Toán", 10):
                    self.searcher._prepared_rewrites["in-flight"] = object()
        self.assertIsNone(self.searcher.subject)
        self.assertIsNone(self.searcher.grade)
        self.assertIsNone(self.searcher.book_id)
        self.assertEqual(self.searcher._prepared_rewrites, {})

    def test_batch_lock_serializes_searcher_scope(self):
        self._patch_scope_readiness()
        entered = threading.Event()
        release = threading.Event()
        second_entered = threading.Event()
        errors = []

        def first_job():
            try:
                with runtime.job_scope("Toán", 10):
                    entered.set()
                    if not release.wait(2):
                        errors.append("first job timed out")
            except Exception as exc:
                errors.append(str(exc))

        def second_job():
            try:
                if not entered.wait(2):
                    errors.append("first job did not enter")
                    return
                with runtime.job_scope("Vật Lí", 11):
                    second_entered.set()
            except Exception as exc:
                errors.append(str(exc))

        with patch("rag.runtime.get_searcher", return_value=self.searcher):
            first = threading.Thread(target=first_job)
            second = threading.Thread(target=second_job)
            first.start()
            second.start()
            self.assertTrue(entered.wait(1))
            self.assertFalse(second_entered.wait(0.05))
            release.set()
            first.join(2)
            second.join(2)

        self.assertEqual(errors, [])
        self.assertTrue(second_entered.is_set())
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())


if __name__ == "__main__":
    unittest.main()
