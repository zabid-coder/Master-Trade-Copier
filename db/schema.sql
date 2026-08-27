CREATE TABLE providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    risk_multiplier NUMERIC(8, 4) NOT NULL DEFAULT 1.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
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
    telegram_message_row_id BIGINT NOT NULL REFERENCES telegram_messages(id),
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
    rejection_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (provider_id, signal_fingerprint)
);

CREATE TABLE trade_decisions (
    id BIGSERIAL PRIMARY KEY,
    signal_id BIGINT NOT NULL REFERENCES normalized_signals(id),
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
    signal_id BIGINT NOT NULL REFERENCES normalized_signals(id),
    mt5_ticket BIGINT NOT NULL UNIQUE,
    broker_symbol TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('BUY', 'SELL')),
    volume NUMERIC(18, 4) NOT NULL,
    open_price NUMERIC(18, 5) NOT NULL,
    stop_loss NUMERIC(18, 5),
    take_profit NUMERIC(18, 5),
    status TEXT NOT NULL,
    opened_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at TIMESTAMPTZ
);

CREATE TABLE position_events (
    id BIGSERIAL PRIMARY KEY,
    position_id BIGINT REFERENCES mt5_positions(id),
    signal_id BIGINT REFERENCES normalized_signals(id),
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE risk_snapshots (
    id BIGSERIAL PRIMARY KEY,
    account_balance NUMERIC(18, 2) NOT NULL,
    account_equity NUMERIC(18, 2) NOT NULL,
    daily_realized_pnl NUMERIC(18, 2) NOT NULL,
    open_risk_percent NUMERIC(8, 4) NOT NULL,
    open_positions INTEGER NOT NULL,
    trading_state TEXT NOT NULL DEFAULT 'TRADING_ENABLED',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_messages_provider_received ON telegram_messages(provider_id, received_at DESC);
CREATE INDEX idx_signals_status ON normalized_signals(status);
CREATE INDEX idx_positions_signal ON mt5_positions(signal_id);
CREATE INDEX idx_position_events_position ON position_events(position_id, created_at DESC);

