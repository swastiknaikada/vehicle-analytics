#Requires -Version 5.1
<#
.SYNOPSIS
  One-time setup for the Windows demo environment.

.DESCRIPTION
  Downloads MediaMTX, FFmpeg, portable PostgreSQL, the demo traffic video and
  YOLO weights; installs Python/Node dependencies; initialises PostgreSQL and
  applies the database schema; builds the React dashboard.

  DeepStream itself is Linux-only and is NOT installed by this script. The
  Windows runner shares the same database, API and dashboard.
#>
param(
    [switch]$SkipDownloads,
    [switch]$SkipNpmBuild
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

$Runtime = Join-Path $Root "runtime"
$Bin = Join-Path $Runtime "bin"
$Assets = Join-Path $Runtime "assets"
$Logs = Join-Path $Runtime "logs"
$Models = Join-Path $Root "models"

New-Item -ItemType Directory -Force -Path $Bin, $Assets, $Logs, $Models,
    (Join-Path $Models "engines") | Out-Null

function Write-Step($text) {
    Write-Host ""
    Write-Host "==> $text" -ForegroundColor Cyan
}

function Get-RemoteFile($url, $dest) {
    if (Test-Path $dest) {
        Write-Host "    already present: $dest"
        return
    }
    Write-Host "    downloading: $url"
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curl) {
        & curl.exe -L --fail --retry 3 --max-time 1800 -o $dest $url
        if ($LASTEXITCODE -ne 0) { throw "download failed: $url" }
    } else {
        Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing
    }
}

function Expand-Zip($zip, $dest) {
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Write-Host "    extracting to $dest"
    Expand-Archive -Path $zip -DestinationPath $dest -Force
}

Write-Host "Vehicle Analytics - Windows setup" -ForegroundColor Green
Write-Host "project root: $Root"

# ---------------------------------------------------------------------------
Write-Step "Checking Python and Node"
& python --version
if ($LASTEXITCODE -ne 0) { throw "Python 3.10+ is required (python.exe not found)" }
& node --version
if ($LASTEXITCODE -ne 0) { throw "Node.js 18+ is required (node.exe not found)" }

# ---------------------------------------------------------------------------
if (-not $SkipDownloads) {
    Write-Step "Downloading runtime binaries"

    if (-not (Test-Path (Join-Path $Bin "mediamtx\mediamtx.exe"))) {
        Get-RemoteFile "https://github.com/bluenviron/mediamtx/releases/download/v1.22.1/mediamtx_v1.22.1_windows_amd64.zip" (Join-Path $Bin "mediamtx.zip")
        Expand-Zip (Join-Path $Bin "mediamtx.zip") (Join-Path $Bin "mediamtx")
    } else {
        Write-Host "    MediaMTX already installed"
    }

    $ffmpegFound = Get-ChildItem (Join-Path $Bin "ffmpeg") -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $ffmpegFound) {
        Get-RemoteFile "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" (Join-Path $Bin "ffmpeg.zip")
        Expand-Zip (Join-Path $Bin "ffmpeg.zip") (Join-Path $Bin "ffmpeg")
    } else {
        Write-Host "    FFmpeg already installed"
    }

    if (-not (Test-Path (Join-Path $Bin "pg\pgsql\bin\pg_ctl.exe"))) {
        Get-RemoteFile "https://get.enterprisedb.com/postgresql/postgresql-17.6-1-windows-x64-binaries.zip" (Join-Path $Bin "postgres.zip")
        Expand-Zip (Join-Path $Bin "postgres.zip") (Join-Path $Bin "pg")
    } else {
        Write-Host "    PostgreSQL already installed"
    }

    Get-RemoteFile "https://upload.wikimedia.org/wikipedia/commons/7/75/Motorway_A40_-_on_bridge_above_the_traffic.webm" (Join-Path $Assets "traffic.webm")
    Get-RemoteFile "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8n.pt" (Join-Path $Models "yolov8n.pt")
}

# ---------------------------------------------------------------------------
Write-Step "Installing Python dependencies"
$VenvDir = Join-Path $Root ".venv"
if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
    & python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "could not create .venv" }
}
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
& $VenvPython -m pip install -r (Join-Path $Root "windows_runner\requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

# ---------------------------------------------------------------------------
Write-Step "Installing Node dependencies and building the dashboard"
Push-Location (Join-Path $Root "backend")
& npm install --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "backend npm install failed" }
Pop-Location

