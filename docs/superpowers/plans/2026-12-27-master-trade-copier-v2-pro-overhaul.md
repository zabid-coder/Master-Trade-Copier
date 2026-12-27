# Master Trade Copier v2.0.0 — Institutional Trading Hub Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade Master Trade Copier from a Gold-only stateless `v0.1.0` prototype into a production-ready `v2.0.0` multi-symbol Telegram → Prop-Firm Risk Engine → MT5 Execution & Smart Multi-TP Hub with SQLite WAL persistence, real-time SSE Institutional Dark Terminal PWA, PIN security, and automated macOS/Windows GitHub Releases.

**Architecture:** Approach 1 — Unified single-process Python 3.11+ Hub (`trade_copier/hub.py`) backed by thread-safe SQLite WAL (`trade_copier/storage.py`), a dependency-free `ThreadingHTTPServer` with Server-Sent Events (`/api/events`) and optional PBKDF2 PIN/Bearer auth (`trade_copier/auth.py`), hardened pure-Python trading & risk modules (`Decimal` math, dynamic MT5 `filling_mode`, Smart Multi-TP partial close + auto-BE, PaperBrokerGateway parity), and a zero-build Institutional Dark Terminal PWA (`web/`).

**Tech Stack:** Python 3.11+ stdlib (`sqlite3`, `decimal`, `http.server`, `hashlib`, `hmac`, `threading`, `asyncio`), vanilla ES2022 + SVG + CSS Grid PWA (`web/`), optional `telethon`, `MetaTrader5`, `fastapi`, `pytest`, `ruff`, `PyInstaller`, GitHub Actions (`ubuntu-latest`, `macos-latest`, `windows-latest`).

## Global Constraints

- Target version across all metadata, APIs, docs, and tags: `2.0.0`.
- All 14 existing unit tests in `tests/test_*.py` must continue passing without breaking existing public APIs (`TradeCopierEngine`, `SignalParser`, `SignalValidator`, `EntryEngine`, `RiskEngine`, `DuplicateGuard`, `SymbolMapper`, `TelegramRuntimeSettings`).
- Pure Python core + HTTP dashboard + SQLite store + PaperBrokerGateway must run with **zero mandatory third-party runtime dependencies** so macOS/Linux/Windows tests and standalone builds work cleanly without `MetaTrader5` or `telethon` installed.
- `MT5` live execution is strictly gated: `SIMULATION` (default), `DEMO` (must verify `ACCOUNT_TRADE_MODE_DEMO`), `LIVE` (must pass explicit `"ENABLE LIVE"` confirmation + PIN if enabled).
- `REMOVE SL` management commands are rejected by default (`allow_remove_sl = False`).
- Dashboard aesthetic: Institutional Dark Terminal (`#0B0D10` obsidian canvas, `#12151B` panel, `#E5AA2F` bullion gold accent, tabular monospace numerals, zero AI slop).
- Strict TDD for every task: write failing test → watch it fail → implement minimal clean code → verify full suite passes → commit.

---

## File Map

| File | Responsibility |
|---|---|
| `trade_copier/__init__.py` | Package version `"2.0.0"` and public exports |
| `trade_copier/models.py` | Domain enums & dataclasses (signals, commands, symbols, providers, positions, waiting signals, account & equity snapshots, execution results) |
| `trade_copier/config.py` | Serializable `TradeRules`, `RiskRules`, `PositionManagementRules`, `SessionRules`, `HubSettings` |
| `trade_copier/symbols.py` | Curated 15-symbol catalog (Metals, FX, Indices, Crypto), alias regex matcher, broker suffix/override resolver, per-symbol tolerances |
| `trade_copier/state.py` | Enforced `SignalStateMachine` (`CANCELLED` added) & `PositionStateMachine` |
| `trade_copier/parser.py` | Multi-symbol, emoji/inline/zone/limit/market-resilient Telegram parser (fixes frozen timestamp, TP index/pip capture bugs) |
| `trade_copier/commands.py` | Management command parser (`BE`, `CLOSE_FULL`, `CLOSE_PARTIAL`, `MODIFY_SL`, `MODIFY_TP`, `CANCEL_WAITING`, `REMOVE_SL`) |
| `trade_copier/validation.py` | Structural, confidence & enabled-symbol validation |
| `trade_copier/risk.py` | Exact `Decimal` `floor_to_step`, prop-firm daily/floating/overall DD guards, projected open risk, UTC session window, provider risk multiplier |
| `trade_copier/entry_engine.py` | Per-symbol spread/tolerance entry logic, expiration enforcement, effective RR calculation |
| `trade_copier/orchestrator.py` | Pure pipeline wiring parser, validator, dedupe, session, entry, risk, and live-tick `BUY NOW` anchor |
| `trade_copier/storage.py` | Thread-safe SQLite WAL store (10 tables, settings/provider/symbol/signal/decision/position/event/equity/dedupe/audit persistence + analytics + CSV) |
| `trade_copier/dedupe.py` | In-memory `DuplicateGuard` + persistent `SQLiteDuplicateGuard` |
| `trade_copier/mt5_adapter.py` | `BrokerGateway` protocol, hardened `MetaTrader5Gateway` (auto `filling_mode`, `digits`/`stops_level`, modify/close/account/positions), pure-Python `PaperBrokerGateway` |
| `trade_copier/position_manager.py` | Smart Multi-TP lot planner (`single_partial` w/ min-lot consolidation & `split_tickets`), tick-driven TP/BE/SL processor, management command executor |
| `trade_copier/execution.py` | 3-tier `ExecutionMode` safety gate (`SIMULATION`/`DEMO`/`LIVE`), Master Kill-Switch, order submission & close-all |
| `trade_copier/hub.py` | Unified `TradingHub` supervisor (SQLite + Engine + Execution + PositionManager + Waiting Queue watcher + SSE EventBus + Telegram runner) |
| `trade_copier/auth.py` | Optional PBKDF2-HMAC-SHA256 PIN lock, HMAC-signed `HttpOnly; SameSite=Strict` session cookies, Bearer token, CSRF origin check |
| `trade_copier/web_server.py` | REST + SSE (`/api/events`) `ThreadingHTTPServer`, frozen bundle path resolver, security headers |
| `trade_copier/launcher.py` | Standalone CLI / PyInstaller entrypoint (`--smoke-test`, `--host`, `--port`, `--open-browser`, `--with-telegram`) |
| `trade_copier/telegram_listener.py` | Telethon listener with reconnect backoff and reply/edit payload extraction |
| `trade_copier/api.py` | Optional FastAPI surface updated to `2.0.0` |
| `web/index.html`, `web/styles.css`, `web/app.js`, `web/manifest.webmanifest`, `web/service-worker.js` | 6-view Institutional Dark Terminal PWA with SVG Price Ladder, SVG Equity Curve, live SSE, Tick Simulator, PIN modal, Kill-Switch |
| `db/schema.sql` | Updated PostgreSQL enterprise schema aligned with v2.0.0 |
| `Master Trade Copier.spec`, `scripts/*.ps1`, `scripts/run_telegram_monitor.py`, `.github/workflows/build.yml` | All-platform packaging, unified Windows Hub scripts, CI/CD + GitHub Release pipeline |
| `pyproject.toml`, `README.md`, `CHANGELOG.md`, `docs/rule_engine_spec.md`, `docs/windows_hub_setup.md` | Version `2.0.0` metadata and updated docs |

