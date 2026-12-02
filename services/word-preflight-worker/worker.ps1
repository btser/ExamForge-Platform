param([Parameter(Mandatory=$true)][string]$Request)
$ErrorActionPreference = 'Stop'
$requestPath = (Resolve-Path -LiteralPath $Request).Path
$requestData = Get-Content -LiteralPath $requestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$outputRoot = [System.IO.Path]::GetFullPath([string]$requestData.output_dir)
if ($outputRoot -cne (Split-Path -Parent $requestPath) -or
    $requestData.version -ne 1 -or $requestData.purpose -ne 'examforge-native-measurement-v1' -or
    [string]$requestData.session_id -cnotmatch '^[0-9a-f]{32}$' -or
    [string]$requestData.job_name -cne ('Local\ExamForgeWord_' + $requestData.session_id) -or
    (Get-FileHash -LiteralPath $PSCommandPath -Algorithm SHA256).Hash.ToLowerInvariant() -cne $requestData.worker_script_sha256) {
    throw 'Invalid worker request or script binding'
}

# Only functions declared here can reach Word. No ROT lookup or COM activation.
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class ExamForgeNativeWindow {
    private delegate bool EnumProc(IntPtr hwnd, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumWindows(EnumProc callback, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumChildWindows(IntPtr parent, EnumProc callback, IntPtr data);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] private static extern int GetClassName(IntPtr window, StringBuilder text, int count);
    [DllImport("oleacc.dll")] private static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint objectId, ref Guid interfaceId, out IntPtr result);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] private static extern IntPtr OpenJobObject(uint access, bool inherit, string name);
    [DllImport("kernel32.dll", SetLastError=true)] private static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", SetLastError=true)] private static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool inside);
    [DllImport("kernel32.dll")] private static extern bool CloseHandle(IntPtr handle);

    public static uint ProcessId(IntPtr window) {
        uint result;
        if (GetWindowThreadProcessId(window, out result) == 0) return 0;
        return result;
    }
    public static bool OwnsProcess(string jobName, uint processId) {
        IntPtr job = IntPtr.Zero, process = IntPtr.Zero;
        try {
            job = OpenJobObject(4, false, jobName); // JOB_OBJECT_QUERY.
            process = OpenProcess(0x1000, false, processId); // QUERY_LIMITED_INFORMATION.
            bool inside;
            return job != IntPtr.Zero && process != IntPtr.Zero && IsProcessInJob(process, job, out inside) && inside;
        } finally {
            // No job query handle is held across a potentially blocking COM call.
            if (process != IntPtr.Zero) CloseHandle(process);
            if (job != IntPtr.Zero) CloseHandle(job);
        }
    }
    public static IntPtr FindDocumentWindow(uint processId) {
        IntPtr found = IntPtr.Zero;
        EnumProc child = delegate(IntPtr window, IntPtr unused) {
            var name = new StringBuilder(128);
            GetClassName(window, name, name.Capacity);
            if (ProcessId(window) == processId && name.ToString() == "_WwG") {
                found = window;
                return false;
            }
            return true;
        };
        EnumProc top = delegate(IntPtr window, IntPtr unused) {
            if (ProcessId(window) == processId) EnumChildWindows(window, child, IntPtr.Zero);
            return found == IntPtr.Zero;
        };
        EnumWindows(top, IntPtr.Zero);
        return found;
    }
    public static object NativeWindow(IntPtr window) {
        Guid dispatch = new Guid("00020400-0000-0000-C000-000000000046");
        IntPtr result = IntPtr.Zero;
        int code = AccessibleObjectFromWindow(window, 0xFFFFFFF0, ref dispatch, out result); // OBJID_NATIVEOM.
        if (code < 0 || result == IntPtr.Zero) Marshal.ThrowExceptionForHR(code < 0 ? code : unchecked((int)0x80004005));
        try { return Marshal.GetObjectForIUnknown(result); }
        finally { Marshal.Release(result); }
    }
}
'@

