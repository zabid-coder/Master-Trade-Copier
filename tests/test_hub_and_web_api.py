from __future__ import annotations

import asyncio
import csv
import io
import json
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from trade_copier.auth import AuthManager
from trade_copier.config import HubSettings
from trade_copier.hub import EventBus, TradingHub
from trade_copier.models import BrokerAccountInfo, HubMode, MarketTick, SignalStatus
from trade_copier.storage import Storage
from trade_copier.telegram_listener import TelegramConfig, TelegramSignalListener
from trade_copier.web_server import create_server


def _http_json(
    url: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = Request(url, data=data, method=method, headers=req_headers)
    try:
        with urlopen(req, timeout=5) as resp:
            return (
                resp.status,
                json.loads(resp.read().decode("utf-8")),
                {k.lower(): v for k, v in resp.headers.items()},
            )
    except HTTPError as err:
        return (
            err.code,
            json.loads(err.read().decode("utf-8")),
            {k.lower(): v for k, v in err.headers.items()},
        )


def _http_text(
    url: str,
    headers: dict[str, str] | None = None,
) -> tuple[int, str, dict[str, str]]:
    req = Request(url, method="GET", headers=headers or {})
    try:
        with urlopen(req, timeout=5) as resp:
            return (
                resp.status,
                resp.read().decode("utf-8"),
                {k.lower(): v for k, v in resp.headers.items()},
            )
    except HTTPError as err:
        return (
            err.code,
            err.read().decode("utf-8"),
            {k.lower(): v for k, v in err.headers.items()},
        )


def _start_test_server(tmp_path: Path):
    hub = TradingHub(db_path=tmp_path / "mtc.db")
    server = create_server("127.0.0.1", 0, hub=hub)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return hub, server, f"http://127.0.0.1:{port}", port


def _stop_test_server(hub: TradingHub, server: Any) -> None:
    server.shutdown()
    server.server_close()
    hub.stop()


def test_hub_end_to_end_http_api_execution_tick_and_pin_lock(tmp_path: Path) -> None:
    hub, server, base, _ = _start_test_server(tmp_path)
    try:
        code, health, resp_headers = _http_json(f"{base}/api/health")
        assert code == 200
        assert health["version"] == "2.0.0"
        assert health["mode"] == "SIMULATION"
        assert resp_headers["x-content-type-options"] == "nosniff"
        assert resp_headers["x-frame-options"] == "DENY"
        assert resp_headers["referrer-policy"] == "no-referrer"
        assert "default-src 'self'" in resp_headers["content-security-policy"]

        # Analyze + Execute a BUY GOLD signal
        code, res, _ = _http_json(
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
        assert res["kind"] == "signal"
        assert res["decision"]["action"] == "ENTER"
        assert len(res["executions"]) == 1 and res["executions"][0]["success"] is True

        # Feed tick crossing TP1 -> triggers partial close & auto-BE
        code, tick_res, _ = _http_json(
            f"{base}/api/tick",
            method="POST",
            body={"symbol": "XAUUSD", "bid": 3385.5, "ask": 3385.7},
        )
        assert code == 200
        assert any(e["event_type"] == "TP_PARTIAL_CLOSE" for e in tick_res["position_events"])
        assert any(e["event_type"] == "AUTO_BREAKEVEN" for e in tick_res["position_events"])

        # Enable PIN lock and verify unauthenticated access is blocked
        code, pin_res, _ = _http_json(f"{base}/api/auth/pin", method="POST", body={"pin": "482910"})
        assert code == 200 and pin_res["pin_enabled"] is True
        code, _, _ = _http_json(f"{base}/api/status")
        assert code == 401
        code, _, _ = _http_json(f"{base}/api/auth/pin", method="POST", body={"pin": "999999"})
        assert code == 401

        # Wrong PIN login rejected
        code, bad_login, _ = _http_json(f"{base}/api/auth/login", method="POST", body={"pin": "000000"})
        assert code == 401 and bad_login["authenticated"] is False

        # Login with PIN and receive Bearer token + HttpOnly SameSite=Strict cookie
        code, login, login_headers = _http_json(f"{base}/api/auth/login", method="POST", body={"pin": "482910"})
        assert code == 200 and login["token"]
        set_cookie = login_headers.get("set-cookie", "")
        assert "mtc_session=" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "SameSite=Strict" in set_cookie
        cookie_pair = set_cookie.split(";", 1)[0]

        code, status, _ = _http_json(f"{base}/api/status", headers={"Authorization": f"Bearer {login['token']}"})
        assert code == 200 and status["mode"] == "SIMULATION" and status["pin_enabled"] is True
        assert status["version"] == "2.0.0"

        code, status_cookie, _ = _http_json(f"{base}/api/status", headers={"Cookie": cookie_pair})
        assert code == 200 and status_cookie["mode"] == "SIMULATION"

        # Logout clears cookie
        code, logout_res, logout_headers = _http_json(f"{base}/api/auth/logout", method="POST")
        assert code == 200 and logout_res["authenticated"] is False
        assert "Max-Age=0" in logout_headers.get("set-cookie", "")

        # Empty or ambiguous /api/auth/pin payloads must NOT disable PIN
        code, empty_res, _ = _http_json(
            f"{base}/api/auth/pin",
            method="POST",
            body={},
            headers={"Authorization": f"Bearer {login['token']}"},
        )
        assert code == 400 and "PIN" in empty_res["error"]
        code, ambig_res, _ = _http_json(
            f"{base}/api/auth/pin",
            method="POST",
            body={"enabled": True},
            headers={"Authorization": f"Bearer {login['token']}"},
        )
        assert code == 400 and "PIN" in ambig_res["error"]
        code, _still_locked, _ = _http_json(f"{base}/api/status")
        assert code == 401

        # Disable PIN while authenticated
        code, dis_res, _ = _http_json(
            f"{base}/api/auth/pin",
            method="POST",
            body={"enabled": False},
            headers={"Authorization": f"Bearer {login['token']}"},
        )
        assert code == 200 and dis_res["pin_enabled"] is False
        assert hub.auth.verify_token(login["token"]) is False
        code, _, _ = _http_json(f"{base}/api/status")
        assert code == 200
    finally:
        _stop_test_server(hub, server)


def test_management_commands_via_analyze_and_manual_position_action(tmp_path: Path) -> None:
    hub, server, base, _ = _start_test_server(tmp_path)
    try:
        code, res, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3385\nTP2 3395",
                "provider_id": "gold-desk",
                "telegram_chat_id": -100123456,
                "telegram_message_id": 42,
                "bid": 3373.80,
                "ask": 3374.00,
                "execute": True,
            },
        )
        assert code == 200 and res["executions"][0]["success"] is True

        # REMOVE SL command must be explicitly blocked
        code, rem_res, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "REMOVE SL",
                "provider_id": "gold-desk",
                "telegram_chat_id": -100123456,
                "reply_to_message_id": 42,
            },
        )
        assert code == 200
        assert rem_res["kind"] == "command"
        assert rem_res["result"]["applied"] is False
        assert rem_res["result"]["reason"] == "REMOVE_SL_FORBIDDEN"

        # Reply-linked CLOSE 50% command
        code, cmd_res, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "CLOSE 50%",
                "provider_id": "gold-desk",
                "telegram_chat_id": -100123456,
                "reply_to_message_id": 42,
            },
        )
        assert code == 200
        assert cmd_res["kind"] == "command"
        assert cmd_res["result"]["applied"] is True

        # Manual BE action via /api/positions/{id}/action
        code, pos_list, _ = _http_json(f"{base}/api/positions?open_only=true")
        assert code == 200 and len(pos_list["positions"]) == 1
        pos_id = pos_list["positions"][0]["id"]
        code, be_res, _ = _http_json(
            f"{base}/api/positions/{pos_id}/action",
            method="POST",
            body={"action": "BE"},
        )
        assert code == 200 and be_res["applied"] is True
        assert be_res["event"]["event_type"] == "MOVE_SL_BREAKEVEN"
    finally:
        _stop_test_server(hub, server)


