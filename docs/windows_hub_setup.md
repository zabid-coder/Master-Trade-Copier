# Windows Hub Setup

The always-on Windows PC owns the Telegram session, rule engine, and MetaTrader 5 terminal. The dashboard can then be installed on Windows, macOS, and Android as a Progressive Web App.

## Prerequisites

- Windows 10 or 11 with Python 3.11 or newer.
- MetaTrader 5 installed and logged into a demo trading account.
- A Telegram API ID and API hash from `https://my.telegram.org` under **API Development Tools**.
- The usernames or numeric IDs of the signal channels to monitor.

## First-time setup

Open PowerShell in the project directory and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup_windows.ps1
```

The script creates an isolated Python environment, installs the Telegram and MT5 adapters, stores the Telegram application values in the current Windows user's environment, and starts Telegram's official login flow.

The Telegram session is saved under `%LOCALAPPDATA%\MasterTradeCopier\telegram`. Treat this session as a password: do not share it, sync it to cloud storage, or commit it to source control.

## Start the hub

```powershell
.\scripts\start_windows_hub.ps1
```

This starts the dashboard on `http://127.0.0.1:8787` and the Telegram monitor. The monitor observes new and edited messages from the configured sources. It does not place live orders yet.

## Access from macOS and Android

Do not expose port 8787 directly to the public internet. Install Tailscale on the Windows PC, Mac, and Android device, and sign all devices into the same private tailnet. With the MTC hub running, open an Administrator PowerShell window on Windows and run:

```powershell
tailscale serve --bg 8787
tailscale serve status
```

Tailscale prints a private HTTPS URL ending in `.ts.net`. Open that URL on each approved device, then install the web app from the browser menu. Tailscale Serve resumes after reboot when configured with `--bg`.

- Windows: Chrome or Edge **Install app**.
- macOS: Safari **File > Add to Dock**, or the Chrome install action.
- Android: Chrome **Install app** or **Add to Home screen**.

Live order execution should only be enabled after the Telegram monitor, symbol mapping, broker precision, duplicate protection, and risk calculations have been validated on an MT5 demo account.
