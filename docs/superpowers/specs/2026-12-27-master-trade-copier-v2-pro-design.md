# Master Trade Copier v2.0.0 — Institutional Trading Hub Design Spec

**Date:** 2026-12-27  
**Target Repository:** `zabid-coder/Master-Trade-Copier` (`/Users/audiovisual/Downloads/Zabid/Master-Trade-Copier`)  
**Target Version:** `2.0.0` (upgraded from `0.1.0`)  
**Architecture:** Approach 1 — Unified Zero-Bloat Single-Process Trading Hub (`SQLite WAL` + `ThreadingHTTPServer` w/ SSE + Hardened Pure-Python Execution Core + Institutional Dark Terminal PWA + All-Platform PyInstaller Releases)

---

## 1. Objectives & Scope

Upgrade Master Trade Copier from a Gold-only, stateless `v0.1.0` simulation prototype into a deterministic, production-grade **Telegram → Signal Intelligence → Prop-Firm Risk Engine → MT5 Execution & Position Manager Hub** accessible across Windows, macOS, and Android.

### Confirmed Product Decisions
- **Execution Scope:** Full Production Trading Hub with 3-tier safety gate (`SIMULATION` / `DEMO` / `LIVE`), Master Emergency Kill-Switch, automatic TP1/TP2/TP3 partial close + Breakeven, Telegram reply management commands, and multi-symbol support with custom broker suffix mapping.
- **Risk & Execution Profile:** Institutional / Prop-Firm Ready — Smart Multi-TP partial close with automatic broker min-lot fallback (plus optional split-ticket mode), daily realized + floating equity drawdown guard, max overall drawdown auto kill-switch, projected open-risk guard, UTC trading session filter, and per-channel risk multipliers.
- **Dashboard & Packaging:** Institutional Dark Terminal ("Quant Desk" Obsidian + Bullion Gold, zero AI slop) PWA with live SSE stream, interactive SVG Zone/SL/TP Price Ladder, optional PIN/Bearer remote-access lock, and automated GitHub Releases (`Master-Trade-Copier-Windows.zip` + `Master-Trade-Copier-macOS.zip`).

---

## 2. Critical Bugs Fixed from v0.1.0 Audit

| Area | v0.1.0 Bug | v2.0.0 Fix |
|---|---|---|
| `parser.py` | `ParseContext.received_at = datetime.now(timezone.utc)` evaluated once at module import (frozen timestamp). | `field(default_factory=lambda: datetime.now(timezone.utc))`. |
| `parser.py` | `"TP 1: 3385"` captures `1.0` as a take-profit; `"TP1 3385 (+100 pips)"` is skipped entirely due to `RELATIVE_RE` matching the whole line. | Strip explicit TP/Target index prefixes before number extraction; strip parenthetical/trailing pip annotations while preserving absolute prices. |
| `parser.py` | Misses real Telegram formats (`BUY NOW`, `3372/3375`, `3372 to 3375`, inline `GOLD BUY 3374 SL 3365 TP 3385`, emoji prefixes, `BUY LIMIT`). | Dedicated pre-cleaner + structured line/inline extractor + direction-aware TP sorting. |
| `risk.py` | `floor_to_step()` uses IEEE-754 float division (`0.29 / 0.01 = 28.999999999999996` → `0.28`). | Exact `decimal.Decimal` arithmetic (`ROUND_FLOOR`). |
| `risk.py` | `check_account_guards()` ignores floating P&L, overall drawdown, and projected `open_risk + new_trade_risk`. | Full Prop-Firm guard evaluation with floating DD, peak-equity overall DD kill-switch, and projected open-risk cap. |
| `mt5_adapter.py` | Hardcodes `ORDER_FILLING_RETURN` (triggers `TRADE_RETCODE_INVALID_FILL 10030` on Exness, IC Markets, FTMO, FundedNext, XM). | Dynamic `filling_mode` negotiation from `symbol_info.filling_mode` bitmask (`FOK` → `IOC` → `RETURN`). |
| `mt5_adapter.py` | Missing `account_info`, `positions_get`, `modify_position`, `close_position`, broker `digits` rounding, and `stops_level` validation. | Full `BrokerGateway` protocol implemented by both `MetaTrader5Gateway` and `PaperBrokerGateway`. |
| `commands.py` | Management commands never wired into orchestrator, Telegram monitor, or dashboard; `REMOVE SL` not explicitly blocked. | First-class command routing (reply-linked + latest-symbol fallback), explicit `REMOVE_SL_FORBIDDEN` rejection, `CANCEL` support. |
| `web_server.py` / `state.py` | Zero persistence (in-memory dedupe & DOM-only activity lost on refresh/restart); `WAITING_ENTRY` queue & `signal_expiration_minutes` never enforced; no remote access auth. | SQLite WAL store, live background waiting-queue/expiration & TP/BE supervisor, SSE real-time push, optional PBKDF2 PIN/Bearer auth. |