def test_waiting_queue_reentry_cancel_and_expiration(tmp_path: Path) -> None:
    hub, server, base, _ = _start_test_server(tmp_path)
    try:
        # Signal with price above BUY zone -> WAIT (with RR >= 1.2)
        code, wait_res, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "BUY GOLD 3370 - 3372\nSL 3360\nTP1 3395\nTP2 3405",
                "provider_id": "gold-desk",
                "bid": 3374.8,
                "ask": 3375.0,
                "execute": True,
            },
        )
        assert code == 200 and wait_res["decision"]["action"] == "WAIT"
        waiting_id = wait_res["signal_id"]

        code, queue_res, _ = _http_json(f"{base}/api/waiting")
        assert code == 200 and any(w["id"] == waiting_id for w in queue_res["waiting"])

        # Tick retraces into zone -> promotes to OPEN position
        code, tick_res, _ = _http_json(
            f"{base}/api/tick",
            method="POST",
            body={"symbol": "XAUUSD", "bid": 3371.4, "ask": 3371.6},
        )
        assert code == 200
        assert any(e["signal_id"] == waiting_id and e["event_type"] == "WAITING_EXECUTED" for e in tick_res["waiting_events"])

        code, pos_res, _ = _http_json(f"{base}/api/positions?open_only=true")
        assert code == 200 and len(pos_res["positions"]) == 1

        # Second waiting signal cancelled manually via API
        code, wait2, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "SELL GOLD 3400 - 3402\nSL 3412\nTP1 3375\nTP2 3365",
                "provider_id": "gold-desk",
                "bid": 3396.8,
                "ask": 3397.0,
            },
        )
        assert code == 200 and wait2["decision"]["action"] == "WAIT"
        cancel_id = wait2["signal_id"]
        code, cancel_res, _ = _http_json(f"{base}/api/waiting/{cancel_id}/cancel", method="POST")
        assert code == 200 and cancel_res["cancelled"] is True
        assert hub.storage.get_signal(cancel_id)["status"] == SignalStatus.CANCELLED.value

        # Third waiting signal expired via expire_waiting_signals()
        past_time = datetime.now(timezone.utc) - timedelta(hours=3)
        exp_res = hub.process_incoming_message(
            "BUY GOLD 3350 - 3352\nSL 3340\nTP1 3375",
            "gold-desk",
            bid=3354.8,
            ask=3355.0,
            received_at=past_time,
            now=past_time,
        )
        assert exp_res["decision"]["action"] == "WAIT"
        expired_ids = hub.expire_waiting_signals(now=datetime.now(timezone.utc))
        assert exp_res["signal_id"] in expired_ids
        assert hub.storage.get_signal(exp_res["signal_id"])["status"] == SignalStatus.EXPIRED.value
    finally:
        _stop_test_server(hub, server)


