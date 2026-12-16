#Requires -Version 5.1
<#
.SYNOPSIS
  Start a fresh inference session without restarting the rest of the demo.

.DESCRIPTION
  Restarts only the YOLOv8 runner (and its annotated FFmpeg publisher). The
  runner registers a new run_id in PostgreSQL, so the dashboard resets
  "Vehicles this session" to 0. MediaMTX, the video publisher, PostgreSQL and
  the API keep running.

  Handy after testing for a while to get a clean counter again.
#>
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

$Runtime = Join-Path $Root "runtime"
$Logs = Join-Path $Runtime "logs"
$PidFile = Join-Path $Runtime "demo-pids.json"

if (-not (Test-Path $PidFile)) {
    Write-Host "Demo is not running. Start it first:" -ForegroundColor Yellow
    Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\windows\start-demo.ps1"
    exit 1
}

$tracked = Get-Content $PidFile -Raw | ConvertFrom-Json
$runnerId = [int]$tracked.runner
if (-not $runnerId) {
    Write-Host "No runner PID in demo-pids.json. Run start-demo.ps1." -ForegroundColor Red
    exit 1
}

$old = Get-Process -Id $runnerId -ErrorAction SilentlyContinue
if ($old) {
    Write-Host "stopping old inference process (pid $runnerId)"
    # /T also stops the runner's annotated-stream FFmpeg child.
    & taskkill.exe /PID $runnerId /T /F *> $null
    Start-Sleep -Seconds 1
}

$stdout = Join-Path $Logs "runner.out.log"
$stderr = Join-Path $Logs "runner.err.log"
$RunnerPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $RunnerPython)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) { Write-Host "Python not found - run scripts\windows\setup.ps1 first." -ForegroundColor Red; exit 1 }
    $RunnerPython = $cmd.Source
}
$proc = Start-Process -FilePath $RunnerPython -ArgumentList @("windows_runner\runner.py") `
    -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $stdout -RedirectStandardError $stderr

$tracked.runner = $proc.Id
$tracked | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

Write-Host ""
Write-Host "Fresh session started (runner pid $($proc.Id))." -ForegroundColor Green
Write-Host "The dashboard resets to 0 within a few seconds - no page reload needed."
Write-Host "New run log: runtime\logs\runner.err.log"
