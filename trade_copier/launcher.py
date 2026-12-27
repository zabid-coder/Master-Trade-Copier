from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import sys
import tempfile
import threading
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from trade_copier import __version__
from trade_copier.hub import TradingHub
from trade_copier.models import HubMode, MarketTick
from trade_copier.runtime_config import TelegramRuntimeSettings, default_data_dir
from trade_copier.telegram_listener import TelegramConfig, TelegramSignalListener
from trade_copier.web_server import LOGO_PATH, WEB_ROOT, create_server

APP_NAME = "Master Trade Copier"
SMOKE_TEST_SIGNAL = """BUY GOLD 3372 - 3375
SL 3365
TP1 3385
TP2 3395
TP3 3410"""


def _browser_url(host: str, port: int) -> str:
    target_host = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
    if ":" in target_host and not target_host.startswith("["):
        target_host = f"[{target_host}]"
    return f"http://{target_host}:{port}"


def run_smoke_test() -> dict[str, Any]:
    """Run a deterministic offline verification inside a temporary directory."""
    with tempfile.TemporaryDirectory(prefix="mtc-smoke-") as tmp_dir:
        hub = TradingHub(db_path=Path(tmp_dir) / "smoke.db")
        try:
            symbols = hub.storage.list_symbols()
            analysis = hub.process_incoming_message(
                raw_text=SMOKE_TEST_SIGNAL,
                provider_id="gold-desk",
                bid=3373.8,
                ask=3374.0,
                execute=True,
            )
            executions = analysis.get("executions") or []
            entry_ok = (
                analysis.get("kind") == "signal"
                and (analysis.get("decision") or {}).get("action") == "ENTER"
                and any(bool(item.get("success")) for item in executions)
            )
            tick_result = hub.process_tick(MarketTick(symbol="XAUUSD", bid=3385.5, ask=3385.7))
            event_types = {ev.get("event_type") for ev in tick_result.get("position_events") or []}
            paper_roundtrip = entry_ok and "TP_PARTIAL_CLOSE" in event_types and "AUTO_BREAKEVEN" in event_types
            assets_ok = (WEB_ROOT / "index.html").is_file() and LOGO_PATH.is_file()
            success = len(symbols) >= 15 and paper_roundtrip and assets_ok
            return {
                "success": success,
                "name": APP_NAME,
                "version": __version__,
                "symbols": len(symbols),
                "paper_roundtrip": paper_roundtrip,
                "assets_ok": assets_ok,
            }
        finally:
            hub.stop()


def _log_telegram_warning(hub: TradingHub, message: str) -> None:
    print(f"[MTC Telegram] WARNING: {message}", flush=True)
    try:
        hub.storage.add_audit("WARNING", "telegram", message)
    except Exception:
        pass