def test_providers_symbols_settings_csv_kill_switch_and_live_gate(tmp_path: Path) -> None:
    hub, server, base, _ = _start_test_server(tmp_path)
    try:
        # Provider CRUD
        code, created, _ = _http_json(
            f"{base}/api/providers",
            method="POST",
            body={
                "id": "london-vip",
                "name": "London VIP",
                "chat_ref": "@londonvip",
                "risk_multiplier": 1.25,
                "allowed_symbols": ["XAUUSD", "EURUSD"],
            },
        )
        assert code == 201 and created["provider"]["id"] == "london-vip"

        code, patched, _ = _http_json(
            f"{base}/api/providers/london-vip",
            method="PATCH",
            body={"risk_multiplier": 0.75, "enabled": False},
        )
        assert code == 200 and patched["provider"]["risk_multiplier"] == 0.75 and patched["provider"]["enabled"] is False

        code, provs, _ = _http_json(f"{base}/api/providers")
        assert code == 200 and any(p["id"] == "london-vip" for p in provs["providers"])

        code, deleted, _ = _http_json(f"{base}/api/providers/london-vip", method="DELETE")
        assert code == 200 and deleted["deleted"] is True

        # Symbol update + broker suffix
        code, sym_upd, _ = _http_json(
            f"{base}/api/symbols/XAUUSD",
            method="PUT",
            body={"max_spread": 0.95},
        )
        assert code == 200 and sym_upd["symbol"]["max_spread"] == 0.95

        code, suf_res, _ = _http_json(
            f"{base}/api/symbols/suffix",
            method="POST",
            body={"suffix": "m"},
        )
        assert code == 200 and suf_res["broker_suffix"] == "m"
        eur = next(s for s in suf_res["symbols"] if s["canonical_symbol"] == "EURUSD")
        assert eur["broker_symbol"] == "EURUSDm"

        # Settings persistence (ignoring mode elevation through PUT /api/settings)
        code, set_res, _ = _http_json(
            f"{base}/api/settings",
            method="PUT",
            body={
                "mode": "LIVE",
                "risk_rules": {"risk_per_trade_percent": 0.8},
                "session_rules": {"enabled": False},
            },
        )
        assert code == 200
        assert set_res["risk_rules"]["risk_per_trade_percent"] == 0.8
        assert set_res["mode"] == "SIMULATION"

        # LIVE mode requires exact confirm_phrase
        code, live_rej, _ = _http_json(
            f"{base}/api/hub/mode",
            method="POST",
            body={"mode": "LIVE", "confirm_phrase": "yes"},
        )
        assert code == 403 and "ENABLE LIVE" in live_rej["error"]

        # Open a position & waiting signal, then trip kill-switch with close_all + cancel_waiting
        code, open_res, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3385",
                "provider_id": "gold-desk",
                "bid": 3373.8,
                "ask": 3374.0,
                "execute": True,
            },
        )
        assert code == 200 and open_res["executions"][0]["success"] is True

        code, wait_res, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "SELL GOLD 3405 - 3408\nSL 3418\nTP1 3380",
                "provider_id": "gold-desk",
                "bid": 3401.8,
                "ask": 3402.0,
            },
        )
        assert code == 200 and wait_res["decision"]["action"] == "WAIT"

        # CSV export contains recorded signals
        code, csv_text, csv_headers = _http_text(f"{base}/api/signals/export.csv")
        assert code == 200
        assert "text/csv" in csv_headers["content-type"]
        assert 'filename="mtc-signals.csv"' in csv_headers["content-disposition"]
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        assert len(rows) >= 2

        code, ks_res, _ = _http_json(
            f"{base}/api/hub/kill-switch",
            method="POST",
            body={"active": True, "reason": "Manual emergency stop", "close_all": True, "cancel_waiting": True},
        )
        assert code == 200 and ks_res["active"] is True
        assert len(ks_res["closed_tickets"]) == 1
        assert wait_res["signal_id"] in ks_res["cancelled_signals"]

        # New signals blocked while kill-switch active
        code, blk_res, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "BUY GOLD 3370 - 3372\nSL 3362\nTP1 3390",
                "provider_id": "gold-desk",
                "bid": 3370.8,
                "ask": 3371.0,
                "execute": True,
            },
        )
        assert code == 200 and blk_res["decision"]["reason"] == "KILL_SWITCH_ACTIVE"

        # Reset kill-switch + reset paper account
        code, ks_reset, _ = _http_json(f"{base}/api/hub/kill-switch", method="POST", body={"active": False})
        assert code == 200 and ks_reset["active"] is False

        code, paper_reset, _ = _http_json(
            f"{base}/api/settings/reset-paper",
            method="POST",
            body={"balance": 25000.0},
        )
        assert code == 200 and paper_reset["account"]["balance"] == 25000.0

        # Analytics & audit endpoints return data
        code, analytics, _ = _http_json(f"{base}/api/analytics")
        assert code == 200 and analytics["total_signals"] >= 3
        code, audit, _ = _http_json(f"{base}/api/audit")
        assert code == 200 and len(audit["logs"]) >= 1
    finally:
        _stop_test_server(hub, server)


