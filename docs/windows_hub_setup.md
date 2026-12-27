# Windows Hub Setup (v2.0.0)

An always-on Windows PC hosts the unified **Master Trade Copier v2.0.0** Trading Hub (SQLite WAL store, rule/risk engine, Telegram listener, MetaTrader 5 gateway, and PWA dashboard). You can install and monitor the dashboard on Windows, macOS, and Android over a private Tailscale network.

## Choose Your Installation Method

### Option A — Prebuilt Windows Release Zip (No Python Required)

`Master-Trade-Copier-Windows.zip` bundles the standalone `Master Trade Copier.exe` with both the **Telethon** and **MetaTrader5** adapters included (the separate macOS `.app` release is for Simulation & Local Review only, since MetaTrader 5 is Windows-native).

1. Download **`Master-Trade-Copier-Windows.zip`** from the repository's GitHub Releases page and extract it to a permanent folder (for example `C:\MasterTradeCopier`).
2. Inside the extracted folder you will find `Master Trade Copier\Master Trade Copier.exe`, `scripts\setup_windows.ps1`, `scripts\start_windows_hub.ps1`, and this guide.
3. Verify the binary offline if desired:

```powershell
& ".\Master Trade Copier\Master Trade Copier.exe" --smoke-test
```

4. Launch the hub (without Telegram first, to test in `SIMULATION` mode):

```powershell
.\scripts\start_windows_hub.ps1 -NoTelegram -OpenBrowser
```

> To enable live Telegram ingestion with the bundled `.exe`, set `MTC_TELEGRAM_API_ID`, `MTC_TELEGRAM_API_HASH`, `MTC_TELEGRAM_CHATS` (and optional `MTC_ACCESS_PIN`) in your Windows user environment, create your Telegram `.session` file once (via Option B's `scripts\connect_telegram.py`), and launch `.\scripts\start_windows_hub.ps1`.

### Option B — Source Setup (Full Telegram & MT5 Integration)

Prerequisites:
- Windows 10 or 11 with Python 3.11 or newer.
- MetaTrader 5 installed and logged into a **demo** trading account.
- A Telegram API ID and API hash from `https://my.telegram.org` (**API Development Tools**).
- Usernames or numeric IDs of the signal channels to monitor.

Open PowerShell in the project folder and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup_windows.ps1
```

The script:
1. Creates `.venv` and installs `.[telegram,mt5]`.
2. Saves `MTC_TELEGRAM_API_ID`, `MTC_TELEGRAM_API_HASH`, and `MTC_TELEGRAM_CHATS` to your Windows user environment.
3. Prompts for an optional **`MTC_ACCESS_PIN`** (minimum 4 characters) to protect the dashboard when accessed over Tailscale.
4. Runs `scripts\connect_telegram.py` to complete Telegram's official login flow.

Data and Telegram sessions are stored under `%LOCALAPPDATA%\MasterTradeCopier` (`mtc.db` and `telegram\master_trade_copier.session`). Treat `.session` files like passwords: never share them, sync them to cloud drives, or commit them to Git.

## Starting the Unified Hub

```powershell
.\scripts\start_windows_hub.ps1
```

This runs one unified process (`trade_copier.launcher` or packaged `Master Trade Copier.exe`) on `http://127.0.0.1:8787` with:
- Persistent SQLite WAL storage and background waiting-queue/heartbeat loop
- Optional live Telegram listener (`--with-telegram`)
- Institutional Dark Terminal PWA with real-time SSE (`/api/events`)

> **Safe ingestion default:** Both `--with-telegram` and `scripts\run_telegram_monitor.py` ingest live Telegram messages in safe review/dry-run mode (`execute=False` by default) — logging, validating, and persisting signals to the dashboard without auto-sending broker orders.

Useful switches:
- `-NoTelegram`: Start in local/simulation mode without starting the Telethon listener.
- `-OpenBrowser`: Open `http://127.0.0.1:8787` automatically on launch.
- `-Port 9000` / `-BindHost 127.0.0.1`: Customize bind address and port.

For a headless monitor-only process backed by SQLite (never auto-enabling `LIVE` mode), you can also run:

```powershell
.\.venv\Scripts\python.exe .\scripts\run_telegram_monitor.py
```

## Secure Remote Access (Tailscale Serve + PIN Lock)

Do **not** expose port `8787` directly to the public internet.

1. Set a Dashboard PIN (at least 4 characters) via `MTC_ACCESS_PIN` or inside **Risk & Hub Config → Security / PIN Lock**.
2. Install Tailscale on the Windows PC, macOS, and Android devices, signed into the same private tailnet.
3. With the hub running, open an Administrator PowerShell window on Windows and run:

```powershell
tailscale serve --bg 8787
tailscale serve status
```

4. Open the private `.ts.net` HTTPS URL printed by Tailscale on each device and install the PWA:
   - **Windows**: Chrome or Edge → **Install app**
   - **macOS**: Safari → **File → Add to Dock** (or Chrome install icon)
   - **Android**: Chrome → **Install app** / **Add to Home screen**

## Moving from Simulation to Demo and Live

- Always begin in **`SIMULATION`** mode to verify signal parsing, multi-symbol mapping/suffixes, prop-firm drawdown limits, and Smart Multi-TP slices.
- Switch to **`DEMO`** only after MT5 is logged into a demo account (`DEMO` mode rejects real MT5 accounts).
- **`LIVE`** mode requires explicit `"ENABLE LIVE"` confirmation (and PIN authentication when enabled) and safely reverts to `SIMULATION` on restart unless you explicitly enable `persist_live_mode`.
