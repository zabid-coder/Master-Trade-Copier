param()

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

Write-Host "Master Trade Copier - Windows Hub Setup" -ForegroundColor Yellow

if (-not (Test-Path $Python)) {
    py -3 -m venv (Join-Path $ProjectRoot ".venv")
}

& $Python -m pip install --upgrade pip
& $Python -m pip install -e "${ProjectRoot}[telegram,mt5]"

$ApiId = Read-Host "Telegram API ID"
$ApiHashSecure = Read-Host "Telegram API Hash" -AsSecureString
$ApiHashPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($ApiHashSecure)
try {
    $ApiHash = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ApiHashPointer)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ApiHashPointer)
}
$Chats = Read-Host "Signal channel usernames or numeric IDs (comma-separated)"

[Environment]::SetEnvironmentVariable("MTC_TELEGRAM_API_ID", $ApiId, "User")
[Environment]::SetEnvironmentVariable("MTC_TELEGRAM_API_HASH", $ApiHash, "User")
[Environment]::SetEnvironmentVariable("MTC_TELEGRAM_CHATS", $Chats, "User")

$env:MTC_TELEGRAM_API_ID = $ApiId
$env:MTC_TELEGRAM_API_HASH = $ApiHash
$env:MTC_TELEGRAM_CHATS = $Chats

Write-Host "`nTelegram login will now request your phone, Telegram code, and 2FA password." -ForegroundColor Cyan
& $Python (Join-Path $ProjectRoot "scripts\connect_telegram.py")

Write-Host "`nSetup complete. Use scripts\start_windows_hub.ps1 to run the dashboard and Telegram monitor." -ForegroundColor Green