def test_startup_reverts_live_mode_when_persist_live_mode_false(tmp_path: Path) -> None:
    db_path = tmp_path / "mtc.db"
    with Storage(db_path) as store:
        settings = store.load_settings()
        store.save_settings(replace(settings, mode=HubMode.LIVE, persist_live_mode=False))

    hub = TradingHub(db_path=db_path)
    try:
        assert hub.execution.current_mode() == HubMode.SIMULATION
        logs = hub.storage.list_audit_logs(limit=10)
        assert any("Reverted LIVE mode to SIMULATION on startup" in log["message"] for log in logs)
    finally:
        hub.stop()


def test_csrf_origin_checks_and_env_pin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MTC_ACCESS_PIN", "135790")
    hub, server, base, port = _start_test_server(tmp_path)
    try:
        assert hub.auth.is_pin_enabled() is True
        assert hub.auth.verify_pin("135790") is True

        # Cross-origin mutating request rejected
        code, _, _ = _http_json(
            f"{base}/api/auth/login",
            method="POST",
            body={"pin": "135790"},
            headers={"Origin": "https://evil.example"},
        )
        assert code == 403

        # Matching localhost alias allowed
        code, login, _ = _http_json(
            f"{base}/api/auth/login",
            method="POST",
            body={"pin": "135790"},
            headers={"Origin": f"http://localhost:{port}"},
        )
        assert code == 200 and login["token"]

        # Exact Tailscale host match unit check
        assert hub.auth.check_csrf_origin(
            {"Origin": "https://desk.tail1234.ts.net"},
            "desk.tail1234.ts.net",
        ) is True
        assert hub.auth.check_csrf_origin({}, "127.0.0.1:8787") is True
        assert hub.auth.check_csrf_origin(
            {"Referer": "https://evil.example/page"},
            "127.0.0.1:8787",
        ) is False
    finally:
        _stop_test_server(hub, server)