---

## 3. System Architecture & Module Boundaries

Each module has one clear responsibility and communicates through typed dataclasses:

```text
trade_copier/
  __init__.py            Version ("2.0.0") & public exports
  models.py              Core domain models (Signal, Command, Position, WaitingSignal, Channel, SymbolSpec, HubMode, AccountSnapshot, EquityPoint)
  config.py              TradeRules, RiskRules, PositionManagementRules, SessionRules, HubSettings (serializable to/from JSON/SQLite)
  symbols.py             Curated multi-symbol catalog (Metals, FX, Indices, Crypto), alias lookup, broker suffix/override mapping, per-symbol tolerances & defaults
  parser.py              Hardened multi-symbol Telegram signal parser (zone, market, limit, inline, emoji, edit-safe)
  commands.py            Management command parser (BE, CLOSE_FULL, CLOSE_PARTIAL, MODIFY_SL, MODIFY_TP, CANCEL, REMOVE_SL rejection)
  validation.py          Structural & confidence validation with per-symbol support check
  entry_engine.py        Deterministic ENTER/WAIT/SKIP engine with per-symbol spread/tolerance & expiration checks
  risk.py                Decimal lot sizing, prop-firm daily/overall drawdown, projected open risk, UTC session window, provider risk multiplier
  dedupe.py              Fingerprint deduplicator backed by SQLite (or in-memory fallback for pure unit tests)
  state.py               Enforced SignalStatus & PositionStatus lifecycle transitions
  storage.py             Thread-safe SQLite WAL persistence layer (settings, providers, symbols, signals, decisions, waiting queue, positions, events, equity snapshots, dedupe, audit log)
  mt5_adapter.py         BrokerGateway protocol + hardened MetaTrader5Gateway + pure-Python PaperBrokerGateway
  position_manager.py    Smart Multi-TP lot planner (single_partial with min-lot fallback, or split_tickets), tick-driven TP1/TP2/TP3 + auto-BE monitor, management command executor
  execution.py           3-tier Execution Mode gate (SIMULATION / DEMO / LIVE), Master Kill-Switch, order submission & reconciliation
  orchestrator.py        Pure analysis pipeline (parse -> validate -> dedupe -> session -> entry -> risk -> volume plan)
  hub.py                 Unified TradingHub supervisor (SQLite + Orchestrator + Execution + PositionManager + Waiting Queue watcher + SSE event bus + optional Telethon runner)
  auth.py                Optional PBKDF2-HMAC-SHA256 PIN lock, signed HttpOnly session cookie, Bearer token verification, CSRF origin check
  web_server.py          Dependency-free ThreadingHTTPServer exposing REST API, SSE (/api/events), static PWA assets, and frozen-bundle path resolution
  launcher.py            Standalone CLI & packaged desktop/hub entrypoint (--host, --port, --open-browser, --smoke-test, --with-telegram)
  telegram_listener.py   Telethon adapter with automatic reconnect backoff and reply/edit payload extraction
  api.py                 Optional FastAPI wrapper aligned with v2.0.0 models
```

---

## 4. Detailed Subsystem Specifications

### 4.1 Multi-Symbol Catalog & Broker Mapping (`symbols.py`)
Default built-in catalog (all configurable & persisted in SQLite):
- **Metals (enabled by default: `XAUUSD`):**
  - `XAUUSD` (aliases: `GOLD`, `XAU`, `XAUUSD`, `XAU/USD`), default `max_spread=0.80`, `entry_tolerance=1.00`, `max_wait_deviation=8.00`, `digits=2`, `tick_size=0.01`, `tick_value=1.0`.
  - `XAGUSD` (aliases: `SILVER`, `XAG`, `XAGUSD`, `XAG/USD`), `max_spread=0.05`, `entry_tolerance=0.08`, `max_wait_deviation=0.60`, `digits=3`, `tick_size=0.001`, `tick_value=5.0`.
