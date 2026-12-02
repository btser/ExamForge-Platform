from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ENGINE = os.path.join(ROOT, "backend", "src", "engine")
API = os.path.join(ROOT, "api")
for path in (API, ENGINE):
    if path not in sys.path:
        sys.path.insert(0, path)


def _load_upload_router():
    """Load the real upload router while stubbing only unavailable API plumbing."""
    auth = types.ModuleType("auth")
    auth.get_current_teacher = lambda: {"user_id": 17}
    db = types.ModuleType("db")
    db.get_cursor = lambda: None
    jsonb = types.ModuleType("jsonb_utils")
    jsonb.to_jsonb = lambda value: value
    models = types.ModuleType("models")

    class UploadConfirmRequest(BaseModel):
        data: list[dict]
        grade: int
        subject: str
        job_id: str | None = None

    class UploadAsContestRequest(UploadConfirmRequest):
        title: str = ""

    models.UploadConfirmRequest = UploadConfirmRequest
    models.UploadAsContestRequest = UploadAsContestRequest
    replacements = {"auth": auth, "db": db, "jsonb_utils": jsonb, "models": models}
    previous = {name: sys.modules.get(name) for name in replacements}
    sys.modules.update(replacements)
    try:
        from routers import upload
        return upload
    finally:
        for name, original in previous.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original


upload = _load_upload_router()


def doc(text: str) -> dict:
    return {"type": "doc", "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": text}]}
    ]}


def item(public_id="draft-1"):
    return {
        "table_question": {
            "public_id": public_id, "parent_id": None, "question_type": "mc",
            "content": doc("Question text"), "solution": doc("Gold solution"),
        },
        "table_images": [],
        "table_details": {"target_table": "q_choice_details", "records": [
            {"content": doc("Choice A"), "is_correct": True},
            {"content": doc("Choice B"), "is_correct": False},
        ]},
    }


class _Future:
    def __init__(self):
        self.cancelled = False
        self.done = False
        self.callbacks = []

    def cancel(self):
        self.cancelled = True
        self._finish()
        return True

    def add_done_callback(self, callback):
        if self.done:
            callback(self)
        else:
            self.callbacks.append(callback)

    def _finish(self):
        if self.done:
            return
        self.done = True
        for callback in self.callbacks:
            callback(self)
        self.callbacks.clear()


class _Executor:
    def __init__(self):
        self.calls = []
        self.futures = []

    def submit(self, fn, *args):
        self.calls.append((fn, args))
        future = _Future()
        self.futures.append(future)
        return future


