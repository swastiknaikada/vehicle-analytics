#Requires -Version 5.1
<#
.SYNOPSIS
  Start the full Windows demo: PostgreSQL, MediaMTX, FFmpeg publisher,
  YOLOv8 inference runner and the Node/React dashboard.

  This is the Windows dev path. The main DeepStream pipeline is in
  deepstream/app.py and needs Linux + an NVIDIA DeepStream container.
#>
param(
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

$Runtime = Join-Path $Root "runtime"
$Bin = Join-Path $Runtime "bin"
$Logs = Join-Path $Runtime "logs"
$PidFile = Join-Path $Runtime "demo-pids.json"
New-Item -ItemType Directory -Force -Path $Logs | Out-Null

function Fail($message) {
    Write-Host "ERROR: $message" -ForegroundColor Red
    exit 1
}

function PortListening($port) {
    return [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

function Start-Background($name, $file, $arguments, $workdir = $Root) {
    $stdout = Join-Path $Logs "$name.out.log"
    $stderr = Join-Path $Logs "$name.err.log"
    $proc = Start-Process -FilePath $file -ArgumentList $arguments `
        -WorkingDirectory $workdir -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    Write-Host ("    {0,-10} pid {1}" -f $name, $proc.Id)
    return $proc
}

if (-not (Test-Path (Join-Path $Root ".env"))) {
    Fail "Missing .env - run scripts\windows\setup.ps1 first."
}
if (-not (Test-Path (Join-Path $Bin "mediamtx\mediamtx.exe"))) {
    Fail "MediaMTX not found - run scripts\windows\setup.ps1 first."
}
$ffmpeg = Get-ChildItem (Join-Path $Bin "ffmpeg") -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $ffmpeg) {
    Fail "FFmpeg not found - run scripts\windows\setup.ps1 first."
}

# The runner needs opencv, ultralytics and torch. Prefer the project venv,
# fall back to python on PATH.
$RunnerPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $RunnerPython)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) { Fail "Python not found - run scripts\windows\setup.ps1 first." }
    $RunnerPython = $cmd.Source
}
if (-not (Test-Path (Join-Path $Root "models\yolov8n.pt"))) {
    Fail "models\yolov8n.pt not found - run scripts\windows\setup.ps1 first."
}
if (-not (Test-Path (Join-Path $Runtime "assets\traffic.webm"))) {
    Fail "runtime\assets\traffic.webm not found - run scripts\windows\setup.ps1 first."
}

$pids = @{}
$PgBin = Join-Path $Bin "pg\pgsql\bin"

function Test-Postgres {
    # psql writes connection failures to stderr; with ErrorActionPreference=Stop
    # PowerShell would turn that into a terminating NativeCommandError.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "SilentlyContinue"
    $out = & (Join-Path $PgBin "psql.exe") -h 127.0.0.1 -p 5433 -U postgres `
        -d vehicle_analytics -tAc "SELECT 1" 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = $previous
    return ($code -eq 0 -and ($out -match "1"))
}

# ---------------------------------------------------------------------------
Write-Host "Starting demo services..." -ForegroundColor Cyan

# PostgreSQL ---------------------------------------------------------------
if (Test-Postgres) {
    Write-Host "    PostgreSQL already running"
} else {
    Write-Host "    starting PostgreSQL on :5433"
    # A stale postmaster can leave pg_ctl reporting success; stop it first.
    & (Join-Path $PgBin "pg_ctl.exe") -D (Join-Path $Runtime "pgdata") status *> $null
    if ($LASTEXITCODE -eq 0) {
        & (Join-Path $PgBin "pg_ctl.exe") -D (Join-Path $Runtime "pgdata") -m fast stop *> $null
        Start-Sleep -Seconds 1
    }
    & (Join-Path $PgBin "pg_ctl.exe") -D (Join-Path $Runtime "pgdata") `
        -l (Join-Path $Logs "postgres.log") -o "-p 5433" start
    for ($i = 0; $i -lt 30 -and -not (Test-Postgres); $i++) {
        Start-Sleep -Milliseconds 500
    }
    if (-not (Test-Postgres)) {
        Fail "PostgreSQL did not start - check runtime\logs\postgres.log"
    }
}

# MediaMTX -----------------------------------------------------------------
if (PortListening 8554) {
    Write-Host "    MediaMTX already listening on :8554"
} else {
    $p = Start-Background "mediamtx" (Join-Path $Bin "mediamtx\mediamtx.exe") `
        @((Join-Path $Root "infra\mediamtx.yml"))
    $pids["mediamtx"] = $p.Id
    Start-Sleep -Seconds 2
}

# FFmpeg publisher ---------------------------------------------------------
if (PortListening 8554) {
    # 15 fps instead of the source's 30: on a busy laptop the inference runner
    # processes ~15-25 fps, and a faster feed just fills MediaMTX's queue and
    # gets frames discarded ("reader is too slow") with H264 decode errors.
    $p = Start-Background "publisher" $ffmpeg.FullName @(
        "-hide_banner", "-loglevel", "warning",
        "-re", "-stream_loop", "-1",
        "-i", (Join-Path $Runtime "assets\traffic.webm"),
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
        "-pix_fmt", "yuv420p", "-r", "15", "-g", "15",
        "-f", "rtsp", "-rtsp_transport", "tcp",
        "rtsp://127.0.0.1:8554/traffic"
    )
    $pids["publisher"] = $p.Id
    Start-Sleep -Seconds 2
}

# Inference runner ---------------------------------------------------------
$p = Start-Background "runner" $RunnerPython @("windows_runner\runner.py")
$pids["runner"] = $p.Id

# API / dashboard ----------------------------------------------------------
if (PortListening 4000) {
    Write-Host "    API already listening on :4000"
} else {
    $p = Start-Background "api" "node" @("backend\server.js")
    $pids["api"] = $p.Id
}

$pids | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "Waiting for the API..." -ForegroundColor Cyan
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:4000/api/health" -UseBasicParsing -TimeoutSec 2
        if ($r.StatusCode -eq 200) { $ready = $true; break }
    } catch {
        Start-Sleep -Milliseconds 700
    }
}
if (-not $ready) {
    Write-Host "API did not become ready. Check runtime\logs\api.err.log" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Demo is running." -ForegroundColor Green
Write-Host "  Dashboard : http://localhost:4000"
Write-Host "  HLS feed  : http://localhost:8888/annotated/index.m3u8"
Write-Host "  RTSP      : rtsp://127.0.0.1:8554/traffic"
Write-Host "  Logs      : runtime\logs"
Write-Host ""
Write-Host "Stop everything with:"
Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\windows\stop-demo.ps1"
Write-Host ""

if (-not $NoBrowser) {
    Start-Process "http://localhost:4000"
}