- **Major Forex (`EURUSD`, `GBPUSD`, `USDJPY`, `GBPJPY`, `AUDUSD`, `USDCAD`, `USDCHF`):**
  - Aliases include slash and compact forms (`EUR/USD`, `EURUSD`, `EU` avoided unless unambiguous; standard 6-char & slash aliases only to prevent false positives).
  - Non-JPY pairs: `digits=5`, `tick_size=0.00001`, `tick_value=1.0`, `max_spread=0.00035`, `entry_tolerance=0.0005`, `max_wait_deviation=0.0040`.
  - JPY pairs: `digits=3`, `tick_size=0.001`, `tick_value=0.67`, `max_spread=0.035`, `entry_tolerance=0.05`, `max_wait_deviation=0.40`.
- **Indices (`US30`, `NAS100`, `SPX500`, `GER40`):**
  - Aliases: `US30`/`DOW`/`DJ30`, `NAS100`/`NASDAQ`/`USTEC`/`NDX`, `SPX500`/`US500`/`SP500`, `GER40`/`DAX`/`DE40`.
- **Crypto (`BTCUSD`, `ETHUSD`):**
  - Aliases: `BTCUSD`/`BTC/USD`/`BITCOIN`/`BTC`, `ETHUSD`/`ETH/USD`/`ETHEREUM`/`ETH`.

**Broker Mapping Resolution Order:**
1. Explicit per-symbol `broker_symbol` override (e.g., `XAUUSD` → `GOLD.pro`).
2. Global `broker_suffix` applied to canonical symbol (e.g., `m` → `XAUUSDm`, `.raw` → `XAUUSD.raw`).
3. On live MT5 connection, optional auto-probe verifies broker visibility via `symbol_select()`.

### 4.2 Signal & Management Command Parser (`parser.py`, `commands.py`)
- **Pre-normalization:** Normalize Unicode dashes (`–`, `—`, `−`), NBSP, strip emojis/decorative bullets (`🟢`, `🔴`, `✅`, `⚡`, `🎯`) without destroying word boundaries, preserve line breaks.
- **Signal Extraction:**
  - Support `BUY`/`LONG`/`BUY NOW`/`BUY LIMIT`/`BUY STOP` and `SELL`/`SHORT`/`SELL NOW`/`SELL LIMIT`/`SELL STOP`.
  - Support single-line signals (`GOLD BUY 3374 SL 3365 TP1 3385 TP2 3395`) by splitting inline labeled clauses (`SL`, `TP\d*`, `ENTRY`) into virtual segments before extraction.
  - Support `BUY NOW` / `SELL NOW` without explicit numeric entry when a live `MarketTick` is provided to `analyze_message` (marked as `EntryType.MARKET` anchored to current executable price with explicit note `"Market entry anchored to live quote"` — only when SL and >=1 TP are present and valid).
  - Strip label indices (`TP\s*\d+`, `TARGET\s*\d+`) and parenthetical/pip suffixes (`\(\+?\d+\s*pips?\)`, `\+?\d+\s*pips?`) before reading prices so `"TP 1: 3385 (+100 pips)"` yields `[3385.0]`.
  - Ignore `"TP: OPEN"` cleanly (only extract numeric TPs).
  - Sort extracted TPs by direction: ascending for `BUY`, descending for `SELL`.
- **Management Commands (`commands.py`):**
  - Recognize `REMOVE SL` / `DELETE SL` / `NO SL` → explicit `ManagementAction.REMOVE_SL` which is **rejected** unless `allow_remove_sl=True` (default `False`).
  - Recognize `BE` / `BREAKEVEN` / `MOVE SL TO ENTRY` / `SL ENTRY` → `MOVE_SL_BREAKEVEN`.
  - Recognize `CLOSE` / `CLOSE ALL` / `CLOSE NOW` / `EXIT` → `CLOSE_FULL`; `CLOSE HALF` / `CLOSE 50%` / `SECURE 50%` / `BOOK PARTIAL` / `CLOSE 30%` → `CLOSE_PARTIAL(close_percent)`.
  - Recognize `SL <price>` / `MOVE SL <price>` → `MODIFY_SL(price)`.
  - Recognize `TP <price>` / `TP1 <price>` → `MODIFY_TP(price)`.
  - Recognize `CANCEL` / `DELETE ORDER` / `INVALIDATED` → `CANCEL_WAITING`.
  - Disambiguate cleanly: a full trade signal (has symbol + direction + SL + TP) is never misrouted as a management command.

