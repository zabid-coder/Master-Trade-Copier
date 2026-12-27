from __future__ import annotations

import argparse
import json
import queue
import re
import sys
import threading
import time
from dataclasses import replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .auth import DEFAULT_SESSION_TTL_SECONDS, SESSION_COOKIE_NAME
from .config import PositionManagementRules, RiskRules, SessionRules, TradeRules
from .hub import TradingHub, jsonable
from .models import (
    AccountSnapshot,
    HubMode,
    ManagementAction,
    MarketTick,
    ProviderProfile,
    SignalStatus,
    SymbolSpec,
)
from .mt5_adapter import MT5ConnectionError


def _resolve_bundle_root() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[1]


PROJECT_ROOT = _resolve_bundle_root()
WEB_ROOT = PROJECT_ROOT / "web"
LOGO_PATH = PROJECT_ROOT / "MTC Logo.png"
MAX_REQUEST_BYTES = 1_000_000
SSE_KEEPALIVE_SECONDS = 15.0

_WAITING_CANCEL_RE = re.compile(r"^/api/waiting/(\d+)/cancel$")
_POSITION_ACTION_RE = re.compile(r"^/api/positions/(\d+)/action$")
_PROVIDER_ITEM_RE = re.compile(r"^/api/providers/([^/]+)$")
_SYMBOL_ITEM_RE = re.compile(r"^/api/symbols/([^/]+)$")

_ACTION_ALIASES: dict[str, ManagementAction] = {
    "BE": ManagementAction.MOVE_SL_BREAKEVEN,
    "BREAKEVEN": ManagementAction.MOVE_SL_BREAKEVEN,
    "MOVE_SL_BREAKEVEN": ManagementAction.MOVE_SL_BREAKEVEN,
    "CLOSE": ManagementAction.CLOSE_FULL,
    "CLOSE_FULL": ManagementAction.CLOSE_FULL,
    "CLOSE_ALL": ManagementAction.CLOSE_FULL,
    "HALF": ManagementAction.CLOSE_PARTIAL,
    "CLOSE_HALF": ManagementAction.CLOSE_PARTIAL,
    "CLOSE_PARTIAL": ManagementAction.CLOSE_PARTIAL,
    "MODIFY_SL": ManagementAction.MODIFY_SL,
    "SL": ManagementAction.MODIFY_SL,
    "MODIFY_TP": ManagementAction.MODIFY_TP,
    "TP": ManagementAction.MODIFY_TP,
    "REMOVE_SL": ManagementAction.REMOVE_SL,
}


def _number(payload: dict[str, Any], key: str, default: float) -> float:
    raw = payload.get(key, default)
    if raw is None or raw == "":
        return float(default)
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} must be a number") from exc


def _opt_number(payload: dict[str, Any], key: str) -> float | None:
    if key not in payload or payload[key] is None or payload[key] == "":
        return None
    try:
        return float(payload[key])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} must be a number") from exc


def _int_query(params: dict[str, list[str]], key: str, default: int, *, minimum: int = 1, maximum: int = 5000) -> int:
    raw = params.get(key, [None])[0]
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be an integer") from exc
    return max(minimum, min(val, maximum))


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower().strip()).strip("-")
    return slug or f"provider-{int(time.time())}"


class MTCHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[BaseHTTPRequestHandler],
        hub: TradingHub,
    ) -> None:
        self.hub = hub
        self.shutdown_event = threading.Event()
        super().__init__(server_address, handler_class)

    def shutdown(self) -> None:
        self.shutdown_event.set()
        super().shutdown()


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = f"MasterTradeCopier/{__version__}"
    protocol_version = "HTTP/1.1"

    @property
    def hub(self) -> TradingHub:
        server = self.server
        assert isinstance(server, MTCHTTPServer)
        return server.hub

    @property
    def shutdown_event(self) -> threading.Event:
        server = self.server
        assert isinstance(server, MTCHTTPServer)
        return server.shutdown_event

    # ------------------------------------------------------------------
    # HTTP method dispatch
    # ------------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        if self._serve_static(path):
            return
        if path == "/api/health":
            self._send_json(
                {
                    "status": "ok",
                    "version": __version__,
                    "mode": self.hub.execution.current_mode().value,
                }
            )
            return
        if path == "/api/auth/status":
            self._send_json(
                {
                    "pin_enabled": self.hub.auth.is_pin_enabled(),
                    "authenticated": (not self.hub.auth.is_pin_enabled())
                    or self.hub.auth.is_authenticated(self.headers),
                }
            )
            return
        if not path.startswith("/api/"):
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return
        if not self._require_auth():
            return

        try:
            if path == "/api/status":
                self._send_json(self.hub.status_payload())
                return
            if path == "/api/events":
                self._handle_sse()
                return
            if path == "/api/signals":
                limit = _int_query(params, "limit", 100)
                action = params.get("action", [None])[0] or None
                provider_id = params.get("provider_id", [None])[0] or None
                self._send_json(
                    {
                        "signals": self.hub.storage.list_signals(
                            limit=limit,
                            action=action,
                            provider_id=provider_id,
                        )
                    }
                )
                return
            if path == "/api/signals/export.csv":
                limit = _int_query(params, "limit", 1000)
                csv_body = self.hub.storage.export_signals_csv(limit=limit).encode("utf-8")
                self._send_bytes(
                    csv_body,
                    "text/csv; charset=utf-8",
                    extra_headers={"Content-Disposition": 'attachment; filename="mtc-signals.csv"'},
                )
                return
            if path == "/api/waiting":
                self._send_json({"waiting": self.hub.storage.list_waiting_signals()})
                return
            if path == "/api/positions":
                open_only_raw = (params.get("open_only", [""])[0] or "").lower()
                open_only = open_only_raw in {"1", "true", "yes"}
                status = params.get("status", [None])[0] or None
                positions = self.hub.storage.list_positions(status=status, open_only=open_only)
                events = self.hub.storage.list_position_events(limit=50)
                self._send_json({"positions": jsonable(positions), "events": events})
                return
            if path == "/api/providers":
                providers = [p.to_dict() for p in self.hub.storage.list_providers()]
                self._send_json({"providers": providers})
                return
            if path == "/api/symbols":
                settings = self.hub.storage.load_settings()
                symbols = [s.to_dict() for s in self.hub.storage.list_symbols()]
                self._send_json({"broker_suffix": settings.broker_suffix, "symbols": symbols})
                return
            if path == "/api/settings":
                data = self.hub.storage.load_settings().to_dict()
                data["paper_account"] = self.hub.storage.get_setting_raw("paper_account", {})
                self._send_json(data)
                return
            if path == "/api/analytics":
                self._send_json(self.hub.storage.compute_analytics())
                return
            if path == "/api/audit":
                limit = _int_query(params, "limit", 100)
                self._send_json({"logs": self.hub.storage.list_audit_logs(limit=limit)})
                return
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except Exception as exc:  # pragma: no cover - safeguard for unexpected runtime errors
            self._send_json({"error": f"Request failed: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch_mutating("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch_mutating("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch_mutating("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch_mutating("DELETE")

    def _dispatch_mutating(self, method: str) -> None:
        path = urlparse(self.path).path
        if not path.startswith("/api/"):
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return
        if not self.hub.auth.check_csrf_origin(self.headers, self.headers.get("Host", "")):
            self._send_json({"error": "Origin rejected by CSRF protection"}, HTTPStatus.FORBIDDEN)
            return

        # Auth endpoints
        if method == "POST" and path == "/api/auth/login":
            self._handle_login()
            return
        if method == "POST" and path == "/api/auth/logout":
            self._handle_logout()
            return
        if method == "POST" and path == "/api/auth/pin":
            if self.hub.auth.is_pin_enabled() and not self.hub.auth.verify_request(self.headers):
                self._send_json({"error": "Authentication required"}, HTTPStatus.UNAUTHORIZED)
                return
            self._handle_set_pin()
            return

        if not self._require_auth():
            return

        try:
            if method == "POST" and path == "/api/analyze":
                self._handle_analyze(self._read_json_body(allow_empty=False))
                return
            if method == "POST" and path == "/api/tick":
                self._handle_tick(self._read_json_body(allow_empty=False))
                return
            if method == "POST" and path == "/api/hub/mode":
                self._handle_set_mode(self._read_json_body(allow_empty=False))
                return
            if method == "POST" and path == "/api/hub/kill-switch":
                self._handle_kill_switch(self._read_json_body(allow_empty=False))
                return
            if method == "POST" and path == "/api/providers":
                self._handle_create_provider(self._read_json_body(allow_empty=False))
                return
            if method == "POST" and path == "/api/symbols/suffix":
                self._handle_symbol_suffix(self._read_json_body(allow_empty=False))
                return
            if method == "PUT" and path == "/api/settings":
                self._handle_update_settings(self._read_json_body(allow_empty=False))
                return
            if method == "POST" and path == "/api/settings/reset-paper":
                self._handle_reset_paper(self._read_json_body(allow_empty=True))
                return

            match_cancel = _WAITING_CANCEL_RE.fullmatch(path)
            if method == "POST" and match_cancel:
                self._handle_cancel_waiting(int(match_cancel.group(1)))
                return

            match_pos_action = _POSITION_ACTION_RE.fullmatch(path)
            if method == "POST" and match_pos_action:
                self._handle_position_action(int(match_pos_action.group(1)), self._read_json_body(allow_empty=False))
                return

            match_provider = _PROVIDER_ITEM_RE.fullmatch(path)
            if match_provider:
                provider_id = unquote(match_provider.group(1))
                if method == "PATCH":
                    self._handle_update_provider(provider_id, self._read_json_body(allow_empty=False))
                    return
                if method == "DELETE":
                    self._handle_delete_provider(provider_id)
                    return

            match_symbol = _SYMBOL_ITEM_RE.fullmatch(path)
            if method == "PUT" and match_symbol:
                canonical = unquote(match_symbol.group(1)).upper().strip()
                self._handle_update_symbol(canonical, self._read_json_body(allow_empty=False))
                return
        except PermissionError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        except MT5ConnectionError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
            return
        except LookupError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            return
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except Exception as exc:  # pragma: no cover - defensive runtime barrier
            self._send_json({"error": f"Operation failed: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    # ------------------------------------------------------------------
    # Route handlers
    # ------------------------------------------------------------------
    def _handle_login(self) -> None:
        try:
            payload = self._read_json_body(allow_empty=False)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        pin = str(payload.get("pin", "")).strip()
        if self.hub.auth.is_pin_enabled() and not self.hub.auth.verify_pin(pin):
            self._send_json({"error": "Invalid PIN", "authenticated": False}, HTTPStatus.UNAUTHORIZED)
            return
        token = self.hub.auth.create_session_token()
        cookie = (
            f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; "
            f"Path=/; Max-Age={DEFAULT_SESSION_TTL_SECONDS}"
        )
        self._send_json(
            {
                "authenticated": True,
                "pin_enabled": self.hub.auth.is_pin_enabled(),
                "token": token,
            },
            extra_headers={"Set-Cookie": cookie},
        )

    def _handle_logout(self) -> None:
        clear_cookie = f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
        self._send_json({"authenticated": False}, extra_headers={"Set-Cookie": clear_cookie})

    def _handle_set_pin(self) -> None:
        try:
            payload = self._read_json_body(allow_empty=False)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        raw_pin = payload.get("pin")
        disable = payload.get("enabled") is False or payload.get("disable") is True or raw_pin in (None, "")
        if disable:
            self.hub.auth.disable_pin()
            self.hub.storage.add_audit("INFO", "auth", "Dashboard PIN lock disabled.")
            clear_cookie = f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
            self._send_json(
                {"pin_enabled": False, "authenticated": True},
                extra_headers={"Set-Cookie": clear_cookie},
            )
            return
        try:
            self.hub.auth.set_pin(str(raw_pin))
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self.hub.storage.add_audit("INFO", "auth", "Dashboard PIN lock enabled/updated.")
        token = self.hub.auth.create_session_token()
        cookie = (
            f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; "
            f"Path=/; Max-Age={DEFAULT_SESSION_TTL_SECONDS}"
        )
        self._send_json(
            {"pin_enabled": True, "authenticated": True, "token": token},
            extra_headers={"Set-Cookie": cookie},
        )

    def _handle_analyze(self, payload: dict[str, Any]) -> None:
        raw_text = str(payload.get("raw_text", "")).strip()
        if not raw_text:
            raise ValueError("Signal text is required")

        provider_id = str(payload.get("provider_id", "gold-desk")).strip() or "gold-desk"
        symbol = str(payload.get("symbol")).strip() if payload.get("symbol") else None
        bid = _opt_number(payload, "bid")
        ask = _opt_number(payload, "ask")
        execute = bool(payload.get("execute", False))

        acct_keys = (
            "balance",
            "equity",
            "daily_realized_pnl",
            "open_risk_percent",
            "open_positions",
            "floating_pnl",
            "peak_equity",
            "daily_starting_equity",
        )
        account_override: AccountSnapshot | None = None
        if any(key in payload for key in acct_keys):
            base = self.hub.account_snapshot()
            balance = _number(payload, "balance", base.balance or 10_000.0)
            equity = _number(payload, "equity", base.equity or balance)
            if balance <= 0 or equity <= 0:
                raise ValueError("Balance and equity must be positive")
            account_override = AccountSnapshot(
                balance=balance,
                equity=equity,
                daily_realized_pnl=_number(payload, "daily_realized_pnl", base.daily_realized_pnl),
                open_risk_percent=_number(payload, "open_risk_percent", base.open_risk_percent),
                open_positions=int(_number(payload, "open_positions", base.open_positions)),
                floating_pnl=_number(payload, "floating_pnl", base.floating_pnl),
                peak_equity=_opt_number(payload, "peak_equity"),
                daily_starting_equity=_opt_number(payload, "daily_starting_equity"),
            )

        msg_id_raw = payload.get("telegram_message_id")
        reply_id_raw = payload.get("reply_to_message_id")
        result = self.hub.process_incoming_message(
            raw_text=raw_text,
            provider_id=provider_id,
            bid=bid,
            ask=ask,
            symbol=symbol,
            telegram_chat_id=payload.get("telegram_chat_id"),
            telegram_message_id=int(msg_id_raw) if msg_id_raw is not None else None,
            reply_to_message_id=int(reply_id_raw) if reply_id_raw is not None else None,
            execute=execute,
            account_override=account_override,
        )
        self._send_json(result)

    def _handle_tick(self, payload: dict[str, Any]) -> None:
        symbol = str(payload.get("symbol", "XAUUSD")).upper().strip() or "XAUUSD"
        bid = _opt_number(payload, "bid")
        ask = _opt_number(payload, "ask")
        if bid is None or ask is None:
            raise ValueError("bid and ask are required")
        result = self.hub.process_tick(MarketTick(symbol=symbol, bid=bid, ask=ask))
        self._send_json(result)

    def _handle_cancel_waiting(self, signal_id: int) -> None:
        sig = self.hub.storage.get_signal(signal_id)
        if sig is None:
            raise LookupError(f"Waiting signal {signal_id} not found")
        if sig["status"] != SignalStatus.WAITING_ENTRY.value:
            raise ValueError(f"Signal {signal_id} is in status {sig['status']}, not WAITING_ENTRY")
        self.hub.storage.update_signal_status(signal_id, SignalStatus.CANCELLED)
        self.hub.storage.add_audit("INFO", "waiting", f"Manually cancelled waiting signal {signal_id}.")
        self.hub.event_bus.publish("waiting", {"cancelled_id": signal_id})
        self._send_json({"cancelled": True, "id": signal_id})

    def _handle_position_action(self, position_id: int, payload: dict[str, Any]) -> None:
        raw_action = str(payload.get("action", "")).upper().strip()
        action = _ACTION_ALIASES.get(raw_action)
        if action is None:
            raise ValueError(f"Unsupported position action: {raw_action}")
        close_percent = _opt_number(payload, "close_percent")
        if raw_action in {"HALF", "CLOSE_HALF"} and close_percent is None:
            close_percent = 50.0
        price = _opt_number(payload, "price")
        res = self.hub.position_manager().manual_action(
            position_id,
            action,
            close_percent=close_percent,
            price=price,
        )
        if res.get("reason") == "POSITION_NOT_FOUND":
            raise LookupError(f"Open position {position_id} not found")
        if res.get("applied"):
            self.hub._record_equity_snapshot()
            self.hub.event_bus.publish("position", res)
        self._send_json(res)

    def _handle_create_provider(self, payload: dict[str, Any]) -> None:
        name = str(payload.get("name", "")).strip()
        if not name:
            raise ValueError("Provider name is required")
        pid = _slugify(str(payload.get("id") or name))
        multiplier = _number(payload, "risk_multiplier", 1.0)
        if multiplier <= 0:
            raise ValueError("risk_multiplier must be positive")
        allowed_raw = payload.get("allowed_symbols") or []
        allowed = tuple(str(s).upper().strip() for s in allowed_raw if str(s).strip())
        provider = ProviderProfile(
            id=pid,
            name=name,
            chat_ref=str(payload.get("chat_ref", "")).strip(),
            enabled=bool(payload.get("enabled", True)),
            risk_multiplier=multiplier,
            allowed_symbols=allowed,
        )
        saved = self.hub.storage.upsert_provider(provider)
        self.hub.storage.add_audit("INFO", "provider", f"Upserted provider '{saved.id}'.", saved.to_dict())
        self.hub.event_bus.publish("status", {"provider_id": saved.id})
        self._send_json({"provider": saved.to_dict()}, HTTPStatus.CREATED)

    def _handle_update_provider(self, provider_id: str, payload: dict[str, Any]) -> None:
        existing = self.hub.storage.get_provider(provider_id)
        if existing is None:
            raise LookupError(f"Provider '{provider_id}' not found")
        multiplier = (
            _number(payload, "risk_multiplier", existing.risk_multiplier)
            if "risk_multiplier" in payload
            else existing.risk_multiplier
        )
        if multiplier <= 0:
            raise ValueError("risk_multiplier must be positive")
        allowed = existing.allowed_symbols
        if "allowed_symbols" in payload:
            raw_allowed = payload.get("allowed_symbols") or []
            allowed = tuple(str(s).upper().strip() for s in raw_allowed if str(s).strip())
        updated = replace(
            existing,
            name=str(payload["name"]).strip() if "name" in payload else existing.name,
            chat_ref=str(payload["chat_ref"]).strip() if "chat_ref" in payload else existing.chat_ref,
            enabled=bool(payload["enabled"]) if "enabled" in payload else existing.enabled,
            risk_multiplier=multiplier,
            allowed_symbols=allowed,
        )
        saved = self.hub.storage.upsert_provider(updated)
        self.hub.storage.add_audit("INFO", "provider", f"Updated provider '{saved.id}'.", saved.to_dict())
        self.hub.event_bus.publish("status", {"provider_id": saved.id})
        self._send_json({"provider": saved.to_dict()})

    def _handle_delete_provider(self, provider_id: str) -> None:
        deleted = self.hub.storage.delete_provider(provider_id)
        if not deleted:
            raise LookupError(f"Provider '{provider_id}' not found")
        self.hub.storage.add_audit("INFO", "provider", f"Deleted provider '{provider_id}'.")
        self.hub.event_bus.publish("status", {"deleted_provider_id": provider_id})
        self._send_json({"deleted": True, "id": provider_id})

    def _handle_symbol_suffix(self, payload: dict[str, Any]) -> None:
        suffix = str(payload.get("suffix", payload.get("broker_suffix", ""))).strip()
        symbols = self.hub.storage.apply_broker_suffix(suffix)
        self.hub.storage.add_audit("INFO", "symbol", f"Applied global broker suffix '{suffix}'.")
        self.hub.event_bus.publish("status", {"broker_suffix": suffix})
        self._send_json({"broker_suffix": suffix, "symbols": [s.to_dict() for s in symbols]})

    def _handle_update_symbol(self, canonical: str, payload: dict[str, Any]) -> None:
        existing = self.hub.storage.get_symbol(canonical)
        merged = existing.to_dict() if existing is not None else {"canonical_symbol": canonical}
        merged.update(payload)
        merged["canonical_symbol"] = canonical
        spec = SymbolSpec.from_dict(merged)
        saved = self.hub.storage.upsert_symbol(spec)
        self.hub.storage.add_audit("INFO", "symbol", f"Updated symbol mapping for {canonical}.", saved.to_dict())
        self.hub.event_bus.publish("status", {"symbol": canonical})
        self._send_json({"symbol": saved.to_dict()})

    def _handle_update_settings(self, payload: dict[str, Any]) -> None:
        current = self.hub.storage.load_settings()
        trade_data = {**current.trade_rules.to_dict(), **(payload.get("trade_rules") or {})}
        risk_data = {**current.risk_rules.to_dict(), **(payload.get("risk_rules") or {})}
        pos_data = {**current.position_rules.to_dict(), **(payload.get("position_rules") or {})}
        session_data = {**current.session_rules.to_dict(), **(payload.get("session_rules") or {})}
        updated = replace(
            current,
            broker_suffix=str(payload["broker_suffix"]).strip() if "broker_suffix" in payload else current.broker_suffix,
            persist_live_mode=bool(payload["persist_live_mode"])
            if "persist_live_mode" in payload
            else current.persist_live_mode,
            trade_rules=TradeRules.from_dict(trade_data),
            risk_rules=RiskRules.from_dict(risk_data),
            position_rules=PositionManagementRules.from_dict(pos_data),
            session_rules=SessionRules.from_dict(session_data),
        )
        self.hub.storage.save_settings(updated)
        if "broker_suffix" in payload:
            self.hub.storage.apply_broker_suffix(updated.broker_suffix)
        self.hub.storage.add_audit("INFO", "settings", "Updated hub settings.")
        self.hub.event_bus.publish("status", {"settings_updated": True})
        self._send_json(updated.to_dict())

    def _handle_reset_paper(self, payload: dict[str, Any]) -> None:
        balance = _number(payload, "balance", 10_000.0)
        clear_history = bool(payload.get("clear_history", False))
        acct = self.hub.reset_paper_account(balance=balance, clear_history=clear_history)
        self._send_json({"account": acct})

    def _handle_set_mode(self, payload: dict[str, Any]) -> None:
        raw_mode = str(payload.get("mode", "")).upper().strip()
        if not raw_mode:
            raise ValueError("mode is required")
        confirm_phrase = payload.get("confirm_phrase")
        mode = self.hub.execution.set_mode(HubMode(raw_mode), confirm_phrase=confirm_phrase)
        self.hub.event_bus.publish("status", {"mode": mode.value})
        self._send_json({"mode": mode.value})

    def _handle_kill_switch(self, payload: dict[str, Any]) -> None:
        active = bool(payload.get("active", True))
        if active:
            reason = str(payload.get("reason", "Emergency kill-switch triggered")).strip() or "Emergency kill-switch triggered"
            close_all = bool(payload.get("close_all", payload.get("close_all_positions", False)))
            cancel_waiting = bool(payload.get("cancel_waiting", payload.get("cancel_all_waiting", False)))
            summary = self.hub.execution.trip_kill_switch(
                reason,
                close_all=close_all,
                cancel_waiting=cancel_waiting,
            )
            if close_all:
                self.hub._record_equity_snapshot()
            self.hub.event_bus.publish("kill_switch", summary)
            self.hub.event_bus.publish("status", {"kill_switch_active": True})
            self._send_json(summary)
            return
        self.hub.execution.reset_kill_switch()
        summary = {"active": False, "reason": ""}
        self.hub.event_bus.publish("kill_switch", summary)
        self.hub.event_bus.publish("status", {"kill_switch_active": False})
        self._send_json(summary)

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self._security_headers(cache_control="no-cache")
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        subscriber = self.hub.event_bus.subscribe()
        last_ping = time.monotonic()
        try:
            initial = json.dumps(self.hub.status_payload())
            self.wfile.write(f"event: status\ndata: {initial}\n\n".encode("utf-8"))
            self.wfile.flush()

            while not self.shutdown_event.is_set():
                try:
                    event = subscriber.get(timeout=0.5)
                    chunk = f"event: {event['event']}\ndata: {json.dumps(event)}\n\n".encode("utf-8")
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    last_ping = time.monotonic()
                except queue.Empty:
                    if time.monotonic() - last_ping >= SSE_KEEPALIVE_SECONDS:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        last_ping = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return
        finally:
            self.hub.event_bus.unsubscribe(subscriber)
            self.close_connection = True

    # ------------------------------------------------------------------
    # Static assets & helpers
    # ------------------------------------------------------------------
    def _serve_static(self, path: str) -> bool:
        routes: dict[str, tuple[Path, str]] = {
            "/": (WEB_ROOT / "index.html", "text/html; charset=utf-8"),
            "/index.html": (WEB_ROOT / "index.html", "text/html; charset=utf-8"),
            "/styles.css": (WEB_ROOT / "styles.css", "text/css; charset=utf-8"),
            "/app.js": (WEB_ROOT / "app.js", "text/javascript; charset=utf-8"),
            "/manifest.webmanifest": (WEB_ROOT / "manifest.webmanifest", "application/manifest+json; charset=utf-8"),
            "/service-worker.js": (WEB_ROOT / "service-worker.js", "text/javascript; charset=utf-8"),
            "/assets/mtc-logo.png": (LOGO_PATH, "image/png"),
            "/favicon.png": (LOGO_PATH, "image/png"),
            "/assets/mtc-icon-192.png": (WEB_ROOT / "assets" / "mtc-icon-192.png", "image/png"),
            "/assets/mtc-icon-512.png": (WEB_ROOT / "assets" / "mtc-icon-512.png", "image/png"),
        }
        entry = routes.get(path)
        if entry is None:
            return False
        self._send_file(entry[0], entry[1])
        return True

    def _require_auth(self) -> bool:
        if self.hub.auth.verify_request(self.headers):
            return True
        self._send_json({"error": "Authentication required"}, HTTPStatus.UNAUTHORIZED)
        return False

    def _read_json_body(self, *, allow_empty: bool) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0").strip()
        try:
            length = int(raw_len) if raw_len else 0
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header") from exc
        if length < 0 or length > MAX_REQUEST_BYTES:
            raise ValueError("Request body is too large")
        if length == 0:
            if allow_empty:
                return {}
            raise ValueError("Request body is empty")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._send_json({"error": "Asset not found"}, HTTPStatus.NOT_FOUND)
            return
        self._send_bytes(path.read_bytes(), content_type)

    def _send_bytes(
        self,
        content: bytes,
        content_type: str,
        status: HTTPStatus = HTTPStatus.OK,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(content)

    def _send_json(
        self,
        payload: dict[str, Any],
        status: HTTPStatus = HTTPStatus.OK,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        content = json.dumps(payload).encode("utf-8")
        self._send_bytes(
            content,
            "application/json; charset=utf-8",
            status=status,
            extra_headers=extra_headers,
        )

    def _security_headers(self, *, cache_control: str = "no-store") -> None:
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'",
        )

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[MTC] {self.address_string()} - {format % args}")


def create_server(host: str = "127.0.0.1", port: int = 8787, hub: TradingHub | None = None) -> MTCHTTPServer:
    """Create a testable ThreadingHTTPServer bound to the supplied TradingHub instance."""
    resolved_hub = hub if hub is not None else TradingHub()
    return MTCHTTPServer((host, port), DashboardHandler, resolved_hub)


def main() -> None:
    parser = argparse.ArgumentParser(description=f"Run the Master Trade Copier v{__version__} Trading Hub.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8787, type=int)
    args = parser.parse_args()

    hub = TradingHub()
    hub.start_background_loop()
    server = create_server(args.host, args.port, hub=hub)
    print(f"Master Trade Copier v{__version__} dashboard: http://{args.host}:{args.port}")
    print(f"Mode: {hub.execution.current_mode().value}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        hub.stop()


if __name__ == "__main__":
    main()
