"""Behavioral regressions for the isolated Word preflight PowerShell worker.

Only selected, trusted PowerShell AST extents are executed. The worker entry
point, Word, and COM are never started by these tests.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[5]
WORKER = REPO_ROOT / "services" / "word-preflight-worker" / "worker.ps1"
POWERSHELL = shutil.which("powershell.exe")


_POWERSHELL_HARNESS = r"""
$ErrorActionPreference = 'Stop'
$workerPath = [System.IO.Path]::GetFullPath($args[0])
$mode = $args[1]
$tokens = $null
$parseErrors = $null
$workerAst = [System.Management.Automation.Language.Parser]::ParseFile($workerPath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count -gt 0) {
    throw ('Worker PowerShell parse errors: ' + (($parseErrors | ForEach-Object { $_.Message }) -join '; '))
}
if ($PSVersionTable.PSVersion.Major -ne 5) {
    throw ('Expected Windows PowerShell 5.1; got ' + $PSVersionTable.PSVersion.ToString())
}

function Get-WorkerFunction([string]$name) {
    $matches = @($workerAst.FindAll({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq $name
    }, $true))
    if ($matches.Count -ne 1) { throw "Expected one worker function AST for $name; found $($matches.Count)" }
    return $matches[0].Extent.Text
}

if ($mode -ceq 'atomic-json') {
    $writeAtomicJsonText = Get-WorkerFunction 'Write-AtomicJson'
    . ([scriptblock]::Create($writeAtomicJsonText))
    $target = [System.IO.Path]::GetFullPath($args[2])
    $payloadPath = [System.IO.Path]::GetFullPath($args[3])
    $payload = Get-Content -LiteralPath $payloadPath -Raw -Encoding UTF8 | ConvertFrom-Json
    # Some sandboxed or non-NTFS workspaces deny ReplaceFile independently of
    # the function under test. Probe that OS capability before interpreting a
    # worker failure as a regression.
    $probeSource = $target + '.probe.tmp'
    $probeTarget = $target + '.probe.json'
    'source' | Set-Content -LiteralPath $probeSource -Encoding UTF8
    'target' | Set-Content -LiteralPath $probeTarget -Encoding UTF8
    try {
        [System.IO.File]::Replace($probeSource, $probeTarget, [NullString]::Value)
    } catch [System.UnauthorizedAccessException] {
        Remove-Item -LiteralPath $probeSource, $probeTarget -Force -ErrorAction SilentlyContinue
        Write-Output 'ATOMIC_REPLACE_UNAVAILABLE'
        exit 3
    }
    Remove-Item -LiteralPath $probeTarget -Force
    Write-AtomicJson $target ([ordered]@{ sequence = 1; text = 'first' })
    Write-AtomicJson $target $payload
    Write-AtomicJson $target ([ordered]@{ sequence = 3; text = $payload.text })
    $actual = Get-Content -LiteralPath $target -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($actual.sequence -ne 3 -or $actual.text -cne $payload.text) { throw 'Atomic JSON did not retain latest Unicode payload' }
    if (Test-Path -LiteralPath ($target + '.tmp')) { throw 'Atomic JSON temporary file was left behind' }
    Write-Output 'ATOMIC_JSON_PASS'
    exit 0
}

