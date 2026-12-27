from __future__ import annotations

import csv
import io
import sqlite3
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from trade_copier.config import HubSettings, RiskRules
from trade_copier.dedupe import DuplicateGuard, SQLiteDuplicateGuard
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
    SymbolSpec,
    TradeDecision,
    VolumePlan,
)
from trade_copier.storage import Storage
from trade_copier.validation import ValidationResult


def _make_signal(
    *,
    provider_id: str = "vip-gold",
    chat_id: int | str | None = -1001,
    msg_id: int | None = 42,
    symbol: str = "XAUUSD",
    direction: Direction = Direction.BUY,
    low: float = 3372.0,
    high: float = 3375.0,
    sl: float = 3365.0,
    tps: tuple[float, ...] = (3385.0, 3395.0),
    status: SignalStatus = SignalStatus.PARSED,
    raw_text: str = "BUY GOLD 3372-3375\nSL 3365\nTP 3385",
) -> NormalizedSignal:
    return NormalizedSignal(
        provider_id=provider_id,
        telegram_chat_id=chat_id,
        telegram_message_id=msg_id,
        raw_text=raw_text,
        symbol=symbol,
        direction=direction,
        entry=Entry.zone(low, high),
        stop_loss=sl,
        take_profits=tps,
        parser_confidence=0.99,
        status=status,
    )


def test_storage_persists_settings_providers_symbols_and_dedupe_across_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "mtc.db"
    store = Storage(db_path)

    settings = HubSettings(
        mode=HubMode.SIMULATION,
        broker_suffix=".raw",
        risk_rules=RiskRules(risk_per_trade_percent=1.25),
    )
    store.save_settings(settings)
    store.upsert_provider(
        ProviderProfile(
            id="vip-gold",
            name="VIP Gold",
            chat_ref="@vipgold",
            enabled=True,
            risk_multiplier=0.75,
        )
    )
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
            id=0,
            signal_id=None,
            provider_id="vip",
            ticket=1001,
            mode=HubMode.SIMULATION,
            canonical_symbol="XAUUSD",
            broker_symbol="XAUUSD",
            direction=Direction.BUY,
            initial_volume=0.10,
            remaining_volume=0.0,
            open_price=3374.0,
            current_price=3390.0,
            stop_loss=3374.0,
            take_profits=(3385.0, 3395.0),
            tp_plan=(0.05, 0.05),
            tp_hits=(0,),
            breakeven_moved=True,
            realized_pnl=160.0,
            unrealized_pnl=0.0,
            status=PositionStatus.CLOSED,
            opened_at=datetime.now(timezone.utc),
            closed_at=datetime.now(timezone.utc),
        )
    )
    assert p1.id > 0
    analytics = store.compute_analytics()
    assert analytics["closed_trades"] == 1
    assert analytics["win_rate"] == 100.0
    assert analytics["net_realized_pnl"] == 160.0
    store.close()


def test_storage_auto_seeds_defaults_and_enables_wal_and_fk(tmp_path: Path) -> None:
    db_path = tmp_path / "mtc.db"
    store = Storage(db_path)

    # Verify WAL & foreign_keys pragmas
    journal_mode = store._conn.execute("PRAGMA journal_mode;").fetchone()[0]
    fk_enabled = store._conn.execute("PRAGMA foreign_keys;").fetchone()[0]
    assert journal_mode.lower() == "wal"
    assert fk_enabled == 1

    # Verify 10 tables exist
    tables = {
        row[0]
        for row in store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
        ).fetchall()
    }
    assert {
        "app_settings",
        "providers",
        "symbol_mappings",
        "signals",
        "decisions",
        "positions",
        "position_events",
        "equity_snapshots",
        "dedupe_cache",
        "audit_logs",
    }.issubset(tables)

    # 15 default symbols seeded
    symbols = store.list_symbols()
    assert len(symbols) == 15
    assert symbols[0].canonical_symbol == "XAUUSD"

    # Default gold-desk provider seeded
    providers = store.list_providers()
    assert len(providers) == 1
    assert providers[0].id == "gold-desk"
    assert providers[0].name == "Gold Desk (Default)"
    assert providers[0].enabled is True
    assert providers[0].risk_multiplier == 1.0

    # Default hub_settings and paper_account seeded
    assert store.load_settings() == HubSettings()
    paper = store.get_setting_raw("paper_account")
    assert paper == {
        "balance": 10000.0,
        "equity": 10000.0,
        "peak_equity": 10000.0,
        "daily_starting_equity": 10000.0,
        "daily_realized_pnl": 0.0,
    }

    # Deleting default provider after adding another must NOT re-seed on reopen
    store.upsert_provider(ProviderProfile(id="other", name="Other", chat_ref="@other"))
    assert store.delete_provider("gold-desk") is True
    assert store.delete_provider("missing") is False
    store.close()

    reopened = Storage(db_path)
    assert [p.id for p in reopened.list_providers()] == ["other"]
    reopened.close()