def test_sse_stream_delivers_initial_status_and_live_event(tmp_path: Path) -> None:
    hub, server, base, port = _start_test_server(tmp_path)
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", "/api/events")
        resp = conn.getresponse()
        assert resp.status == 200
        assert "text/event-stream" in resp.getheader("Content-Type", "")

        first_event = resp.readline().decode("utf-8").strip()
        first_data = resp.readline().decode("utf-8").strip()
        blank = resp.readline().decode("utf-8")
        assert first_event == "event: status"
        envelope = json.loads(first_data.removeprefix("data: "))
        assert envelope["event"] == "status"
        assert envelope["timestamp"]
        assert envelope["data"]["version"] == "2.0.0"
        assert blank == "\n"

        # Publish live event and verify SSE delivers it immediately
        hub.event_bus.publish("signal", {"symbol": "XAUUSD", "action": "ENTER"})
        live_event = resp.readline().decode("utf-8").strip()
        live_data = resp.readline().decode("utf-8").strip()
        assert live_event == "event: signal"
        assert json.loads(live_data.removeprefix("data: "))["data"]["symbol"] == "XAUUSD"
    finally:
        conn.close()
        _stop_test_server(hub, server)


def test_event_bus_drops_oldest_when_full() -> None:
    bus = EventBus()
    q = bus.subscribe(maxsize=2)
    bus.publish("e", {"n": 1})
    bus.publish("e", {"n": 2})
    bus.publish("e", {"n": 3})
    items = [q.get_nowait()["data"]["n"], q.get_nowait()["data"]["n"]]
    assert items == [2, 3]
    bus.unsubscribe(q)


def test_telegram_listener_listen_forever_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    listener = TelegramSignalListener(TelegramConfig(api_id=123, api_hash="hash"))
    attempts = 0
    stop_event = asyncio.Event()
    delays: list[float] = []

    async def fake_listen(chats: list[int | str], handler: Any) -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("network drop")
        stop_event.set()

    async def fake_wait_for(coro: Any, timeout: float) -> Any:
        coro.close()
        delays.append(timeout)
        raise TimeoutError()

    monkeypatch.setattr(listener, "listen", fake_listen)
    monkeypatch.setattr(asyncio, "wait_for", fake_wait_for)

    async def _noop(payload: dict[str, Any]) -> None:
        return None

    asyncio.run(listener.listen_forever(["@gold"], _noop, stop_event=stop_event, base_delay=1.5, max_delay=10.0))
    assert attempts == 3
    assert delays == [1.5, 3.0]


