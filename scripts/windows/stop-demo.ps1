#Requires -Version 5.1
<#
.SYNOPSIS
  Stop the Windows demo started by start-demo.ps1.
#>
param(
    [switch]$KeepPostgres
)

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

$Runtime = Join-Path $Root "runtime"
$PidFile = Join-Path $Runtime "demo-pids.json"

if (Test-Path $PidFile) {
    $tracked = Get-Content $PidFile -Raw | ConvertFrom-Json
    foreach ($entry in $tracked.PSObject.Properties) {
        $id = [int]$entry.Value
        $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
        if ($proc) {
            Write-Host "stopping $($entry.Name) (pid $id)"
            # /T also stops child processes (the runner's FFmpeg publisher).
            & taskkill.exe /PID $id /T /F *> $null
        }
    }
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
} else {
    Write-Host "No demo-pids.json found; stopping known process names."
    Get-Process mediamtx, ffmpeg -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

if (-not $KeepPostgres) {
    $PgCtl = Join-Path $Runtime "bin\pg\pgsql\bin\pg_ctl.exe"
    if (Test-Path $PgCtl) {
        & $PgCtl -D (Join-Path $Runtime "pgdata") status *> $null
        if ($LASTEXITCODE -eq 0) {
            Write-Host "stopping PostgreSQL"
            & $PgCtl -D (Join-Path $Runtime "pgdata") -m fast stop
        }
    }
}

Write-Host "Demo stopped." -ForegroundColor Green