### 4.3 Prop-Firm Risk Engine & Session Filter (`risk.py`, `config.py`)
- **Decimal Precision:** `floor_to_step(value, step)` uses `Decimal(str(value))` divided by `Decimal(str(step))` with `ROUND_FLOOR`.
- **Effective Risk %:** `effective_risk_pct = min(risk_per_trade_percent * provider.risk_multiplier, max_risk_per_trade_percent)`.
- **Account Guards (evaluated before every entry):**
  1. `KILL_SWITCH_ACTIVE`: Hub kill-switch is tripped.
  2. `PROVIDER_DISABLED`: Provider is paused/disabled, or symbol not in provider's allowlist.
  3. `OUTSIDE_TRADING_SESSION`: If `session_rules.enabled`, checks current UTC hour/minute against configured windows (Asian `00:00–08:00`, London `07:00–16:00`, New York `12:00–21:00`, or custom UTC range).
  4. `DAILY_LOSS_LIMIT`: Evaluates `effective_daily_pnl = daily_realized_pnl + min(0.0, floating_pnl)` (configurable toggle `include_floating_in_daily_dd = True`) against `-(daily_starting_equity * daily_loss_limit_percent / 100)`.
  5. `MAX_OVERALL_DRAWDOWN`: Evaluates `(peak_equity - current_equity) / peak_equity * 100 >= max_overall_drawdown_percent` (default `8.0%`). If breached, returns `MAX_OVERALL_DRAWDOWN` AND automatically trips the **Master Kill-Switch** with an audit log entry.
  6. `MAX_OPEN_RISK`: Checks `account.open_risk_percent + effective_risk_pct > max_open_risk_percent` (projected open risk!).
  7. `MAX_POSITIONS`: Checks `account.open_positions >= max_positions`.

### 4.4 Execution Safety Gate, MT5 Hardening & Smart Multi-TP (`execution.py`, `mt5_adapter.py`, `position_manager.py`)
- **Execution Mode State Machine:**
  - `SIMULATION`: Routes all orders to `PaperBrokerGateway` persisted in SQLite. Never touches MT5.
  - `DEMO`: Requires live MT5 connection AND verifies `account_info.trade_mode == DEMO`. Refuses execution (`LIVE_ACCOUNT_BLOCKED_IN_DEMO_MODE`) if MT5 terminal is logged into a real/live account.
  - `LIVE`: Requires explicit arming via `POST /api/hub/mode` with `confirm_phrase == "ENABLE LIVE"` (and valid PIN session if PIN is enabled) AND verifies live MT5 connection. Resets safely to `SIMULATION` unless `persist_live_mode` is explicitly confirmed in settings (default: reverts to `DEMO` or `SIMULATION` on restart for safety, configurable).
- **MT5 Filling Mode Auto-Negotiation:**
  - Inspect `symbol_info.filling_mode` bitmask (`1 = SYMBOL_FILLING_FOK`, `2 = SYMBOL_FILLING_IOC`): prefer `ORDER_FILLING_IOC` if bit 2 is set, else `ORDER_FILLING_FOK` if bit 1 is set, else `ORDER_FILLING_RETURN`.
  - Normalize `price`, `sl`, `tp` using `round(val, symbol.digits)`. Validate minimum stop distance against `stops_level * point`.
  - Always run `order_check()` before `order_send()`, logging retcode + comment into SQLite `audit_logs`.
- **Smart Multi-TP Planner (`position_manager.py`):**
  - Modes: `single_partial` (default) or `split_tickets`.
  - Given `total_volume` and `take_profits = (tp1, tp2, tp3)` with `tp_close_percentages = (40, 30, 30)`:
    - Computes floored slice volumes for each TP using `Decimal`.
    - **Min-Lot Fallback:** In `single_partial` mode, if any partial close slice `< volume_min` or leaving `< volume_min` remainder, consolidates remaining slices cleanly (e.g., `0.02` lot → `0.01` at TP1 + `0.01` runner at TP2/TP3; `0.01` lot → single `0.01` full-close target with auto-BE at TP1). In `split_tickets` mode, skips splitting below `volume_min` and falls back to 1–2 valid tickets summing to `<= total_volume`.
  - **Tick Monitor:** On each live/simulated tick update:
    1. Re-evaluates all active `WAITING_ENTRY` signals: expires past `expires_at`, skips on degraded RR/excess deviation, or promotes to `ENTER` when price enters zone/tolerance.
    2. Checks open positions against SL, TP1, TP2, TP3: triggers partial close, moves SL to `open_price + breakeven_offset` after `breakeven_after_tp_index`, or closes position on SL/final TP hit, recording realized P&L and equity snapshots.

