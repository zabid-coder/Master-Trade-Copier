from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import HubSettings
from .models import (
    DecisionAction,
    Direction,
    HubMode,
    NormalizedSignal,
    PositionRecord,
    PositionStatus,
    ProviderProfile,
    SignalStatus,
    SymbolSpec,
    TradeDecision,
)
from .symbols import SymbolMapper
from .validation import ValidationResult

_DEFAULT_PAPER_ACCOUNT: dict[str, float] = {
    "balance": 10000.0,
    "equity": 10000.0,
    "peak_equity": 10000.0,
    "daily_starting_equity": 10000.0,
    "daily_realized_pnl": 0.0,
}

_DEFAULT_PROVIDER = ProviderProfile(
    id="gold-desk",
    name="Gold Desk (Default)",
    chat_ref="",
    enabled=True,
    risk_multiplier=1.0,
)

_DEFAULT_SIGNAL_STATUSES = frozenset(
    {
        SignalStatus.RECEIVED,
        SignalStatus.PARSED,
        SignalStatus.VALIDATED,
    }
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    chat_ref TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    risk_multiplier REAL NOT NULL DEFAULT 1.0,
    allowed_symbols_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS symbol_mappings (
    canonical_symbol TEXT PRIMARY KEY,
    broker_symbol TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    asset_class TEXT NOT NULL DEFAULT 'fx',
    max_spread REAL NOT NULL,
    entry_tolerance REAL NOT NULL,
    max_wait_deviation REAL NOT NULL,
    digits INTEGER NOT NULL,
    tick_size REAL NOT NULL,
    tick_value REAL NOT NULL,
    volume_min REAL NOT NULL DEFAULT 0.01,
    volume_max REAL NOT NULL DEFAULT 100.0,
    volume_step REAL NOT NULL DEFAULT 0.01,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    point REAL NOT NULL DEFAULT 0.00001,
    stops_level INTEGER NOT NULL DEFAULT 0,
    filling_mode INTEGER NOT NULL DEFAULT 0,
    broker_override INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id TEXT NOT NULL,
    telegram_chat_id TEXT,
    telegram_message_id INTEGER,
    fingerprint TEXT,
    canonical_symbol TEXT,
    broker_symbol TEXT,
    direction TEXT,
    entry_type TEXT,
    entry_low REAL,
    entry_high REAL,
    stop_loss REAL,
    take_profits_json TEXT NOT NULL DEFAULT '[]',
    parser_confidence REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL,
    raw_text TEXT NOT NULL DEFAULT '',
    rejection_reasons_json TEXT NOT NULL DEFAULT '[]',
    received_at TEXT NOT NULL,
    expires_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_id INTEGER NOT NULL REFERENCES signals(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    reason TEXT NOT NULL,
    executable_price REAL,
    effective_rr REAL,
    spread REAL,
    requested_risk_amount REAL,
    calculated_volume REAL,
    notes_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_id INTEGER REFERENCES signals(id) ON DELETE SET NULL,
    provider_id TEXT NOT NULL DEFAULT '',
    ticket INTEGER NOT NULL UNIQUE,
    mode TEXT NOT NULL,
    canonical_symbol TEXT NOT NULL,
    broker_symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    initial_volume REAL NOT NULL,
    remaining_volume REAL NOT NULL,
    open_price REAL NOT NULL,
    current_price REAL NOT NULL DEFAULT 0.0,
    stop_loss REAL NOT NULL,
    take_profits_json TEXT NOT NULL DEFAULT '[]',
    tp_plan_json TEXT NOT NULL DEFAULT '[]',
    tp_hits_json TEXT NOT NULL DEFAULT '[]',
    breakeven_moved INTEGER NOT NULL DEFAULT 0,
    realized_pnl REAL NOT NULL DEFAULT 0.0,
    unrealized_pnl REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    closed_at TEXT
);

CREATE TABLE IF NOT EXISTS position_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    position_id INTEGER REFERENCES positions(id) ON DELETE SET NULL,
    signal_id INTEGER REFERENCES signals(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS equity_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    balance REAL NOT NULL,
    equity REAL NOT NULL,
    peak_equity REAL NOT NULL,
    daily_realized_pnl REAL NOT NULL DEFAULT 0.0,
    floating_pnl REAL NOT NULL DEFAULT 0.0,
    open_risk_percent REAL NOT NULL DEFAULT 0.0,
    open_positions INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dedupe_cache (
    fingerprint TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL DEFAULT '',
    seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_signals_status ON signals(status);
CREATE INDEX IF NOT EXISTS idx_signals_provider_received ON signals(provider_id, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_signals_chat_msg ON signals(telegram_chat_id, telegram_message_id);
CREATE INDEX IF NOT EXISTS idx_decisions_signal ON decisions(signal_id);
CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status);
CREATE INDEX IF NOT EXISTS idx_positions_signal ON positions(signal_id);
CREATE INDEX IF NOT EXISTS idx_positions_provider ON positions(provider_id, opened_at DESC);
CREATE INDEX IF NOT EXISTS idx_position_events_position ON position_events(position_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_equity_snapshots_recorded ON equity_snapshots(recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_dedupe_seen_at ON dedupe_cache(seen_at);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC);
"""

_SIGNAL_SELECT = """
SELECT
    s.*,
    d.id AS decision_id,
    d.action AS decision_action,
    d.reason AS decision_reason,
    d.executable_price AS decision_executable_price,
    d.effective_rr AS decision_effective_rr,
    d.spread AS decision_spread,
    d.requested_risk_amount AS decision_requested_risk_amount,
    d.calculated_volume AS decision_calculated_volume,
    d.notes_json AS decision_notes_json,
    d.created_at AS decision_created_at
FROM signals s
LEFT JOIN decisions d
    ON d.id = (SELECT MAX(d2.id) FROM decisions d2 WHERE d2.signal_id = s.id)
"""


def _to_utc_iso(dt: datetime | None = None) -> str:
    value = dt or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def _normalize_iso(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00") if value.endswith("Z") else value)
    return _to_utc_iso(parsed)


def _from_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00") if value.endswith("Z") else value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _json_loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    return json.loads(raw)


def _normalize_chat_ref(value: int | str | None) -> str:
    if value is None:
        return ""
    text = str(value).strip().lower()
    if text.startswith("@"):
        text = text[1:].strip()
    return text


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value:
        stripped = value.lstrip(" ")
        if value[0] in ("=", "+", "-", "@", "\t", "\r") or (
            stripped and stripped[0] in ("=", "+", "-", "@", "\t", "\r")
        ):
            return "'" + value
    return value


def _resolve_signal_status(signal: NormalizedSignal, decision: TradeDecision) -> SignalStatus:
    if signal.status not in _DEFAULT_SIGNAL_STATUSES:
        return signal.status
    if decision.action == DecisionAction.WAIT:
        return SignalStatus.WAITING_ENTRY
    if decision.action == DecisionAction.ENTER:
        return SignalStatus.EXECUTABLE
    if decision.action == DecisionAction.SKIP:
        return SignalStatus.REJECTED
    return signal.status


def _row_to_provider(row: sqlite3.Row) -> ProviderProfile:
    allowed = tuple(str(item) for item in _json_loads(row["allowed_symbols_json"], []))
    return ProviderProfile(
        id=str(row["id"]),
        name=str(row["name"]),
        chat_ref=str(row["chat_ref"]),
        enabled=bool(row["enabled"]),
        risk_multiplier=float(row["risk_multiplier"]),
        allowed_symbols=allowed,
        created_at=str(row["created_at"]),
    )


def _row_to_symbol(row: sqlite3.Row) -> SymbolSpec:
    canonical = str(row["canonical_symbol"])
    aliases_raw = _json_loads(row["aliases_json"], [])
    aliases = tuple(str(item) for item in aliases_raw) if aliases_raw else (canonical,)
    return SymbolSpec(
        canonical_symbol=canonical,
        broker_symbol=str(row["broker_symbol"]),
        aliases=aliases,
        asset_class=str(row["asset_class"]),
        enabled=bool(row["enabled"]),
        max_spread=float(row["max_spread"]),
        entry_tolerance=float(row["entry_tolerance"]),
        max_wait_deviation=float(row["max_wait_deviation"]),
        digits=int(row["digits"]),
        point=float(row["point"]),
        tick_size=float(row["tick_size"]),
        tick_value=float(row["tick_value"]),
        volume_min=float(row["volume_min"]),
        volume_max=float(row["volume_max"]),
        volume_step=float(row["volume_step"]),
        stops_level=int(row["stops_level"]),
        filling_mode=int(row["filling_mode"]),
    )


def _row_to_signal_dict(row: sqlite3.Row) -> dict[str, Any]:
    notes = _json_loads(row["decision_notes_json"], [])
    has_decision = row["decision_id"] is not None
    decision = (
        {
            "id": int(row["decision_id"]),
            "action": row["decision_action"],
            "reason": row["decision_reason"],
            "executable_price": row["decision_executable_price"],
            "effective_rr": row["decision_effective_rr"],
            "spread": row["decision_spread"],
            "requested_risk_amount": row["decision_requested_risk_amount"],
            "calculated_volume": row["decision_calculated_volume"],
            "notes": notes,
            "created_at": row["decision_created_at"],
        }
        if has_decision
        else None
    )
    return {
        "id": int(row["id"]),
        "provider_id": str(row["provider_id"]),
        "telegram_chat_id": row["telegram_chat_id"],
        "telegram_message_id": row["telegram_message_id"],
        "fingerprint": row["fingerprint"],
        "canonical_symbol": row["canonical_symbol"],
        "broker_symbol": row["broker_symbol"],
        "direction": row["direction"],
        "entry_type": row["entry_type"],
        "entry_low": row["entry_low"],
        "entry_high": row["entry_high"],
        "stop_loss": row["stop_loss"],
        "take_profits": _json_loads(row["take_profits_json"], []),
        "parser_confidence": float(row["parser_confidence"]),
        "status": str(row["status"]),
        "raw_text": str(row["raw_text"]),
        "rejection_reasons": _json_loads(row["rejection_reasons_json"], []),
        "received_at": str(row["received_at"]),
        "expires_at": row["expires_at"],
        "updated_at": str(row["updated_at"]),
        "action": row["decision_action"],
        "reason": row["decision_reason"],
        "executable_price": row["decision_executable_price"],
        "effective_rr": row["decision_effective_rr"],
        "spread": row["decision_spread"],
        "requested_risk_amount": row["decision_requested_risk_amount"],
        "calculated_volume": row["decision_calculated_volume"],
        "notes": notes,
        "decision": decision,
    }


def _row_to_position(row: sqlite3.Row) -> PositionRecord:
    opened_at = _from_iso(row["opened_at"]) or datetime.now(timezone.utc)
    return PositionRecord(
        id=int(row["id"]),
        signal_id=int(row["signal_id"]) if row["signal_id"] is not None else None,
        provider_id=str(row["provider_id"]),
        ticket=int(row["ticket"]),
        mode=HubMode(str(row["mode"])),
        canonical_symbol=str(row["canonical_symbol"]),
        broker_symbol=str(row["broker_symbol"]),
        direction=Direction(str(row["direction"])),
        initial_volume=float(row["initial_volume"]),
        remaining_volume=float(row["remaining_volume"]),
        open_price=float(row["open_price"]),
        current_price=float(row["current_price"]),
        stop_loss=float(row["stop_loss"]),
        take_profits=tuple(float(tp) for tp in _json_loads(row["take_profits_json"], [])),
        tp_plan=tuple(_json_loads(row["tp_plan_json"], [])),
        tp_hits=tuple(int(idx) for idx in _json_loads(row["tp_hits_json"], [])),
        breakeven_moved=bool(row["breakeven_moved"]),
        realized_pnl=float(row["realized_pnl"]),
        unrealized_pnl=float(row["unrealized_pnl"]),
        status=PositionStatus(str(row["status"])),
        opened_at=opened_at,
        closed_at=_from_iso(row["closed_at"]),
    )


def _row_to_equity_snapshot(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "balance": float(row["balance"]),
        "equity": float(row["equity"]),
        "peak_equity": float(row["peak_equity"]),
        "daily_realized_pnl": float(row["daily_realized_pnl"]),
        "floating_pnl": float(row["floating_pnl"]),
        "open_risk_percent": float(row["open_risk_percent"]),
        "open_positions": int(row["open_positions"]),
        "mode": str(row["mode"]),
        "recorded_at": str(row["recorded_at"]),
    }


class Storage:
    """Thread-safe SQLite WAL persistence layer for Master Trade Copier v2.0.0."""

    def __init__(self, db_path: Path | str) -> None:
        raw_path = str(db_path)
        self.db_path = Path(raw_path)
        if raw_path != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(raw_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.executescript(_SCHEMA_SQL)
            self._seed_defaults()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _seed_defaults(self) -> None:
        now = _to_utc_iso()
        self._conn.execute(
            "INSERT OR IGNORE INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?)",
            ("hub_settings", json.dumps(HubSettings().to_dict()), now),
        )
        self._conn.execute(
            "INSERT OR IGNORE INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?)",
            ("paper_account", json.dumps(_DEFAULT_PAPER_ACCOUNT), now),
        )

        provider_count = self._conn.execute("SELECT COUNT(*) FROM providers").fetchone()[0]
        if provider_count == 0:
            self._conn.execute(
                """
                INSERT INTO providers (id, name, chat_ref, enabled, risk_multiplier, allowed_symbols_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _DEFAULT_PROVIDER.id,
                    _DEFAULT_PROVIDER.name,
                    _DEFAULT_PROVIDER.chat_ref,
                    int(_DEFAULT_PROVIDER.enabled),
                    _DEFAULT_PROVIDER.risk_multiplier,
                    json.dumps(list(_DEFAULT_PROVIDER.allowed_symbols)),
                    now,
                ),
            )

        symbol_count = self._conn.execute("SELECT COUNT(*) FROM symbol_mappings").fetchone()[0]
        if symbol_count == 0:
            for spec in SymbolMapper.default_catalog().values():
                self._insert_symbol_row(spec, broker_override=False)

        self._conn.commit()

    def _insert_symbol_row(self, spec: SymbolSpec, *, broker_override: bool) -> None:
        self._conn.execute(
            """
            INSERT INTO symbol_mappings (
                canonical_symbol, broker_symbol, enabled, asset_class,
                max_spread, entry_tolerance, max_wait_deviation,
                digits, tick_size, tick_value,
                volume_min, volume_max, volume_step,
                aliases_json, point, stops_level, filling_mode, broker_override
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(canonical_symbol) DO UPDATE SET
                broker_symbol = excluded.broker_symbol,
                enabled = excluded.enabled,
                asset_class = excluded.asset_class,
                max_spread = excluded.max_spread,
                entry_tolerance = excluded.entry_tolerance,
                max_wait_deviation = excluded.max_wait_deviation,
                digits = excluded.digits,
                tick_size = excluded.tick_size,
                tick_value = excluded.tick_value,
                volume_min = excluded.volume_min,
                volume_max = excluded.volume_max,
                volume_step = excluded.volume_step,
                aliases_json = excluded.aliases_json,
                point = excluded.point,
                stops_level = excluded.stops_level,
                filling_mode = excluded.filling_mode,
                broker_override = excluded.broker_override
            """,
            (
                spec.canonical_symbol,
                spec.broker_symbol,
                int(spec.enabled),
                spec.asset_class,
                spec.max_spread,
                spec.entry_tolerance,
                spec.max_wait_deviation,
                spec.digits,
                spec.tick_size,
                spec.tick_value,
                spec.volume_min,
                spec.volume_max,
                spec.volume_step,
                json.dumps(list(spec.aliases)),
                spec.point,
                spec.stops_level,
                spec.filling_mode,
                int(broker_override),
            ),
        )

    # ------------------------------------------------------------------
    # Settings & KV
    # ------------------------------------------------------------------
    def load_settings(self) -> HubSettings:
        data = self.get_setting_raw("hub_settings")
        if not isinstance(data, dict):
            return HubSettings()
        return HubSettings.from_dict(data)

    def save_settings(self, settings: HubSettings) -> None:
        self.set_setting_raw("hub_settings", settings.to_dict())

    def get_setting_raw(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return default
            return json.loads(row["value_json"])

    def set_setting_raw(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO app_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value), _to_utc_iso()),
            )
            self._conn.commit()

    def delete_setting_raw(self, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))
            self._conn.commit()

    # ------------------------------------------------------------------
    # Providers
    # ------------------------------------------------------------------
    def list_providers(self) -> list[ProviderProfile]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM providers ORDER BY created_at ASC, id ASC"
            ).fetchall()
            return [_row_to_provider(row) for row in rows]

    def get_provider(self, provider_id: str) -> ProviderProfile | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM providers WHERE id = ?",
                (provider_id,),
            ).fetchone()
            return _row_to_provider(row) if row is not None else None

    def find_provider_by_chat_ref(self, chat_ref: int | str | None) -> ProviderProfile | None:
        target = _normalize_chat_ref(chat_ref)
        if not target:
            return None
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM providers WHERE chat_ref != '' ORDER BY created_at ASC, id ASC"
            ).fetchall()
            for row in rows:
                if _normalize_chat_ref(row["chat_ref"]) == target:
                    return _row_to_provider(row)
            return None

    def upsert_provider(self, provider: ProviderProfile) -> ProviderProfile:
        with self._lock:
            existing = self._conn.execute(
                "SELECT created_at FROM providers WHERE id = ?",
                (provider.id,),
            ).fetchone()
            created_at = (
                str(existing["created_at"])
                if existing is not None
                else (provider.created_at or _to_utc_iso())
            )
            persisted = replace(provider, created_at=created_at)
            self._conn.execute(
                """
                INSERT INTO providers (id, name, chat_ref, enabled, risk_multiplier, allowed_symbols_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    chat_ref = excluded.chat_ref,
                    enabled = excluded.enabled,
                    risk_multiplier = excluded.risk_multiplier,
                    allowed_symbols_json = excluded.allowed_symbols_json
                """,
                (
                    persisted.id,
                    persisted.name,
                    persisted.chat_ref,
                    int(persisted.enabled),
                    persisted.risk_multiplier,
                    json.dumps(list(persisted.allowed_symbols)),
                    persisted.created_at,
                ),
            )
            self._conn.commit()
            return persisted

    def delete_provider(self, provider_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM providers WHERE id = ?", (provider_id,))
            self._conn.commit()
            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Symbols & Broker Mapping
    # ------------------------------------------------------------------
    def list_symbols(self) -> list[SymbolSpec]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM symbol_mappings ORDER BY rowid ASC"
            ).fetchall()
            return [_row_to_symbol(row) for row in rows]

    def get_symbol(self, canonical_symbol: str) -> SymbolSpec | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM symbol_mappings WHERE canonical_symbol = ?",
                (canonical_symbol.upper().strip(),),
            ).fetchone()
            return _row_to_symbol(row) if row is not None else None

    def upsert_symbol(self, spec: SymbolSpec) -> SymbolSpec:
        with self._lock:
            suffix = self.load_settings().broker_suffix.strip()
            expected = f"{spec.canonical_symbol}{suffix}" if suffix else spec.canonical_symbol
            broker_override = spec.broker_symbol != expected
            self._insert_symbol_row(spec, broker_override=broker_override)
            self._conn.commit()
            return spec

    def apply_broker_suffix(self, suffix: str) -> list[SymbolSpec]:
        cleaned = suffix.strip()
        with self._lock:
            settings = self.load_settings()
            updated_settings = replace(settings, broker_suffix=cleaned)
            now = _to_utc_iso()
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute(
                    """
                    INSERT INTO app_settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    ("hub_settings", json.dumps(updated_settings.to_dict()), now),
                )
                self._conn.execute(
                    "UPDATE symbol_mappings SET broker_symbol = canonical_symbol || ? WHERE broker_override = 0",
                    (cleaned,),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            return self.list_symbols()

    def build_symbol_mapper(self) -> SymbolMapper:
        with self._lock:
            suffix = self.load_settings().broker_suffix.strip()
            rows = self._conn.execute(
                "SELECT * FROM symbol_mappings ORDER BY rowid ASC"
            ).fetchall()
            specs = {str(row["canonical_symbol"]): _row_to_symbol(row) for row in rows}
            mapper = SymbolMapper(specs=specs, broker_suffix=suffix)
            for row in rows:
                if bool(row["broker_override"]):
                    mapper.set_symbol_override(str(row["canonical_symbol"]), str(row["broker_symbol"]))
            return mapper

    # ------------------------------------------------------------------
    # Signals & Decisions
    # ------------------------------------------------------------------
    def record_analysis(
        self,
        signal: NormalizedSignal,
        validation: ValidationResult,
        decision: TradeDecision,
        expires_at: datetime | None = None,
        *,
        spread: float | None = None,
    ) -> int:
        with self._lock:
            now = _to_utc_iso()
            broker_symbol: str | None = None
            if signal.symbol:
                row = self._conn.execute(
                    "SELECT broker_symbol FROM symbol_mappings WHERE canonical_symbol = ?",
                    (signal.symbol.upper().strip(),),
                ).fetchone()
                broker_symbol = str(row["broker_symbol"]) if row is not None else signal.symbol

            status = _resolve_signal_status(signal, decision)
            entry_type = signal.entry.type.value if signal.entry is not None else None
            entry_low = signal.entry.low if signal.entry is not None else None
            entry_high = signal.entry.high if signal.entry is not None else None
            chat_id = str(signal.telegram_chat_id) if signal.telegram_chat_id is not None else None

            sig_cursor = self._conn.execute(
                """
                INSERT INTO signals (
                    provider_id, telegram_chat_id, telegram_message_id, fingerprint,
                    canonical_symbol, broker_symbol, direction, entry_type,
                    entry_low, entry_high, stop_loss, take_profits_json,
                    parser_confidence, status, raw_text, rejection_reasons_json,
                    received_at, expires_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    signal.provider_id,
                    chat_id,
                    signal.telegram_message_id,
                    signal.fingerprint(),
                    signal.symbol,
                    broker_symbol,
                    signal.direction.value if signal.direction is not None else None,
                    entry_type,
                    entry_low,
                    entry_high,
                    signal.stop_loss,
                    json.dumps(list(signal.take_profits)),
                    signal.parser_confidence,
                    status.value,
                    signal.raw_text,
                    json.dumps(list(validation.reasons)),
                    _to_utc_iso(signal.received_at),
                    _to_utc_iso(expires_at) if expires_at is not None else None,
                    now,
                ),
            )
            signal_id = int(sig_cursor.lastrowid)

            vol_plan = decision.volume_plan
            self._conn.execute(
                """
                INSERT INTO decisions (
                    signal_id, action, reason, executable_price, effective_rr,
                    spread, requested_risk_amount, calculated_volume, notes_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    signal_id,
                    decision.action.value,
                    decision.reason.value,
                    decision.executable_price,
                    decision.effective_rr,
                    spread,
                    vol_plan.requested_risk_amount if vol_plan is not None else None,
                    vol_plan.volume if vol_plan is not None else None,
                    json.dumps(list(decision.notes)),
                    now,
                ),
            )
            self._conn.commit()
            return signal_id

    def get_signal(self, signal_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                f"{_SIGNAL_SELECT} WHERE s.id = ?",
                (signal_id,),
            ).fetchone()
            return _row_to_signal_dict(row) if row is not None else None

    def list_signals(
        self,
        limit: int = 100,
        action: str | None = None,
        provider_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if action:
            clauses.append("UPPER(d.action) = ?")
            params.append(action.upper().strip())
        if provider_id:
            clauses.append("s.provider_id = ?")
            params.append(provider_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(
                f"{_SIGNAL_SELECT} {where_sql} ORDER BY s.id DESC LIMIT ?",
                params,
            ).fetchall()
            return [_row_to_signal_dict(row) for row in rows]

    def list_waiting_signals(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                f"{_SIGNAL_SELECT} WHERE s.status = ? ORDER BY s.id ASC",
                (SignalStatus.WAITING_ENTRY.value,),
            ).fetchall()
            return [_row_to_signal_dict(row) for row in rows]

    def update_signal_status(self, signal_id: int, status: SignalStatus | str) -> bool:
        status_value = status.value if isinstance(status, SignalStatus) else str(status)
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE signals SET status = ?, updated_at = ? WHERE id = ?",
                (status_value, _to_utc_iso(), signal_id),
            )
            self._conn.commit()
            return cursor.rowcount > 0

    def export_signals_csv(self, limit: int = 1000) -> str:
        rows = self.list_signals(limit=limit)
        buf = io.StringIO(newline="")
        writer = csv.writer(buf)
        writer.writerow(
            [
                "id",
                "received_at",
                "provider_id",
                "canonical_symbol",
                "broker_symbol",
                "direction",
                "entry_type",
                "entry_low",
                "entry_high",
                "stop_loss",
                "take_profits",
                "parser_confidence",
                "status",
                "action",
                "reason",
                "executable_price",
                "effective_rr",
                "spread",
                "requested_risk_amount",
                "calculated_volume",
                "rejection_reasons",
                "expires_at",
                "fingerprint",
                "raw_text",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["id"],
                    row["received_at"],
                    _csv_safe(row["provider_id"]),
                    _csv_safe(row["canonical_symbol"]),
                    _csv_safe(row["broker_symbol"]),
                    _csv_safe(row["direction"]),
                    _csv_safe(row["entry_type"]),
                    row["entry_low"],
                    row["entry_high"],
                    row["stop_loss"],
                    ",".join(str(tp) for tp in row["take_profits"]),
                    row["parser_confidence"],
                    _csv_safe(row["status"]),
                    _csv_safe(row["action"]),
                    _csv_safe(row["reason"]),
                    row["executable_price"],
                    row["effective_rr"],
                    row["spread"],
                    row["requested_risk_amount"],
                    row["calculated_volume"],
                    _csv_safe(",".join(str(r) for r in row["rejection_reasons"])),
                    row["expires_at"],
                    _csv_safe(row["fingerprint"]),
                    _csv_safe(row["raw_text"]),
                ]
            )
        return buf.getvalue()

    # ------------------------------------------------------------------
    # Positions & Events
    # ------------------------------------------------------------------
    def create_position(self, pos: PositionRecord) -> PositionRecord:
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO positions (
                    signal_id, provider_id, ticket, mode, canonical_symbol, broker_symbol,
                    direction, initial_volume, remaining_volume, open_price, current_price,
                    stop_loss, take_profits_json, tp_plan_json, tp_hits_json,
                    breakeven_moved, realized_pnl, unrealized_pnl, status, opened_at, closed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pos.signal_id,
                    pos.provider_id,
                    pos.ticket,
                    pos.mode.value,
                    pos.canonical_symbol,
                    pos.broker_symbol,
                    pos.direction.value,
                    pos.initial_volume,
                    pos.remaining_volume,
                    pos.open_price,
                    pos.current_price,
                    pos.stop_loss,
                    json.dumps(list(pos.take_profits)),
                    json.dumps(list(pos.tp_plan)),
                    json.dumps(list(pos.tp_hits)),
                    int(pos.breakeven_moved),
                    pos.realized_pnl,
                    pos.unrealized_pnl,
                    pos.status.value,
                    _to_utc_iso(pos.opened_at),
                    _to_utc_iso(pos.closed_at) if pos.closed_at is not None else None,
                ),
            )
            self._conn.commit()
            return replace(pos, id=int(cursor.lastrowid))

    def update_position(self, pos: PositionRecord) -> PositionRecord:
        with self._lock:
            values = (
                pos.signal_id,
                pos.provider_id,
                pos.ticket,
                pos.mode.value,
                pos.canonical_symbol,
                pos.broker_symbol,
                pos.direction.value,
                pos.initial_volume,
                pos.remaining_volume,
                pos.open_price,
                pos.current_price,
                pos.stop_loss,
                json.dumps(list(pos.take_profits)),
                json.dumps(list(pos.tp_plan)),
                json.dumps(list(pos.tp_hits)),
                int(pos.breakeven_moved),
                pos.realized_pnl,
                pos.unrealized_pnl,
                pos.status.value,
                _to_utc_iso(pos.opened_at),
                _to_utc_iso(pos.closed_at) if pos.closed_at is not None else None,
            )
            if pos.id is not None and pos.id > 0:
                cursor = self._conn.execute(
                    """
                    UPDATE positions SET
                        signal_id = ?, provider_id = ?, ticket = ?, mode = ?,
                        canonical_symbol = ?, broker_symbol = ?, direction = ?,
                        initial_volume = ?, remaining_volume = ?, open_price = ?,
                        current_price = ?, stop_loss = ?, take_profits_json = ?,
                        tp_plan_json = ?, tp_hits_json = ?, breakeven_moved = ?,
                        realized_pnl = ?, unrealized_pnl = ?, status = ?,
                        opened_at = ?, closed_at = ?
                    WHERE id = ?
                    """,
                    (*values, pos.id),
                )
                resolved_id = pos.id
            else:
                cursor = self._conn.execute(
                    """
                    UPDATE positions SET
                        signal_id = ?, provider_id = ?, ticket = ?, mode = ?,
                        canonical_symbol = ?, broker_symbol = ?, direction = ?,
                        initial_volume = ?, remaining_volume = ?, open_price = ?,
                        current_price = ?, stop_loss = ?, take_profits_json = ?,
                        tp_plan_json = ?, tp_hits_json = ?, breakeven_moved = ?,
                        realized_pnl = ?, unrealized_pnl = ?, status = ?,
                        opened_at = ?, closed_at = ?
                    WHERE ticket = ?
                    """,
                    (*values, pos.ticket),
                )
                row = self._conn.execute(
                    "SELECT id FROM positions WHERE ticket = ?",
                    (pos.ticket,),
                ).fetchone()
                resolved_id = int(row["id"]) if row is not None else pos.id

            if cursor.rowcount == 0:
                raise LookupError(f"Position not found (id={pos.id}, ticket={pos.ticket})")
            self._conn.commit()
            return replace(pos, id=resolved_id)

    def get_position(self, position_id: int) -> PositionRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM positions WHERE id = ?",
                (position_id,),
            ).fetchone()
            return _row_to_position(row) if row is not None else None

    def get_position_by_ticket(self, ticket: int) -> PositionRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM positions WHERE ticket = ?",
                (ticket,),
            ).fetchone()
            return _row_to_position(row) if row is not None else None

    def list_positions(
        self,
        status: PositionStatus | str | None = None,
        open_only: bool = False,
    ) -> list[PositionRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if open_only:
            clauses.append("status != ?")
            params.append(PositionStatus.CLOSED.value)
        if status is not None:
            status_val = status.value if isinstance(status, PositionStatus) else str(status)
            clauses.append("status = ?")
            params.append(status_val)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM positions {where_sql} ORDER BY id DESC",
                params,
            ).fetchall()
            return [_row_to_position(row) for row in rows]

    def find_position_by_telegram_msg(
        self,
        chat_id: int | str | None,
        msg_id: int | None,
    ) -> list[PositionRecord]:
        if chat_id is None or msg_id is None:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT p.* FROM positions p
                JOIN signals s ON p.signal_id = s.id
                WHERE s.telegram_chat_id = ? AND s.telegram_message_id = ?
                ORDER BY p.id DESC
                """,
                (str(chat_id), int(msg_id)),
            ).fetchall()
            return [_row_to_position(row) for row in rows]

    def find_latest_open_position(
        self,
        provider_id: str,
        symbol: str | None = None,
    ) -> PositionRecord | None:
        clauses = ["provider_id = ?", "status != ?"]
        params: list[Any] = [provider_id, PositionStatus.CLOSED.value]
        if symbol:
            clauses.append("canonical_symbol = ?")
            params.append(symbol.upper().strip())
        with self._lock:
            row = self._conn.execute(
                f"SELECT * FROM positions WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT 1",
                params,
            ).fetchone()
            return _row_to_position(row) if row is not None else None

    def record_position_event(
        self,
        position_id: int | None,
        signal_id: int | None,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> int:
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO position_events (position_id, signal_id, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (position_id, signal_id, event_type, json.dumps(payload or {}), _to_utc_iso()),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def list_position_events(
        self,
        position_id: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if position_id is not None:
                rows = self._conn.execute(
                    "SELECT * FROM position_events WHERE position_id = ? ORDER BY id DESC LIMIT ?",
                    (position_id, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM position_events ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [
                {
                    "id": int(row["id"]),
                    "position_id": row["position_id"],
                    "signal_id": row["signal_id"],
                    "event_type": str(row["event_type"]),
                    "payload": _json_loads(row["payload_json"], {}),
                    "created_at": str(row["created_at"]),
                }
                for row in rows
            ]

    # ------------------------------------------------------------------
    # Equity Snapshots & Analytics
    # ------------------------------------------------------------------
    def record_equity_snapshot(
        self,
        balance: float,
        equity: float,
        peak_equity: float,
        daily_realized_pnl: float,
        floating_pnl: float,
        open_risk_percent: float,
        open_positions: int,
        mode: HubMode | str,
    ) -> int:
        mode_value = mode.value if isinstance(mode, HubMode) else str(mode)
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO equity_snapshots (
                    balance, equity, peak_equity, daily_realized_pnl,
                    floating_pnl, open_risk_percent, open_positions, mode, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    float(balance),
                    float(equity),
                    float(peak_equity),
                    float(daily_realized_pnl),
                    float(floating_pnl),
                    float(open_risk_percent),
                    int(open_positions),
                    mode_value,
                    _to_utc_iso(),
                ),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def list_equity_snapshots(self, limit: int = 120) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM equity_snapshots ORDER BY id DESC LIMIT ?
                ) ORDER BY id ASC
                """,
                (int(limit),),
            ).fetchall()
            return [_row_to_equity_snapshot(row) for row in rows]

    def compute_analytics(self) -> dict[str, Any]:
        with self._lock:
            total_signals = int(
                self._conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
            )
            providers = {
                str(row["id"]): str(row["name"])
                for row in self._conn.execute("SELECT id, name FROM providers").fetchall()
            }
            signal_counts = {
                str(row["provider_id"]): int(row["cnt"])
                for row in self._conn.execute(
                    "SELECT provider_id, COUNT(*) AS cnt FROM signals GROUP BY provider_id"
                ).fetchall()
            }
            positions = self._conn.execute(
                "SELECT provider_id, status, realized_pnl FROM positions"
            ).fetchall()

            closed_trades = 0
            open_trades = 0
            wins = 0
            losses = 0
            gross_profit = 0.0
            gross_loss = 0.0
            net_realized_pnl = 0.0

            stats_map: dict[str, dict[str, Any]] = {}

            def _ensure_bucket(pid: str) -> dict[str, Any]:
                bucket = stats_map.get(pid)
                if bucket is None:
                    bucket = {
                        "provider_id": pid,
                        "name": providers.get(pid, pid),
                        "signals": signal_counts.get(pid, 0),
                        "closed_trades": 0,
                        "open_trades": 0,
                        "wins": 0,
                        "losses": 0,
                        "win_rate": 0.0,
                        "net_realized_pnl": 0.0,
                    }
                    stats_map[pid] = bucket
                return bucket

            for pid in (*providers.keys(), *signal_counts.keys()):
                _ensure_bucket(pid)

            for row in positions:
                pid = str(row["provider_id"])
                status = str(row["status"])
                pnl = float(row["realized_pnl"])
                bucket = _ensure_bucket(pid)

                if status == PositionStatus.CLOSED.value:
                    closed_trades += 1
                    net_realized_pnl += pnl
                    bucket["closed_trades"] += 1
                    bucket["net_realized_pnl"] += pnl
                    if pnl > 0:
                        wins += 1
                        gross_profit += pnl
                        bucket["wins"] += 1
                    elif pnl < 0:
                        losses += 1
                        gross_loss += abs(pnl)
                        bucket["losses"] += 1
                else:
                    open_trades += 1
                    bucket["open_trades"] += 1

            by_provider: list[dict[str, Any]] = []
            for bucket in stats_map.values():
                if bucket["closed_trades"] > 0:
                    bucket["win_rate"] = round(
                        bucket["wins"] / bucket["closed_trades"] * 100.0, 2
                    )
                bucket["net_realized_pnl"] = round(bucket["net_realized_pnl"], 2)
                by_provider.append(bucket)
            by_provider.sort(key=lambda item: (-item["net_realized_pnl"], item["provider_id"]))

            win_rate = round(wins / closed_trades * 100.0, 2) if closed_trades > 0 else 0.0
            expectancy = round(net_realized_pnl / closed_trades, 2) if closed_trades > 0 else 0.0
            if gross_loss > 0:
                profit_factor: float | None = round(gross_profit / gross_loss, 2)
            elif gross_profit > 0:
                profit_factor = None
            else:
                profit_factor = 0.0

            all_snaps = self._conn.execute(
                "SELECT equity, peak_equity FROM equity_snapshots ORDER BY id ASC"
            ).fetchall()
            running_peak = 0.0
            max_dd_pct = 0.0
            for snap in all_snaps:
                equity = float(snap["equity"])
                snap_peak = float(snap["peak_equity"])
                running_peak = max(running_peak, snap_peak, equity)
                if running_peak > 0:
                    dd_pct = (running_peak - equity) / running_peak * 100.0
                    if dd_pct > max_dd_pct:
                        max_dd_pct = dd_pct

            equity_curve = self.list_equity_snapshots(limit=120)

            return {
                "total_signals": total_signals,
                "closed_trades": closed_trades,
                "open_trades": open_trades,
                "wins": wins,
                "losses": losses,
                "win_rate": win_rate,
                "profit_factor": profit_factor,
                "expectancy": expectancy,
                "net_realized_pnl": round(net_realized_pnl, 2),
                "gross_profit": round(gross_profit, 2),
                "gross_loss": round(gross_loss, 2),
                "max_drawdown_percent": round(max_dd_pct, 2),
                "by_provider": by_provider,
                "equity_curve": equity_curve,
            }

    # ------------------------------------------------------------------
    # Persistent Dedupe Cache
    # ------------------------------------------------------------------
    def dedupe_is_seen(self, fingerprint: str, cutoff_iso: str) -> bool:
        normalized_cutoff = _normalize_iso(cutoff_iso)
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM dedupe_cache WHERE fingerprint = ? AND seen_at >= ?",
                (fingerprint, normalized_cutoff),
            ).fetchone()
            return row is not None

    def dedupe_remember(self, fingerprint: str, provider_id: str, seen_at_iso: str) -> None:
        normalized_seen = _normalize_iso(seen_at_iso)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO dedupe_cache (fingerprint, provider_id, seen_at)
                VALUES (?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    provider_id = excluded.provider_id,
                    seen_at = excluded.seen_at
                """,
                (fingerprint, provider_id, normalized_seen),
            )
            self._conn.commit()

    def dedupe_expire(self, cutoff_iso: str) -> int:
        normalized_cutoff = _normalize_iso(cutoff_iso)
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM dedupe_cache WHERE seen_at < ?",
                (normalized_cutoff,),
            )
            self._conn.commit()
            return cursor.rowcount

    def dedupe_check_and_remember(
        self,
        fingerprint: str,
        provider_id: str,
        now_iso: str,
        cutoff_iso: str,
    ) -> bool:
        normalized_now = _normalize_iso(now_iso)
        normalized_cutoff = _normalize_iso(cutoff_iso)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute(
                    "DELETE FROM dedupe_cache WHERE seen_at < ?",
                    (normalized_cutoff,),
                )
                row = self._conn.execute(
                    "SELECT 1 FROM dedupe_cache WHERE fingerprint = ? AND seen_at >= ?",
                    (fingerprint, normalized_cutoff),
                ).fetchone()
                if row is not None:
                    self._conn.commit()
                    return True
                self._conn.execute(
                    """
                    INSERT INTO dedupe_cache (fingerprint, provider_id, seen_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(fingerprint) DO UPDATE SET
                        provider_id = excluded.provider_id,
                        seen_at = excluded.seen_at
                    """,
                    (fingerprint, provider_id, normalized_now),
                )
                self._conn.commit()
                return False
            except Exception:
                self._conn.rollback()
                raise

    def dedupe_clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM dedupe_cache")
            self._conn.commit()

    # ------------------------------------------------------------------
    # Audit Logs
    # ------------------------------------------------------------------
    def add_audit(
        self,
        level: str,
        category: str,
        message: str,
        payload: dict[str, Any] | None = None,
    ) -> int:
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO audit_logs (level, category, message, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (level.upper(), category, message, json.dumps(payload or {}), _to_utc_iso()),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [
                {
                    "id": int(row["id"]),
                    "level": str(row["level"]),
                    "category": str(row["category"]),
                    "message": str(row["message"]),
                    "payload": _json_loads(row["payload_json"], {}),
                    "created_at": str(row["created_at"]),
                }
                for row in rows
            ]
