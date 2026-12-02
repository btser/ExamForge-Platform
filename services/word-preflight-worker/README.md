# Word preflight worker (experimental)

Explicit local adapter for a trusted **interactive Windows desktop** with Word
installed. It is not called by the normal exporter or supported as a Windows
service. This phase does not turn `candidate_fit` into release approval.

Python entry point:

```python
from doctree.write.docx_native_runner import run_native_measurement
result = run_native_measurement(plan_path, new_output_dir, timeout_seconds=120)
```

An explicit `word_executable` can override registry/Office16 discovery. No extra
Python package is required; it uses Windows APIs and Windows PowerShell 5.1.
Use a fresh output directory. The plan and four DOCX copies are hash-validated
before launch and staged read-only. Originals are never opened by Word.

The parent creates PowerShell suspended, assigns it to a private Windows Job
Object, then resumes it. Word is a descendant launched with `/w`. The worker
binds only the `_WwG` native window of that launched process and checks job
membership and application HWND before making changes. It never uses the ROT,
`New-Object Word.Application`, or name-based process termination. Existing Word
sessions are not added to the job. Do not manually interact with the private
hidden automation instance while it is running.

If the worker detects an unexpected initial/recovered document, an extra document
or a source binding mismatch, it records a sticky ownership-conflict signal and
does not close the unknown document or call `Quit()`. The parent validates that
signal against the current session, clears this job's kill-on-close flag, and
terminates only its PowerShell worker. Word remains for manual attention; the
session is failed and cannot release anything. If disabling job termination fails,
the parent retains the job handle rather than knowingly closing the document.
This OS-error case needs prompt manual attention: shutting down the parent can
still terminate that retained job. It is not an unconditional preservation claim.

The configurable deadline covers the native session. Timeout/crash cleans only
the owned job, using handles rather than recycled PIDs; cleanup has an additional
five-second budget. Input staging and later PDF evaluation are not interrupted
by this native deadline. A blocked COM `Quit()` remains inside the deadline.

Output includes `request.json`, `input/`, `stdout.log`, `stderr.log`, atomic
`progress.json`, `worker_receipt.json` when available, authoritative parent
`receipt.json`, `session.json`, and a measurement `report.json` after successful
collection. Failure receipts have a fatal error and cannot pass the evaluator.
A completed session can still measure `overflow` or `unmeasurable`.

No native execution has been claimed from code or unit tests. Acceptance needs
AG/user verification of success, timeout/crash cleanup, and an unrelated Word
session remaining unaffected. If isolation/window binding fails, preserve the
failure receipt; do not fall back to an arbitrary running Word instance.

Reference behavior: [Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects),
[Word native window object model](https://learn.microsoft.com/en-us/windows/win32/api/oleacc/nf-oleacc-accessibleobjectfromwindow),
and [Office startup switches](https://support.microsoft.com/en-us/office/lifecycle/command-line-switches-for-microsoft-office-products).
The launcher uses only `/w`; Microsoft documents one startup switch at a time.

Worker runtime regressions execute only AST-extracted JSON/handle snippets with
fake objects, never the worker entry point or Word/COM. From the repository root:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/src/engine/doctree/tests -p test_word_preflight_worker_runtime.py -v
```

They cover repeated atomic JSON writes (`[NullString]::Value`) and HWND binding
from `Word.Window`, including foreign PID/job rejection. A sandbox that denies
`File.Replace` is reported as an environment skip, not a passed runtime check.