### 4.5 SQLite WAL Persistence (`storage.py`)
Single SQLite database (`mtc.db`) with `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;` and automatic schema creation/migration on startup:
- `app_settings` (`key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT`)
- `providers` (`id TEXT PRIMARY KEY, name TEXT, chat_ref TEXT, enabled INTEGER, risk_multiplier REAL, allowed_symbols_json TEXT, created_at TEXT`)
- `symbol_mappings` (`canonical_symbol TEXT PRIMARY KEY, broker_symbol TEXT, enabled INTEGER, asset_class TEXT, max_spread REAL, entry_tolerance REAL, max_wait_deviation REAL, digits INTEGER, tick_size REAL, tick_value REAL, volume_min REAL, volume_max REAL, volume_step REAL`)
- `signals` (`id INTEGER PRIMARY KEY AUTOINCREMENT, provider_id TEXT, telegram_chat_id TEXT, telegram_message_id INTEGER, fingerprint TEXT, canonical_symbol TEXT, broker_symbol TEXT, direction TEXT, entry_type TEXT, entry_low REAL, entry_high REAL, stop_loss REAL, take_profits_json TEXT, parser_confidence REAL, status TEXT, raw_text TEXT, rejection_reasons_json TEXT, received_at TEXT, expires_at TEXT, updated_at TEXT`)
- `decisions` (`id INTEGER PRIMARY KEY AUTOINCREMENT, signal_id INTEGER, action TEXT, reason TEXT, executable_price REAL, effective_rr REAL, spread REAL, requested_risk_amount REAL, calculated_volume REAL, notes_json TEXT, created_at TEXT`)
- `positions` (`id INTEGER PRIMARY KEY AUTOINCREMENT, signal_id INTEGER, provider_id TEXT, ticket INTEGER UNIQUE, mode TEXT, canonical_symbol TEXT, broker_symbol TEXT, direction TEXT, initial_volume REAL, remaining_volume REAL, open_price REAL, current_price REAL, stop_loss REAL, take_profits_json TEXT, tp_plan_json TEXT, tp_hits_json TEXT, breakeven_moved INTEGER, realized_pnl REAL, unrealized_pnl REAL, status TEXT, opened_at TEXT, closed_at TEXT`)
- `position_events` (`id INTEGER PRIMARY KEY AUTOINCREMENT, position_id INTEGER, signal_id INTEGER, event_type TEXT, payload_json TEXT, created_at TEXT`)
- `equity_snapshots` (`id INTEGER PRIMARY KEY AUTOINCREMENT, balance REAL, equity REAL, peak_equity REAL, daily_realized_pnl REAL, floating_pnl REAL, open_risk_percent REAL, open_positions INTEGER, mode TEXT, recorded_at TEXT`)
- `dedupe_cache` (`fingerprint TEXT PRIMARY KEY, provider_id TEXT, seen_at TEXT`)
- `audit_logs` (`id INTEGER PRIMARY KEY AUTOINCREMENT, level TEXT, category TEXT, message TEXT, payload_json TEXT, created_at TEXT`)

`db/schema.sql` (PostgreSQL) will also be updated to mirror these tables for users who deploy PostgreSQL externally.

### 4.6 HTTP API, Real-Time SSE & Security (`web_server.py`, `auth.py`)
- **Security (`auth.py`):**
  - Optional Dashboard PIN (`MTC_ACCESS_PIN` env var or configured in Risk & Hub Config; stored as `pbkdf2_sha256$<iterations>$<salt>$<hash>` in `app_settings`).
  - When PIN is enabled: all `/api/*` endpoints except `/api/health` and `/api/auth/*` require a valid `HttpOnly; SameSite=Strict` session cookie or `Authorization: Bearer <token>`.
  - Strict security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, tight `Content-Security-Policy`) + Origin/Host check on mutating requests.