---

### Task 1: Core Models, Multi-Symbol Catalog, Config & State Machines

**Files:**
- Modify: `trade_copier/__init__.py`
- Modify: `trade_copier/models.py`
- Modify: `trade_copier/config.py`
- Modify: `trade_copier/symbols.py`
- Modify: `trade_copier/state.py`
- Create: `tests/test_symbols_and_config.py`

**Interfaces:**
- Produces:
  - `trade_copier.__version__ == "2.0.0"`
  - `HubMode(StrEnum)`: `SIMULATION`, `DEMO`, `LIVE`
  - `MultiTpMode(StrEnum)`: `SINGLE_PARTIAL`, `SPLIT_TICKETS`
  - `PositionStatus(StrEnum)`: `OPEN`, `PARTIAL_TP`, `BREAKEVEN`, `CLOSED`
  - `DecisionReason` additions: `KILL_SWITCH_ACTIVE`, `PROVIDER_DISABLED`, `OUTSIDE_TRADING_SESSION`, `MAX_OVERALL_DRAWDOWN`, `SIGNAL_EXPIRED`, `LIVE_ACCOUNT_BLOCKED`, `REMOVE_SL_FORBIDDEN`, `MT5_EXECUTION_FAILED`
  - `ManagementAction` additions: `CANCEL_WAITING`, `REMOVE_SL`
  - `SignalStatus` addition: `CANCELLED`
  - `SymbolSpec`, `ProviderProfile`, `BrokerAccountInfo`, `PositionRecord`, `OrderExecutionResult`, `SessionRules`, `HubSettings` (with `.to_dict()` / `.from_dict()`)
  - `SymbolMapper.default_catalog() -> dict[str, SymbolSpec]`, `SymbolMapper.set_broker_suffix(suffix: str)`, `SymbolMapper.get_spec(canonical: str) -> SymbolSpec | None`, `SymbolMapper.broker_symbol(canonical: str) -> str | None`, `SymbolMapper.supports(canonical: str | None) -> bool`

- [ ] **Step 1: Write failing tests in `tests/test_symbols_and_config.py`**

```python
from __future__ import annotations

import pytest

from trade_copier import __version__
from trade_copier.config import HubSettings, PositionManagementRules, RiskRules, SessionRules, TradeRules
from trade_copier.models import HubMode, MultiTpMode, SignalStatus
from trade_copier.state import SignalStateMachine
from trade_copier.symbols import SymbolMapper


def test_package_version_is_2_0_0() -> None:
    assert __version__ == "2.0.0"


def test_default_symbol_catalog_covers_metals_fx_indices_crypto() -> None:
    mapper = SymbolMapper()
    assert mapper.canonical_from_text("BUY GOLD 3375") == "XAUUSD"
    assert mapper.canonical_from_text("SELL EUR/USD 1.0850") == "EURUSD"
    assert mapper.canonical_from_text("BUY NASDAQ 21500") == "NAS100"
    assert mapper.canonical_from_text("SELL BITCOIN 95000") == "BTCUSD"
    assert mapper.supports("XAUUSD") is True
    assert mapper.supports("EURUSD") is True
    assert mapper.supports("UNKNOWNXYZ") is False


def test_broker_suffix_and_explicit_override() -> None:
    mapper = SymbolMapper()
    mapper.set_broker_suffix("m")
    assert mapper.broker_symbol("XAUUSD") == "XAUUSDm"
    assert mapper.broker_symbol("EURUSD") == "EURUSDm"

    mapper.set_symbol_override("XAUUSD", "GOLD.pro")
    assert mapper.broker_symbol("XAUUSD") == "GOLD.pro"
    assert mapper.broker_symbol("EURUSD") == "EURUSDm"


def test_disabled_symbol_is_not_supported() -> None:
    mapper = SymbolMapper()
    mapper.set_symbol_enabled("BTCUSD", False)
    assert mapper.canonical_from_text("BUY BTCUSD 90000") == "BTCUSD"
    assert mapper.supports("BTCUSD") is False


def test_hub_settings_round_trip() -> None:
    settings = HubSettings(
        mode=HubMode.DEMO,
        broker_suffix=".raw",
        trade_rules=TradeRules(min_executable_rr=1.5),
        risk_rules=RiskRules(max_overall_drawdown_percent=8.0, include_floating_in_daily_dd=True),
        position_rules=PositionManagementRules(multi_tp_mode=MultiTpMode.SPLIT_TICKETS),
        session_rules=SessionRules(enabled=True, allow_london=True, allow_new_york=True, allow_asian=False),
    )
    restored = HubSettings.from_dict(settings.to_dict())
    assert restored == settings


def test_signal_state_machine_allows_waiting_to_cancelled() -> None:
    sm = SignalStateMachine(SignalStatus.WAITING_ENTRY)
    sm.transition(SignalStatus.CANCELLED)
    assert sm.status == SignalStatus.CANCELLED
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_symbols_and_config.py -v`
Expected: FAIL (`ImportError` / assertion failures).

- [ ] **Step 3: Implement updates in `__init__.py`, `models.py`, `config.py`, `symbols.py`, `state.py`**

Implement all dataclasses, enums, default 15-symbol catalog with per-symbol `max_spread` / `entry_tolerance` / `max_wait_deviation` / `digits` / `tick_size` / `tick_value`, `HubSettings.to_dict()`/`from_dict()`, and `SignalStatus.CANCELLED` + `PositionStateMachine`, while keeping `SymbolMapper(provider_aliases=..., broker_symbols=...)` backwards-compatible.

- [ ] **Step 4: Run tests to verify all pass (including existing 14 tests)**