Push-Location (Join-Path $Root "frontend")
& npm install --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "frontend npm install failed" }
if (-not $SkipNpmBuild) {
    & npm run build
    if ($LASTEXITCODE -ne 0) { Pop-Location; throw "frontend build failed" }
}
Pop-Location

# ---------------------------------------------------------------------------
Write-Step "Writing local .env"
$envPath = Join-Path $Root ".env"
if (-not (Test-Path $envPath)) {
    $envText = @"
DATABASE_URL=postgresql://postgres@127.0.0.1:5433/vehicle_analytics
API_PORT=4000
HLS_ORIGIN=http://127.0.0.1:8888
RTSP_URL=rtsp://127.0.0.1:8554/traffic
ANNOTATED_RTSP_URL=rtsp://127.0.0.1:8554/annotated
CAMERA_ID=traffic-cam-1
LINE_NAME=main_line
LINE_ORIENTATION=vertical
LINE_POS=0.5
LINE_SPAN_START=0.33
LINE_SPAN_END=0.95
YOLO_CONF=0.30
YOLO_IOU=0.5
YOLO_DEVICE=0
"@
    [System.IO.File]::WriteAllText($envPath, $envText, [System.Text.UTF8Encoding]::new($false))
    Write-Host "    wrote $envPath"
} else {
    Write-Host "    .env already exists, leaving it untouched"
}

# ---------------------------------------------------------------------------
Write-Step "Initialising PostgreSQL (port 5433, trust auth for local demo)"
$PgBin = Join-Path $Bin "pg\pgsql\bin"
$PgData = Join-Path $Runtime "pgdata"
if (-not (Test-Path (Join-Path $PgData "PG_VERSION"))) {
    & (Join-Path $PgBin "initdb.exe") -D $PgData -U postgres -A trust -E UTF8 --locale=C
    if ($LASTEXITCODE -ne 0) { throw "initdb failed" }
}

function Test-Postgres {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "SilentlyContinue"
    $out = & (Join-Path $PgBin "psql.exe") -h 127.0.0.1 -p 5433 -U postgres `
        -d postgres -tAc "SELECT 1" 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = $previous
    return ($code -eq 0 -and ($out -match "1"))
}

if (-not (Test-Postgres)) {
    & (Join-Path $PgBin "pg_ctl.exe") -D $PgData status *> $null
    if ($LASTEXITCODE -eq 0) {
        & (Join-Path $PgBin "pg_ctl.exe") -D $PgData -m fast stop *> $null
        Start-Sleep -Seconds 1
    }
    & (Join-Path $PgBin "pg_ctl.exe") -D $PgData -l (Join-Path $Logs "postgres.log") -o "-p 5433" start
    for ($i = 0; $i -lt 30 -and -not (Test-Postgres); $i++) {
        Start-Sleep -Milliseconds 500
    }
    if (-not (Test-Postgres)) {
        throw "PostgreSQL did not start - check runtime\logs\postgres.log"
    }
}

$dbExists = & (Join-Path $PgBin "psql.exe") -h 127.0.0.1 -p 5433 -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='vehicle_analytics'"
if (-not ($dbExists -match "1")) {
    & (Join-Path $PgBin "createdb.exe") -h 127.0.0.1 -p 5433 -U postgres vehicle_analytics
}
& (Join-Path $PgBin "psql.exe") -h 127.0.0.1 -p 5433 -U postgres -d vehicle_analytics -f (Join-Path $Root "database\schema.sql")
if ($LASTEXITCODE -ne 0) { throw "database schema failed" }

# ---------------------------------------------------------------------------
Write-Step "Validating MediaMTX configuration"
& (Join-Path $Bin "mediamtx\mediamtx.exe") --validate-conf (Join-Path $Root "infra\mediamtx.yml")
if ($LASTEXITCODE -ne 0) { throw "MediaMTX configuration is invalid" }

Write-Host ""
Write-Host "Setup complete." -ForegroundColor Green
Write-Host "Start the demo with:"
Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\windows\start-demo.ps1"
Write-Host "or:"
Write-Host "  npm run demo:win"