def test_storage_kv_and_provider_crud(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    assert store.get_setting_raw("missing", "fallback") == "fallback"
    store.set_setting_raw("pin_hash", {"algo": "pbkdf2", "salt": "abc"})
    assert store.get_setting_raw("pin_hash") == {"algo": "pbkdf2", "salt": "abc"}
    store.delete_setting_raw("pin_hash")
    assert store.get_setting_raw("pin_hash") is None

    created = store.upsert_provider(
        ProviderProfile(
            id="fx-desk",
            name="FX Desk",
            chat_ref="-100999",
            enabled=True,
            risk_multiplier=0.5,
            allowed_symbols=("EURUSD", "GBPUSD"),
        )
    )
    assert created.created_at != ""
    updated = store.upsert_provider(
        ProviderProfile(
            id="fx-desk",
            name="FX Desk Pro",
            chat_ref="-100999",
            enabled=False,
            risk_multiplier=1.25,
            allowed_symbols=("EURUSD",),
        )
    )
    assert updated.created_at == created.created_at
    fetched = store.get_provider("fx-desk")
    assert fetched is not None
    assert fetched.name == "FX Desk Pro"
    assert fetched.enabled is False
    assert fetched.allowed_symbols == ("EURUSD",)
    assert store.get_provider("nonexistent") is None
    store.close()


def test_storage_symbols_suffix_preserves_overrides_and_builds_mapper(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    xau = store.get_symbol("xauusd")
    assert xau is not None
    assert xau.broker_symbol == "XAUUSD"

    # Explicit override on XAUUSD and disable ETHUSD
    store.upsert_symbol(replace(xau, broker_symbol="GOLD.pro", stops_level=20, filling_mode=2))
    eth = store.get_symbol("ETHUSD")
    assert eth is not None
    store.upsert_symbol(replace(eth, enabled=False))

    # Apply global broker suffix
    updated_syms = store.apply_broker_suffix(".raw")
    by_sym = {s.canonical_symbol: s for s in updated_syms}
    assert by_sym["XAUUSD"].broker_symbol == "GOLD.pro"
    assert by_sym["EURUSD"].broker_symbol == "EURUSD.raw"
    assert by_sym["GBPUSD"].broker_symbol == "GBPUSD.raw"
    assert store.load_settings().broker_suffix == ".raw"

    mapper = store.build_symbol_mapper()
    assert mapper.broker_symbol("XAUUSD") == "GOLD.pro"
    assert mapper.broker_symbol("EURUSD") == "EURUSD.raw"
    assert mapper.supports("ETHUSD") is False
    assert mapper.canonical_from_text("BUY GOLD 3375") == "XAUUSD"
    xau_mapped = mapper.get_spec("XAUUSD")
    assert xau_mapped is not None
    assert xau_mapped.stops_level == 20
    assert xau_mapped.filling_mode == 2
    assert xau_mapped.point == 0.01

    # Clearing override and suffix reverts cleanly
    store.upsert_symbol(replace(by_sym["XAUUSD"], broker_symbol="XAUUSD.raw"))
    reverted = {s.canonical_symbol: s for s in store.apply_broker_suffix("")}
    assert reverted["XAUUSD"].broker_symbol == "XAUUSD"
    assert reverted["EURUSD"].broker_symbol == "EURUSD"
    store.close()


def test_storage_signals_decisions_filtering_and_csv_export(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")

    s_wait = _make_signal(provider_id="vip-a", msg_id=10, raw_text='BUY GOLD, "now"\nSL 3365\nTP 3385')
    id_wait = store.record_analysis(
        s_wait,
        ValidationResult(True),
        TradeDecision(DecisionAction.WAIT, DecisionReason.WAITING_FOR_ENTRY, s_wait.fingerprint(), 3377.0, 1.5),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        spread=0.35,
    )

    s_enter = _make_signal(provider_id="vip-b", msg_id=11, symbol="EURUSD", low=1.1, high=1.1005, sl=1.095, tps=(1.11,))
    id_enter = store.record_analysis(
        s_enter,
        ValidationResult(True),
        TradeDecision(
            DecisionAction.ENTER,
            DecisionReason.OK,
            s_enter.fingerprint(),
            1.1002,
            1.9,
            volume_plan=VolumePlan(0.20, 50.0, 48.0, 240.0),
            notes=("Session OK",),
        ),
        spread=0.00015,
    )

    s_skip = _make_signal(provider_id="vip-a", msg_id=12, symbol="BTCUSD", low=90000, high=90100, sl=89000, tps=(92000,))
    id_skip = store.record_analysis(
        s_skip,
        ValidationResult(False, ("SPREAD_TOO_HIGH",)),
        TradeDecision(DecisionAction.SKIP, DecisionReason.SPREAD_TOO_HIGH, s_skip.fingerprint(), notes=("spread=80",)),
        spread=80.0,
    )

    # Status mapping from DecisionAction
    assert store.get_signal(id_wait)["status"] == SignalStatus.WAITING_ENTRY.value
    assert store.get_signal(id_enter)["status"] == SignalStatus.EXECUTABLE.value
    assert store.get_signal(id_enter)["calculated_volume"] == 0.20
    assert store.get_signal(id_enter)["requested_risk_amount"] == 50.0
    assert store.get_signal(id_skip)["status"] == SignalStatus.REJECTED.value
    assert store.get_signal(id_skip)["rejection_reasons"] == ["SPREAD_TOO_HIGH"]
    assert store.get_signal(99999) is None

    # Filtering
    assert len(store.list_signals()) == 3
    assert [r["id"] for r in store.list_signals(action="WAIT")] == [id_wait]
    assert {r["id"] for r in store.list_signals(provider_id="vip-a")} == {id_wait, id_skip}
    assert len(store.list_waiting_signals()) == 1

    # Updating status removes it from waiting queue
    assert store.update_signal_status(id_wait, SignalStatus.CANCELLED) is True
    assert store.update_signal_status(99999, SignalStatus.CANCELLED) is False
    assert store.list_waiting_signals() == []

    # CSV export parses cleanly with quoted fields intact
    csv_text = store.export_signals_csv()
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 3
    wait_row = next(r for r in rows if int(r["id"]) == id_wait)
    assert wait_row["raw_text"] == 'BUY GOLD, "now"\nSL 3365\nTP 3385'
    assert wait_row["spread"] == "0.35"
    store.close()


def test_storage_positions_lookup_events_and_analytics_full(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    sig = _make_signal(provider_id="vip-a", chat_id=-10055, msg_id=777, status=SignalStatus.WAITING_ENTRY)
    sig_id = store.record_analysis(
        sig,
        ValidationResult(True),
        TradeDecision(DecisionAction.ENTER, DecisionReason.OK, sig.fingerprint(), 3374.0, 2.0),
    )

    t0 = datetime(2026, 12, 27, 8, 0, tzinfo=timezone.utc)
    open_pos = store.create_position(
        PositionRecord(
            id=None,
            signal_id=sig_id,
            provider_id="vip-a",
            ticket=2001,
            mode=HubMode.SIMULATION,
            canonical_symbol="XAUUSD",
            broker_symbol="XAUUSD",
            direction=Direction.BUY,
            initial_volume=0.10,
            remaining_volume=0.10,
            open_price=3374.0,
            current_price=3376.0,
            stop_loss=3365.0,
            take_profits=(3385.0, 3395.0),
            tp_plan=({"tp_index": 0, "price": 3385.0, "volume": 0.05},),
            tp_hits=(),
            breakeven_moved=False,
            realized_pnl=0.0,
            unrealized_pnl=20.0,
            status=PositionStatus.OPEN,
            opened_at=t0,
        )
    )
    assert open_pos.id is not None
    assert store.get_position(open_pos.id) == open_pos
    assert store.get_position_by_ticket(2001) == open_pos
    assert store.find_position_by_telegram_msg(-10055, 777) == [open_pos]
    assert store.find_position_by_telegram_msg(None, 777) == []
    assert store.find_latest_open_position("vip-a", "xauusd") == open_pos
    assert store.find_latest_open_position("vip-a", "EURUSD") is None

    updated = store.update_position(
        replace(open_pos, remaining_volume=0.05, breakeven_moved=True, status=PositionStatus.PARTIAL_TP, tp_hits=(0,))
    )
    assert updated.tp_hits == (0,)
    assert len(store.list_positions(open_only=True)) == 1
    assert len(store.list_positions(status=PositionStatus.PARTIAL_TP)) == 1

    with pytest.raises(LookupError):
        store.update_position(replace(open_pos, id=99999, ticket=99999))

    # Closed winning & losing trades across providers
    store.create_position(
        PositionRecord(
            ticket=2002, signal_id=None, provider_id="vip-a", canonical_symbol="XAUUSD",
            broker_symbol="XAUUSD", direction=Direction.BUY, initial_volume=0.1, remaining_volume=0.0,
            open_price=3370.0, current_price=3390.0, stop_loss=3365.0, realized_pnl=200.0,
            status=PositionStatus.CLOSED, opened_at=t0, closed_at=t0 + timedelta(minutes=30),
        )
    )
    store.create_position(
        PositionRecord(
            ticket=2003, signal_id=None, provider_id="vip-b", canonical_symbol="EURUSD",
            broker_symbol="EURUSD", direction=Direction.SELL, initial_volume=0.1, remaining_volume=0.0,
            open_price=1.1, current_price=1.105, stop_loss=1.105, realized_pnl=-50.0,
            status=PositionStatus.CLOSED, opened_at=t0, closed_at=t0 + timedelta(minutes=45),
        )
    )

    ev_id = store.record_position_event(open_pos.id, sig_id, "TP1_HIT", {"closed_volume": 0.05})
    assert ev_id > 0
    events = store.list_position_events(position_id=open_pos.id)
    assert len(events) == 1
    assert events[0]["event_type"] == "TP1_HIT"
    assert events[0]["payload"] == {"closed_volume": 0.05}

    # Equity snapshots chronological ordering & drawdown
    store.record_equity_snapshot(10000.0, 10000.0, 10000.0, 0.0, 0.0, 0.0, 0, HubMode.SIMULATION)
    store.record_equity_snapshot(10200.0, 10200.0, 10200.0, 200.0, 0.0, 0.5, 1, HubMode.SIMULATION)
    store.record_equity_snapshot(10150.0, 9690.0, 10200.0, 150.0, -460.0, 0.5, 1, HubMode.SIMULATION)
    snaps = store.list_equity_snapshots(limit=2)
    assert len(snaps) == 2
    assert snaps[0]["equity"] == 10200.0
    assert snaps[1]["equity"] == 9690.0

    analytics = store.compute_analytics()
    assert analytics["total_signals"] == 1
    assert analytics["closed_trades"] == 2
    assert analytics["open_trades"] == 1
    assert analytics["wins"] == 1
    assert analytics["losses"] == 1
    assert analytics["win_rate"] == 50.0
    assert analytics["gross_profit"] == 200.0
    assert analytics["gross_loss"] == 50.0
    assert analytics["profit_factor"] == 4.0
    assert analytics["expectancy"] == 75.0
    assert analytics["net_realized_pnl"] == 150.0
    assert analytics["max_drawdown_percent"] == 5.0
    assert len(analytics["equity_curve"]) == 3
    by_prov = {row["provider_id"]: row for row in analytics["by_provider"]}
    assert by_prov["vip-a"]["net_realized_pnl"] == 200.0
    assert by_prov["vip-a"]["open_trades"] == 1
    assert by_prov["vip-b"]["net_realized_pnl"] == -50.0
    store.close()


def test_sqlite_dedupe_expiration_clear_and_backcompat_guard(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    sig = _make_signal()
    t0 = datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc)

    # In-memory guard remains 100% compatible
    mem_guard = DuplicateGuard(window_seconds=60)
    assert mem_guard.check_and_remember(sig, now=t0) is False
    assert mem_guard.is_duplicate(sig, now=t0 + timedelta(seconds=30)) is True
    assert mem_guard.is_duplicate(sig, now=t0 + timedelta(seconds=61)) is False

    # SQLite-backed guard mirrors exact behavior
    db_guard = SQLiteDuplicateGuard(store, window_seconds=60)
    assert db_guard.check_and_remember(sig, now=t0) is False
    assert db_guard.check_and_remember(sig, now=t0 + timedelta(seconds=30)) is True
    assert db_guard.is_duplicate(sig, now=t0 + timedelta(seconds=61)) is False
    assert db_guard.check_and_remember(sig, now=t0 + timedelta(seconds=61)) is False

    # Clear removes everything
    store.dedupe_clear()
    assert db_guard.is_duplicate(sig, now=t0 + timedelta(seconds=65)) is False
    store.close()


def test_storage_audit_logs_and_thread_safety(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    guard = SQLiteDuplicateGuard(store, window_seconds=3600)
    sig = _make_signal()

    # Verify only ONE thread wins check_and_remember for identical signal
    results: list[bool] = []
    lock = threading.Lock()

    def worker(idx: int) -> None:
        dup = guard.check_and_remember(sig)
        store.add_audit("INFO", "test", f"worker-{idx}", {"idx": idx, "dup": dup})
        with lock:
            results.append(dup)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count(False) == 1
    assert results.count(True) == 7
    audits = store.list_audit_logs(limit=20)
    assert len(audits) == 8
    assert audits[0]["category"] == "test"
    assert isinstance(audits[0]["payload"], dict)
    store.close()


def test_record_analysis_accepts_positional_expires_at(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    sig = _make_signal(provider_id="adhoc-vip")
    exp = datetime(2026, 12, 27, 14, 0, tzinfo=timezone.utc)
    sig_id = store.record_analysis(
        sig,
        ValidationResult(True),
        TradeDecision(DecisionAction.WAIT, DecisionReason.WAITING_FOR_ENTRY, sig.fingerprint(), 3377.0, 1.5),
        exp,
        spread=0.25,
    )
    row = store.get_signal(sig_id)
    assert row is not None
    assert row["expires_at"] == "2026-12-27T14:00:00.000000+00:00"
    assert row["spread"] == 0.25
    store.close()


def test_apply_broker_suffix_is_atomic_and_ticket_is_not_null(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    # positions.ticket must be NOT NULL UNIQUE
    ticket_col = next(
        row for row in store._conn.execute("PRAGMA table_info(positions);").fetchall() if row[1] == "ticket"
    )
    assert ticket_col[3] == 1  # notnull flag

    # Abort symbol_mappings update to prove hub_settings.broker_suffix rolls back atomically
    store._conn.execute(
        """
        CREATE TRIGGER block_symbol_update
        BEFORE UPDATE ON symbol_mappings
        BEGIN
            SELECT RAISE(ABORT, 'simulated failure');
        END;
        """
    )
    store._conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        store.apply_broker_suffix(".raw")
    assert store.load_settings().broker_suffix == ""
    assert store.get_symbol("XAUUSD").broker_symbol == "XAUUSD"
    store.close()


def test_sqlite_dedupe_cross_instance_atomicity(tmp_path: Path) -> None:
    db_path = tmp_path / "shared.db"
    # Initialize schema once before opening multiple concurrent connections
    init_store = Storage(db_path)
    init_store.close()

    worker_count = 6
    stores = [Storage(db_path) for _ in range(worker_count)]
    barrier = threading.Barrier(worker_count)
    sig = _make_signal(provider_id="vip-race")
    results: list[bool] = []
    lock = threading.Lock()

    def race(store: Storage) -> None:
        guard = SQLiteDuplicateGuard(store, window_seconds=3600)
        barrier.wait()
        dup = guard.check_and_remember(sig)
        with lock:
            results.append(dup)

    threads = [threading.Thread(target=race, args=(s,)) for s in stores]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for s in stores:
        s.close()

    assert results.count(False) == 1
    assert results.count(True) == worker_count - 1


def test_postgres_schema_mirrors_v2_tables() -> None:
    schema_path = Path(__file__).resolve().parents[1] / "db" / "schema.sql"
    sql = schema_path.read_text(encoding="utf-8")
    for expected in (
        "app_settings",
        "symbol_mappings",
        "providers",
        "chat_ref",
        "allowed_symbols",
        "normalized_signals",
        "expires_at",
        "mt5_positions",
        "tp_plan",
        "realized_pnl",
        "equity_snapshots",
        "dedupe_cache",
        "audit_logs",
    ):
        assert expected in sql, f"Missing {expected!r} in db/schema.sql"
    # normalized_signals.provider_id must not FK-constrain ad-hoc/demo provider IDs
    signals_block = sql.split("CREATE TABLE normalized_signals (", 1)[1].split(");", 1)[0]
    assert "provider_id TEXT NOT NULL," in signals_block
    assert "REFERENCES providers(id)" not in signals_block


def test_export_signals_csv_escapes_formula_injection(tmp_path: Path) -> None:
    import csv
    import io

    with Storage(tmp_path / "csv.db") as store:
        evil = '=HYPERLINK("http://evil")\nBUY GOLD 3374\nSL 3365\nTP 3385'
        sig = replace(_make_signal(provider_id="+evil-provider"), raw_text=evil)
        dec = TradeDecision(DecisionAction.ENTER, DecisionReason.OK, sig.fingerprint(), 3374.0, 1.22)
        store.record_analysis(sig, ValidationResult(True), dec)
        csv_text = store.export_signals_csv()
        reader = csv.DictReader(io.StringIO(csv_text))
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]["raw_text"].startswith("'=HYPERLINK(")
        assert rows[0]["provider_id"] == "'+evil-provider"


def test_find_provider_by_chat_ref_normalization(tmp_path: Path) -> None:
    with Storage(tmp_path / "chatref.db") as store:
        store.upsert_provider(
            ProviderProfile(id="vip-num", name="VIP Num", chat_ref="-100999888", enabled=False)
        )
        store.upsert_provider(
            ProviderProfile(id="vip-at", name="VIP At", chat_ref="@GoldDeskVIP", enabled=True)
        )
        assert store.find_provider_by_chat_ref(-100999888).id == "vip-num"
        assert store.find_provider_by_chat_ref("-100999888").id == "vip-num"
        assert store.find_provider_by_chat_ref("golddeskvip").id == "vip-at"
        assert store.find_provider_by_chat_ref("@GOLDDESKVIP").id == "vip-at"
        assert store.find_provider_by_chat_ref("") is None
        assert store.find_provider_by_chat_ref(None) is None
