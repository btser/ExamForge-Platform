"""Native measurement runner contract tests; never launch Word or COM."""
from __future__ import annotations

import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
import uuid

from doctree.write.docx_minipage_frames import build_candidate
from doctree.write.docx_native_measurement import MeasurementError, prepare_measurement
from doctree.write import docx_native_runner as runner


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _artifact():
    """Build a tiny valid frozen artifact without invoking external tools."""
    column = {
        "width": 0.5,
        "align": "left",
        "valign": "center",
        "minipage": {"width": r".5\linewidth", "position": "c", "height": "6cm",
                     "inner_position": "t"},
        "content": [{"type": "paragraph", "content": [
            {"type": "text", "text": "native runner fixture"},
        ]}],
    }
    source = [{"type": "doc", "content": [{"type": "columns", "columns": [column]}]}]

    def serialize(document, _batch, **_kwargs):
        stream = io.BytesIO()
        document.save(stream)
        return stream.getvalue()

    with patch("doctree.write.docx_minipage_frames.finalize_math_document", side_effect=serialize), \
            patch("doctree.write.docx_minipage_frames.embed_document_fonts", side_effect=lambda data: data):
        return build_candidate(source, figures={})


class _FakeSession:
    def __init__(self, *, exit_code=0, wait_error=None, close_error=None):
        self.pid = 42142
        self.exit_code = exit_code
        self.wait_error = wait_error
        self.close_error = close_error
        self.wait_calls = []
        self.close_calls = 0
        self.preserve_word_calls = []

    def wait(self, timeout_seconds):
        self.wait_calls.append(timeout_seconds)
        if self.wait_error:
            raise self.wait_error
        return self.exit_code

    def close(self, preserve_word=False):
        self.close_calls += 1
        self.preserve_word_calls.append(preserve_word)
        if self.close_error:
            raise self.close_error


class NativeRunnerContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.input_dir = self.root / "source-plan"
        self.plan = prepare_measurement(_artifact(), self.input_dir)
        self.plan_path = self.input_dir / "plan.json"
        self.output = self.root / "run"
        self.worker_script = self.root / "worker.ps1"
        self.worker_script.write_text("# Test-only file hashed as input; never executed.\n", encoding="utf-8")
        self.worker_path_patch = patch.object(runner, "_worker_path", return_value=self.worker_script)
        self.worker_path_patch.start()
        self.addCleanup(self.worker_path_patch.stop)
        self.word_path = self.root / "WINWORD.EXE"
        self.word_path_patch = patch.object(runner, "_resolve_word_executable",
                                            return_value=self.word_path)
        self.word_path_patch.start()
        self.addCleanup(self.word_path_patch.stop)

    def _receipt_for_request(self, request, *, worker_pid=42142, mutation=None):
        output = Path(request["output_dir"])
        staged_plan_path = Path(request["input_plan_path"])
        plan = json.loads(staged_plan_path.read_text(encoding="utf-8"))
        exports = []
        for variant, descriptor in plan["documents"].items():
            data = (staged_plan_path.parent / descriptor["path"]).read_bytes()
            pdf_rel = f"pdfs/{variant}.pdf"
            pdf_path = output / pdf_rel
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            pdf_bytes = (b"synthetic test PDF bytes:" + variant.encode("ascii"))
            pdf_path.write_bytes(pdf_bytes)
            exports.append({
                "variant": variant,
                "doc_sha256": _sha(data),
                "pdf_path": pdf_rel,
                "pdf_sha256": _sha(pdf_bytes),
                "status": "ok",
                "error": None,
            })
        receipt = {
            "version": 1,
            "purpose": "examforge-native-measurement-v1",
            "provider": "MicrosoftWord",
            "word_version": "16.0-test-stub",
            "word_build": "stub",
            "plan_sha256": _sha(staged_plan_path.read_bytes()),
            "session_id": request["session_id"],
            "job_name": request["job_name"],
            "ownership_verified": True,
            "worker_pid": worker_pid,
            "word_pid": 42143,
            "word_hwnd": 77881,
            "source_update_requested": False,
            "ole_edit_requested": False,
            "fatal_error": None,
            "exports": exports,
        }
        if mutation:
            mutation(receipt, output)
        (output / "worker_receipt.json").write_text(
            json.dumps(receipt), encoding="utf-8")

    def _launch_factory(self, *, session=None, receipt_mutation=None, omit_receipt=False,
                        unrelated=None, launch_error=None, observed=None,
                        progress_builder=None):
        session = session or _FakeSession()

        def launch(request_path, stdout_path, stderr_path, job_name):
            if launch_error:
                raise launch_error
            request_path = Path(request_path)
            request = json.loads(request_path.read_text(encoding="utf-8"))
            if observed is not None:
                observed.update(request=request, request_path=request_path,
                                stdout_path=Path(stdout_path), stderr_path=Path(stderr_path),
                                job_name=job_name)
            if progress_builder is not None:
                progress = progress_builder(request, session)
                (Path(request["output_dir"]) / "progress.json").write_text(
                    json.dumps(progress), encoding="utf-8")
            if not omit_receipt:
                self._receipt_for_request(request, worker_pid=session.pid,
                                          mutation=receipt_mutation)
            return session

        return launch, session

    def test_validates_entire_source_before_launch_and_stages_immutable_hash_bound_copies(self):
        original_plan = self.plan_path.read_bytes()
        original_docs = {
            item["path"]: (self.input_dir / item["path"]).read_bytes()
            for item in self.plan["documents"].values()
        }
        # Corrupt a staged input hash. Validation must fail before the OS launch seam.
        bad = json.loads(original_plan.decode("utf-8"))
        bad["documents"]["exact"]["sha256"] = "0" * 64
        self.plan_path.write_text(json.dumps(bad), encoding="utf-8")
        launch, _session = self._launch_factory()
        with patch.object(runner, "_launch_worker", side_effect=launch) as start:
            result = runner.run_native_measurement(self.plan_path, self.output)
        start.assert_not_called()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["production_enabled"])
        receipt = json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8"))
        self.assertIsNotNone(receipt["fatal_error"])
        self.assertEqual(receipt.get("exports", []), [])
        # The source plan/docs remain exactly as supplied (only plan was deliberately mutated).
        self.assertEqual(self.plan_path.read_bytes(), json.dumps(bad).encode("utf-8"))
        for relative, payload in original_docs.items():
            self.assertEqual((self.input_dir / relative).read_bytes(), payload)

        # A valid rerun makes an isolated staged copy and leaves every original byte intact.
        self.plan_path.write_bytes(original_plan)
        self.output = self.root / "run-valid"
        observed = {}
        launch, session = self._launch_factory(observed=observed)
        candidate = {"status": "candidate_fit", "production_enabled": False,
                     "frames": [{"status": "candidate_fit"}]}
        with patch.object(runner, "_launch_worker", side_effect=launch), \
                patch.object(runner, "evaluate_measurement", return_value=candidate) as evaluate:
            result = runner.run_native_measurement(self.plan_path, self.output)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["measurement_report"]["status"], "candidate_fit")
        self.assertFalse(result["production_enabled"])
        evaluate.assert_called_once()
        request = observed["request"]
        staged_plan = Path(request["input_plan_path"])
        self.assertNotEqual(staged_plan.resolve(), self.plan_path.resolve())
        self.assertEqual(staged_plan.read_bytes(), original_plan)
        for relative, payload in original_docs.items():
            self.assertEqual((self.input_dir / relative).read_bytes(), payload)
            self.assertEqual((staged_plan.parent / relative).read_bytes(), payload)
        self.assertEqual(session.close_calls, 1)
        self.assertEqual(session.preserve_word_calls, [False])

    def test_existing_output_invalid_timeout_and_unavailable_word_fail_closed(self):
        self.output.mkdir()
        launch, _session = self._launch_factory()
        with patch.object(runner, "_launch_worker", side_effect=launch) as start:
            with self.assertRaises(FileExistsError):
                runner.run_native_measurement(self.plan_path, self.output)
            start.assert_not_called()

        self.output.rmdir()
        for timeout in (0, -1, True, float("inf")):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ValueError):
                    runner.run_native_measurement(self.plan_path, self.root / f"bad-{str(timeout)}",
                                                  timeout_seconds=timeout)

        launch, _session = self._launch_factory()
        with patch.object(runner, "_resolve_word_executable",
                          side_effect=FileNotFoundError("Word unavailable")), \
                patch.object(runner, "_launch_worker", side_effect=launch) as start:
            result = runner.run_native_measurement(self.plan_path, self.output)
        start.assert_not_called()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["production_enabled"])
        receipt = json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8"))
        self.assertIsNotNone(receipt["fatal_error"])

    def test_only_complete_owned_worker_receipt_reaches_evaluator(self):
        candidate = {"status": "candidate_fit", "production_enabled": False,
                     "frames": [{"status": "candidate_fit"}]}
        observed = {}
        launch, session = self._launch_factory(observed=observed)
        with patch.object(runner, "_launch_worker", side_effect=launch), \
                patch.object(runner, "evaluate_measurement", return_value=candidate) as evaluate:
            result = runner.run_native_measurement(self.plan_path, self.output,
                                                   timeout_seconds=7,
                                                   word_executable=str(self.word_path))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["measurement_report"], candidate)
        self.assertFalse(result["production_enabled"])
        evaluate.assert_called_once()
        self.assertEqual(len(session.wait_calls), 1)
        self.assertGreater(session.wait_calls[0], 6.9)
        self.assertLessEqual(session.wait_calls[0], 7)
        self.assertEqual(session.close_calls, 1)
        self.assertEqual(session.preserve_word_calls, [False])
        self.assertEqual(observed["request"]["word_executable"], str(self.word_path))

    def test_missing_failed_and_tampered_receipts_never_reach_evaluator(self):
        cases = [
            ("missing", None, True),
            ("worker-fatal", lambda receipt, _out: receipt.update(fatal_error="Word error"), False),
            ("unverified-owner", lambda receipt, _out: receipt.update(ownership_verified=False), False),
            ("session-mismatch", lambda receipt, _out: receipt.update(session_id="foreign"), False),
            ("job-mismatch", lambda receipt, _out: receipt.update(job_name="foreign"), False),
            ("bad-word-pid", lambda receipt, _out: receipt.update(word_pid=0), False),
            ("missing-variant", lambda receipt, _out: receipt.update(exports=receipt["exports"][:-1]), False),
            ("wrong-plan-hash", lambda receipt, _out: receipt.update(plan_sha256="0" * 64), False),
            ("bad-pdf-hash", lambda receipt, _out: receipt["exports"][0].update(pdf_sha256="0" * 64), False),
            ("unsafe-pdf-path", lambda receipt, _out: receipt["exports"][0].update(pdf_path="../foreign.pdf"), False),
            ("failed-export", lambda receipt, _out: receipt["exports"][0].update(status="failed"), False),
        ]
        for label, mutation, missing in cases:
            with self.subTest(case=label), TemporaryDirectory() as temporary:
                out = Path(temporary) / "result"
                launch, session = self._launch_factory(
                    receipt_mutation=mutation, omit_receipt=missing)
                with patch.object(runner, "_launch_worker", side_effect=launch), \
                        patch.object(runner, "evaluate_measurement", return_value={"status": "candidate_fit"}) as evaluate:
                    result = runner.run_native_measurement(self.plan_path, out)
                self.assertEqual(result["status"], "failed")
                self.assertFalse(result["production_enabled"])
                evaluate.assert_not_called()
                self.assertEqual(session.close_calls, 1)
                self.assertEqual(session.preserve_word_calls, [False])
                final_receipt = json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8"))
                self.assertIsNotNone(final_receipt["fatal_error"])
                self.assertNotEqual(final_receipt.get("status"), "ok")

    def test_timeout_crash_and_cleanup_error_are_diagnostic_and_never_success(self):
        # A sentinel stands in for an unrelated process. The runner is given no
        # PID handle for it; cleanup must close only the session's owned job.
        unrelated_session = _FakeSession()
        cases = [
            ("timeout", _FakeSession(wait_error=TimeoutError("deadline")), "timeout"),
            ("crash", _FakeSession(exit_code=17), "failed"),
            ("cleanup", _FakeSession(close_error=OSError("job close failed")), "failed"),
        ]
        for label, session, expected in cases:
            with self.subTest(case=label), TemporaryDirectory() as temporary:
                out = Path(temporary) / "result"
                launch, _ = self._launch_factory(session=session)
                with patch.object(runner, "_launch_worker", side_effect=launch), \
                        patch.object(runner, "evaluate_measurement") as evaluate:
                    result = runner.run_native_measurement(self.plan_path, out)
                self.assertEqual(result["status"], expected)
                self.assertFalse(result["production_enabled"])
                self.assertEqual(session.close_calls, 1)
                self.assertEqual(session.preserve_word_calls, [False])
                evaluate.assert_not_called()
                self.assertEqual(unrelated_session.close_calls, 0)
                self.assertTrue(result["diagnostics"])
                final_receipt = json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8"))
                self.assertIsNotNone(final_receipt["fatal_error"])
                self.assertFalse(any(item.get("status") == "ok"
                                     for item in final_receipt.get("exports", [])))

    def test_only_current_verified_conflict_progress_preserves_word_descendant(self):
        cases = ("current_conflict", "stale_session", "wrong_job", "wrong_worker",
                 "unverified_owner", "invalid_word_pid", "missing_hwnd", "missing_reason")
        for case in cases:
            with self.subTest(case=case), TemporaryDirectory() as temporary:
                out = Path(temporary) / "result"
                session = _FakeSession(wait_error=TimeoutError("worker deadline"))

                def progress(request, owned_session):
                    value = {
                        "session_id": request["session_id"],
                        "job_name": request["job_name"],
                        "worker_pid": owned_session.pid,
                        "word_pid": owned_session.pid + 1,
                        "word_hwnd": 77881,
                        "ownership_verified": True,
                        "preserve_word": True,
                        "stage": "ownership_conflict",
                        "conflict_reason": "Word window ownership changed",
                    }
                    if case == "stale_session":
                        value["session_id"] = "previous-session"
                    elif case == "wrong_job":
                        value["job_name"] = "Local\\OtherJob"
                    elif case == "wrong_worker":
                        value["worker_pid"] += 1
                    elif case == "unverified_owner":
                        value["ownership_verified"] = False
                    elif case == "invalid_word_pid":
                        value["word_pid"] = 0
                    elif case == "missing_hwnd":
                        value["word_hwnd"] = 0
                    elif case == "missing_reason":
                        value["conflict_reason"] = ""
                    return value

                launch, _ = self._launch_factory(session=session, progress_builder=progress,
                                                  omit_receipt=True)
                with patch.object(runner, "_launch_worker", side_effect=launch), \
                        patch.object(runner, "evaluate_measurement") as evaluate:
                    result = runner.run_native_measurement(self.plan_path, out)
                self.assertFalse(result["production_enabled"])
                evaluate.assert_not_called()
                final_receipt = json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8"))
                self.assertIsNotNone(final_receipt["fatal_error"])
                self.assertEqual(final_receipt.get("exports"), [])
                if case == "current_conflict":
                    self.assertEqual(result["status"], "failed")
                    self.assertEqual(session.preserve_word_calls, [True])
                    self.assertEqual(result["diagnostics"].get("cleanup"),
                                     "word_preserved_on_conflict")
                    self.assertTrue(result["diagnostics"].get("manual_attention_required"))
                else:
                    self.assertEqual(result["status"], "timeout")
                    self.assertEqual(session.preserve_word_calls, [False])
                    self.assertNotEqual(result["diagnostics"].get("cleanup"),
                                        "word_preserved_on_conflict")
                    self.assertFalse(result["diagnostics"].get("manual_attention_required", False))

    @unittest.skipUnless(os.name == "nt", "Windows Job Objects are Windows-only")
    def test_real_owned_job_bounds_collisions_and_preservation_with_python_children(self):
        """Exercise job timeout, collision isolation and preservation without Office."""
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            session = runner._WindowsJobSession(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                root / "child.stdout.log", root / "child.stderr.log",
                "Local\\ExamForgeTest_" + uuid.uuid4().hex,
            )
            self.assertIsInstance(session.pid, int)
            kernel = session._kernel
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            current_process = kernel.GetCurrentProcess()
            duplicate = ctypes.c_void_p()
            kernel.DuplicateHandle.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                                               ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel.DuplicateHandle.restype = ctypes.c_int
            self.assertTrue(kernel.DuplicateHandle(current_process, session._process,
                                                   current_process, ctypes.byref(duplicate),
                                                   0, False, 0x2))
            try:
                with self.assertRaises(TimeoutError):
                    session.wait(0.1)
            finally:
                # close() terminates only the session's owned Job Object.
                session.close()
            try:
                # Verify the exact process handle we duplicated before close is
                # signalled. No process-name scan or unrelated PID is involved.
                self.assertEqual(kernel.WaitForSingleObject(duplicate, 2000), 0)
                self.assertTrue(session._closed)
                self.assertIsNone(session._process)
            finally:
                # If a cleanup defect leaves this test child alive, terminate
                # only the exact child handle created above to avoid a leak.
                if kernel.WaitForSingleObject(duplicate, 0) == 258:
                    kernel.TerminateProcess(duplicate, 2)
                    kernel.WaitForSingleObject(duplicate, 2000)
                kernel.CloseHandle(duplicate)

            # A duplicate named job must fail without taking over or killing
            # the independent process already assigned to the original job.
            collision_name = "Local\\ExamForgeCollision_" + uuid.uuid4().hex
            independent = runner._WindowsJobSession(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                root / "independent.stdout.log", root / "independent.stderr.log",
                collision_name,
            )
            try:
                with self.assertRaises(MeasurementError):
                    runner._WindowsJobSession(
                        [sys.executable, "-c", "pass"],
                        root / "collision.stdout.log", root / "collision.stderr.log",
                        collision_name,
                    )
                with self.assertRaises(TimeoutError):
                    independent.wait(0.1)
            finally:
                independent.close()

            # A Python child models Word. preserve_word must terminate the
            # owned worker while leaving its job descendant alive for recovery.
            child_pid_file = root / "grandchild.pid"
            child_code = "import time; time.sleep(30)"
            parent_code = (
                "import pathlib,subprocess,sys,time; "
                "child=subprocess.Popen([sys.executable,'-c',sys.argv[2]]); "
                "pathlib.Path(sys.argv[1]).write_text(str(child.pid)); "
                "time.sleep(30)"
            )
            preserved = runner._WindowsJobSession(
                [sys.executable, "-c", parent_code, str(child_pid_file), child_code],
                root / "preserve.stdout.log", root / "preserve.stderr.log",
                "Local\\ExamForgePreserve_" + uuid.uuid4().hex,
            )
            deadline = time.monotonic() + 3
            while not child_pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            kernel = preserved._kernel
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            current_process = kernel.GetCurrentProcess()
            worker_handle = ctypes.c_void_p()
            kernel.DuplicateHandle.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                                               ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel.DuplicateHandle.restype = ctypes.c_int
            descendant_handle = None
            try:
                self.assertTrue(child_pid_file.exists(), "controlled worker did not start its child")
                child_pid = int(child_pid_file.read_text(encoding="utf-8"))
                self.assertTrue(kernel.DuplicateHandle(current_process, preserved._process,
                                                       current_process, ctypes.byref(worker_handle),
                                                       0, False, 0x2))
                kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
                kernel.OpenProcess.restype = ctypes.c_void_p
                descendant_handle = kernel.OpenProcess(0x00100001, False, child_pid)
                self.assertTrue(descendant_handle, "cannot open the exact test-owned descendant")
                with self.assertRaises(TimeoutError):
                    preserved.wait(0.1)
                preserved.close(preserve_word=True)
                self.assertEqual(kernel.WaitForSingleObject(worker_handle, 2000), 0)
                self.assertEqual(kernel.WaitForSingleObject(descendant_handle, 0), 258,
                                 "preservation mode terminated the job descendant")
            finally:
                # Clean up only the exact descendant launched by this test.
                if descendant_handle:
                    if kernel.WaitForSingleObject(descendant_handle, 0) == 258:
                        kernel.TerminateProcess(descendant_handle, 2)
                        kernel.WaitForSingleObject(descendant_handle, 2000)
                    kernel.CloseHandle(descendant_handle)
                if worker_handle:
                    kernel.CloseHandle(worker_handle)
                if not preserved._closed:
                    preserved.close()


if __name__ == "__main__":
    unittest.main()
