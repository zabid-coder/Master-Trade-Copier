# Rule Engine Specification (v2.0.0)

## Supported Multi-Symbol Catalog & Broker Mapping

Master Trade Copier v2.0.0 supports **15 built-in canonical symbols** (all configurable and persisted in SQLite `symbol_mappings`):

| Asset Class | Canonical Symbols | Key Aliases |
|---|---|---|
| Metals | `XAUUSD`, `XAGUSD` | `GOLD`, `XAU`, `XAU/USD`, `SILVER`, `XAG`, `XAG/USD` |
| Forex (non-JPY) | `EURUSD`, `GBPUSD`, `AUDUSD`, `USDCAD`, `USDCHF` | Compact & slash forms (e.g. `EUR/USD`) |
| Forex (JPY) | `USDJPY`, `GBPJPY` | Compact & slash forms (e.g. `USD/JPY`) |
| Indices | `US30`, `NAS100`, `SPX500`, `GER40` | `DOW`/`DJ30`, `NASDAQ`/`USTEC`/`NDX`, `US500`/`SP500`, `DAX`/`DE40` |
| Crypto | `BTCUSD`, `ETHUSD` | `BTC`, `BTC/USD`, `BITCOIN`, `ETH`, `ETH/USD`, `ETHEREUM` |

Broker symbol resolution order:
1. Per-symbol `broker_symbol` override (e.g., `XAUUSD` → `GOLD.pro`).
2. Global `broker_suffix` appended to the canonical symbol (e.g., `m` → `XAUUSDm`, `.raw` → `XAUUSD.raw`).

Each symbol carries its own `max_spread`, `entry_tolerance`, `max_wait_deviation`, `digits`, `point`, `tick_size`, `tick_value`, `volume_min`, `volume_max`, and `volume_step`.

## Signal & Position Lifecycles

Signal lifecycle:

```text
RECEIVED -> PARSED -> VALIDATED -> WAITING_ENTRY -> EXECUTABLE -> EXECUTING -> OPEN
OPEN -> PARTIAL_TP -> BREAKEVEN -> CLOSED
```

Terminal / cancellation branches: `REJECTED`, `EXPIRED`, `CANCELLED`, `EXECUTION_FAILED`, `CLOSED`.

## Parsing & Structural Validation

Signals support:
- Multi-line and single-line inline formats (`GOLD BUY 3374 SL 3365 TP1 3385 TP2 3395`).
- Zones (`3372 - 3375`, `3372/3375`, `3372 to 3375`), limit/stop orders (`BUY LIMIT`, `SELL STOP`), and `BUY NOW` / `SELL NOW` anchored to the live quote when SL and at least one TP are present.
- Unicode dashes, emojis, `TP 1:` / `Target 1:` indices, and trailing/parenthetical pip annotations (e.g., `TP1 3385 (+100 pips)`).
- Non-numeric `TP: OPEN` lines are safely ignored.
- Take profits are sorted ascending for `BUY` and descending for `SELL`.
- `ParseContext.received_at` is generated dynamically per message.

Structural invariant:
- **BUY:** `SL < entry_low <= entry_high < every TP`
- **SELL:** `every TP < entry_low <= entry_high < SL`

Minimum parser confidence defaults to `0.95`.

## Entry Decision

Executable price uses **ask** for `BUY` and **bid** for `SELL`, evaluated against per-symbol tolerances:

1. Reject invalid or low-confidence signals, unsupported/disabled symbols, or duplicates.
2. Wait if spread exceeds the symbol's `max_spread`.
3. Recalculate effective R:R from the executable price to the configured TP target (`rr_target_index`).
4. Skip if stop or target is no longer reachable, or if effective R:R `< min_executable_rr`.
5. Enter if inside the entry zone or within `entry_tolerance`.
6. Wait for retrace if chasing within `max_wait_deviation`; skip if beyond `max_wait_deviation`.
7. On the better side of the zone, wait unless `enter_better_price` is enabled.

Defaults (XAUUSD baseline):

```text
min_executable_rr = 1.20
entry_tolerance_price = 1.00
max_wait_price_deviation = 8.00
max_spread_price = 0.80
signal_expiration_minutes = 120
```

Active `WAITING_ENTRY` signals are persisted in SQLite, re-evaluated on every incoming tick, expired automatically past `expires_at`, or cancelled manually (`CANCEL_WAITING` command or UI/API).

## Prop-Firm Risk Engine & Session Filter