- **REST & Streaming Endpoints:**
  - `GET /api/health` — Public health check (`status`, `version`, `mode`).
  - `GET /api/auth/status`, `POST /api/auth/login`, `POST /api/auth/logout`, `POST /api/auth/pin` — Session & PIN management.
  - `GET /api/status` — Hub mode, kill-switch state, account snapshot, drawdown stats, Telegram/MT5 connection status, analytics summary.
  - `GET /api/events` — Real-time Server-Sent Events (`text/event-stream`) pushing `signal`, `decision`, `position`, `waiting`, `kill_switch`, `status`, and heartbeat events.
  - `POST /api/analyze` — Analyze signal OR management command (`execute: bool` optional to open paper/broker trade or apply command immediately).
  - `POST /api/tick` — Feed simulated market quote (`symbol`, `bid`, `ask`) to trigger live waiting-queue evaluation, TP1/TP2/TP3 partial close, BE move, and unrealized P&L update.
  - `GET /api/signals` & `GET /api/signals/export.csv` — Filterable persistent decision journal + CSV export.
  - `GET /api/waiting`, `POST /api/waiting/{id}/cancel` — Active waiting-entry queue & manual cancel.
  - `GET /api/positions`, `POST /api/positions/{id}/action` — Live/paper open & closed positions + manual `BE`, `CLOSE_PARTIAL`, `CLOSE_FULL`, `MODIFY_SL`, `MODIFY_TP`.
  - `GET /api/providers`, `POST /api/providers`, `PATCH /api/providers/{id}`, `DELETE /api/providers/{id}` — Channel management.
  - `GET /api/symbols`, `PUT /api/symbols/{canonical}`, `POST /api/symbols/suffix` — Multi-symbol & broker suffix configuration.
  - `GET /api/settings`, `PUT /api/settings` — Persistent TradeRules, RiskRules, PositionManagementRules, SessionRules, and Paper Account reset.
  - `POST /api/hub/mode` — Switch `SIMULATION` / `DEMO` / `LIVE` (enforcing `"ENABLE LIVE"` confirmation for `LIVE`).
  - `POST /api/hub/kill-switch` — Trip/reset Master Kill-Switch (with optional `close_all_positions` + `cancel_all_waiting`).
  - `GET /api/analytics` — Win rate, profit factor, expectancy, net R, drawdown metrics, equity curve series, and per-provider breakdown.

### 4.7 Institutional Dark Terminal PWA (`web/`)
- **Palette & Typography:**
  - Canvas `#0B0D10`, Sidebar `#0E1116`, Panel `#12151B`, Elevated Card `#181D26`, Border `#242B37`, Text `#EEF1F5`, Muted `#8B95A5`.
  - Accents: Bullion Gold `#E5AA2F`, Emerald `#22C58B`, Crimson `#EF5350`, Amber `#F59E0B`, Cyan `#38BDF8`.
  - Strict `font-variant-numeric: tabular-nums` + monospace font on all prices, spreads, volumes, P&L, and fingerprints.
- **Six Dedicated Views (instant view switching, zero page reload, mobile-responsive bottom/top nav):**
  1. **Overview (Command Center):** Mode pill (`SIMULATION`/`DEMO`/`LIVE`), Live SSE indicator, **Emergency Kill-Switch button**, 4 KPI cards with Daily & Overall Drawdown progress gauges, live 4-stage execution pipeline, recent positions & signal ticker.
  2. **Signal & Command Lab:** Multi-symbol signal/command composer, preset sample selector (Gold Buy Zone, Gold Sell Limit, EURUSD Signal, BE Command, Close 50% Command, Invalid SL Signal), Bid/Ask controls + spread guard readout, **Live SVG Visual Price Ladder** (plotting SL, Entry Zone, Live Bid/Ask, TP1/TP2/TP3, R:R ratios, and exact TP lot split), plus **Analyze Only** and **Analyze & Execute** buttons.
  3. **Positions & Queue:** Active Open Positions cards/table with live unrealized P&L, TP1/TP2/TP3 milestone pills, BE badge, and instant action buttons (`BE`, `50%`, `Close`, `Edit SL/TP`), plus a **Tick Simulator** bar (slide/enter market price to test TP1 partial close + auto-BE live!), and the **Waiting-Entry Queue** with expiration countdown and Cancel action.
  4. **Journal & Analytics:** Inline **SVG Equity Curve**, Win Rate / Profit Factor / Net P&L / Avg R summary strip, filterable signal/decision history table with expandable raw Telegram message & notes, and **Export CSV** button.
  5. **Channels & Symbols:** Provider CRUD cards with enable toggle, risk multiplier slider (`0.25x`–`2.00x`), and per-channel stats; Multi-Symbol table with global Broker Suffix setter (e.g., `m` or `.raw`), enable toggle, and inline max-spread/tolerance editing.
  6. **Risk & Hub Config:** Prop-Firm Risk form (persisted immediately to SQLite), Multi-TP split mode (`Single Partial` vs `Split Tickets`) & close percentages, UTC Session Filter toggles (Asian / London / New York), Execution Mode Switcher (with `"ENABLE LIVE"` safety modal), PIN Lock setup/change/disable, Telegram & MT5 host diagnostics, and Reset Demo Ledger button.
