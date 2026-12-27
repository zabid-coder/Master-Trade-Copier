# Master Trade Copier v2.0.0

An institutional-grade, single-process **Telegram → Signal Intelligence → Prop-Firm Risk Engine → MT5 Execution & Position Manager Hub** with an installable **Institutional Dark Terminal PWA** and packaged Windows/macOS releases.

## Features

- **Unified Trading Hub (`SIMULATION` / `DEMO` / `LIVE`)**: SQLite WAL persistence, real-time Server-Sent Events (`/api/events`), waiting-entry expiration & promotion loop, live tick-driven position manager, and Master Emergency Kill-Switch in one zero-bloat process.
- **Multi-Symbol Signal & Command Intelligence**: 15 built-in symbols across Metals (`XAUUSD`, `XAGUSD`), Forex (`EURUSD`, `GBPUSD`, `AUDUSD`, `USDCAD`, `USDCHF`, `USDJPY`, `GBPJPY`), Indices (`US30`, `NAS100`, `SPX500`, `GER40`), and Crypto (`BTCUSD`, `ETHUSD`), with global broker suffix (e.g. `m`, `.raw`) and per-symbol overrides. Handles zones, `BUY NOW`, limit/stop orders, inline signals, emojis, and pip annotations.
- **Prop-Firm Risk Engine**: Exact `Decimal` lot sizing (`ROUND_FLOOR`), daily realized + floating drawdown guard, peak-equity max overall drawdown auto kill-switch, projected open-risk cap, per-channel risk multipliers, and UTC session windows (Asian, London, New York, or custom).
- **Hardened MT5 & Smart Multi-TP Execution**: Dynamic `filling_mode` negotiation (`IOC` / `FOK` / `RETURN` to avoid retcode `10030`), `order_check()` preflight, broker digits rounding, `stops_level` validation, `DEMO` mode blocking live MT5 accounts, explicit `"ENABLE LIVE"` arming gate, and Smart Multi-TP partial close or split-ticket modes with min-lot consolidation and auto-breakeven.
- **Management Command Routing**: Reply-linked (and latest-symbol fallback) support for `BE`, `CLOSE`, `CLOSE 50%`, `MODIFY_SL`, `MODIFY_TP`, and `CANCEL_WAITING`. `REMOVE_SL` is forbidden by default.
- **Institutional Dark Terminal PWA**: 6 responsive views with live SVG Price Ladder, Tick Simulator, SVG Equity Curve, filterable Journal with CSV export, Channel & Symbol configuration, and Risk & Hub controls under strict CSP.
- **Remote-Access Security**: Optional PBKDF2-HMAC-SHA256 PIN lock (`MTC_ACCESS_PIN` or UI config), `HttpOnly; SameSite=Strict` signed session cookies, Bearer token support, and CSRF origin checks for safe Tailscale Serve access.

## Architecture

```text
Telegram (Telethon, optional) ──┐
Signal & Command Lab / API ─────┼──► TradingHub (hub.py)
                                │      ├── Parser & Commands (parser.py, commands.py)
                                │      ├── Validation & Entry Engine (validation.py, entry_engine.py)
                                │      ├── Prop-Firm Risk & Session Filter (risk.py)
                                │      ├── Execution Safety Gate (execution.py)
                                │      │     ├── PaperBrokerGateway (SIMULATION)
                                │      │     └── MetaTrader5Gateway (DEMO / LIVE)
                                │      ├── Smart Multi-TP Position Manager (position_manager.py)
                                │      ├── SQLite WAL Store (storage.py)
                                │      └── Auth & SSE Event Bus (auth.py, web_server.py)
                                │
                                └──► Dark Terminal PWA (web/) — Desktop & Mobile
```

## Quick Start (From Source)

Requires Python 3.11 or newer.

```bash
python3 -m pip install -e ".[dev]"
python3 -m trade_copier.launcher --open-browser
```

Open `http://127.0.0.1:8787` (defaults to `SIMULATION` mode with a paper ledger).

Common launcher options:

```bash
python3 -m trade_copier.launcher --host 127.0.0.1 --port 8787 --db ./my-hub.db --with-telegram
python3 -m trade_copier.launcher --smoke-test
```

> **Note:** Both `--with-telegram` and `scripts/run_telegram_monitor.py` ingest live Telegram messages in safe review/dry-run mode (`execute=False` by default) — logging, validating, and persisting signals to the dashboard without auto-sending broker orders.

Install optional integrations only where needed:

