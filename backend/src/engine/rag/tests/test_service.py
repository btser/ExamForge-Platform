from __future__ import annotations

import copy
import unittest
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from rag.service import classify_import


def doc(text: str) -> dict:
    return {"type": "doc", "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": text}]}
    ]}


def parsed_item(public_id="draft-1", subject="Toán"):
    return {
        "table_question": {
            "public_id": public_id, "parent_id": None, "question_type": "mc",
            "content": doc("Question about probability"), "solution": doc("Answer"),
            "chapter": "Teacher label", "lesson": "Teacher label",
        },
        "table_images": [],
        "table_details": {"records": [{"content": doc("Option A"), "is_correct": True}]},
    }


def candidate():
    return {
        "book_id": "math12", "section_id": "toan12_ch06_l18_s01",
        "rank": 1, "content": "Xác suất có điều kiện",
        "metadata": {
            "subject": "Toán", "grade": 12,
            "chapter_id": "toan12_ch06", "lesson_id": "toan12_ch06_l18",
        },
    }


class ImportServiceTests(unittest.TestCase):
    def test_all_cache_hits_reuse_without_loading_searcher(self):
        item = parsed_item()
        state = {"fingerprint": "pipeline-v1", "cacheable": True}
        searcher = MagicMock()
        searcher.classify.return_value = {"candidates": [candidate()]}
        with patch("rag.service.runtime.enabled", return_value=True), patch(
            "rag.service.runtime.pipeline_state", side_effect=[state, state, state, state]
        ), patch("rag.service.runtime.job_scope", return_value=nullcontext(searcher)) as scope:
            first = classify_import([item], "Toán", 12, cache={}, run_token="run-1")
            self.assertEqual(first["counters"]["classified_new"], 1)
            self.assertEqual(len(first["cache_updates"]), 1)
            second = classify_import(
                [item], "Toán", 12, cache=first["cache_updates"], run_token="run-2",
            )
        self.assertEqual(second["counters"]["reused"], 1)
        self.assertTrue(second["suggestions"][0]["reused"])
        self.assertEqual(second["suggestions"][0]["source_run_token"], "run-1")
        self.assertEqual(second["cache_updates"], {})
        self.assertEqual(scope.call_count, 1)
        self.assertEqual(searcher.classify.call_count, 1)

    def test_changed_question_only_reclassifies_that_draft_in_large_snapshot(self):
        drafts = [parsed_item(f"draft-{index}") for index in range(1005)]
        state = {"fingerprint": "pipeline-v1", "cacheable": True}
        searcher = MagicMock()
        searcher.classify.return_value = {"candidates": [candidate()]}
        with patch("rag.service.runtime.enabled", return_value=True), patch(
            "rag.service.runtime.pipeline_state", side_effect=[state, state, state, state]
        ), patch("rag.service.runtime.job_scope", return_value=nullcontext(searcher)):
            first = classify_import(drafts, "Toán", 12, cache={}, run_token="run-1")
            edited = copy.deepcopy(drafts)
            edited[501]["table_question"]["content"] = doc("Only this question changed")
            second = classify_import(
                edited, "Toán", 12, cache=first["cache_updates"], run_token="run-2",
            )
        self.assertEqual(first["counters"]["classified_new"], 1005)
        self.assertEqual(second["counters"]["classified_new"], 1)
        self.assertEqual(second["counters"]["reused"], 1004)
        self.assertEqual(searcher.classify.call_count, 1006)

    def test_parent_context_change_invalidates_only_dependent_child(self):
        parent1 = parsed_item("parent-1")
        parent1["table_question"]["question_type"] = "st"
        parent2 = parsed_item("parent-2")
        parent2["table_question"]["question_type"] = "st"
        child1 = parsed_item("child-1")
        child1["table_question"]["parent_id"] = "parent-1"
        child2 = parsed_item("child-2")
        child2["table_question"]["parent_id"] = "parent-2"
        drafts = [parent1, child1, parent2, child2]
        state = {"fingerprint": "pipeline-v1", "cacheable": True}
        searcher = MagicMock()
        searcher.classify.return_value = {"candidates": [candidate()]}
        with patch("rag.service.runtime.enabled", return_value=True), patch(
            "rag.service.runtime.pipeline_state", side_effect=[state, state, state, state]
        ), patch("rag.service.runtime.job_scope", return_value=nullcontext(searcher)):
            first = classify_import(drafts, "Toán", 12, cache={}, run_token="run-1")
            changed = copy.deepcopy(drafts)
            changed[0]["table_question"]["content"] = doc("Updated parent context")
            second = classify_import(
                changed, "Toán", 12, cache=first["cache_updates"], run_token="run-2",
            )
        self.assertEqual(first["counters"]["classified_new"], 2)
        self.assertEqual(second["counters"]["classified_new"], 1)
        self.assertEqual(second["counters"]["reused"], 1)
        self.assertEqual(searcher.classify.call_count, 3)
        by_id = {entry["draft_id"]: entry for entry in second["suggestions"]}
        self.assertFalse(by_id["child-1"]["reused"])
        self.assertTrue(by_id["child-2"]["reused"])

    def test_pipeline_fingerprint_change_invalidates_previous_result(self):
        item = parsed_item()
        first_state = {"fingerprint": "pipeline-v1", "cacheable": True}
        second_state = {"fingerprint": "pipeline-v2", "cacheable": True}
        searcher = MagicMock()
        searcher.classify.return_value = {"candidates": [candidate()]}
        with patch("rag.service.runtime.enabled", return_value=True), patch(
            "rag.service.runtime.pipeline_state", side_effect=[first_state, first_state, second_state, second_state]
        ), patch("rag.service.runtime.job_scope", return_value=nullcontext(searcher)):
            first = classify_import([item], "Toán", 12, cache={}, run_token="run-1")
            second = classify_import(
                [item], "Toán", 12, cache=first["cache_updates"], run_token="run-2",
            )
        self.assertEqual(second["counters"]["classified_new"], 1)
        self.assertEqual(second["counters"]["reused"], 0)
        self.assertEqual(searcher.classify.call_count, 2)

    def test_disabled_classification_returns_suggestions_without_loading_searcher(self):
        item = parsed_item()
        before = copy.deepcopy(item)
        progress = []
        with patch("rag.service.runtime.enabled", return_value=False), patch(
            "rag.service.runtime.job_scope", side_effect=AssertionError("must stay lazy")
        ):
            result = classify_import([item], "Toán", 12, lambda done, total: progress.append((done, total)))
        suggestion = result["suggestions"][0]
        self.assertEqual(suggestion["outcome"], "disabled")
        self.assertIsNone(suggestion["suggestion"])
        self.assertEqual(progress, [(1, 1)])
        self.assertEqual(item, before)

    def test_evidence_produces_suggestion_but_does_not_apply_it_to_draft(self):
        item = parsed_item()
        before = copy.deepcopy(item)
        searcher = MagicMock()
        searcher.classify.return_value = {"candidates": [candidate()]}
        progress = []
        with patch("rag.service.runtime.enabled", return_value=True), patch(
            "rag.service.runtime.job_scope", return_value=nullcontext(searcher)
        ):
            result = classify_import([item], "Toán", 12, lambda done, total: progress.append((done, total)))
        suggestion = result["suggestions"][0]
        self.assertEqual(suggestion["outcome"], "suggested")
        self.assertEqual(suggestion["suggestion"]["lesson"], "Bài 18. Xác suất có điều kiện")
        self.assertEqual(suggestion["evidence"][0]["section_id"], "toan12_ch06_l18_s01")
        self.assertEqual(progress, [(1, 1)])
        self.assertEqual(item, before)

    def test_biology_10_is_reported_unsupported_without_retrieval(self):
        item = parsed_item("bio-10", "Sinh Học")
        with patch("rag.service.runtime.enabled", return_value=True), patch(
            "rag.service.runtime.job_scope", side_effect=AssertionError("excluded scope must not search")
        ):
            result = classify_import([item], "Sinh Học", 10)
        self.assertEqual(result["suggestions"][0]["outcome"], "unsupported_scope")

    def test_runtime_failure_is_a_per_item_error(self):
        progress = []
        with patch("rag.service.runtime.enabled", return_value=True), patch(
            "rag.service.runtime.job_scope", side_effect=RuntimeError("driver detail")
        ):
            result = classify_import([parsed_item()], "Toán", 12, lambda done, total: progress.append((done, total)))
        suggestion = result["suggestions"][0]
        self.assertEqual(suggestion["outcome"], "error")
        self.assertEqual(suggestion["reason"], "runtime_unavailable")
        self.assertEqual(suggestion["error"], {"type": "RuntimeError"})
        self.assertNotIn("driver detail", str(suggestion))
        self.assertEqual(progress, [(1, 1)])


if __name__ == "__main__":
    unittest.main()