Run: `python3 -m pytest tests/ -v`
Expected: All tests in `test_symbols_and_config.py` + all 14 existing tests PASS.

- [ ] **Step 5: Commit**

```bash
git add trade_copier/__init__.py trade_copier/models.py trade_copier/config.py trade_copier/symbols.py trade_copier/state.py tests/test_symbols_and_config.py
git commit -m "feat: add v2.0.0 multi-symbol catalog, prop-firm config models, and state transitions"
```

---

### Task 2: Bulletproof Signal & Management Command Parser + Validation

**Files:**
- Modify: `trade_copier/parser.py`
- Modify: `trade_copier/commands.py`
- Modify: `trade_copier/validation.py`
- Create: `tests/test_parser_and_commands_v2.py`

**Interfaces:**
- Consumes: `SymbolMapper`, `Direction`, `Entry`, `EntryType`, `NormalizedSignal`, `ManagementAction`, `ManagementCommand`, `TradeRules`
- Produces:
  - `ParseContext` with `received_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))`
  - `SignalParser.parse(raw_text: str, context: ParseContext, live_price: float | None = None) -> NormalizedSignal` (handles `TP 1: 3385`, `TP1 3385 (+100 pips)`, emojis, `3372/3375`, `3372 to 3375`, `BUY NOW` with live_price anchor, inline single-line signals, `TP: OPEN`, direction-sorted TPs)
  - `parse_management_command(raw_text: str, provider_id: str, ...) -> ManagementCommand | None` (never steals full signals; recognizes `REMOVE_SL`, `CANCEL_WAITING`, `MOVE_SL_BREAKEVEN`, `CLOSE_FULL`, `CLOSE_PARTIAL`, `MODIFY_SL`, `MODIFY_TP`)

- [ ] **Step 1: Write failing tests in `tests/test_parser_and_commands_v2.py`**

```python
from __future__ import annotations

import time
from datetime import datetime, timezone

from trade_copier.commands import parse_management_command
from trade_copier.models import Direction, EntryType, ManagementAction
from trade_copier.parser import ParseContext, SignalParser
from trade_copier.validation import SignalValidator


def test_parse_context_received_at_is_not_frozen() -> None:
    first = ParseContext(provider_id="p1")
    time.sleep(0.01)
    second = ParseContext(provider_id="p1")
    assert second.received_at > first.received_at


def test_tp_space_index_and_pip_annotation_do_not_corrupt_prices() -> None:
    raw = """
    🟢 BUY GOLD 3372 / 3375
    🔴 SL: 3365 (-70 pips)
    ✅ TP 1: 3385 (+100 pips)
    ✅ Target 2 - 3395 (+200 pips)
    ✅ TP3: 3410 (+350 pips)
    """
    sig = SignalParser().parse(raw, ParseContext(provider_id="vip"))
    assert sig.symbol == "XAUUSD"
    assert sig.direction == Direction.BUY
    assert sig.entry is not None and sig.entry.low == 3372.0 and sig.entry.high == 3375.0
    assert sig.stop_loss == 3365.0
    assert sig.take_profits == (3385.0, 3395.0, 3410.0)
    assert SignalValidator().validate(sig).valid is True


def test_inline_single_line_signal_and_tp_sorting_for_sell() -> None:
    raw = "SELL EUR/USD 1.0850 to 1.0860 SL 1.0890 TP2 1.0750 TP1 1.0800 TP3 OPEN"
    sig = SignalParser().parse(raw, ParseContext(provider_id="fx"))
    assert sig.symbol == "EURUSD"
    assert sig.direction == Direction.SELL
    assert sig.entry is not None and sig.entry.low == 1.0850 and sig.entry.high == 1.0860
    assert sig.stop_loss == 1.0890
    assert sig.take_profits == (1.0800, 1.0750)
    assert SignalValidator().validate(sig).valid is True


def test_buy_now_anchors_to_live_price() -> None:
    raw = "⚡ XAUUSD BUY NOW\nSL 3365\nTP1 3385\nTP2 3398"
    sig = SignalParser().parse(raw, ParseContext(provider_id="vip"), live_price=3374.0)
    assert sig.entry is not None
    assert sig.entry.type == EntryType.MARKET
    assert sig.entry.low == 3374.0
    assert SignalValidator().validate(sig).valid is True


def test_management_commands_and_remove_sl_detection() -> None:
    assert parse_management_command("Move SL to entry", "p1").action == ManagementAction.MOVE_SL_BREAKEVEN
    assert parse_management_command("Secure 50% now", "p1").action == ManagementAction.CLOSE_PARTIAL
    assert parse_management_command("Secure 50% now", "p1").close_percent == 50.0
    assert parse_management_command("Cancel order", "p1").action == ManagementAction.CANCEL_WAITING
    assert parse_management_command("Remove SL please", "p1").action == ManagementAction.REMOVE_SL
    # Full trade signal must NOT be classified as a management command
    assert parse_management_command("BUY GOLD 3374\nSL 3365\nTP 3385", "p1") is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_parser_and_commands_v2.py -v`
Expected: FAIL on frozen timestamp, `TP 1` / pip parsing, inline parsing, `BUY NOW`, and `REMOVE_SL` / `CANCEL_WAITING` / full-signal disambiguation.

- [ ] **Step 3: Implement hardened `parser.py`, `commands.py`, and `validation.py`**

Fix `ParseContext` default factory, add emoji/noise normalization, inline clause splitting (`SL`, `TP\d*`, `TARGET\s*\d*`, `ENTRY`), label-index & pip-annotation stripping, `BUY NOW` live-price fallback, direction-aware TP sorting, and comprehensive management command parsing with full-signal guard.

- [ ] **Step 4: Run full test suite**

Run: `python3 -m pytest tests/ -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add trade_copier/parser.py trade_copier/commands.py trade_copier/validation.py tests/test_parser_and_commands_v2.py
git commit -m "fix(parser): harden multi-symbol signal parser, management commands, and validation"
```

---

### Task 3: Decimal Prop-Firm Risk Engine, Session Filter & Per-Symbol Entry Engine

**Files:**
- Modify: `trade_copier/risk.py`
- Modify: `trade_copier/entry_engine.py`
- Modify: `trade_copier/orchestrator.py`
- Create: `tests/test_prop_firm_risk_and_entry.py`

