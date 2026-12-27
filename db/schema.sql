-- Master Trade Copier v2.0.0 — PostgreSQL Enterprise Schema
-- Mirrors the SQLite WAL hub schema in trade_copier/storage.py.

CREATE TABLE app_settings (
    key TEXT PRIMARY KEY,
    value_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    chat_ref TEXT NOT NULL DEFAULT '',
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    risk_multiplier NUMERIC(8, 4) NOT NULL DEFAULT 1.0,
    allowed_symbols JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE symbol_mappings (
    canonical_symbol TEXT PRIMARY KEY,
    broker_symbol TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    asset_class TEXT NOT NULL DEFAULT 'fx',
    aliases JSONB NOT NULL DEFAULT '[]'::jsonb,
    max_spread NUMERIC(18, 6) NOT NULL,
    entry_tolerance NUMERIC(18, 6) NOT NULL,
    max_wait_deviation NUMERIC(18, 6) NOT NULL,
    digits INTEGER NOT NULL,
    point NUMERIC(18, 8) NOT NULL DEFAULT 0.00001,
    tick_size NUMERIC(18, 8) NOT NULL,
    tick_value NUMERIC(18, 6) NOT NULL,
    volume_min NUMERIC(18, 4) NOT NULL DEFAULT 0.01,
    volume_max NUMERIC(18, 4) NOT NULL DEFAULT 100.0,
    volume_step NUMERIC(18, 4) NOT NULL DEFAULT 0.01,
    stops_level INTEGER NOT NULL DEFAULT 0,
    filling_mode INTEGER NOT NULL DEFAULT 0,
    broker_override BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE telegram_messages (
    id BIGSERIAL PRIMARY KEY,
    provider_id TEXT NOT NULL REFERENCES providers(id),
    telegram_chat_id TEXT NOT NULL,
    telegram_message_id BIGINT NOT NULL,
    raw_text TEXT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    edited_at TIMESTAMPTZ,
    reply_to_message_id BIGINT,
    UNIQUE (telegram_chat_id, telegram_message_id)
);

CREATE TABLE normalized_signals (
    id BIGSERIAL PRIMARY KEY,
    provider_id TEXT NOT NULL REFERENCES providers(id),
    telegram_message_row_id BIGINT REFERENCES telegram_messages(id) ON DELETE SET NULL,
    telegram_chat_id TEXT,
    telegram_message_id BIGINT,
    signal_fingerprint TEXT NOT NULL,
    canonical_symbol TEXT,
    broker_symbol TEXT,
    direction TEXT CHECK (direction IN ('BUY', 'SELL')),
    entry_type TEXT CHECK (entry_type IN ('MARKET', 'ZONE')),
    entry_low NUMERIC(18, 5),
    entry_high NUMERIC(18, 5),
    stop_loss NUMERIC(18, 5),
    take_profits JSONB NOT NULL DEFAULT '[]'::jsonb,
    parser_confidence NUMERIC(5, 4) NOT NULL,
    status TEXT NOT NULL,
    raw_text TEXT NOT NULL DEFAULT '',
    rejection_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE trade_decisions (
    id BIGSERIAL PRIMARY KEY,
    signal_id BIGINT NOT NULL REFERENCES normalized_signals(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (action IN ('ENTER', 'WAIT', 'SKIP', 'MANAGE')),
    reason TEXT NOT NULL,
    executable_price NUMERIC(18, 5),
    effective_rr NUMERIC(12, 5),
    spread NUMERIC(18, 5),
    requested_risk_amount NUMERIC(18, 2),
    calculated_volume NUMERIC(18, 4),
    notes JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE mt5_positions (
    id BIGSERIAL PRIMARY KEY,
    signal_id BIGINT REFERENCES normalized_signals(id) ON DELETE SET NULL,
    provider_id TEXT NOT NULL DEFAULT '',
    mt5_ticket BIGINT NOT NULL UNIQUE,
    mode TEXT NOT NULL DEFAULT 'SIMULATION' CHECK (mode IN ('SIMULATION', 'DEMO', 'LIVE')),
    canonical_symbol TEXT NOT NULL,
    broker_symbol TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('BUY', 'SELL')),
    initial_volume NUMERIC(18, 4) NOT NULL,
    remaining_volume NUMERIC(18, 4) NOT NULL,
    open_price NUMERIC(18, 5) NOT NULL,
    current_price NUMERIC(18, 5) NOT NULL DEFAULT 0.0,
    stop_loss NUMERIC(18, 5) NOT NULL,
    take_profits JSONB NOT NULL DEFAULT '[]'::jsonb,
    tp_plan JSONB NOT NULL DEFAULT '[]'::jsonb,
    tp_hits JSONB NOT NULL DEFAULT '[]'::jsonb,
    breakeven_moved BOOLEAN NOT NULL DEFAULT FALSE,
    realized_pnl NUMERIC(18, 2) NOT NULL DEFAULT 0.0,
    unrealized_pnl NUMERIC(18, 2) NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL,
    opened_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at TIMESTAMPTZ
);

CREATE TABLE position_events (
    id BIGSERIAL PRIMARY KEY,
    position_id BIGINT REFERENCES mt5_positions(id) ON DELETE SET NULL,
    signal_id BIGINT REFERENCES normalized_signals(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE equity_snapshots (
    id BIGSERIAL PRIMARY KEY,
    balance NUMERIC(18, 2) NOT NULL,
    equity NUMERIC(18, 2) NOT NULL,
    peak_equity NUMERIC(18, 2) NOT NULL,
    daily_realized_pnl NUMERIC(18, 2) NOT NULL DEFAULT 0.0,
    floating_pnl NUMERIC(18, 2) NOT NULL DEFAULT 0.0,
    open_risk_percent NUMERIC(8, 4) NOT NULL DEFAULT 0.0,
    open_positions INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'SIMULATION' CHECK (mode IN ('SIMULATION', 'DEMO', 'LIVE')),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE dedupe_cache (
    fingerprint TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL DEFAULT '',
    seen_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE audit_logs (
    id BIGSERIAL PRIMARY KEY,
    level TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_messages_provider_received ON telegram_messages(provider_id, received_at DESC);
CREATE INDEX idx_signals_status ON normalized_signals(status);
CREATE INDEX idx_signals_provider_received ON normalized_signals(provider_id, received_at DESC);
CREATE INDEX idx_signals_chat_msg ON normalized_signals(telegram_chat_id, telegram_message_id);
CREATE INDEX idx_signals_fingerprint ON normalized_signals(provider_id, signal_fingerprint);
CREATE INDEX idx_decisions_signal ON trade_decisions(signal_id);
CREATE INDEX idx_positions_status ON mt5_positions(status);
CREATE INDEX idx_positions_signal ON mt5_positions(signal_id);
CREATE INDEX idx_positions_provider ON mt5_positions(provider_id, opened_at DESC);
CREATE INDEX idx_position_events_position ON position_events(position_id, created_at DESC);
CREATE INDEX idx_equity_snapshots_recorded ON equity_snapshots(recorded_at DESC);
CREATE INDEX idx_dedupe_seen_at ON dedupe_cache(seen_at);
CREATE INDEX idx_audit_logs_created ON audit_logs(created_at DESC);