def test_auth_token_expiry_and_settings_restart_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "persist.db"
    hub1 = TradingHub(db_path=db_path)
    try:
        hub1.auth.set_pin("246810")
        tok = hub1.auth.create_session_token(ttl_seconds=60)
        assert hub1.auth.verify_token(tok) is True
        assert hub1.auth.verify_token(tok[:-1] + ("0" if tok[-1] != "0" else "1")) is False
        assert hub1.auth.verify_token("1.nonce.deadbeef") is False

        settings = hub1.storage.load_settings()
        hub1.storage.save_settings(replace(settings, broker_suffix=".raw"))
        hub1.storage.apply_broker_suffix(".raw")
    finally:
        hub1.stop()

    hub2 = TradingHub(db_path=db_path)
    try:
        assert hub2.auth.is_pin_enabled() is True
        assert hub2.auth.verify_token(tok) is True
        assert hub2.storage.load_settings().broker_suffix == ".raw"
        assert hub2.storage.get_symbol("EURUSD").broker_symbol == "EURUSD.raw"
    finally:
        hub2.stop()


def test_background_loop_starts_and_stops_cleanly(tmp_path: Path) -> None:
    hub = TradingHub(db_path=tmp_path / "bg.db")
    try:
        hub.start_background_loop(interval_seconds=0.25)
        assert hub._bg_thread is not None and hub._bg_thread.is_alive()
    finally:
        hub.stop()
    assert hub._bg_thread is None


def test_concurrent_ticks_do_not_double_fill_waiting_signal(tmp_path: Path) -> None:
    hub = TradingHub(db_path=tmp_path / "race.db")
    try:
        wait_res = hub.process_incoming_message(
            "BUY GOLD 3370 - 3372\nSL 3360\nTP1 3395\nTP2 3405",
            "gold-desk",
            bid=3374.8,
            ask=3375.0,
        )
        assert wait_res["decision"]["action"] == "WAIT"

        barrier = threading.Barrier(4)
        errors: list[Exception] = []
        executed_count = 0
        count_lock = threading.Lock()

        def worker() -> None:
            nonlocal executed_count
            try:
                barrier.wait(timeout=5)
                res = hub.process_tick(MarketTick(symbol="XAUUSD", bid=3371.4, ask=3371.6))
                if any(ev["event_type"] == "WAITING_EXECUTED" for ev in res["waiting_events"]):
                    with count_lock:
                        executed_count += 1
            except Exception as exc:
                with count_lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert not errors
        assert executed_count == 1
        assert len(hub.storage.list_positions(open_only=True)) == 1
    finally:
        hub.stop()


def test_pin_rotation_revokes_previous_tokens_and_real_expired_token(tmp_path: Path) -> None:
    with Storage(tmp_path / "auth.db") as store:
        auth = AuthManager(store)
        auth.set_pin("111111")
        old_token = auth.create_session_token(ttl_seconds=3600)
        expired_token = auth.create_session_token(ttl_seconds=-1)
        assert auth.verify_token(old_token) is True
        assert auth.verify_token(expired_token) is False

        # Rotating PIN must invalidate old_token immediately
        auth.set_pin("222222")
        assert auth.verify_token(old_token) is False
        new_token = auth.create_session_token(ttl_seconds=3600)
        assert auth.verify_token(new_token) is True

        # Disabling PIN must invalidate new_token too
        auth.disable_pin()
        assert auth.verify_token(new_token) is False


def test_mt5_drawdown_baseline_persists_peak_equity_across_losses(tmp_path: Path) -> None:
    class _FakeMT5:
        def __init__(self, balance: float, equity: float) -> None:
            self.is_connected = True
            self._balance = balance
            self._equity = equity

        def account_info(self) -> BrokerAccountInfo:
            return BrokerAccountInfo(
                login=555001,
                server="Demo-Server",
                trade_mode="DEMO",
                balance=self._balance,
                equity=self._equity,
                profit=round(self._equity - self._balance, 2),
            )

    fake_mt5 = _FakeMT5(10_000.0, 10_000.0)
    hub = TradingHub(db_path=tmp_path / "mt5.db", mt5_gateway=fake_mt5)  # type: ignore[arg-type]
    try:
        settings = hub.storage.load_settings()
        hub.storage.save_settings(replace(settings, mode=HubMode.DEMO))

        snap1 = hub.account_snapshot()
        assert snap1.peak_equity == 10_000.0
        assert snap1.daily_starting_equity == 10_000.0

        # Account drops from 10,000 -> 9,150 balance/equity
        fake_mt5._balance = 9_150.0
        fake_mt5._equity = 9_150.0
        snap2 = hub.account_snapshot()
        assert snap2.peak_equity == 10_000.0
        assert snap2.daily_starting_equity == 10_000.0
        assert snap2.daily_realized_pnl == -850.0

        status = hub.status_payload()
        assert status["drawdown"]["overall_drawdown_percent"] == 8.5
    finally:
        hub.stop()


