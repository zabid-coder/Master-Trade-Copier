from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
from dataclasses import asdict, is_dataclass
from datetime import datetime
from enum import Enum
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import RiskRules
from .dedupe import DuplicateGuard
from .models import AccountSnapshot, BrokerSymbolInfo, MarketTick
from .orchestrator import TradeCopierEngine
from .runtime_config import default_data_dir, telegram_session_file


PROJECT_ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = PROJECT_ROOT / "web"
LOGO_PATH = PROJECT_ROOT / "MTC Logo.png"
MAX_REQUEST_BYTES = 1_000_000
duplicate_guard = DuplicateGuard()


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _number(payload: dict[str, Any], key: str, default: float) -> float:
    try:
        return float(payload.get(key, default))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} must be a number") from exc


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "MasterTradeCopier/0.1"

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            self._send_file(WEB_ROOT / "index.html", "text/html; charset=utf-8")
            return
        if path == "/styles.css":
            self._send_file(WEB_ROOT / "styles.css", "text/css; charset=utf-8")
            return
        if path == "/app.js":
            self._send_file(WEB_ROOT / "app.js", "text/javascript; charset=utf-8")
            return
        if path == "/manifest.webmanifest":
            self._send_file(WEB_ROOT / "manifest.webmanifest", "application/manifest+json; charset=utf-8")
            return
        if path == "/service-worker.js":
            self._send_file(WEB_ROOT / "service-worker.js", "text/javascript; charset=utf-8")
            return
        if path in {"/assets/mtc-logo.png", "/favicon.png"}:
            self._send_file(LOGO_PATH, "image/png")
            return
        if path == "/assets/mtc-icon-192.png":
            self._send_file(WEB_ROOT / "assets" / "mtc-icon-192.png", "image/png")
            return
        if path == "/assets/mtc-icon-512.png":
            self._send_file(WEB_ROOT / "assets" / "mtc-icon-512.png", "image/png")
            return
        if path == "/api/health":
            self._send_json({"status": "ok", "mode": "simulation"})
            return
        if path == "/api/status":
            self._send_json(self._runtime_status())
            return
        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/api/analyze":
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_REQUEST_BYTES:
                raise ValueError("Request body is empty or too large")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            response = self._analyze(payload)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except Exception as exc:  # pragma: no cover - keeps the local preview useful
            self._send_json({"error": f"Analysis failed: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self._send_json(response)

    def _analyze(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_text = str(payload.get("raw_text", "")).strip()
        if not raw_text:
            raise ValueError("Signal text is required")

        risk_percent = min(max(_number(payload, "risk_percent", 0.5), 0.1), 2.0)
        bid = _number(payload, "bid", 3373.8)
        ask = _number(payload, "ask", 3374.0)
        if bid <= 0 or ask <= 0 or ask < bid:
            raise ValueError("Bid and ask prices are invalid")

        account = AccountSnapshot(
            balance=_number(payload, "balance", 10_000.0),
            equity=_number(payload, "equity", 10_000.0),
            daily_realized_pnl=_number(payload, "daily_realized_pnl", 0.0),
            open_risk_percent=_number(payload, "open_risk_percent", 0.0),
            open_positions=int(_number(payload, "open_positions", 0)),
        )
        if account.balance <= 0 or account.equity <= 0:
            raise ValueError("Balance and equity must be positive")

        engine = TradeCopierEngine(
            risk_rules=RiskRules(risk_per_trade_percent=risk_percent),
            duplicate_guard=duplicate_guard,
        )
        symbol_info = BrokerSymbolInfo(
            canonical_symbol="XAUUSD",
            broker_symbol="XAUUSD",
            point=0.01,
            tick_size=0.01,
            tick_value=1.0,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            digits=2,
        )
        result = engine.analyze_message(
            raw_text=raw_text,
            provider_id=str(payload.get("provider_id", "demo-provider")).strip() or "demo-provider",
            tick=MarketTick(symbol="XAUUSD", bid=bid, ask=ask),
            telegram_chat_id="local-preview",
            telegram_message_id=int(datetime.now().timestamp() * 1000),
            account=account,
            symbol_info=symbol_info,
        )
        return {
            "mode": "simulation",
            "analyzed_at": datetime.now().astimezone().isoformat(),
            "risk_percent": risk_percent,
            "signal": _jsonable(result.signal),
            "validation": _jsonable(result.validation),
            "decision": _jsonable(result.decision),
        }

    def _runtime_status(self) -> dict[str, Any]:
        session_value = os.environ.get("MTC_TELEGRAM_SESSION", "").strip()
        session_path = Path(session_value) if session_value else default_data_dir() / "telegram" / "master_trade_copier"
        session_file = telegram_session_file(session_path)
        telegram_configured = bool(
            os.environ.get("MTC_TELEGRAM_API_ID", "").strip()
            and os.environ.get("MTC_TELEGRAM_API_HASH", "").strip()
        )
        telegram_connected = telegram_configured and session_file.is_file()
        mt5_available = importlib.util.find_spec("MetaTrader5") is not None
        return {
            "mode": "simulation",
            "platform": platform.system(),
            "telegram": {
                "configured": telegram_configured,
                "connected": telegram_connected,
                "adapter_installed": importlib.util.find_spec("telethon") is not None,
            },
            "mt5": {
                "adapter_installed": mt5_available,
                "supported_host": platform.system() == "Windows",
            },
            "pwa": {"installable": True},
        }

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._send_json({"error": "Asset not found"}, HTTPStatus.NOT_FOUND)
            return
        content = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        content = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _security_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'",
        )

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[MTC] {self.address_string()} - {format % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Master Trade Copier local dashboard.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8787, type=int)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    print(f"Master Trade Copier dashboard: http://{args.host}:{args.port}")
    print("Mode: local simulation (Telegram and MT5 are not connected)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
