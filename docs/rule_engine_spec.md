# V1 Rule Engine Specification

## Fixed V1 Target

V1 trades GOLD/XAUUSD only. Other symbols should be rejected until they have explicit broker symbol mapping, precision checks, parser tests, and risk-sizing verification.

## Signal Lifecycle

```text
RECEIVED -> PARSED -> VALIDATED -> WAITING_ENTRY -> EXECUTABLE -> EXECUTING -> OPEN
OPEN -> PARTIAL_TP -> BREAKEVEN -> CLOSED
```

Terminal branches:

```text
REJECTED
EXPIRED
EXECUTION_FAILED
CLOSED
```

## Required Signal Fields

A signal must contain:

- Symbol or supported alias: GOLD, XAU, XAUUSD, XAU/USD.
- Direction: BUY/LONG or SELL/SHORT.
- Entry price or entry zone.
- Stop loss.
- At least one take-profit level.
- Parser confidence greater than or equal to `0.95`.

## Structural Validation

For BUY:

```text
SL < entry_low <= entry_high < every TP
```

For SELL:

```text
every TP < entry_low <= entry_high < SL
```

Reject when:

- Symbol is missing or unsupported.
- Direction is ambiguous.
- SL is missing.
- TP is missing.
- SL or TP violates the direction.
- Parser confidence is below threshold.

## Entry Decision

Use the executable market price:

- BUY uses ask.
- SELL uses bid.

Decision order:

1. Reject invalid signals.
2. Wait if spread is above `max_spread_price`.
3. Recalculate effective RR from current market price to the configured TP target.
4. Skip if target or stop is no longer reachable.
5. Skip if effective RR is below `min_executable_rr`.
6. Enter if price is inside the entry zone.
7. Enter if price is within `entry_tolerance_price`.
8. If price is beyond the zone in the chasing direction, wait for retrace unless the price is beyond `max_wait_price_deviation`.
9. If price is on the better side of the zone, wait unless `enter_better_price` is explicitly enabled.

Default parameters:

```text
min_executable_rr = 1.20
entry_tolerance_price = 1.00
max_wait_price_deviation = 8.00
max_spread_price = 0.80
signal_expiration_minutes = 120
```

## Risk Rules

Default:

```text
risk_per_trade_percent = 0.50
max_risk_per_trade_percent = 2.00
daily_loss_limit_percent = 3.00
max_open_risk_percent = 2.00
max_positions = 4
```

Volume calculation:

```text
risk_amount = account_equity * risk_percent
loss_per_lot = abs(entry - SL) / tick_size * tick_value
raw_volume = risk_amount / loss_per_lot
volume = floor(raw_volume, broker_volume_step)
```

Reject when the calculated volume is below the broker minimum. Do not round up into extra risk.

## Duplicate Protection

The signal fingerprint is derived from:

- Provider ID.
- Canonical symbol.
- Direction.
- Entry low/high.
- Stop loss.
- Take-profit list.

Within the duplicate window, the first signal is accepted and repeated copies are skipped.

## Position Management Defaults

For three TP levels:

```text
TP1 -> close 40%, move SL to breakeven
TP2 -> close 30%
TP3 -> close remaining 30%
```

Supported management commands:

- `BE`, `SL BE`, `MOVE SL BE`.
- `CLOSE`, `CLOSE NOW`, `CLOSE FULL`.
- `CLOSE HALF`, `CLOSE 50%`.
- `SL 3377`.
- `TP 3400`.

`REMOVE SL` is forbidden by default.

