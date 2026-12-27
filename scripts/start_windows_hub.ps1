param(
    [int]$Port = 8787,
    [string]$BindHost = "127.0.0.1",
    [switch]$NoTelegram,
    [switch]$OpenBrowser
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PackagedExe = Join-Path $ProjectRoot "Master Trade Copier\Master Trade Copier.exe"

$ArgsList = @("--host", $BindHost, "--port", "$Port")
if (-not $NoTelegram) {
    $ArgsList += "--with-telegram"
}
if ($OpenBrowser) {
    $ArgsList += "--open-browser"
} else {
    $ArgsList += "--no-browser"
}

if (Test-Path $Python) {
    Write-Host "Starting Master Trade Copier v2.0.0 unified hub on http://${BindHost}:${Port}" -ForegroundColor Green
    Write-Host "Press Ctrl+C to stop the hub." -ForegroundColor Cyan
    & $Python -m trade_copier.launcher @ArgsList
    exit $LASTEXITCODE
}

if (Test-Path $PackagedExe) {
    Write-Host "Starting packaged Master Trade Copier v2.0.0 hub on http://${BindHost}:${Port}" -ForegroundColor Green
    Write-Host "Press Ctrl+C to stop the hub." -ForegroundColor Cyan
    & $PackagedExe @ArgsList
    exit $LASTEXITCODE
}

throw "Neither .venv\Scripts\python.exe nor packaged 'Master Trade Copier\Master Trade Copier.exe' was found. Run scripts\setup_windows.ps1 first or extract the full Windows release zip."