class UploadRagApiTests(unittest.TestCase):
    def setUp(self):
        upload._jobs.clear()
        upload._rag_futures.clear()
        upload._rag_executor = _Executor()
        upload._rag_slots = __import__("threading").BoundedSemaphore(4)
        self.original_enabled = os.environ.get("RAG_ENABLED")
        os.environ["RAG_ENABLED"] = "true"
        self.parsed = [item()]
        upload._jobs["job-1"] = {
            "status": "done", "progress": 0, "total": 0,
            "result": self.parsed, "teacher_id": 17,
            "job_dir": "", "created_at": 0,
        }
        self.service = types.ModuleType("rag.service")
        self.service.prepare_import = lambda data, subject, grade: [
            {"draft_id": row["table_question"]["public_id"]} for row in data
        ]
        self.service.classify_import = lambda data, subject, grade, progress_callback=None, **kwargs: {
            "suggestions": [{"draft_id": "draft-1", "outcome": "suggested", "chapter": "C", "lesson": "L"}],
            "cache_updates": {}, "counters": {"processed": 1},
        }
        sys.modules["rag.service"] = self.service
        app = FastAPI()
        app.include_router(upload.router)
        app.dependency_overrides[upload.get_current_teacher] = lambda: {"user_id": 17}
        self.client = TestClient(app)

    def tearDown(self):
        if self.original_enabled is None:
            os.environ.pop("RAG_ENABLED", None)
        else:
            os.environ["RAG_ENABLED"] = self.original_enabled
        sys.modules.pop("rag.service", None)

    def test_classify_returns_202_and_preserves_parsed_result(self):
        edited = [item()]
        edited[0]["table_question"]["content"] = doc("Teacher edited question")
        response = self.client.post("/upload/job/job-1/classify", json={
            "data": edited, "subject": "Toán", "grade": 10,
        })
        self.assertEqual(response.status_code, 202, response.text)
        payload = response.json()
        self.assertEqual(payload["rag_status"], "pending")
        self.assertTrue(payload["rag_run_token"])
        self.assertEqual(upload._jobs["job-1"]["result"], self.parsed)
        scheduled = upload._rag_executor.calls[-1][1]
        self.assertEqual(scheduled[2][0]["table_question"]["content"], edited[0]["table_question"]["content"])
        status = self.client.get("/upload/job/job-1").json()
        self.assertEqual(status["data"], self.parsed)
        self.assertEqual(status["rag_run_token"], payload["rag_run_token"])

    def test_classification_is_owner_scoped_and_disabled_by_default(self):
        app = FastAPI()
        app.include_router(upload.router)
        app.dependency_overrides[upload.get_current_teacher] = lambda: {"user_id": 99}
        other = TestClient(app).post("/upload/job/job-1/classify", json={
            "data": self.parsed, "subject": "Toán", "grade": 10,
        })
        self.assertEqual(other.status_code, 404)

        os.environ["RAG_ENABLED"] = "false"
        disabled = self.client.post("/upload/job/job-1/classify", json={
            "data": self.parsed, "subject": "Toán", "grade": 10,
        })
        self.assertEqual(disabled.status_code, 503)
        self.assertEqual(upload._jobs["job-1"]["result"], self.parsed)

    def test_malformed_preview_is_rejected_without_scheduling(self):
        response = self.client.post("/upload/job/job-1/classify", json={
            "data": [item("foreign-id")], "subject": "Toán", "grade": 10,
        })
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(upload._rag_executor.calls, [])

    def test_invalid_nested_image_reference_is_rejected(self):
        malformed = item()
        malformed["table_question"]["content"] = {
            "type": "doc", "content": [{"type": "paragraph", "content": [
                {"type": "image", "figure_id": 999},
            ]}],
        }
        response = self.client.post("/upload/job/job-1/classify", json={
            "data": [malformed], "subject": "Toán", "grade": 10,
        })
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(upload._rag_executor.calls, [])
        self.assertEqual(upload._jobs["job-1"]["result"], self.parsed)

    def test_nested_docx_option_trees_validate_and_queue_without_running_model(self):
        from docx import Document
        from doctree.importer import import_docx

        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, "choices.docx")
            document = Document()
            document.add_paragraph("Câu 1: Choose the correct answer.")
            document.add_paragraph("A. First option")
            document.add_paragraph("B. Second option")
            document.save(source)
            with (
                patch("doctree.read.docx.mathtype.convert_docx_equations", return_value={}),
            ):
                imported_preview = import_docx(source, 17, "Toán", 10, "", "", 1,
                                               os.path.join(directory, "images"))

        option_tree = imported_preview[0]["table_details"]["records"][0]["content"]
        upload._jobs["job-1"]["result"] = imported_preview
        self.service.prepare_import = lambda data, subject, grade: [
            {"draft_id": row["table_question"]["public_id"]} for row in data
        ]

        response = self.client.post("/upload/job/job-1/classify", json={
            "data": imported_preview, "subject": "Toán", "grade": 10,
        })

        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(len(upload._rag_executor.calls), 1)
        self.assertEqual(upload._rag_executor.calls[0][1][2][0]["table_details"]["records"][0]["content"],
                         option_tree)
        self.assertEqual(upload._jobs["job-1"]["result"], imported_preview)
        self.assertEqual(upload._jobs["job-1"]["rag_status"], "pending")

    def test_full_queue_rejects_without_changing_existing_state(self):
        upload._rag_slots = __import__("threading").BoundedSemaphore(0)
        response = self.client.post("/upload/job/job-1/classify", json={
            "data": self.parsed, "subject": "Toán", "grade": 10,
        })
        self.assertEqual(response.status_code, 429)
        self.assertEqual(upload._jobs["job-1"]["result"], self.parsed)
        self.assertEqual(upload._rag_executor.calls, [])

    def test_more_than_one_thousand_small_drafts_are_accepted_in_one_run(self):
        drafts = [item(f"draft-{index}") for index in range(1005)]
        upload._jobs["large-job"] = {
            "status": "done", "progress": 0, "total": 0,
            "result": drafts, "teacher_id": 17, "job_dir": "", "created_at": 0,
        }
        self.service.prepare_import = lambda data, subject, grade: [
            {"draft_id": row["table_question"]["public_id"]} for row in data
        ]
        response = self.client.post("/upload/job/large-job/classify", json={
            "data": drafts, "subject": "Toán", "grade": 10,
        })
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(len(upload._rag_executor.calls), 1)
        self.assertEqual(len(upload._rag_executor.calls[0][1][2]), 1005)
        self.assertEqual(upload._jobs["large-job"]["result"], drafts)

    def test_payload_cap_reports_size_error_without_partial_schedule(self):
        oversized = item()
        oversized["table_question"]["solution"] = doc("x" * (8 * 1024 * 1024 + 1024))
        response = self.client.post("/upload/job/job-1/classify", json={
            "data": [oversized], "subject": "Toán", "grade": 10,
        })
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("8 MiB", response.text)
        self.assertEqual(upload._rag_executor.calls, [])

    def test_superseding_run_cancels_old_future_and_releases_its_slot(self):
        payload = {"data": self.parsed, "subject": "Toán", "grade": 10}
        first = self.client.post("/upload/job/job-1/classify", json=payload)
        self.assertEqual(first.status_code, 202)
        old_future = upload._rag_futures["job-1"]
        second = self.client.post("/upload/job/job-1/classify", json=payload)
        self.assertEqual(second.status_code, 202)
        self.assertTrue(old_future.cancelled)
        self.assertNotEqual(first.json()["rag_run_token"], second.json()["rag_run_token"])
        self.assertEqual(upload._jobs["job-1"]["rag_run_token"], second.json()["rag_run_token"])
        available = [upload._rag_slots.acquire(blocking=False) for _ in range(4)]
        self.assertEqual(available, [True, True, True, False])
        for _ in range(3):
            upload._rag_slots.release()
        upload._rag_futures["job-1"].cancel()
        available_after_cancel = [upload._rag_slots.acquire(blocking=False) for _ in range(4)]
        self.assertEqual(available_after_cancel, [True, True, True, True])

    def test_old_run_cannot_publish_after_new_token_replaces_it(self):
        job = upload._jobs["job-1"]
        job["rag_run_token"] = "new-token"
        job["rag_status"] = "pending"
        upload._run_classification("job-1", "old-token", self.parsed, "Toán", 10)
        self.assertEqual(job["rag_run_token"], "new-token")
        self.assertEqual(job["rag_status"], "pending")
        self.assertEqual(job.get("suggestions", []), [])

    def test_stale_progress_and_result_are_fenced_after_retry(self):
        job = upload._jobs["job-1"]
        job["rag_run_token"] = "old-token"
        def finish_old_run(data, subject, grade, progress_callback=None, **kwargs):
            job["rag_run_token"] = "new-token"
            job["rag_status"] = "pending"
            progress_callback(1, 1)
            return {
                "suggestions": [{"draft_id": "draft-1", "outcome": "suggested"}],
                "cache_updates": {"stale-key": {"outcome": "suggested"}},
                "counters": {"processed": 1},
            }
        self.service.classify_import = finish_old_run
        upload._run_classification("job-1", "old-token", self.parsed, "Toán", 10)
        self.assertEqual(job["rag_run_token"], "new-token")
        self.assertEqual(job["rag_status"], "pending")
        self.assertEqual(job.get("rag_progress", 0), 0)
        self.assertEqual(job.get("suggestions", []), [])
        self.assertNotIn("_rag_cache", job)

    def test_active_run_publishes_progress_and_suggestions(self):
        def classify(data, subject, grade, progress_callback=None, **kwargs):
            progress_callback(1, 1)
            return {
                "suggestions": [{"draft_id": "draft-1", "outcome": "suggested"}],
                "cache_updates": {"good-key": {"outcome": "suggested", "payload": "ok"}},
                "counters": {"processed": 1, "classified_new": 1, "reused": 0},
            }
        self.service.classify_import = classify
        job = upload._jobs["job-1"]
        job["rag_run_token"] = "current-token"
        upload._run_classification("job-1", "current-token", self.parsed, "Toán", 10)
        self.assertEqual(job["rag_status"], "done")
        self.assertEqual(job["rag_progress"], 1)
        self.assertEqual(job["rag_total"], 1)
        self.assertEqual(job["suggestions"][0]["run_token"], "current-token")
        self.assertEqual(job["result"], self.parsed)
        self.assertIn("good-key", job["_rag_cache"])

    def test_cache_is_passed_into_next_run_and_kept_separate_from_suggestions(self):
        job = upload._jobs["job-1"]
        calls = []

        def classify(data, subject, grade, progress_callback=None, **kwargs):
            calls.append(kwargs.get("cache"))
            if len(calls) == 1:
                return {
                    "suggestions": [{"draft_id": "draft-1", "outcome": "suggested"}],
                    "cache_updates": {"cached-key": {"outcome": "suggested", "suggestion": {"chapter": "C"}}},
                    "counters": {"processed": 1, "classified_new": 1, "reused": 0},
                }
            return {
                "suggestions": [{"draft_id": "draft-1", "outcome": "suggested", "reused": True}],
                "cache_updates": {},
                "counters": {"processed": 1, "classified_new": 0, "reused": 1},
            }

        self.service.classify_import = classify
        job["rag_run_token"] = "run-one"
        upload._run_classification("job-1", "run-one", self.parsed, "Toán", 10)
        first_cache = job["_rag_cache"].copy()
        job["rag_run_token"] = "run-two"
        upload._run_classification("job-1", "run-two", self.parsed, "Toán", 10)
        self.assertEqual(calls[0], {})
        self.assertEqual(calls[1], first_cache)
        self.assertEqual(job["_rag_cache"], first_cache)
        self.assertTrue(job["suggestions"][0]["reused"])

    def test_successful_parse_leaves_rag_idle_without_queuing_classification(self):
        result = item()
        import_module = types.ModuleType("doctree.importer")
        import_module.import_docx = lambda *args: [result]
        import_module.import_tex = lambda *args: [result]
        previous = sys.modules.get("doctree.importer")
        sys.modules["doctree.importer"] = import_module
        calls = []
        try:
            with tempfile.TemporaryDirectory() as job_dir:
                source = os.path.join(job_dir, "sample.tex")
                with open(source, "w", encoding="utf-8") as stream:
                    stream.write("sample")
                upload._jobs["auto-job"] = {
                    "status": "processing", "progress": 0, "total": 0,
                    "result": None, "teacher_id": 17, "job_dir": job_dir,
                    "created_at": 0, "rag_status": "idle",
                }
                def schedule(*args, **kwargs):
                    calls.append(args)
                    upload._set_job("auto-job", rag_status="pending", rag_run_token="run-1")
                    return "run-1"
                with patch.object(upload, "_schedule_classification", side_effect=schedule):
                    upload._run_job("auto-job", source, job_dir, 17, "Toán", "10", "", "", 1)
            job = upload._jobs["auto-job"]
            self.assertEqual(job["status"], "done")
            self.assertEqual(job["result"], [result])
            self.assertIsNone(job.get("rag_run_token"))
            self.assertEqual(job.get("rag_status"), "idle")
            self.assertEqual(calls, [])
        finally:
            if previous is None:
                sys.modules.pop("doctree.importer", None)
            else:
                sys.modules["doctree.importer"] = previous

    def test_initial_parse_hook_does_not_supersede_user_retry(self):
        result = item()
        import_module = types.ModuleType("doctree.importer")
        import_module.import_docx = lambda *args: [result]
        import_module.import_tex = lambda *args: [result]
        previous = sys.modules.get("doctree.importer")
        sys.modules["doctree.importer"] = import_module
        try:
            with tempfile.TemporaryDirectory() as job_dir:
                source = os.path.join(job_dir, "sample.tex")
                with open(source, "w", encoding="utf-8") as stream:
                    stream.write("sample")
                upload._jobs["retry-job"] = {
                    "status": "processing", "progress": 0, "total": 0,
                    "result": None, "teacher_id": 17, "job_dir": job_dir,
                    "created_at": 0, "rag_run_token": "teacher-retry-token",
                    "rag_status": "running", "suggestions": [{"draft_id": "edited-result"}],
                }
                upload._run_job("retry-job", source, job_dir, 17, "Toán", "10", "", "", 1)
            job = upload._jobs["retry-job"]
            self.assertEqual(job["status"], "done")
            self.assertEqual(job["rag_run_token"], "teacher-retry-token")
            self.assertEqual(job["rag_status"], "running")
            self.assertEqual(job["suggestions"], [{"draft_id": "edited-result"}])
            self.assertEqual(upload._rag_executor.calls, [])
        finally:
            if previous is None:
                sys.modules.pop("doctree.importer", None)
            else:
                sys.modules["doctree.importer"] = previous

    def test_classification_failure_keeps_successful_parse(self):
        def fail(*args, **kwargs):
            raise RuntimeError("local retrieval unavailable")
        self.service.classify_import = fail
        job = upload._jobs["job-1"]
        job["rag_run_token"] = "token"
        with self.assertLogs(upload.logger, level="ERROR"):
            upload._run_classification("job-1", "token", self.parsed, "Toán", 10)
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result"], self.parsed)
        self.assertEqual(job["rag_status"], "error")
        self.assertEqual(job["suggestions"], [])


if __name__ == "__main__":
    unittest.main()