**Interfaces:**
- Consumes: `RiskRules`, `TradeRules`, `SessionRules`, `SymbolMapper`, `ProviderProfile`, `AccountSnapshot`, `BrokerSymbolInfo`, `MarketTick`
- Produces:
  - `floor_to_step(value: float, step: float) -> float` (exact `Decimal` floor)
  - `is_within_session(now_utc: datetime, rules: SessionRules) -> bool`
  - `RiskEngine.check_account_guards(account: AccountSnapshot, *, new_trade_risk_percent: float = 0.0, kill_switch_active: bool = False) -> GuardResult` (includes `overall_dd_breached: bool` property)
  - `RiskEngine.calculate_volume(..., risk_multiplier: float = 1.0) -> VolumePlan`
  - `EntryEngine.decide(signal, tick, *, now: datetime | None = None, symbol_spec: SymbolSpec | None = None) -> TradeDecision` (enforces expiration & per-symbol spread/tolerance)
  - `TradeCopierEngine.analyze_message(..., provider: ProviderProfile | None = None, session_rules: SessionRules | None = None, kill_switch_active: bool = False) -> AnalysisResult`

- [ ] **Step 1: Write failing tests in `tests/test_prop_firm_risk_and_entry.py`**

```python
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from trade_copier.config import RiskRules, SessionRules, TradeRules
from trade_copier.entry_engine import EntryEngine
from trade_copier.models import (
    AccountSnapshot,
    BrokerSymbolInfo,
    DecisionAction,
    DecisionReason,
    Direction,
    Entry,
    MarketTick,
    NormalizedSignal,
    ProviderProfile,
)
from trade_copier.orchestrator import TradeCopierEngine
from trade_copier.risk import RiskEngine, floor_to_step, is_within_session
from trade_copier.symbols import SymbolMapper


def test_decimal_floor_to_step_avoids_ieee754_truncation() -> None:
    assert floor_to_step(0.29, 0.01) == 0.29
    assert floor_to_step(0.57, 0.01) == 0.57
    assert floor_to_step(0.137, 0.01) == 0.13


def test_prop_firm_floating_daily_dd_and_overall_dd_and_projected_risk() -> None:
    engine = RiskEngine(
        RiskRules(
            risk_per_trade_percent=1.0,
            daily_loss_limit_percent=3.0,
            max_overall_drawdown_percent=8.0,
            max_open_risk_percent=2.0,
            include_floating_in_daily_dd=True,
        )
    )
    # Realized -200 + floating -150 = -350 <= -300 (3% of 10k)
    daily = engine.check_account_guards(
        AccountSnapshot(balance=10_000, equity=9_850, daily_realized_pnl=-200.0, floating_pnl=-150.0, peak_equity=10_000)
    )
    assert not daily.allowed
    assert DecisionReason.DAILY_LOSS_LIMIT in daily.reasons

    # Overall DD: peak 10k, equity 9150 -> 8.5% >= 8.0%
    overall = engine.check_account_guards(
        AccountSnapshot(balance=9_200, equity=9_150, peak_equity=10_000)
    )
    assert not overall.allowed
    assert DecisionReason.MAX_OVERALL_DRAWDOWN in overall.reasons
    assert overall.should_trip_kill_switch is True

    # Projected open risk: existing 1.5% + new 1.0% = 2.5% > 2.0%
    projected = engine.check_account_guards(
        AccountSnapshot(balance=10_000, equity=10_000, open_risk_percent=1.5),
        new_trade_risk_percent=1.0,
    )
    assert not projected.allowed
    assert DecisionReason.MAX_OPEN_RISK in projected.reasons


def test_session_filter_utc_windows() -> None:
    rules = SessionRules(enabled=True, allow_asian=False, allow_london=True, allow_new_york=True)
    assert is_within_session(datetime(2026, 12, 27, 3, 0, tzinfo=timezone.utc), rules) is False
    assert is_within_session(datetime(2026, 12, 27, 9, 30, tzinfo=timezone.utc), rules) is True
    assert is_within_session(datetime(2026, 12, 27, 15, 0, tzinfo=timezone.utc), rules) is True


def test_entry_engine_expires_stale_signal_and_uses_eurusd_spread_limit() -> None:
    mapper = SymbolMapper()
    eur_spec = mapper.get_spec("EURUSD")
    old_sig = NormalizedSignal(
        provider_id="fx",
        telegram_chat_id=None,
        telegram_message_id=None,
        raw_text="BUY EURUSD 1.0850 SL 1.0800 TP 1.0950",
        symbol="EURUSD",
        direction=Direction.BUY,
        entry=Entry.market(1.0850),
        stop_loss=1.0800,
        take_profits=(1.0950,),
        parser_confidence=0.99,
        received_at=datetime(2026, 12, 27, 8, 0, tzinfo=timezone.utc),
    )
    expired = EntryEngine(TradeRules(signal_expiration_minutes=60)).decide(
        old_sig,
        MarketTick("EURUSD", bid=1.0849, ask=1.0850),
        now=datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc),
        symbol_spec=eur_spec,
    )
    assert expired.action == DecisionAction.SKIP
    assert expired.reason == DecisionReason.SIGNAL_EXPIRED

    wide_spread = EntryEngine().decide(
        old_sig,
        MarketTick("EURUSD", bid=1.0840, ask=1.0850),  # 10 pips spread > 3.5 pips default
        now=datetime(2026, 12, 27, 8, 5, tzinfo=timezone.utc),
        symbol_spec=eur_spec,
    )
    assert wide_spread.action == DecisionAction.WAIT
    assert wide_spread.reason == DecisionReason.SPREAD_TOO_HIGH


def test_orchestrator_applies_provider_multiplier_and_kill_switch() -> None:
    engine = TradeCopierEngine()
    symbol = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)
    account = AccountSnapshot(balance=10_000, equity=10_000)
    tick = MarketTick("XAUUSD", bid=3373.8, ask=3374.0)
    raw = "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3385"

    halved = engine.analyze_message(
        raw, "vip", tick, account=account, symbol_info=symbol,
        provider=ProviderProfile(id="vip", name="VIP", enabled=True, risk_multiplier=0.5),
    )
    assert halved.decision.action == DecisionAction.ENTER
    assert halved.decision.volume_plan is not None
    assert halved.decision.volume_plan.requested_risk_amount == 25.0

    killed = engine.analyze_message(
        raw, "vip2", tick, account=account, symbol_info=symbol, kill_switch_active=True
    )
    assert killed.decision.action == DecisionAction.SKIP
    assert killed.decision.reason == DecisionReason.KILL_SWITCH_ACTIVE
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_prop_firm_risk_and_entry.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement Decimal `risk.py`, per-symbol/expiration `entry_engine.py`, and upgraded `orchestrator.py`**

Update `floor_to_step` to use `Decimal`, add `should_trip_kill_switch`, daily floating DD, overall peak-equity DD, projected open-risk, UTC session check, per-symbol spread/tolerance, signal expiration, `BUY NOW` live quote anchor, and provider gating.

- [ ] **Step 4: Run full test suite**

Run: `python3 -m pytest tests/ -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add trade_copier/risk.py trade_copier/entry_engine.py trade_copier/orchestrator.py tests/test_prop_firm_risk_and_entry.py
git commit -m "feat(risk): add Decimal lot math, prop-firm DD guards, session filter, and per-symbol entry rules"
```

---

### Task 4: Thread-Safe SQLite WAL Persistence & Persistent Dedupe

**Files:**
- Create: `trade_copier/storage.py`
- Modify: `trade_copier/dedupe.py`
- Modify: `db/schema.sql`
- Create: `tests/test_storage.py`

**Interfaces:**
- Consumes: `HubSettings`, `ProviderProfile`, `SymbolSpec`, `NormalizedSignal`, `TradeDecision`, `PositionRecord`, `AccountSnapshot`, `SymbolMapper`
- Produces:
  - `Storage(db_path: Path | str)`:
    - Settings: `load_settings() -> HubSettings`, `save_settings(settings: HubSettings)`
    - Auth/KV: `get_setting_raw(key: str)`, `set_setting_raw(key: str, value: Any)`
    - Providers: `list_providers()`, `upsert_provider(provider: ProviderProfile)`, `delete_provider(provider_id: str)`
    - Symbols: `list_symbols()`, `upsert_symbol(spec: SymbolSpec)`, `apply_broker_suffix(suffix: str)`
    - Signals & Decisions: `record_analysis(signal, validation, decision, expires_at=None) -> int`, `list_signals(limit=100, action=None, provider_id=None)`, `list_waiting_signals()`, `update_signal_status(signal_id, status)`, `export_signals_csv() -> str`
    - Positions & Events: `create_position(pos: PositionRecord) -> PositionRecord`, `update_position(pos: PositionRecord)`, `list_positions(status=None)`, `get_position(position_id: int)`, `find_position_by_telegram_msg(chat_id, msg_id)`, `find_latest_open_position(provider_id, symbol=None)`, `record_position_event(position_id, signal_id, event_type, payload)`
    - Equity & Analytics: `record_equity_snapshot(...)`, `list_equity_snapshots(limit=120)`, `compute_analytics() -> dict[str, Any]`
    - Audit: `add_audit(level, category, message, payload=None)`, `list_audit_logs(limit=100)`
  - `SQLiteDuplicateGuard(storage: Storage, window_seconds: int = 3600)` (same interface as `DuplicateGuard`)

- [ ] **Step 1: Write failing tests in `tests/test_storage.py`**

```python
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from trade_copier.config import HubSettings, RiskRules
from trade_copier.dedupe import SQLiteDuplicateGuard
from trade_copier.models import (
    DecisionAction,
    DecisionReason,
    Direction,
    Entry,
    HubMode,
    NormalizedSignal,
    PositionRecord,
    PositionStatus,
    ProviderProfile,
    SignalStatus,
    TradeDecision,
)
from trade_copier.storage import Storage
from trade_copier.validation import ValidationResult