- **PWA Updates:** Update `manifest.webmanifest` (`background_color: "#0B0D10"`, `theme_color: "#0B0D10"`) and bump `service-worker.js` cache to `mtc-dashboard-v3` (never caching `/api/*`).

### 4.8 Packaging, Scripts & GitHub Actions CI/CD
- **Standalone Launcher (`trade_copier/launcher.py`) & PyInstaller Spec (`Master Trade Copier.spec`):**
  - Resolves bundled `web/` and `MTC Logo.png` via `sys._MEIPASS` when frozen.
  - `--smoke-test` verifies imports, SQLite initialization in temp dir, symbol catalog, parser/validator/risk/paper execution, and prints JSON summary then exits 0.
  - Updates `scripts/setup_windows.ps1` and `scripts/start_windows_hub.ps1` to launch the unified `trade_copier.hub` process (dashboard + monitor + waiting/position loop together).
- **CI Workflow (`.github/workflows/build.yml`):**
  - `Verify` job across `ubuntu-latest`, `macos-latest`, `windows-latest`: `python -m compileall`, `ruff check`, `pytest -q tests`, `python -m trade_copier.launcher --smoke-test`.
  - `Package Windows` (`windows-latest`): builds PyInstaller bundle, runs packaged `.exe --smoke-test`, packages `Master-Trade-Copier-Windows.zip` (exe + PowerShell hub scripts + docs).
  - `Package macOS` (`macos-latest`): builds PyInstaller `.app` bundle, runs packaged app `--smoke-test`, packages `Master-Trade-Copier-macOS.zip`.
  - `Publish GitHub Release`: triggers on `v*` tags, attaches both zips with auto-generated release notes.

---

## 5. Testing & Verification Strategy

All core logic must be built with **TDD (RED → GREEN → REFACTOR)** and verified across:
1. **Parser & Commands Suite:** Gold/FX/Indices/Crypto signals, `"TP 1: 3385 (+100 pips)"`, slash/to ranges, inline single-line signals, `BUY NOW`, emojis, `ParseContext` non-frozen timestamps, management commands (`BE`, `CLOSE 50%`, `SL`, `TP`, `CANCEL`, `REMOVE SL` blocked).
2. **Risk & Prop-Firm Suite:** Decimal `floor_to_step` precision (`0.29 / 0.01 == 0.29`), daily realized + floating DD guard, overall peak-equity DD auto kill-switch, projected open-risk rejection, UTC session window allow/block, per-provider risk multiplier.
3. **Execution, MT5 & Smart Multi-TP Suite:** Auto `filling_mode` selection (`IOC`/`FOK`/`RETURN`) via mocked MT5 module, `DEMO` mode blocking live MT5 accounts, `LIVE` mode requiring `"ENABLE LIVE"`, Smart Multi-TP partial close + min-lot fallback (`0.01`, `0.02`, `0.05`, `0.10` lots), auto-BE on TP1 hit, `split_tickets` mode, waiting signal retrace trigger & expiration.
4. **Persistence, Hub & HTTP API Suite:** SQLite restart persistence (settings, providers, symbols, dedupe, positions, equity snapshots), PIN lock auth + Bearer token + session cookie + CSRF check, SSE event emission, CSV export, kill-switch close-all.
5. **Live Visual & End-to-End Verification:** Start live `trade_copier.launcher` locally, inspect the live Institutional Dark Terminal PWA across Desktop & Mobile viewports in the built-in browser, test real Signal Lab -> Visual Ladder -> Paper Execution -> Tick Simulation -> TP1 Partial Close + Auto-BE -> Kill-Switch flow, build local macOS PyInstaller bundle + `--smoke-test`, and confirm all GitHub Actions jobs + `v2.0.0` release assets pass green.
