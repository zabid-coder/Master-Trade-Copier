param(
    [int]$Port = 8787
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
    throw "Windows setup is incomplete. Run scripts\setup_windows.ps1 first."
}

Start-Process -FilePath $Python `
    -ArgumentList "-m", "trade_copier.web_server", "--host", "127.0.0.1", "--port", $Port `
    -WorkingDirectory $ProjectRoot

Write-Host "Dashboard started at http://127.0.0.1:$Port" -ForegroundColor Green
Write-Host "Starting Telegram monitor. Press Ctrl+C to stop monitoring." -ForegroundColor Cyan
& $Python (Join-Path $ProjectRoot "scripts\run_telegram_monitor.py")