def test_storage_persists_settings_providers_symbols_and_dedupe_across_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "mtc.db"
    store = Storage(db_path)

    settings = HubSettings(mode=HubMode.SIMULATION, broker_suffix=".raw", risk_rules=RiskRules(risk_per_trade_percent=1.25))
    store.save_settings(settings)
    store.upsert_provider(ProviderProfile(id="vip-gold", name="VIP Gold", chat_ref="@vipgold", enabled=True, risk_multiplier=0.75))
    store.apply_broker_suffix(".raw")

    sig = NormalizedSignal(
        provider_id="vip-gold",
        telegram_chat_id=-1001,
        telegram_message_id=42,
        raw_text="BUY GOLD 3372-3375\nSL 3365\nTP 3385",
        symbol="XAUUSD",
        direction=Direction.BUY,
        entry=Entry.zone(3372, 3375),
        stop_loss=3365.0,
        take_profits=(3385.0, 3395.0),
        parser_confidence=0.99,
        status=SignalStatus.WAITING_ENTRY,
    )
    guard = SQLiteDuplicateGuard(store, window_seconds=3600)
    assert guard.check_and_remember(sig) is False

    sig_id = store.record_analysis(
        sig,
        ValidationResult(True),
        TradeDecision(DecisionAction.WAIT, DecisionReason.WAITING_FOR_ENTRY, sig.fingerprint(), 3377.0, 1.4),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
    )
    assert sig_id > 0
    store.close()

    # Re-open from disk and verify zero data loss
    reopened = Storage(db_path)
    assert reopened.load_settings().risk_rules.risk_per_trade_percent == 1.25
    assert reopened.load_settings().broker_suffix == ".raw"
    assert any(p.id == "vip-gold" and p.risk_multiplier == 0.75 for p in reopened.list_providers())
    assert next(s for s in reopened.list_symbols() if s.canonical_symbol == "XAUUSD").broker_symbol == "XAUUSD.raw"
    assert SQLiteDuplicateGuard(reopened, window_seconds=3600).is_duplicate(sig) is True
    assert len(reopened.list_waiting_signals()) == 1
    assert "XAUUSD" in reopened.export_signals_csv()
    reopened.close()