Defaults:

```text
risk_per_trade_percent = 0.50
max_risk_per_trade_percent = 2.00
daily_loss_limit_percent = 3.00
max_overall_drawdown_percent = 8.00
include_floating_in_daily_dd = true
max_open_risk_percent = 2.00
max_positions = 4
```

Effective risk per trade:

```text
effective_risk_percent = min(risk_per_trade_percent * provider.risk_multiplier, max_risk_per_trade_percent)
```

Account guard evaluation order (before every entry and waiting promotion):
1. `KILL_SWITCH_ACTIVE`
2. `PROVIDER_DISABLED` (paused provider or symbol outside `allowed_symbols`)
3. `OUTSIDE_TRADING_SESSION` (when `session_rules.enabled`, evaluates UTC windows: Asian `00:00–08:00`, London `07:00–16:00`, New York `12:00–21:00`, or custom UTC range)
4. `DAILY_LOSS_LIMIT` (`daily_realized_pnl + min(0, floating_pnl)` when `include_floating_in_daily_dd` is true, measured against `daily_starting_equity`)
5. `MAX_OVERALL_DRAWDOWN` (`(peak_equity - equity) / peak_equity * 100 >= max_overall_drawdown_percent`) — **automatically trips the Master Kill-Switch** and logs an audit entry
6. `MAX_OPEN_RISK` (projected `account.open_risk_percent + effective_risk_percent > max_open_risk_percent`)
7. `MAX_POSITIONS`

Volume calculation uses exact `decimal.Decimal` arithmetic (`ROUND_FLOOR`):

```text
risk_amount = account_equity * effective_risk_percent / 100
loss_per_lot = abs(entry - SL) / tick_size * tick_value
raw_volume = risk_amount / loss_per_lot
volume = floor_decimal(raw_volume, volume_step)
```

Volumes below `volume_min` are rejected (never rounded up into extra risk).

## Execution Safety Modes & MT5 Hardening

- **`SIMULATION`**: Paper ledger in SQLite; never touches MT5.
- **`DEMO`**: Requires connected MT5 terminal logged into a **demo** account (`LIVE_ACCOUNT_BLOCKED_IN_DEMO_MODE` blocks real accounts).
- **`LIVE`**: Requires explicit `confirm_phrase == "ENABLE LIVE"` (and valid PIN session if enabled). Reverts to `SIMULATION` on startup unless `persist_live_mode` is explicitly enabled.
- Dynamic MT5 `filling_mode` negotiation from `symbol_info.filling_mode` bitmask (`IOC` → `FOK` → `RETURN`), `digits` rounding, `stops_level` checks, and `order_check()` before `order_send()`.

## Smart Multi-TP & Management Commands

Default TP allocation for three targets:

```text
TP1 -> close 40%, move SL to breakeven (breakeven_after_tp_index = 0)
TP2 -> close 30%
TP3 -> close remaining 30%
```

Modes:
- **`single_partial`** (default): Single broker ticket closed incrementally at TP milestones using exact `Decimal` slices.
- **`split_tickets`**: Separate tickets per valid slice.

**Min-lot consolidation:** When a planned partial slice or remainder falls below `volume_min`, slices are consolidated downward cleanly (e.g., `0.02` lot splits to `0.01` + `0.01`; `0.01` lot becomes a single full-close target with auto-breakeven on TP1).

Supported management commands (reply-linked first, then latest open/waiting position for symbol):
- `BE`, `BREAKEVEN`, `SL BE`, `MOVE SL TO ENTRY` → `MOVE_SL_BREAKEVEN`
- `CLOSE`, `CLOSE ALL`, `CLOSE NOW`, `EXIT` → `CLOSE_FULL`
- `CLOSE HALF`, `CLOSE 50%`, `SECURE 50%`, `CLOSE 30%` → `CLOSE_PARTIAL`
- `SL <price>`, `MOVE SL <price>` → `MODIFY_SL`
- `TP <price>`, `TP1 <price>` → `MODIFY_TP`
- `CANCEL`, `DELETE ORDER`, `INVALIDATED` → `CANCEL_WAITING`
- `REMOVE SL`, `DELETE SL`, `NO SL` → `REMOVE_SL` (**forbidden** by default unless `allow_remove_sl = true`)

## Duplicate Protection

Fingerprints are persisted in SQLite `dedupe_cache` and derived from provider ID, canonical symbol, direction, entry low/high, stop loss, and take-profit list.