def test_telegram_listener_disconnect_error_does_not_abort_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    listener = TelegramSignalListener(TelegramConfig(api_id=123, api_hash="hash"))
    stop_event = asyncio.Event()
    attempts = 0

    async def fake_listen(chats: list[int | str], handler: Any) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ConnectionError("drop")
        stop_event.set()

    async def bad_disconnect() -> None:
        raise RuntimeError("disconnect boom")

    async def fake_wait_for(coro: Any, timeout: float) -> Any:
        coro.close()
        raise TimeoutError()

    monkeypatch.setattr(listener, "listen", fake_listen)
    monkeypatch.setattr(listener, "disconnect", bad_disconnect)
    monkeypatch.setattr(asyncio, "wait_for", fake_wait_for)

    async def _noop(payload: dict[str, Any]) -> None:
        return None

    asyncio.run(listener.listen_forever(["@gold"], _noop, stop_event=stop_event, base_delay=0.1, max_delay=0.5))
    assert attempts == 2


def test_csp_style_src_is_strict_self(tmp_path: Path) -> None:
    hub, server, base, _ = _start_test_server(tmp_path)
    try:
        code, _, headers = _http_json(f"{base}/api/health")
        assert code == 200
        assert "style-src 'self'" in headers["content-security-policy"]
        assert "'unsafe-inline'" not in headers["content-security-policy"]
    finally:
        _stop_test_server(hub, server)


def test_analyze_execute_ignores_spoofed_account_override(tmp_path: Path) -> None:
    from trade_copier.models import AccountSnapshot

    hub, server, base, _ = _start_test_server(tmp_path)
    try:
        code, res, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3385\nTP2 3395",
                "provider_id": "gold-desk",
                "bid": 3373.8,
                "ask": 3374.0,
                "balance": 999_999_999,
                "equity": 999_999_999,
                "execute": True,
            },
        )
        assert code == 200
        vol_plan = res["decision"]["volume_plan"]
        # 0.5% of $10,000 paper account = $50 (NOT $5,000,000!)
        assert vol_plan["requested_risk_amount"] == 50.0
        assert vol_plan["volume"] <= 0.10

        # Direct hub call with execute=True must also ignore account_override
        res2 = hub.process_incoming_message(
            "BUY EURUSD 1.0850\nSL 1.0800\nTP1 1.0950",
            provider_id="gold-desk",
            bid=1.0849,
            ask=1.0850,
            execute=True,
            account_override=AccountSnapshot(balance=500_000_000, equity=500_000_000),
        )
        assert res2["decision"]["volume_plan"]["requested_risk_amount"] == 50.0
    finally:
        _stop_test_server(hub, server)


def test_analyze_tick_symbol_mismatch_returns_skip_without_caching(tmp_path: Path) -> None:
    hub, server, base, _ = _start_test_server(tmp_path)
    try:
        code, res, _ = _http_json(
            f"{base}/api/analyze",
            method="POST",
            body={
                "raw_text": "BUY NOW EURUSD\nSL 1.0800\nTP1 1.0950",
                "symbol": "XAUUSD",
                "bid": 3373.8,
                "ask": 3374.0,
                "execute": True,
            },
        )
        assert code == 200
        assert res["decision"]["action"] == "SKIP"
        assert res["decision"]["reason"] == "INVALID_SIGNAL"
        assert any("TICK_SYMBOL_MISMATCH" in note for note in res["decision"]["notes"])
        assert res["signal"]["entry"] is None
        assert res["executions"] == []
        # Must NOT cache a mismatched tick inside paper_gateway
        assert not hub.paper_gateway._ticks
    finally:
        _stop_test_server(hub, server)