def test_storage_positions_and_analytics(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    p1 = store.create_position(
        PositionRecord(
            id=0, signal_id=None, provider_id="vip", ticket=1001, mode=HubMode.SIMULATION,
            canonical_symbol="XAUUSD", broker_symbol="XAUUSD", direction=Direction.BUY,
            initial_volume=0.10, remaining_volume=0.0, open_price=3374.0, current_price=3390.0,
            stop_loss=3374.0, take_profits=(3385.0, 3395.0), tp_plan=(0.05, 0.05), tp_hits=(0,),
            breakeven_moved=True, realized_pnl=160.0, unrealized_pnl=0.0, status=PositionStatus.CLOSED,
            opened_at=datetime.now(timezone.utc), closed_at=datetime.now(timezone.utc),
        )
    )
    assert p1.id > 0
    analytics = store.compute_analytics()
    assert analytics["closed_trades"] == 1
    assert analytics["win_rate"] == 100.0
    assert analytics["net_realized_pnl"] == 160.0
    store.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_storage.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'trade_copier.storage'`).

- [ ] **Step 3: Implement `trade_copier/storage.py`, update `trade_copier/dedupe.py` and `db/schema.sql`**

Use a `threading.RLock()` wrapping SQLite WAL connection (`check_same_thread=False`), auto-seed default 15 symbols and default `"gold-desk"` provider on fresh DB, implement full CRUD, CSV export, and analytics computation. Update `db/schema.sql` to mirror v2.0.0 tables.

- [ ] **Step 4: Run full test suite**

Run: `python3 -m pytest tests/ -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add trade_copier/storage.py trade_copier/dedupe.py db/schema.sql tests/test_storage.py
git commit -m "feat(storage): add thread-safe SQLite WAL persistence, persistent dedupe, and analytics"
```

---

### Task 5: Hardened MT5 Gateway, PaperBrokerGateway, Smart Multi-TP Position Manager & Execution Safety Gate

**Files:**
- Modify: `trade_copier/mt5_adapter.py`
- Create: `trade_copier/position_manager.py`
- Create: `trade_copier/execution.py`
- Create: `tests/test_execution_and_mt5.py`

**Interfaces:**
- Consumes: `Storage`, `BrokerSymbolInfo`, `MarketTick`, `PositionRecord`, `ManagementCommand`, `PositionManagementRules`, `HubMode`, `MultiTpMode`
- Produces:
  - `BrokerGateway` protocol (`connect`, `shutdown`, `account_info`, `symbol_info`, `tick`, `positions_get`, `order_check`, `order_send`, `modify_position`, `close_position`)
  - `select_filling_mode(filling_mode_flags: int, mt5_module: Any) -> int` (dynamic `IOC` → `FOK` → `RETURN`)
  - `MetaTrader5Gateway` (hardened with auto filling mode, `digits` rounding, `stops_level` check, `account_info`, `positions_get`, `modify_position`, `close_position`)
  - `PaperBrokerGateway` (pure-Python full fidelity broker simulator backed by `Storage`)
  - `plan_multi_tp_slices(total_volume: float, tp_count: int, percentages: tuple[float, ...], volume_min: float, volume_step: float) -> tuple[float, ...]` (Decimal smart consolidation when min-lot blocks full split)
  - `PositionManager(storage, gateway, rules)` (`process_tick(tick)`, `apply_management_command(command, reply_to_message_id=None, chat_id=None)`, `manual_action(position_id, action, ...)`)
  - `ExecutionService(storage, paper_gateway, mt5_gateway)` (`set_mode(mode, confirm_phrase=None)`, `trip_kill_switch(reason, close_all=False, cancel_waiting=False)`, `reset_kill_switch()`, `execute_entry(signal, decision, symbol_info, pos_rules)`)

- [ ] **Step 1: Write failing tests in `tests/test_execution_and_mt5.py`**

```python
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from trade_copier.config import PositionManagementRules
from trade_copier.execution import ExecutionService
from trade_copier.models import (
    BrokerSymbolInfo,
    DecisionAction,
    DecisionReason,
    Direction,
    Entry,
    HubMode,
    ManagementAction,
    ManagementCommand,
    MarketTick,
    MultiTpMode,
    NormalizedSignal,
    PositionStatus,
    TradeDecision,
    VolumePlan,
)
from trade_copier.mt5_adapter import MarketOrderRequest, MetaTrader5Gateway, PaperBrokerGateway, select_filling_mode
from trade_copier.position_manager import PositionManager, plan_multi_tp_slices
from trade_copier.storage import Storage


def test_mt5_select_filling_mode_prefers_ioc_then_fok_then_return() -> None:
    mt5 = SimpleNamespace(ORDER_FILLING_FOK=0, ORDER_FILLING_IOC=1, ORDER_FILLING_RETURN=2)
    assert select_filling_mode(2, mt5) == 1  # IOC
    assert select_filling_mode(3, mt5) == 1  # Both -> IOC
    assert select_filling_mode(1, mt5) == 0  # FOK only
    assert select_filling_mode(0, mt5) == 2  # Fallback RETURN


def test_smart_multi_tp_slices_with_min_lot_fallback() -> None:
    # 0.10 lot across (40, 30, 30) -> (0.04, 0.03, 0.03)
    assert plan_multi_tp_slices(0.10, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == (0.04, 0.03, 0.03)
    # 0.02 lot cannot split 3 ways -> consolidates to (0.01, 0.01)
    assert plan_multi_tp_slices(0.02, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == (0.01, 0.01)
    # 0.01 lot -> single (0.01,)
    assert plan_multi_tp_slices(0.01, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == (0.01,)


def test_paper_execution_auto_tp1_partial_close_and_breakeven(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    paper = PaperBrokerGateway(store)
    exec_svc = ExecutionService(store, paper_gateway=paper)
    pos_mgr = PositionManager(store, paper, PositionManagementRules())

    sig = NormalizedSignal(
        provider_id="vip", telegram_chat_id=-100, telegram_message_id=77,
        raw_text="BUY GOLD 3374 SL 3365 TP1 3385 TP2 3395 TP3 3410",
        symbol="XAUUSD", direction=Direction.BUY, entry=Entry.market(3374.0),
        stop_loss=3365.0, take_profits=(3385.0, 3395.0, 3410.0), parser_confidence=0.99,
    )
    decision = TradeDecision(
        DecisionAction.ENTER, DecisionReason.OK, sig.fingerprint(), 3374.0, 1.22,
        volume_plan=VolumePlan(0.10, 90.0, 90.0, 900.0),
    )
    sym = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)
    results = exec_svc.execute_entry(sig, decision, sym, PositionManagementRules())
    assert len(results) == 1 and results[0].success is True

    # Simulate price hitting TP1 (3385.0)
    events = pos_mgr.process_tick(MarketTick("XAUUSD", bid=3385.2, ask=3385.4))
    assert any(e["event_type"] == "TP_PARTIAL_CLOSE" for e in events)
    assert any(e["event_type"] == "AUTO_BREAKEVEN" for e in events)

    pos = store.list_positions()[0]
    assert pos.remaining_volume == 0.06
    assert pos.stop_loss == 3374.0
    assert pos.breakeven_moved is True
    assert pos.realized_pnl > 0
    store.close()


def test_live_mode_requires_explicit_confirmation_and_remove_sl_is_blocked(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    paper = PaperBrokerGateway(store)
    exec_svc = ExecutionService(store, paper_gateway=paper)
    pos_mgr = PositionManager(store, paper, PositionManagementRules(allow_remove_sl=False))

    with pytest.raises(PermissionError):
        exec_svc.set_mode(HubMode.LIVE, confirm_phrase="wrong")

    res = pos_mgr.apply_management_command(
        ManagementCommand("vip", -100, 88, ManagementAction.REMOVE_SL, "Remove SL", parser_confidence=0.95)
    )
    assert res["applied"] is False
    assert res["reason"] == DecisionReason.REMOVE_SL_FORBIDDEN.value
    store.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_execution_and_mt5.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement hardened `mt5_adapter.py`, `position_manager.py`, and `execution.py`**

Implement `select_filling_mode`, full `MetaTrader5Gateway` (digits rounding, stops_level guard, modify/close/account/positions), `PaperBrokerGateway`, `plan_multi_tp_slices`, `PositionManager` (TP1/TP2/TP3 partial close, auto-BE, SL hit, reply-linked & manual management commands), and `ExecutionService` (mode gates, `DEMO` account check, `"ENABLE LIVE"` check, Kill-Switch w/ close-all & cancel-waiting, `SINGLE_PARTIAL` and `SPLIT_TICKETS`).

- [ ] **Step 4: Run full test suite**

Run: `python3 -m pytest tests/ -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add trade_copier/mt5_adapter.py trade_copier/position_manager.py trade_copier/execution.py tests/test_execution_and_mt5.py
git commit -m "feat(execution): harden MT5 filling/modify/close, add PaperBroker, Smart Multi-TP, and safety gates"
```

---

### Task 6: Unified TradingHub Supervisor, Optional PIN Auth, REST API & SSE Server

**Files:**
- Create: `trade_copier/auth.py`
- Create: `trade_copier/hub.py`
- Modify: `trade_copier/web_server.py`
- Modify: `trade_copier/telegram_listener.py`
- Modify: `trade_copier/api.py`
- Create: `tests/test_hub_and_web_api.py`

**Interfaces:**
- Consumes: `Storage`, `TradeCopierEngine`, `ExecutionService`, `PositionManager`, `PaperBrokerGateway`, `MetaTrader5Gateway`, `TelegramSignalListener`
- Produces:
  - `AuthManager(storage: Storage)` (`is_pin_enabled()`, `set_pin(pin)`, `disable_pin()`, `verify_pin(pin)`, `create_session_token()`, `verify_request(headers, cookie_header) -> bool`, `check_csrf_origin(headers, host) -> bool`)
  - `EventBus` (thread-safe pub/sub queue for `/api/events` SSE streaming)
  - `TradingHub(db_path: Path | None = None)` (`process_incoming_message(..., execute: bool = False)`, `process_tick(tick)`, `expire_waiting_signals(now=None)`, `status_payload()`, `start_background_loop()`, `stop()`)
  - `create_server(host, port, hub=None) -> ThreadingHTTPServer` (testable on ephemeral port `0`)

- [ ] **Step 1: Write failing tests in `tests/test_hub_and_web_api.py`**

```python
from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from trade_copier.hub import TradingHub
from trade_copier.web_server import create_server


def _http_json(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = Request(url, data=data, method=method, headers=req_headers)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_hub_end_to_end_http_api_execution_tick_and_pin_lock(tmp_path: Path) -> None:
    hub = TradingHub(db_path=tmp_path / "mtc.db")
    server = create_server("127.0.0.1", 0, hub=hub)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        code, health = _http_json(f"{base}/api/health")
        assert code == 200 and health["version"] == "2.0.0"

        # Analyze + Execute a BUY GOLD signal
        code, res = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3385\nTP2 3395\nTP3 3410",
                "provider_id": "gold-desk",
                "bid": 3373.80,
                "ask": 3374.00,
                "execute": True,
            },
        )
        assert code == 200
        assert res["decision"]["action"] == "ENTER"
        assert len(res["executions"]) == 1 and res["executions"][0]["success"] is True

        # Feed tick crossing TP1 -> triggers partial close & auto-BE
        code, tick_res = _http_json(
            f"{base}/api/tick",
            method="POST",
            body={"symbol": "XAUUSD", "bid": 3385.5, "ask": 3385.7},
        )
        assert code == 200
        assert any(e["event_type"] == "AUTO_BREAKEVEN" for e in tick_res["position_events"])

        # Enable PIN lock and verify unauthenticated access is blocked
        code, _ = _http_json(f"{base}/api/auth/pin", method="POST", body={"pin": "482910"})
        assert code == 200
        code, _ = _http_json(f"{base}/api/status")
        assert code == 401

        # Login with PIN and receive Bearer token
        code, login = _http_json(f"{base}/api/auth/login", method="POST", body={"pin": "482910"})
        assert code == 200 and login["token"]
        code, status = _http_json(f"{base}/api/status", headers={"Authorization": f"Bearer {login['token']}"})
        assert code == 200 and status["mode"] == "SIMULATION"
    finally:
        server.shutdown()
        server.server_close()
        hub.stop()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_hub_and_web_api.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement `auth.py`, `hub.py`, upgraded `web_server.py`, hardened `telegram_listener.py`, and updated `api.py`**

Wire all REST endpoints from Spec Section 4.6, `/api/events` SSE streaming, PBKDF2 PIN auth + session cookies + Bearer tokens + CSRF origin check, waiting-queue tick re-evaluation + expiration, and reconnect backoff in `telegram_listener.py`.

- [ ] **Step 4: Run full test suite**

Run: `python3 -m pytest tests/ -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add trade_copier/auth.py trade_copier/hub.py trade_copier/web_server.py trade_copier/telegram_listener.py trade_copier/api.py tests/test_hub_and_web_api.py
git commit -m "feat(hub): add unified TradingHub, SSE live stream, PIN auth, and full REST API"
```

---

### Task 7: Institutional Dark Terminal PWA (`web/`)

**Files:**
- Modify: `web/index.html`
- Modify: `web/styles.css`
- Modify: `web/app.js`
- Modify: `web/manifest.webmanifest`
- Modify: `web/service-worker.js`

**Interfaces:**
- Consumes: All REST endpoints & `/api/events` SSE from Task 6 (`/api/status`, `/api/auth/*`, `/api/analyze`, `/api/tick`, `/api/signals`, `/api/signals/export.csv`, `/api/waiting`, `/api/positions`, `/api/providers`, `/api/symbols`, `/api/settings`, `/api/hub/mode`, `/api/hub/kill-switch`, `/api/analytics`).
- Produces: Complete 6-view Institutional Dark Terminal PWA (`Overview`, `Signal Lab`, `Positions & Queue`, `Journal & Analytics`, `Channels & Symbols`, `Risk & Hub Config`) with real-time SVG Price/Zone/SL/TP Ladder, inline SVG Equity Curve, interactive Tick Simulator, Emergency Kill-Switch modal, `"ENABLE LIVE"` safety modal, and PIN Unlock overlay.

- [ ] **Step 1: Implement `web/manifest.webmanifest` and `web/service-worker.js`**

Set Obsidian dark theme colors (`#0B0D10`), bump cache version to `mtc-dashboard-v3`, strictly bypass caching for `/api/*`.

- [ ] **Step 2: Implement `web/index.html` and `web/styles.css`**

Craft the Institutional Dark Terminal layout:
- Obsidian surfaces (`#0B0D10` / `#12151B` / `#181D26`), crisp `1px` `#242B37` borders, Bullion Gold (`#E5AA2F`) accents, tabular monospace typography (`tabular-nums`).
- Clean 6-view tabbed workspace with persistent top Execution Bar (Mode badge, SSE Live dot, Kill-Switch toggle, Account chip) and responsive mobile navigation for Android/iPhone PWA.
- Zero emoji clutter, zero bloated animations, sharp broadcast/trading-desk hierarchy.

- [ ] **Step 3: Implement `web/app.js`**

Wire:
- Live SSE subscription (`/api/events`) with graceful auto-reconnect.
- Real-time **SVG Price/Zone/SL/TP Visual Ladder** in Signal Lab + preset sample picker + **Analyze Only** / **Analyze & Execute**.
- Live **Positions & Waiting Queue** actions (`BE`, `50%`, `Close`, `Edit SL/TP`, `Cancel`) + interactive **Tick Simulator** bar.
- Persistent **Journal & Analytics** with inline **SVG Equity Curve**, filter pills, expandable raw message inspector, and **Export CSV**.
- **Channels & Symbols** live CRUD (add/toggle/risk-multiplier providers, global broker suffix, per-symbol max spread/tolerance).
- **Risk & Hub Config** persisted settings save, UTC session toggles, `SIMULATION`/`DEMO`/`LIVE` mode switcher with `"ENABLE LIVE"` confirmation modal, Emergency Kill-Switch modal, and PIN Lock overlay/settings.

- [ ] **Step 4: Run JavaScript syntax check & HTTP static/API tests**

Run: `node --check web/app.js && node --check web/service-worker.js && python3 -m pytest tests/ -v`
Expected: Zero syntax errors, all pytest tests PASS.

- [ ] **Step 5: Commit**

```bash
git add web/index.html web/styles.css web/app.js web/manifest.webmanifest web/service-worker.js
git commit -m "feat(ui): build Institutional Dark Terminal PWA with live SSE, SVG price ladder, and full hub controls"
```

---

### Task 8: Standalone Launcher, Windows Hub Scripts, Packaging, Docs & All-Platform GitHub Release CI

**Files:**
- Create: `trade_copier/launcher.py`
- Create: `Master Trade Copier.spec`
- Create: `.github/workflows/build.yml`
- Create: `CHANGELOG.md`
- Create: `tests/test_launcher_smoke.py`
- Modify: `pyproject.toml`
- Modify: `.gitignore`
- Modify: `scripts/setup_windows.ps1`
- Modify: `scripts/start_windows_hub.ps1`
- Modify: `scripts/run_telegram_monitor.py`
- Modify: `README.md`
- Modify: `docs/rule_engine_spec.md`
- Modify: `docs/windows_hub_setup.md`

**Interfaces:**
- Produces:
  - `python3 -m trade_copier.launcher --smoke-test` → JSON `{ "success": true, "name": "Master Trade Copier", "version": "2.0.0", "symbols": 15, ... }` exit code `0`
  - `Master Trade Copier.spec` building `dist/Master Trade Copier.app` (macOS) and `dist/Master Trade Copier/Master Trade Copier.exe` (Windows)
  - `.github/workflows/build.yml` running `Verify (ubuntu/macos/windows)` → `Package macOS` & `Package Windows` → `Publish GitHub Release` on `v*` tag push.

- [ ] **Step 1: Write failing smoke test in `tests/test_launcher_smoke.py`**

```python
from __future__ import annotations

import json
import subprocess
import sys


def test_launcher_smoke_test_cli() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "trade_copier.launcher", "--smoke-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout.strip())
    assert payload["success"] is True
    assert payload["version"] == "2.0.0"
    assert payload["symbols"] >= 15
    assert payload["paper_roundtrip"] is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_launcher_smoke.py -v`
Expected: FAIL (`No module named trade_copier.launcher`).

- [ ] **Step 3: Implement `launcher.py`, `Master Trade Copier.spec`, `pyproject.toml`, `.gitignore`, PowerShell scripts, docs, `CHANGELOG.md`, and `.github/workflows/build.yml`**

Ensure `launcher.py` supports PyInstaller `sys._MEIPASS`, `--smoke-test`, `--host`, `--port`, `--open-browser`, `--with-telegram`; update `scripts/start_windows_hub.ps1` to run unified hub; update `README.md`, `CHANGELOG.md`, `docs/rule_engine_spec.md`, `docs/windows_hub_setup.md`; author `.github/workflows/build.yml`.

- [ ] **Step 4: Run full verification suite + live browser QA + local macOS PyInstaller smoke test**

Run:
1. `python3 -m compileall -q trade_copier scripts tests`
2. `python3 -m pytest -q tests`
3. `python3 -m trade_copier.launcher --smoke-test`
4. Launch live `python3 -m trade_copier.launcher --host 127.0.0.1 --port 8787` and visually verify all 6 views of the Institutional Dark Terminal PWA (desktop + mobile) and full interactive trading loop (Signal Lab → SVG Ladder → Paper Execute → Tick Simulator TP1 + Auto-BE → Journal Equity Curve → Kill-Switch) via the built-in browser subagent.
5. Build local macOS bundle via `python3 -m PyInstaller --noconfirm "Master Trade Copier.spec"`, run packaged binary `--smoke-test`, then clean `build/` and `dist/`.

- [ ] **Step 5: Commit, Push to `main`, Tag `v2.0.0`, and Verify GitHub Actions & Release**

```bash
git add -A
git commit -m "chore(release): add v2.0.0 standalone launcher, packaging, docs, and all-platform CI"
git push origin main
git tag -a v2.0.0 -m "Master Trade Copier v2.0.0"
git push origin v2.0.0
```
Monitor GitHub Actions until all jobs (`Verify ubuntu/macos/windows`, `Package macOS`, `Package Windows`, `Publish GitHub Release`) pass green and release assets are live.
