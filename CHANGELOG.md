# Changelog

All notable changes to Master Trade Copier are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.0] - 2026-12-27

### Added
- **Unified Single-Process Trading Hub (`trade_copier/hub.py`)**: Coordinates SQLite WAL persistence, signal/command routing, execution safety gates, waiting-entry expiration & promotion, live tick-driven position management, auth, and Server-Sent Events (`/api/events`) in one process.
- **Standalone Launcher & Packaging (`trade_copier/launcher.py`, `Master Trade Copier.spec`)**: Added `master-trade-copier` CLI entrypoint with `--host`, `--port`, `--db`, `--open-browser`/`--no-browser`, `--with-telegram`, and deterministic `--smoke-test` JSON self-check, plus PyInstaller `.app` (macOS) and `.exe` (Windows) specs.
- **Multi-Symbol Catalog & Broker Mapping (`trade_copier/symbols.py`)**: Expanded from Gold-only to 15 built-in symbols across Metals (`XAUUSD`, `XAGUSD`), Forex (`EURUSD`, `GBPUSD`, `AUDUSD`, `USDCAD`, `USDCHF`, `USDJPY`, `GBPJPY`), Indices (`US30`, `NAS100`, `SPX500`, `GER40`), and Crypto (`BTCUSD`, `ETHUSD`) with global broker suffix and per-symbol override mapping.
- **Institutional SQLite WAL Storage (`trade_copier/storage.py`)**: Persistent settings, provider profiles, symbol specs, signals, decisions, waiting queue, open/closed positions, position events, equity snapshots, dedupe cache, and audit logs.
- **Prop-Firm Risk Engine & Session Filter (`trade_copier/risk.py`)**: Daily realized + floating drawdown guard, peak-equity max overall drawdown auto kill-switch, projected open-risk cap, per-provider risk multipliers, and UTC session filtering (Asian / London / New York / custom).
- **3-Tier Execution Safety Gate & Hardened MT5 Adapter (`trade_copier/execution.py`, `trade_copier/mt5_adapter.py`)**: `SIMULATION` / `DEMO` / `LIVE` mode separation (`DEMO` blocks live MT5 accounts; `LIVE` requires explicit `"ENABLE LIVE"` confirmation), Master Emergency Kill-Switch, dynamic `filling_mode` negotiation (`IOC` / `FOK` / `RETURN`), `order_check()` preflight, broker digits rounding, and `stops_level` validation.
- **Smart Multi-TP Position Manager (`trade_copier/position_manager.py`)**: `single_partial` and `split_tickets` modes with exact `Decimal` lot slicing and broker min-lot consolidation, automatic TP1/TP2/TP3 partial closes, auto-breakeven, and Telegram reply-linked management command execution.
- **Optional PIN & Remote-Access Security (`trade_copier/auth.py`)**: PBKDF2-HMAC-SHA256 PIN lock (`MTC_ACCESS_PIN` or UI config), signed `HttpOnly; SameSite=Strict` session cookies, Bearer token support, strict CSP, and CSRF origin checks.
- **Institutional Dark Terminal PWA (`web/`)**: Obsidian + Bullion Gold interface with 6 dedicated views (Overview, Signal & Command Lab with SVG Price Ladder, Positions & Queue with Tick Simulator, Journal & Analytics with SVG Equity Curve & CSV export, Channels & Symbols, Risk & Hub Config), live SSE streaming, and `mtc-dashboard-v3` service worker.
- **All-Platform Release CI (`.github/workflows/build.yml`)**: Matrix verification on Ubuntu, macOS, and Windows, PyInstaller packaging with packaged binary smoke tests, and automated GitHub Releases on `v*` tags.
- **Updated Windows Hub Scripts & Standalone Monitor**: Unified `scripts/start_windows_hub.ps1` (`-NoTelegram`, `-OpenBrowser`), optional `MTC_ACCESS_PIN` prompting in `scripts/setup_windows.ps1`, and `TradingHub`-backed `scripts/run_telegram_monitor.py`.

### Fixed
- **Frozen `ParseContext.received_at`**: Replaced import-time default timestamp with `default_factory`.
- **TP Label & Pip Suffix Parsing**: Stripped `TP 1:` / `Target 1:` indices and `(+100 pips)` suffixes so prices parse cleanly without capturing index numbers or dropping lines.
- **Extended Telegram Signal Formats**: Added support for `BUY NOW`, `BUY LIMIT`, `BUY STOP`, slash/`to` ranges, emoji prefixes, single-line inline signals, and direction-aware TP sorting.
- **IEEE-754 Lot Rounding Bug**: Switched `floor_to_step()` and Multi-TP slicing to exact `decimal.Decimal` (`ROUND_FLOOR`).
- **Command Disambiguation & Safety**: Wired management commands (`BE`, `CLOSE`, `CLOSE 50%`, `MODIFY_SL`, `MODIFY_TP`, `CANCEL_WAITING`) into the hub and explicitly rejected `REMOVE_SL` by default.
- **Hardcoded `ORDER_FILLING_RETURN`**: Replaced with bitmask auto-negotiation to prevent MT5 retcode `10030` across brokers.

## [0.1.0] - 2026-12-27

### Added
- Initial Gold/XAUUSD-only deterministic signal copier prototype with basic parser, validator, entry engine, lot sizing, in-memory dedupe, PostgreSQL schema draft, Telethon/MT5 adapter stubs, and stateless local dashboard.