$planPath = [System.IO.Path]::GetFullPath([string]$requestData.input_plan_path)
$inputRoot = Split-Path -Parent $planPath
$inputPrefix = $inputRoot.TrimEnd('\') + '\'
$expectedInput = Join-Path $outputRoot 'input\plan.json'
if ($planPath -cne $expectedInput) { throw 'Plan is outside staged input' }
$planHash = (Get-FileHash -LiteralPath $planPath -Algorithm SHA256).Hash.ToLowerInvariant()
if ($planHash -cne $requestData.plan_sha256) { throw 'Staged plan hash mismatch' }
$plan = Get-Content -LiteralPath $planPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($plan.version -ne 1 -or $plan.purpose -ne $requestData.purpose -or
    $plan.prototype_only -ne $true -or $plan.production_enabled -ne $false) { throw 'Unsupported measurement plan' }

function Write-AtomicJson([string]$path, $value) {
    $temporary = $path + '.tmp'
    $value | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $temporary -Encoding UTF8
    if (Test-Path -LiteralPath $path) {
        [System.IO.File]::Replace($temporary, $path, [NullString]::Value)
    } else {
        [System.IO.File]::Move($temporary, $path)
    }
}

$wordProcess = $null
$wordApplication = $null
$nativeWindow = $null
$ownedWordPid = 0
$ownedWordHwnd = 0L
$ownedWordStartUtc = ''
$ownershipVerified = $false
$preserveWord = $false
$conflictReason = ''
$wordVersion = ''
$wordBuild = ''
$exports = @()
$fatalError = $null
$currentStage = 'validate_worker_job'

function Save-Progress([string]$stage) {
    $script:currentStage = $stage
    Write-AtomicJson (Join-Path $outputRoot 'progress.json') ([ordered]@{
        session_id=$requestData.session_id; job_name=$requestData.job_name;
        worker_pid=$PID; word_pid=$ownedWordPid; word_hwnd=$ownedWordHwnd;
        word_started_utc=$ownedWordStartUtc; preserve_word=$preserveWord; conflict_reason=$conflictReason;
        ownership_verified=$ownershipVerified; stage=$stage;
        utc=[DateTime]::UtcNow.ToString('o')
    })
}

function Set-OwnershipConflict([string]$reason) {
    # Sticky progress is written before any close/quit attempt. The parent can
    # preserve Word instead of closing an unexpected user/recovery document.
    $script:preserveWord = $true
    $script:conflictReason = $reason
    Save-Progress 'ownership_conflict'
    throw $reason
}

function Assert-ApplicationOwned {
    if (-not $ownershipVerified -or $null -eq $wordApplication -or
        -not [ExamForgeNativeWindow]::OwnsProcess($requestData.job_name, [uint32]$ownedWordPid)) {
        throw 'Word ownership is no longer verified'
    }
    if ([ExamForgeNativeWindow]::ProcessId([IntPtr]([long]$ownedWordHwnd)) -ne $ownedWordPid) {
        throw 'Word COM object is outside the owned process'
    }
}

function Resolve-StagedInput($descriptor) {
    $relative = [string]$descriptor.path
    if (-not $relative -or $relative.Contains('\') -or $relative.Contains(':') -or
        [System.IO.Path]::IsPathRooted($relative) -or
        @($relative.Split('/') | Where-Object { $_ -eq '' -or $_ -eq '.' -or $_ -eq '..' }).Count) {
        throw 'Unsafe staged input descriptor'
    }
    $path = [System.IO.Path]::GetFullPath((Join-Path $inputRoot $relative))
    if (-not $path.StartsWith($inputPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'Input escapes staging directory'
    }
    $cursor = $path
    while ($cursor.StartsWith($inputPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        $item = Get-Item -LiteralPath $cursor
        if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Reparse input path' }
        $cursor = Split-Path -Parent $cursor
    }
    if ([string]$descriptor.sha256 -cnotmatch '^[0-9a-f]{64}$' -or
        (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -cne $descriptor.sha256) {
        throw 'Missing or changed staged DOCX'
    }
    return $path
}

try {
    Save-Progress 'validate_worker_job'
    # Direct invocation outside the parent's private job never launches Word.
    if (-not [ExamForgeNativeWindow]::OwnsProcess($requestData.job_name, [uint32]$PID)) {
        throw 'Worker is not a member of its requested job'
    }
    $jobs = @()
    foreach ($variant in @('exact','shadow','exact_probe','shadow_probe')) {
        $descriptor = $plan.documents.$variant
        $jobs += [pscustomobject]@{variant=$variant; descriptor=$descriptor; source=(Resolve-StagedInput $descriptor)}
    }
    $wordPath = [System.IO.Path]::GetFullPath([string]$requestData.word_executable)
    if ([System.IO.Path]::GetFileName($wordPath) -ine 'WINWORD.EXE' -or -not (Test-Path -LiteralPath $wordPath -PathType Leaf)) {
        throw 'Invalid explicit Word executable'
    }
    Save-Progress 'start_owned_word'
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $wordPath
    # /w is Word's documented new-instance + blank-document startup switch.
    $start.Arguments = '/w'
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    $wordProcess = [System.Diagnostics.Process]::Start($start)
    $ownedWordPid = $wordProcess.Id
    $ownedWordStartUtc = $wordProcess.StartTime.ToUniversalTime().ToString('o')
    if (-not [ExamForgeNativeWindow]::OwnsProcess($requestData.job_name, [uint32]$ownedWordPid)) {
        throw 'Launched Word did not inherit the private job'
    }
    Save-Progress 'bind_owned_word_window'
    $documentHandle = [IntPtr]::Zero
    while ($documentHandle -eq [IntPtr]::Zero) {
        if ($wordProcess.HasExited) { throw 'Launched Word exited before a native window was available' }
        $documentHandle = [ExamForgeNativeWindow]::FindDocumentWindow([uint32]$ownedWordPid)
        if ($documentHandle -eq [IntPtr]::Zero) { Start-Sleep -Milliseconds 50 }
    }
    $nativeWindow = [ExamForgeNativeWindow]::NativeWindow($documentHandle)
    $wordApplication = $nativeWindow.Application
    $applicationHandle = [BitConverter]::ToUInt32([BitConverter]::GetBytes([int]$nativeWindow.Hwnd), 0)
    if ([ExamForgeNativeWindow]::ProcessId([IntPtr]([long]$applicationHandle)) -ne $ownedWordPid -or
        -not [ExamForgeNativeWindow]::OwnsProcess($requestData.job_name, [uint32]$ownedWordPid)) {
        throw 'Native object is not the specifically launched Word process'
    }
    $ownedWordHwnd = [long]$applicationHandle
    $ownershipVerified = $true
    Assert-ApplicationOwned
    $wordApplication.Visible = $false
    $wordApplication.DisplayAlerts = 0
    $wordApplication.AutomationSecurity = 3
    $wordVersion = [string]$wordApplication.Version
    $wordBuild = [string]$wordApplication.Build
    if ($wordApplication.Documents.Count -ne 1) { Set-OwnershipConflict 'Dedicated Word has an unexpected initial document set' }
    Save-Progress 'close_owned_blank_document'
    $blank = $wordApplication.Documents.Item(1)
    try {
        if ([string]$blank.Path -ne '' -or [string]$blank.Content.Text -cne "`r" -or
            $blank.Tables.Count -ne 0 -or $blank.Shapes.Count -ne 0 -or $blank.InlineShapes.Count -ne 0 -or
            $blank.Fields.Count -ne 0) {
            Set-OwnershipConflict 'Initial Word document is not the expected empty bootstrap document'
        }
        $blank.Close(0)
    } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($blank) }
    New-Item -ItemType Directory -Path (Join-Path $outputRoot 'pdfs') | Out-Null
    foreach ($job in $jobs) {
        $document = $null
        $documentBound = $false
        $row = [ordered]@{variant=$job.variant; doc_sha256=$job.descriptor.sha256;
            pdf_path=('pdfs/' + $job.variant + '.pdf'); pdf_sha256=$null; status='failed'; error=$null}
        try {
            Assert-ApplicationOwned
            if ($wordApplication.Documents.Count -ne 0) { Set-OwnershipConflict 'Unexpected document in private Word session' }
            [void](Resolve-StagedInput $job.descriptor)
            Save-Progress ('open:' + $job.variant)
            $document = $wordApplication.Documents.Open($job.source, $false, $true, $false)
            if (-not $document.ReadOnly -or
                [System.IO.Path]::GetFullPath([string]$document.FullName) -ine $job.source) {
                Set-OwnershipConflict 'Read-only document binding did not match the staged source'
            }
            $documentBound = $true
            if ($wordApplication.Documents.Count -ne 1) { Set-OwnershipConflict 'Unexpected additional document in private Word session' }
            Save-Progress ('repaginate:' + $job.variant)
            $document.Repaginate()
            Save-Progress ('export:' + $job.variant)
            $pdfPath = [System.IO.Path]::GetFullPath((Join-Path $outputRoot $row.pdf_path))
            if (Test-Path -LiteralPath $pdfPath) { throw 'PDF output already exists' }
            $document.ExportAsFixedFormat($pdfPath, 17, $false)
            [void](Resolve-StagedInput $job.descriptor)
            $row.pdf_sha256 = (Get-FileHash -LiteralPath $pdfPath -Algorithm SHA256).Hash.ToLowerInvariant()
            $row.status = 'ok'
        } catch {
            $row.error = $_.Exception.Message
            $fatalError = $row.error
        } finally {
            if ($null -ne $document) {
                try {
                    if ($documentBound) {
                        Save-Progress ('close:' + $job.variant)
                        Assert-ApplicationOwned
                        $document.Close(0)
                    }
                } catch {
                    $row.status = 'failed'
                    $row.error = (@($row.error, $_.Exception.Message) | Where-Object { $_ }) -join '; '
                    $fatalError = $row.error
                } finally {
                    [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($document)
                }
            }
            $exports += [pscustomobject]$row
        }
        if ($fatalError) { break }
    }
    if ((Get-FileHash -LiteralPath $planPath -Algorithm SHA256).Hash.ToLowerInvariant() -cne $planHash) {
        throw 'Plan changed during Word collection'
    }
} catch {
    $fatalError = $_.Exception.Message
} finally {
    # Any blocking call below remains subject to the parent's job deadline.
    try {
        if ($ownershipVerified -and -not $preserveWord -and $null -ne $wordApplication) {
            try {
                Assert-ApplicationOwned
                if ($wordApplication.Documents.Count -ne 0) { Set-OwnershipConflict 'Refusing Quit with an unexpected document set' }
                Save-Progress 'quit_owned_word'
                $wordApplication.Quit()
            } catch { $fatalError = (@($fatalError, $_.Exception.Message) | Where-Object { $_ }) -join '; ' }
        }
        if ($null -ne $nativeWindow) { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($nativeWindow) }
        if ($null -ne $wordApplication) { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($wordApplication) }
        if ($null -ne $wordProcess) { $wordProcess.Dispose() }
    } catch {
        $fatalError = (@($fatalError, $_.Exception.Message) | Where-Object { $_ }) -join '; '
    } finally {
        $receipt = [ordered]@{
            version=1; purpose=$requestData.purpose; prototype_only=$true; provider='MicrosoftWord';
            session_id=$requestData.session_id; job_name=$requestData.job_name; worker_pid=$PID;
            word_pid=$ownedWordPid; word_hwnd=$ownedWordHwnd; ownership_verified=$ownershipVerified;
            word_started_utc=$ownedWordStartUtc; preserve_word=$preserveWord; conflict_reason=$conflictReason;
            plan_sha256=$planHash; word_version=$wordVersion; word_build=$wordBuild;
            source_update_requested=$false; ole_edit_requested=$false; fatal_error=$fatalError;
            last_stage=$currentStage; finished_utc=[DateTime]::UtcNow.ToString('o'); exports=@($exports)
        }
        Write-AtomicJson (Join-Path $outputRoot 'worker_receipt.json') $receipt
    }
}
if ($fatalError -or $exports.Count -ne 4 -or @($exports | Where-Object { $_.status -ne 'ok' }).Count) { exit 2 }