def test_provider_chat_ref_fallback_blocks_disabled_provider(tmp_path: Path) -> None:
    hub, server, base, _ = _start_test_server(tmp_path)
    try:
        code, _, _ = _http_json(
            f"{base}/api/providers",
            method="POST",
            body={
                "id": "vip-gold",
                "name": "VIP Gold",
                "chat_ref": "-100999888",
                "enabled": False,
                "risk_multiplier": 1.0,
            },
        )
        assert code == 201

        res = hub.process_incoming_message(
            "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3385",
            provider_id="-100999888",
            telegram_chat_id=-100999888,
            bid=3373.8,
            ask=3374.0,
        )
        assert res["decision"]["action"] == "SKIP"
        assert res["decision"]["reason"] == "PROVIDER_DISABLED"
    finally:
        _stop_test_server(hub, server)


def test_settings_symbol_and_provider_validation_returns_400(tmp_path: Path) -> None:
    hub, server, base, _ = _start_test_server(tmp_path)
    try:
        bad_settings_payloads = [
            {"risk_rules": {"max_overall_drawdown_percent": 0}},
            {"risk_rules": {"risk_per_trade_percent": 150}},
            {"risk_rules": {"max_positions": 0}},
            {"risk_rules": "bad"},
            {"trade_rules": {"min_executable_rr": 0}},
            {"trade_rules": {"min_parser_confidence": 1.5}},
            {"trade_rules": {"signal_expiration_minutes": 0}},
            {"trade_rules": {"entry_tolerance_price": -1}},
            {"trade_rules": {"max_spread_price": -0.1}},
        ]
        for payload in bad_settings_payloads:
            code, body, _ = _http_json(f"{base}/api/settings", method="PUT", body=payload)
            assert code == 400, f"Expected 400 for {payload}, got {code}: {body}"

        bad_symbol_payloads = [
            {"tick_size": 0},
            {"tick_value": -1},
            {"volume_min": 0.1, "volume_max": 0.05},
            {"volume_step": 0},
            {"max_spread": -1},
            {"digits": -1},
        ]
        for payload in bad_symbol_payloads:
            code, body, _ = _http_json(f"{base}/api/symbols/XAUUSD", method="PUT", body=payload)
            assert code == 400, f"Expected 400 for {payload}, got {code}: {body}"

        # String allowed_symbols splits cleanly on commas instead of char-by-char
        code, prov_res, _ = _http_json(
            f"{base}/api/providers",
            method="POST",
            body={
                "id": "fx-csv",
                "name": "FX CSV",
                "allowed_symbols": " eurusd , gbpusd ",
            },
        )
        assert code == 201
        assert prov_res["provider"]["allowed_symbols"] == ["EURUSD", "GBPUSD"]

        # Non-list, non-string allowed_symbols returns 400
        code, _, _ = _http_json(
            f"{base}/api/providers",
            method="POST",
            body={"id": "bad-prov", "name": "Bad", "allowed_symbols": 12345},
        )
        assert code == 400
    finally:
        _stop_test_server(hub, server)


def test_hub_locked_mutation_methods(tmp_path: Path) -> None:
    from trade_copier.models import ProviderProfile, SymbolSpec

    hub = TradingHub(db_path=tmp_path / "locked.db")
    try:
        assert hub.set_mode(HubMode.SIMULATION) == HubMode.SIMULATION
        updated = hub.update_settings({"broker_suffix": "m", "risk_rules": {"risk_per_trade_percent": 0.75}})
        assert updated.broker_suffix == "m"
        assert updated.risk_rules.risk_per_trade_percent == 0.75

        prov = hub.upsert_provider(ProviderProfile(id="desk-2", name="Desk 2", chat_ref="@DeskTwo"))
        assert prov.id == "desk-2"
        assert hub.delete_provider("desk-2") is True
        assert hub.delete_provider("desk-2") is False

        spec = hub.upsert_symbol(SymbolSpec(canonical_symbol="XAUUSD", broker_symbol="GOLD.pro", max_spread=1.0, entry_tolerance=1.0, max_wait_deviation=8.0, digits=2, point=0.01, tick_size=0.01, tick_value=1.0))
        assert spec.broker_symbol == "GOLD.pro"
        symbols = hub.apply_broker_suffix(".raw")
        assert any(s.canonical_symbol == "EURUSD" and s.broker_symbol == "EURUSD.raw" for s in symbols)
    finally:
        hub.stop()