class _TelegramBridge:
    """Runs TelegramSignalListener inside a dedicated daemon thread and asyncio loop."""

    def __init__(self, hub: TradingHub) -> None:
        self.hub = hub
        self._state_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_async: asyncio.Event | None = None
        self._stop_requested = threading.Event()

    def start(self) -> bool:
        if importlib.util.find_spec("telethon") is None:
            _log_telegram_warning(
                self.hub,
                'Telethon is not installed. Install with: pip install -e ".[telegram]" (dashboard continues running).',
            )
            return False

        try:
            settings = TelegramRuntimeSettings.from_environment(require_chats=True)
        except RuntimeError as exc:
            _log_telegram_warning(self.hub, f"{exc} (dashboard continues running without Telegram listener).")
            return False

        if not settings.session_file.is_file():
            _log_telegram_warning(
                self.hub,
                f"Telegram session not found at {settings.session_file}. Run scripts/connect_telegram.py first.",
            )
            return False

        self._stop_requested.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            args=(settings,),
            name="mtc-telegram-listener",
            daemon=True,
        )
        self._thread.start()
        return True

    def _run_loop(self, settings: TelegramRuntimeSettings) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        stop_async = asyncio.Event()
        with self._state_lock:
            if self._stop_requested.is_set():
                loop.close()
                return
            self._loop = loop
            self._stop_async = stop_async

        listener = TelegramSignalListener(
            TelegramConfig(
                api_id=settings.api_id,
                api_hash=settings.api_hash,
                session_name=str(settings.session_path),
            )
        )

        async def handle_message(payload: dict[str, Any]) -> None:
            raw_text = str(payload.get("raw_text", "")).strip()
            if not raw_text:
                return
            event_tag = "EDIT" if payload.get("edited") else "NEW"
            received = payload.get("received_at")
            received_dt = received if isinstance(received, datetime) else datetime.now(timezone.utc)
            try:
                result = self.hub.process_incoming_message(
                    raw_text=raw_text,
                    provider_id=str(payload.get("provider_id", "unknown")),
                    telegram_chat_id=payload.get("telegram_chat_id"),
                    telegram_message_id=payload.get("telegram_message_id"),
                    reply_to_message_id=payload.get("reply_to_message_id"),
                    received_at=received_dt,
                    execute=False,
                )
            except Exception as exc:
                _log_telegram_warning(self.hub, f"[{event_tag}] Failed to process Telegram message: {exc}")
                return

            if result.get("kind") == "command":
                cmd = result.get("command") or {}
                res = result.get("result") or {}
                print(
                    f"[MTC Telegram] [{event_tag}] COMMAND action={cmd.get('action')} "
                    f"applied={res.get('applied')} reason={res.get('reason')}",
                    flush=True,
                )
            else:
                sig = result.get("signal") or {}
                dec = result.get("decision") or {}
                print(
                    f"[MTC Telegram] [{event_tag}] SIGNAL id={result.get('signal_id')} "
                    f"symbol={sig.get('symbol')} direction={sig.get('direction')} "
                    f"action={dec.get('action')} reason={dec.get('reason')}",
                    flush=True,
                )

        print(
            f"[MTC Telegram] Listening to {len(settings.chats)} source(s) "
            f"(mode={self.hub.execution.current_mode().value}).",
            flush=True,
        )
        try:
            loop.run_until_complete(
                listener.listen_forever(list(settings.chats), handle_message, stop_event=stop_async)
            )
        except Exception as exc:
            _log_telegram_warning(self.hub, f"Telegram listener stopped unexpectedly: {exc}")
        finally:
            try:
                loop.close()
            finally:
                with self._state_lock:
                    self._loop = None
                    self._stop_async = None

    def stop(self) -> None:
        with self._state_lock:
            self._stop_requested.set()
            loop = self._loop
            stop_async = self._stop_async
        if loop is not None and stop_async is not None:
            try:
                loop.call_soon_threadsafe(stop_async.set)
            except RuntimeError:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="master-trade-copier",
        description=f"Run the {APP_NAME} v{__version__} standalone Trading Hub.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", default=8787, type=int, help="Bind port (default: 8787)")
    parser.add_argument("--db", default=None, help="Optional custom SQLite database path")
    browser_group = parser.add_mutually_exclusive_group()
    browser_group.add_argument(
        "--open-browser",
        action="store_true",
        help="Open the dashboard URL in the default web browser on startup",
    )
    browser_group.add_argument(
        "--no-browser",
        action="store_true",
        help="Disable automatic browser launch (even for packaged builds)",
    )
    parser.add_argument(
        "--with-telegram",
        action="store_true",
        help="Start the Telegram signal listener in a background thread",
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Run a deterministic offline self-check, emit JSON, and exit",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)

    if args.smoke_test:
        payload = run_smoke_test()
        print(json.dumps(payload), flush=True)
        return 0 if payload["success"] else 1

    db_path = Path(args.db).expanduser() if args.db else default_data_dir() / "mtc.db"
    hub = TradingHub(db_path=db_path)
    hub.start_background_loop()

    telegram_bridge: _TelegramBridge | None = None
    if args.with_telegram:
        telegram_bridge = _TelegramBridge(hub)
        telegram_bridge.start()

    server = create_server(args.host, args.port, hub=hub)
    url = _browser_url(args.host, server.server_port)
    print(f"{APP_NAME} v{__version__} running at {url}", flush=True)
    print(f"Mode: {hub.execution.current_mode().value} | Database: {db_path}", flush=True)
    if hub.execution.current_mode() == HubMode.SIMULATION:
        print("Safety: Simulation mode active (paper ledger only; MT5 orders disabled).", flush=True)

    browser_timer: threading.Timer | None = None
    should_open_browser = args.open_browser or (getattr(sys, "frozen", False) and not args.no_browser)
    if should_open_browser:
        browser_timer = threading.Timer(0.6, lambda: webbrowser.open(url))
        browser_timer.daemon = True

    try:
        if browser_timer is not None:
            browser_timer.start()
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Master Trade Copier...", flush=True)
    finally:
        if browser_timer is not None:
            browser_timer.cancel()
        if telegram_bridge is not None:
            telegram_bridge.stop()
        server.shutdown()
        server.server_close()
        hub.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
