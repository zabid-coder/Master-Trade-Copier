param()

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

Write-Host "Master Trade Copier v2.0.0 - Windows Hub Setup" -ForegroundColor Yellow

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
$AccessPinSecure = Read-Host "Optional Dashboard PIN for Tailscale access (min 4 chars, Enter to skip)" -AsSecureString
$AccessPinPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($AccessPinSecure)
try {
    $AccessPin = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($AccessPinPointer)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($AccessPinPointer)
}

[Environment]::SetEnvironmentVariable("MTC_TELEGRAM_API_ID", $ApiId, "User")
[Environment]::SetEnvironmentVariable("MTC_TELEGRAM_API_HASH", $ApiHash, "User")
[Environment]::SetEnvironmentVariable("MTC_TELEGRAM_CHATS", $Chats, "User")

$env:MTC_TELEGRAM_API_ID = $ApiId
$env:MTC_TELEGRAM_API_HASH = $ApiHash
$env:MTC_TELEGRAM_CHATS = $Chats

if ($AccessPin -and $AccessPin.Trim().Length -ge 4) {
    [Environment]::SetEnvironmentVariable("MTC_ACCESS_PIN", $AccessPin.Trim(), "User")
    $env:MTC_ACCESS_PIN = $AccessPin.Trim()
    Write-Host "Saved MTC_ACCESS_PIN for remote dashboard protection." -ForegroundColor Cyan
} elseif ($AccessPin -and $AccessPin.Trim().Length -gt 0) {
    Write-Host "Skipped MTC_ACCESS_PIN (must be at least 4 characters; you can also configure it in Risk & Hub Config)." -ForegroundColor DarkYellow
} else {
    Write-Host "No MTC_ACCESS_PIN set. You can configure a PIN later in Risk & Hub Config before sharing via Tailscale." -ForegroundColor DarkGray
}

Write-Host "`nTelegram login will now request your phone, Telegram code, and 2FA password." -ForegroundColor Cyan
& $Python (Join-Path $ProjectRoot "scripts\connect_telegram.py")

Write-Host "`nSetup complete (v2.0.0 unified Trading Hub)." -ForegroundColor Green
Write-Host "Run .\scripts\start_windows_hub.ps1 to start the dashboard + SQLite hub + Telegram listener." -ForegroundColor Green
Write-Host "Use -NoTelegram to run offline/simulation only, or -OpenBrowser to launch the UI automatically." -ForegroundColor DarkGray