if ($mode -ceq 'hwnd-binding') {
    $bindingCandidates = @($workerAst.FindAll({
        param($node)
        if ($node -isnot [System.Management.Automation.Language.AssignmentStatementAst]) { return $false }
        if ($node.Left -isnot [System.Management.Automation.Language.VariableExpressionAst] -or
            $node.Left.VariablePath.UserPath -cne 'applicationHandle') { return $false }
        return $true
    }, $true))
    if ($bindingCandidates.Count -ne 1) { throw "Expected one HWND binding assignment AST; found $($bindingCandidates.Count)" }
    $bindingText = $bindingCandidates[0].Extent.Text
    $assertOwnedText = Get-WorkerFunction 'Assert-ApplicationOwned'

    Add-Type -TypeDefinition @'
using System;
public static class ExamForgeNativeWindow {
    public static bool JobOwnsProcess = true;
    public static uint WindowProcessId = 4101;
    public static long ExpectedHandle = 0;
    public static long LastWindowHandle = 0;
    public static bool OwnsProcess(string jobName, uint processId) { return JobOwnsProcess; }
    public static uint ProcessId(IntPtr window) {
        LastWindowHandle = window.ToInt64();
        return LastWindowHandle == ExpectedHandle ? WindowProcessId : 0;
    }
}
'@
    $binding = [scriptblock]::Create($bindingText)
    foreach ($sample in @(
        [pscustomobject]@{ hwnd = [int]123456; expected = [uint32]123456 },
        [pscustomobject]@{ hwnd = [int]-2147483647; expected = [uint32]2147483649 }
    )) {
        $nativeWindow = [pscustomobject]@{
            Hwnd = $sample.hwnd
            Application = [pscustomobject]@{ Name = 'fake Word application' }
        }
        $wordApplication = $nativeWindow.Application
        if ($wordApplication.PSObject.Properties['Hwnd']) { throw 'Fake application unexpectedly has Hwnd' }
        [ExamForgeNativeWindow]::ExpectedHandle = [long]$sample.expected
        . $binding
        if ([uint32]$applicationHandle -ne $sample.expected) { throw 'HWND binding did not preserve the HWND bit pattern' }
        [void][ExamForgeNativeWindow]::ProcessId([IntPtr]([long]$applicationHandle))
        if ([ExamForgeNativeWindow]::LastWindowHandle -ne [long]$sample.expected) { throw 'Bound HWND was not passed to native PID validation' }
    }

    . ([scriptblock]::Create($assertOwnedText))
    $requestData = [pscustomobject]@{ job_name = 'Local\ExamForgeWord_test' }
    $ownedWordPid = [uint32]4101
    $ownedWordHwnd = [long]2147483649
    $ownershipVerified = $true
    $wordApplication = [pscustomobject]@{ Name = 'fake Word application' }
    [ExamForgeNativeWindow]::ExpectedHandle = $ownedWordHwnd
    [ExamForgeNativeWindow]::WindowProcessId = $ownedWordPid
    [ExamForgeNativeWindow]::JobOwnsProcess = $true
    Assert-ApplicationOwned

    [ExamForgeNativeWindow]::WindowProcessId = [uint32]4102
    $wrongPidRejected = $false
    try { Assert-ApplicationOwned } catch { $wrongPidRejected = $true }
    if (-not $wrongPidRejected) { throw 'Ownership check accepted a foreign window PID' }

    [ExamForgeNativeWindow]::WindowProcessId = $ownedWordPid
    [ExamForgeNativeWindow]::JobOwnsProcess = $false
    $foreignJobRejected = $false
    try { Assert-ApplicationOwned } catch { $foreignJobRejected = $true }
    if (-not $foreignJobRejected) { throw 'Ownership check accepted a process outside the private job' }
    Write-Output 'HWND_BINDING_PASS'
    exit 0
}

throw "Unknown harness mode: $mode"
"""


class WordPreflightWorkerRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not POWERSHELL:
            raise unittest.SkipTest("Windows PowerShell 5.1 (powershell.exe) is unavailable")
        if not WORKER.is_file():
            raise AssertionError(f"Word preflight worker not found: {WORKER}")

    def _run_harness(self, mode: str, *arguments: str) -> str:
        with tempfile.TemporaryDirectory(prefix=".worker-runtime-", dir=REPO_ROOT) as temp_dir:
            script = Path(temp_dir) / "ast_snippet_harness.ps1"
            # ASCII source; Unicode data is passed via a separate UTF-8 JSON file.
            script.write_text(_POWERSHELL_HARNESS, encoding="ascii")
            result = subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(script), str(WORKER), mode, *map(str, arguments)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if result.returncode == 3 and "ATOMIC_REPLACE_UNAVAILABLE" in result.stdout:
                self.skipTest("Windows filesystem denies ReplaceFile in this sandboxed workspace")
            if result.returncode != 0:
                self.fail(
                    f"PowerShell AST harness failed ({mode}, exit {result.returncode})\n"
                    f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
                )
            return result.stdout

    def test_atomic_json_replaces_existing_file_with_unicode_payload(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".atomic-json-", dir=REPO_ROOT) as temp_dir:
            target = Path(temp_dir) / "progress.json"
            payload_path = Path(temp_dir) / "payload.json"
            payload_path.write_text(
                json.dumps({"sequence": 2, "text": "hằng số nước; nhiệt độ"}, ensure_ascii=False),
                encoding="utf-8",
            )
            self._run_harness("atomic-json", str(target), str(payload_path))
            saved = json.loads(target.read_text(encoding="utf-8-sig"))
            self.assertEqual(saved, {"sequence": 3, "text": "hằng số nước; nhiệt độ"})
            self.assertFalse(Path(str(target) + ".tmp").exists())

    def test_window_handle_binding_and_ownership_use_native_window(self) -> None:
        output = self._run_harness("hwnd-binding")
        self.assertIn("HWND_BINDING_PASS", output)


if __name__ == "__main__":
    unittest.main()
