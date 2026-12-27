from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from urllib.request import Request, urlopen

from trade_copier.hub import TradingHub
from trade_copier.web_server import create_server

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = REPO_ROOT / "web"


def _fetch(url: str) -> tuple[int, str, dict[str, str]]:
    req = Request(url, method="GET")
    with urlopen(req, timeout=5) as resp:
        return (
            resp.status,
            resp.read().decode("utf-8"),
            {k.lower(): v for k, v in resp.headers.items()},
        )


def test_static_web_routes_return_200_with_strict_csp(tmp_path: Path) -> None:
    hub = TradingHub(db_path=tmp_path / "mtc.db")
    server = create_server("127.0.0.1", 0, hub=hub)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        expected_csp = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'; connect-src 'self'"
        )
        for route in ("/", "/styles.css", "/app.js", "/manifest.webmanifest", "/service-worker.js"):
            code, body, headers = _fetch(f"{base}{route}")
            assert code == 200, f"{route} returned {code}"
            assert len(body) > 0, f"{route} returned empty body"
            assert headers.get("content-security-policy") == expected_csp
            assert headers.get("x-content-type-options") == "nosniff"
            assert headers.get("x-frame-options") == "DENY"
    finally:
        server.shutdown()
        server.server_close()
        hub.stop()


def test_index_html_has_no_csp_violating_inline_styles_or_handlers() -> None:
    html = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
    assert re.search(r"\bstyle\s*=", html, re.IGNORECASE) is None
    assert re.search(r"<style\b", html, re.IGNORECASE) is None
    assert re.search(r"\bon[a-z]+\s*=", html, re.IGNORECASE) is None
    # No inline script blocks (external script with src= is expected)
    for match in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.IGNORECASE | re.DOTALL):
        attrs, inner = match.group(1), match.group(2).strip()
        assert "src=" in attrs.lower(), "Found inline <script> without src"
        assert inner == "", "Found non-empty inline <script> body"

    # All 6 dedicated views exist
    for view in ("overview", "signal-lab", "positions", "journal", "channels", "settings"):
        assert f'data-view="{view}"' in html
        assert f'data-view-pane="{view}"' in html

    # Persistent top execution bar includes compact Account chip
    assert 'id="topAccountChip"' in html
    assert 'id="topAccountEquity"' in html
    assert 'id="topAccountMeta"' in html


def test_app_js_is_xss_and_csp_clean() -> None:
    js = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
    assert ".innerHTML" not in js
    assert ".outerHTML" not in js
    assert "insertAdjacentHTML" not in js
    assert 'setAttribute("style"' not in js
    assert "setAttribute('style'" not in js
    assert re.search(r"\.style\.", js) is None
    assert "document.write" not in js
    assert "JSON.stringify(res.result)" not in js
    assert "authData.pin_enabled && !authData.authenticated" in js
    assert "state.initialized && !state.locked && !options.skipFetch" in js


def test_manifest_uses_obsidian_dark_theme() -> None:
    manifest = json.loads((WEB_ROOT / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["background_color"] == "#0B0D10"
    assert manifest["theme_color"] == "#0B0D10"
    assert manifest["display"] == "standalone"
    assert "2.0.0" in manifest["description"]
    icon_srcs = {item["src"] for item in manifest["icons"]}
    assert "/assets/mtc-icon-192.png" in icon_srcs
    assert "/assets/mtc-icon-512.png" in icon_srcs


def test_service_worker_uses_v3_cache_and_skips_api() -> None:
    sw = (WEB_ROOT / "service-worker.js").read_text(encoding="utf-8")
    assert 'CACHE_NAME = "mtc-dashboard-v3"' in sw
    assert 'url.pathname.startsWith("/api/")' in sw
    assert "return;" in sw