```bash
python3 -m pip install -e ".[telegram,mt5,api,dev]"
```

Run verification checks:

```bash
python3 -m compileall -q trade_copier scripts tests
python3 -m pytest -q tests
python3 -m trade_copier.launcher --smoke-test
node --check web/app.js && node --check web/service-worker.js
```

## Prebuilt Releases (Windows & macOS)

Tag pushes matching `v*` run the all-platform GitHub Actions workflow (`.github/workflows/build.yml`), which verifies Ubuntu, macOS, and Windows and publishes:

- **`Master-Trade-Copier-Windows.zip`**: Standalone `Master Trade Copier\Master Trade Copier.exe` with the **Telethon** and **MetaTrader5** adapters bundled in (set env vars + authenticate your Telegram session once for live ingestion, or run directly in `SIMULATION` mode), plus `scripts/setup_windows.ps1`, `scripts/start_windows_hub.ps1`, `docs/windows_hub_setup.md`, `README.md`, and `LICENSE`.
- **`Master-Trade-Copier-macOS.zip`**: Simulation & Local Review `Master Trade Copier.app` bundle (macOS does not run native Windows MetaTrader 5; local SQLite data and sessions are stored under `~/Library/Application Support/MasterTradeCopier/`).

Each packaged binary is smoke-tested with `--smoke-test` in CI before upload.

## Windows Hub + Tailscale PWA + PIN Lock

For 24/7 operation, keep Telegram and MetaTrader 5 on an always-on Windows PC and access the dashboard privately from Windows, macOS, and Android via Tailscale Serve (`tailscale serve --bg 8787`). Configure an optional `MTC_ACCESS_PIN` (or enable the PIN lock inside **Risk & Hub Config**) before sharing over your tailnet.

See [`docs/windows_hub_setup.md`](docs/windows_hub_setup.md) for step-by-step setup and [`docs/rule_engine_spec.md`](docs/rule_engine_spec.md) for the deterministic v2.0.0 rules.

## Project Layout

```text
trade_copier/
  launcher.py            Standalone CLI & packaged entrypoint (--smoke-test, --with-telegram)
  hub.py                 Unified single-process TradingHub supervisor & SSE EventBus
  web_server.py          Dependency-free ThreadingHTTPServer (REST, SSE, PWA assets)
  auth.py                Optional PBKDF2 PIN lock, cookies, Bearer auth, CSRF checks
  storage.py             Thread-safe SQLite WAL persistence & analytics
  symbols.py             15-symbol catalog, alias lookup, broker suffix/override mapping
  parser.py              Hardened multi-symbol Telegram signal parser
  commands.py            Management command parser & REMOVE_SL guard
  validation.py          Structural & confidence validation
  entry_engine.py        ENTER/WAIT/SKIP engine with per-symbol tolerances
  risk.py                Decimal lot sizing, prop-firm DD guards, UTC session filter
  dedupe.py              Fingerprint deduplicator (SQLite & in-memory)
  state.py               Signal & position lifecycle state machines
  mt5_adapter.py         BrokerGateway protocol, hardened MT5 & PaperBroker gateways
  position_manager.py    Smart Multi-TP planner, tick monitor, command executor
  execution.py           3-tier mode gate (SIMULATION/DEMO/LIVE) & Kill-Switch
  orchestrator.py        Pure analysis pipeline
  telegram_listener.py   Optional Telethon listener with reconnect backoff
  api.py                 Optional FastAPI wrapper
  config.py              Serializable rule & hub settings dataclasses
  models.py              Core domain models
  runtime_config.py      Environment & data-dir configuration
scripts/                 Windows hub setup/launch, Telegram login & monitor, signal demo
web/                     Institutional Dark Terminal PWA (HTML/CSS/JS, manifest, SW)
docs/                    Rule engine spec & Windows Hub setup guide
db/schema.sql            PostgreSQL mirror schema
.github/workflows/       All-platform verify, PyInstaller packaging & release CI
tests/                   Unit, integration, API, web-asset & launcher smoke tests
```

## Safety Disclaimer

Automated trading carries significant financial risk. Always test signal parsing, broker symbol mapping, spread/tolerance thresholds, lot sizing, drawdown guards, and Multi-TP management thoroughly in `SIMULATION` mode and on an MT5 **demo** account before ever considering `LIVE` mode. Never expose port `8787` directly to the public internet, and treat Telegram `.session` files as sensitive credentials.

Released under the [MIT License](LICENSE).
