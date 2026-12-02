"""Explicit, isolated Word measurement runner; never imported by an exporter.

The Windows job owns the worker and descendants before either can execute.
Only the dedicated worker binds Word's native window model. This module never
creates a Word COM object, kills processes by name, or approves document release.
Run it in a trusted interactive desktop session, not a Windows service.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import time
import uuid

from .docx_native_measurement import (
    PURPOSE, VARIANTS, MeasurementError, _bound, _check_ancestors, _json,
    _manifest, _palette, _parts_equal, _read, _sha, _variant, evaluate_measurement,
)
from .docx_preflight_contract import freeze_artifact

_monotonic = time.monotonic


def _write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(temporary, path)


def _validated_plan(path):
    path = Path(path)
    raw = _read(path)
    plan = _json(raw)
    if (type(plan.get("version")) is not int or plan["version"] != 1 or
            plan.get("purpose") != PURPOSE or plan.get("prototype_only") is not True or
            plan.get("production_enabled") is not False):
        raise MeasurementError("Unsupported measurement plan")
    manifest = _manifest(plan.get("manifest"))
    if not manifest.frames or manifest.manifest_sha256 != plan.get("manifest_sha256"):
        raise MeasurementError("Measurement manifest changed")
    descriptors = plan.get("documents")
    if type(descriptors) is not dict or set(descriptors) != set(VARIANTS):
        raise MeasurementError("Incomplete measurement inputs")
    inputs = {name: _bound(path.parent, descriptors[name]) for name in VARIANTS}
    artifact = freeze_artifact(inputs["exact"], manifest)
    _check_ancestors(inputs["exact"])
    if artifact.docx_sha256 != plan.get("artifact_sha256") or plan.get("frames") != _palette(artifact):
        raise MeasurementError("Measurement source or palette changed")
    if any(not _parts_equal(inputs[name], _variant(inputs["exact"], plan["frames"], name)) for name in VARIANTS):
        raise MeasurementError("Unexpected measurement copy mutation")
    return raw, plan, inputs


def _resolve_word_executable(explicit=None):
    candidates = []
    if explicit is not None:
        candidates.append(Path(explicit))
    elif os.name == "nt":
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\WINWORD.EXE",
                                        0, winreg.KEY_READ | view) as key:
                        candidates.append(Path(winreg.QueryValue(key, None).strip('"')))
                except OSError:
                    pass
        for variable in ("ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(variable):
                for suffix in ("Microsoft Office/root/Office16/WINWORD.EXE", "Microsoft Office/Office16/WINWORD.EXE"):
                    candidates.append(Path(os.environ[variable]) / suffix)
    for candidate in candidates:
        if candidate.name.casefold() == "winword.exe" and candidate.is_file():
            return candidate.resolve()
    raise MeasurementError("Cannot locate WINWORD.EXE; configure word_executable explicitly")


class _WindowsJobSession:
    """Own handles, not PIDs. No native application is started by importing it.

    ``command`` is a list so controlled Python children can test the supervisor
    without starting Word. The public runner supplies only the bundled worker.
    """

    def __init__(self, command, stdout_path, stderr_path, job_name):
        if os.name != "nt":
            raise MeasurementError("Word native runner requires Windows")
        import msvcrt
        self._kernel = kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._job = self._process = self._thread = None
        self._files = []
        self.pid = None
        self._closed = False
        pointer = ctypes.c_void_p
        size = ctypes.c_size_t

        class BasicLimits(ctypes.Structure):
            _fields_ = [("per_process_time", ctypes.c_int64), ("per_job_time", ctypes.c_int64),
                        ("flags", wintypes.DWORD), ("minimum_ws", size), ("maximum_ws", size),
                        ("active_limit", wintypes.DWORD), ("affinity", size),
                        ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

        class IOCounts(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("basic", BasicLimits), ("io", IOCounts)] + [(name, size) for name in ("process_memory", "job_memory", "peak_process_memory", "peak_job_memory")]

        class Accounting(ctypes.Structure):
            _fields_ = [(name, ctypes.c_int64) for name in ("user", "kernel", "period_user", "period_kernel")] + [
                (name, wintypes.DWORD) for name in ("faults", "total", "active", "terminated")]

        class Startup(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR),
                        ("title", wintypes.LPWSTR)] + [(name, wintypes.DWORD) for name in ("x", "y", "x_size", "y_size", "x_count", "y_count", "fill", "flags")] + [
                        ("show", wintypes.WORD), ("reserved_count", wintypes.WORD), ("reserved_bytes", pointer),
                        ("stdin", wintypes.HANDLE), ("stdout", wintypes.HANDLE), ("stderr", wintypes.HANDLE)]

        class StartupEx(ctypes.Structure):
            _fields_ = [("startup", Startup), ("attributes", pointer)]

        class ProcessInfo(ctypes.Structure):
            _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE), ("pid", wintypes.DWORD), ("tid", wintypes.DWORD)]

        self._accounting_type = Accounting
        self._limits_type = ExtendedLimits
        for name, result, arguments in (
            ("CreateJobObjectW", wintypes.HANDLE, [pointer, wintypes.LPCWSTR]),
            ("SetInformationJobObject", wintypes.BOOL, [wintypes.HANDLE, ctypes.c_int, pointer, wintypes.DWORD]),
            ("AssignProcessToJobObject", wintypes.BOOL, [wintypes.HANDLE, wintypes.HANDLE]),
            ("TerminateJobObject", wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT]),
            ("QueryInformationJobObject", wintypes.BOOL, [wintypes.HANDLE, ctypes.c_int, pointer, wintypes.DWORD, pointer]),
            ("CloseHandle", wintypes.BOOL, [wintypes.HANDLE]),
            ("WaitForSingleObject", wintypes.DWORD, [wintypes.HANDLE, wintypes.DWORD]),
            ("GetExitCodeProcess", wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]),
            ("TerminateProcess", wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT]),
            ("ResumeThread", wintypes.DWORD, [wintypes.HANDLE]),
            ("InitializeProcThreadAttributeList", wintypes.BOOL, [pointer, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(size)]),
            ("UpdateProcThreadAttribute", wintypes.BOOL, [pointer, wintypes.DWORD, size, pointer, size, pointer, pointer]),
            ("DeleteProcThreadAttributeList", None, [pointer]),
            ("CreateProcessW", wintypes.BOOL, [wintypes.LPCWSTR, wintypes.LPWSTR, pointer, pointer, wintypes.BOOL,
                                           wintypes.DWORD, pointer, wintypes.LPCWSTR, pointer, ctypes.POINTER(ProcessInfo)]),
        ):
            function = getattr(kernel, name)
            function.restype, function.argtypes = result, arguments
        attributes = None
        attributes_initialized = False
        assigned = False
        try:
            ctypes.set_last_error(0)
            self._job = kernel.CreateJobObjectW(None, job_name)
            self._check(self._job)
            if ctypes.get_last_error() == 183:
                # This handle did not create the job. Never terminate it.
                kernel.CloseHandle(self._job)
                self._job = None
                raise MeasurementError("Refusing an existing job object")
            limits = ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE; no breakaway.
            self._check(kernel.SetInformationJobObject(self._job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
            self._files = [open(os.devnull, "rb"), open(stdout_path, "xb", buffering=0), open(stderr_path, "xb", buffering=0)]
            handles = (wintypes.HANDLE * 3)(*(msvcrt.get_osfhandle(file.fileno()) for file in self._files))
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            amount = size()
            kernel.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(amount))
            attributes = ctypes.create_string_buffer(amount.value)
            self._check(kernel.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(amount)))
            attributes_initialized = True
            self._check(kernel.UpdateProcThreadAttribute(attributes, 0, 0x00020002, handles, ctypes.sizeof(handles), None, None))
            startup = StartupEx()
            startup.startup.cb = ctypes.sizeof(startup)
            startup.startup.flags = 0x100 | 1  # STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW.
            startup.startup.show = 0
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = handles
            startup.attributes = ctypes.cast(attributes, pointer)
            info = ProcessInfo()
            command = [str(item) for item in command]
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            self._check(kernel.CreateProcessW(command[0], line, None, None, True,
                                             0x00000004 | 0x08000000 | 0x00080000,
                                             None, str(Path(stdout_path).parent), ctypes.byref(startup), ctypes.byref(info)))
            self._process, self._thread, self.pid = info.process, info.thread, int(info.pid)
            self._check(kernel.AssignProcessToJobObject(self._job, self._process))
            assigned = True
            if kernel.ResumeThread(self._thread) == 0xFFFFFFFF:
                self._check(False)
            kernel.CloseHandle(self._thread)
            self._thread = None
        except BaseException:
            # The only process eligible here is the handle returned by our
            # CreateProcessW. It has never resumed before job assignment.
            if self._process and not assigned:
                kernel.TerminateProcess(self._process, 2)
                kernel.WaitForSingleObject(self._process, 1000)
            self.close()
            raise
        finally:
            if attributes_initialized:
                kernel.DeleteProcThreadAttributeList(attributes)
            for file in self._files:
                if not file.closed:
                    os.set_handle_inheritable(msvcrt.get_osfhandle(file.fileno()), False)

    @staticmethod
    def _check(value):
        if not value:
            raise ctypes.WinError(ctypes.get_last_error())
        return value

    def wait(self, timeout_seconds):
        milliseconds = max(0, min(0xFFFFFFFE, math.ceil(timeout_seconds * 1000)))
        result = self._kernel.WaitForSingleObject(self._process, milliseconds)
        if result == 258:
            raise TimeoutError("Native Word measurement exceeded its session deadline")
        if result != 0:
            self._check(False)
        code = wintypes.DWORD()
        self._check(self._kernel.GetExitCodeProcess(self._process, ctypes.byref(code)))
        return int(code.value)

    def close(self, preserve_word=False):
        if self._closed:
            return
        self._closed = True
        error = None
        retain_job_handle = False
        try:
            if self._job and preserve_word:
                # A detected unexpected document takes priority over cleanup.
                # Clear KILL_ON_JOB_CLOSE before closing any job handle.
                limits = self._limits_type()
                problems = []
                if not self._kernel.SetInformationJobObject(self._job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                    retain_job_handle = True
                    problems.append("Cannot disable job termination; job handle retained for manual attention")
                if self._process:
                    try:
                        state = self._kernel.WaitForSingleObject(self._process, 0)
                        if state == 258:
                            self._check(self._kernel.TerminateProcess(self._process, 2))
                        elif state != 0:
                            self._check(False)
                        if self._kernel.WaitForSingleObject(self._process, 5000) != 0:
                            raise MeasurementError("Owned worker did not exit while preserving Word")
                    except Exception as exc:
                        problems.append(f"Owned worker stop failed: {exc}")
                if problems:
                    raise MeasurementError("; ".join(problems))
            elif self._job:
                self._check(self._kernel.TerminateJobObject(self._job, 2))
                deadline = _monotonic() + 5
                if self._process:
                    # Job accounting can reach zero before the process has
                    # finished releasing inherited output handles.
                    result = self._kernel.WaitForSingleObject(self._process, 5000)
                    if result != 0:
                        raise MeasurementError("Owned worker did not exit during cleanup")
                while True:
                    accounting = self._accounting_type()
                    self._check(self._kernel.QueryInformationJobObject(self._job, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None))
                    if accounting.active == 0:
                        break
                    if _monotonic() >= deadline:
                        raise MeasurementError("Owned job did not finish cleanup within five seconds")
                    time.sleep(.02)
        except Exception as exc:
            error = exc
        finally:
            for handle in (self._thread, self._process, None if retain_job_handle else self._job):
                if handle:
                    self._kernel.CloseHandle(handle)
            self._thread = self._process = None
            if not retain_job_handle:
                self._job = None
            for file in self._files:
                file.close()
        if error is not None:
            raise error


def _worker_path():
    return Path(__file__).resolve().parents[5] / "services/word-preflight-worker/worker.ps1"


def _launch_worker(request_path, stdout_path, stderr_path, job_name):
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    worker = _worker_path()
    if not powershell.is_file() or not worker.is_file():
        raise MeasurementError("Missing Windows PowerShell or bundled Word worker")
    return _WindowsJobSession([str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-ExecutionPolicy", "Bypass",
                               "-File", str(worker), "-Request", str(request_path)], stdout_path, stderr_path, job_name)


def _successful_worker_receipt(path, request, plan, worker_pid):
    receipt = _json(_read(path))
    if (receipt.get("session_id") != request["session_id"] or receipt.get("job_name") != request["job_name"] or
            receipt.get("ownership_verified") is not True or type(receipt.get("worker_pid")) is not int or
            receipt["worker_pid"] != worker_pid or type(receipt.get("word_pid")) is not int or receipt["word_pid"] <= 0 or
            type(receipt.get("word_hwnd")) is not int or receipt["word_hwnd"] <= 0 or
            receipt.get("source_update_requested") is not False or receipt.get("ole_edit_requested") is not False or
            receipt.get("version") != 1 or type(receipt.get("version")) is not int or receipt.get("purpose") != PURPOSE or
            receipt.get("provider") != "MicrosoftWord" or receipt.get("plan_sha256") != request["plan_sha256"] or
            "fatal_error" not in receipt or receipt["fatal_error"] is not None or
            any(type(receipt.get(key)) is not str or not receipt[key].strip() for key in ("word_version", "word_build"))):
        raise MeasurementError("Worker receipt lacks this session's verified ownership")
    exports = receipt.get("exports")
    if (type(exports) is not list or len(exports) != 4 or any(type(item) is not dict for item in exports) or
            sorted(item.get("variant", "") for item in exports) != sorted(VARIANTS)):
        raise MeasurementError("Incomplete worker export receipt")
    for item in exports:
        name = item["variant"]
        if (item.get("status") != "ok" or "error" not in item or item["error"] is not None or
                item.get("doc_sha256") != plan["documents"][name]["sha256"] or
                item.get("pdf_path") != f"pdfs/{name}.pdf"):
            raise MeasurementError("Failed or unbound worker export")
        _bound(Path(path).parent, {"path": item["pdf_path"], "sha256": item.get("pdf_sha256")})
    return receipt


def run_native_measurement(plan_path, output_dir, timeout_seconds=120, word_executable=None):
    """Collect and evaluate one plan explicitly, leaving failure receipts.

    This is not a native-fit provider for ``release_artifact``. A completed
    session may still measure overflow or unknown. Tests patch the launch seam;
    this function is never reached by the default exporter.
    """
    if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be finite and greater than zero")
    output = Path(output_dir).resolve()
    if output.exists():
        raise FileExistsError("Output exists; choose a new session directory")
    output.mkdir(parents=True)
    source = Path(plan_path).resolve()
    session_id = uuid.uuid4().hex
    job_name = "Local\\ExamForgeWord_" + session_id
    diagnostics = {"session_id": session_id, "job_name": job_name, "timeout_seconds": timeout_seconds,
                   "source_plan_path": str(source), "stage": "validate_inputs", "cleanup": "not_started"}
    status, error, measurement = "failed", None, None
    session, raw, plan, request = None, None, None, None
    receipt = {"version": 1, "purpose": PURPOSE, "provider": "MicrosoftWord", "prototype_only": True,
               "plan_sha256": None, "word_version": "", "word_build": "", "source_update_requested": False,
               "ole_edit_requested": False, "session_id": session_id, "job_name": job_name,
               "fatal_error": "Session did not complete", "exports": []}
    try:
        raw, plan, inputs = _validated_plan(source)
        receipt["plan_sha256"] = _sha(raw)
        staged = output / "input"
        staged.mkdir()
        for name in VARIANTS:
            target = staged / plan["documents"][name]["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(inputs[name])
            target.chmod(0o444)
        staged_plan = staged / "plan.json"
        staged_plan.write_bytes(raw)
        staged_plan.chmod(0o444)
        word = _resolve_word_executable(word_executable)
        request = {"version": 1, "purpose": PURPOSE, "session_id": session_id, "job_name": job_name,
                   "plan_sha256": _sha(raw), "input_plan_path": str(staged_plan), "output_dir": str(output),
                   "word_executable": str(word), "worker_script_sha256": _sha(_read(_worker_path()))}
        _write_json(output / "request.json", request)
        diagnostics["stage"] = "launch_worker"
        started = _monotonic()
        session = _launch_worker(output / "request.json", output / "stdout.log", output / "stderr.log", job_name)
        diagnostics["worker_pid"] = session.pid
        diagnostics["cleanup"] = "required"
        remaining = timeout_seconds - (_monotonic() - started)
        if remaining <= 0:
            raise TimeoutError("Session deadline expired during worker launch")
        code = session.wait(remaining)
        diagnostics["worker_exit_code"] = code
        if code != 0:
            raise MeasurementError(f"Native worker failed with exit code {code}")
        diagnostics["stage"] = "validate_worker_receipt"
        receipt = _successful_worker_receipt(output / "worker_receipt.json", request, plan, session.pid)
        diagnostics["stage"] = "validate_unchanged_inputs"
        if _validated_plan(source)[0:1] != (raw,) or _validated_plan(staged_plan)[0:1] != (raw,):
            raise MeasurementError("Plan changed during collection")
        status = "completed"
    except TimeoutError as exc:
        status, error = "timeout", str(exc)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    except KeyboardInterrupt:
        error = "Collection cancelled by operator"
        diagnostics["cancelled"] = True
    finally:
        preserve_word = False
        progress = output / "progress.json"
        if progress.exists():
            try:
                value = _json(_read(progress))
                diagnostics["last_progress"] = value
                if value.get("preserve_word") is True:
                    if (request is not None and session is not None and
                            value.get("session_id") == session_id and value.get("job_name") == job_name and
                            type(value.get("worker_pid")) is int and value["worker_pid"] == session.pid and
                            value.get("ownership_verified") is True and type(value.get("word_pid")) is int and
                            value["word_pid"] > 0 and value["word_pid"] != session.pid and
                            type(value.get("word_hwnd")) is int and value["word_hwnd"] > 0 and
                            type(value.get("conflict_reason")) is str and value["conflict_reason"].strip()):
                        preserve_word = True
                        diagnostics["manual_attention_required"] = True
                        status, error = "failed", "Unexpected document in private Word session; Word preserved for manual attention"
                    else:
                        diagnostics["preservation_signal_error"] = "Unbound or invalid preservation signal"
            except (ValueError, OSError):
                diagnostics["last_progress_error"] = "Unreadable worker progress"
        if session is not None:
            try:
                if preserve_word:
                    session.close(preserve_word=True)
                    diagnostics["cleanup"] = "word_preserved_on_conflict"
                else:
                    session.close()
                    diagnostics["cleanup"] = "owned_job_terminated_and_closed"
            except Exception as exc:
                status, error = "failed", f"Owned job cleanup failed: {exc}"
                diagnostics["cleanup"] = "failed"
    if error is not None:
        receipt.update(fatal_error=error, exports=[])
    receipt["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    receipt["supervisor_status"] = status
    _write_json(output / "receipt.json", receipt)
    if status == "completed":
        try:
            diagnostics["stage"] = "evaluate_measurement"
            measurement = evaluate_measurement(output / "input/plan.json", output / "receipt.json")
            _write_json(output / "report.json", measurement)
        except Exception as exc:
            status = "failed"
            error = f"Evidence evaluation failed: {exc}"
            receipt.update(fatal_error=error, supervisor_status=status)
            _write_json(output / "receipt.json", receipt)
    diagnostics["error"] = error
    result = {"status": status, "production_enabled": False, "receipt_path": str(output / "receipt.json"),
              "measurement_report": measurement, "diagnostics": diagnostics}
    _write_json(output / "session.json", result)
    return result
