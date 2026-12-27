from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from collections.abc import Mapping
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlparse

from .storage import Storage

PIN_HASH_KEY = "auth_pin_hash"
PIN_DISABLED_KEY = "auth_pin_disabled"
SIGNING_SECRET_KEY = "auth_signing_secret"
SESSION_COOKIE_NAME = "mtc_session"
PBKDF2_ITERATIONS = 200_000
DEFAULT_SESSION_TTL_SECONDS = 86400 * 7
MIN_PIN_LENGTH = 4
_LOCALHOST_ALIASES = frozenset({"localhost", "127.0.0.1", "::1"})


def _header_get(headers: Mapping[str, str], name: str) -> str:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return str(value)
    return ""


def _parse_host_port(netloc: str, scheme: str = "") -> tuple[str, int | None]:
    raw = netloc.strip().lower()
    if not raw:
        return "", None
    parsed = urlparse(f"{scheme or 'http'}://{raw}")
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        return host, None
    if port is None and scheme:
        if scheme == "https":
            port = 443
        elif scheme == "http":
            port = 80
    return host, port


def _origin_matches_host(origin_url: str, host_header: str) -> bool:
    if not origin_url or origin_url.strip().lower() == "null":
        return False
    parsed_origin = urlparse(origin_url.strip())
    if not parsed_origin.netloc:
        return False
    origin_netloc = parsed_origin.netloc.strip().lower()
    target_netloc = host_header.strip().lower()
    if not target_netloc:
        return False
    if origin_netloc == target_netloc:
        return True

    origin_host, origin_port = _parse_host_port(origin_netloc, parsed_origin.scheme.lower())
    target_host, target_port = _parse_host_port(target_netloc, parsed_origin.scheme.lower())
    if not origin_host or not target_host:
        return False
    if origin_host == target_host and origin_port == target_port:
        return True
    if origin_host in _LOCALHOST_ALIASES and target_host in _LOCALHOST_ALIASES and origin_port == target_port:
        return True
    return False


def _extract_cookie_value(cookie_header: str, name: str) -> str:
    if not cookie_header:
        return ""
    try:
        jar: SimpleCookie[str] = SimpleCookie()
        jar.load(cookie_header)
        morsel = jar.get(name)
        if morsel is not None:
            return morsel.value
    except CookieError:
        pass
    for part in cookie_header.split(";"):
        if "=" not in part:
            continue
        key, val = part.split("=", 1)
        if key.strip() == name:
            return val.strip()
    return ""


class AuthManager:
    """Optional PBKDF2 PIN lock, HMAC-SHA256 session tokens, Bearer/Cookie auth, and CSRF check."""

    def __init__(self, storage: Storage) -> None:
        self.storage = storage
        self._seed_from_env()

    def _seed_from_env(self) -> None:
        env_pin = os.environ.get("MTC_ACCESS_PIN", "").strip()
        if not env_pin:
            return
        if self.storage.get_setting_raw(PIN_HASH_KEY):
            return
        if self.storage.get_setting_raw(PIN_DISABLED_KEY, False):
            return
        if len(env_pin) < MIN_PIN_LENGTH:
            self.storage.add_audit(
                "WARNING",
                "auth",
                f"Ignored MTC_ACCESS_PIN shorter than {MIN_PIN_LENGTH} characters.",
            )
            return
        self.set_pin(env_pin)

    def _signing_secret(self) -> bytes:
        raw = self.storage.get_setting_raw(SIGNING_SECRET_KEY)
        if isinstance(raw, str) and len(raw) >= 32:
            return bytes.fromhex(raw)
        new_hex = secrets.token_hex(32)
        self.storage.set_setting_raw(SIGNING_SECRET_KEY, new_hex)
        return bytes.fromhex(new_hex)

    def _rotate_signing_secret(self) -> None:
        self.storage.set_setting_raw(SIGNING_SECRET_KEY, secrets.token_hex(32))

    def is_pin_enabled(self) -> bool:
        stored = self.storage.get_setting_raw(PIN_HASH_KEY)
        return isinstance(stored, str) and bool(stored.strip())

    def set_pin(self, pin: str) -> None:
        cleaned = str(pin).strip()
        if len(cleaned) < MIN_PIN_LENGTH:
            raise ValueError(f"PIN must be at least {MIN_PIN_LENGTH} characters.")
        salt = secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", cleaned.encode("utf-8"), salt, PBKDF2_ITERATIONS)
        encoded = f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"
        self.storage.set_setting_raw(PIN_HASH_KEY, encoded)
        self.storage.delete_setting_raw(PIN_DISABLED_KEY)
        self._rotate_signing_secret()

    def disable_pin(self) -> None:
        self.storage.delete_setting_raw(PIN_HASH_KEY)
        self.storage.set_setting_raw(PIN_DISABLED_KEY, True)
        self._rotate_signing_secret()

    def verify_pin(self, pin: str) -> bool:
        stored = self.storage.get_setting_raw(PIN_HASH_KEY)
        if not isinstance(stored, str) or not stored:
            return False
        parts = stored.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        try:
            iterations = int(parts[1])
            salt = bytes.fromhex(parts[2])
            expected_hex = parts[3]
        except ValueError:
            return False
        cleaned = str(pin).strip()
        actual_dk = hashlib.pbkdf2_hmac("sha256", cleaned.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual_dk.hex(), expected_hex)

    def create_session_token(self, ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS) -> str:
        expiry_ts = int(time.time()) + int(ttl_seconds)
        nonce = secrets.token_hex(16)
        payload = f"{expiry_ts}.{nonce}"
        sig = hmac.new(self._signing_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_token(self, token: str) -> bool:
        if not token or not isinstance(token, str):
            return False
        parts = token.strip().split(".")
        if len(parts) != 3:
            return False
        expiry_raw, nonce, sig_hex = parts
        if not nonce or not sig_hex:
            return False
        try:
            expiry_ts = int(expiry_raw)
        except ValueError:
            return False
        if expiry_ts < int(time.time()):
            return False
        payload = f"{expiry_raw}.{nonce}"
        expected_sig = hmac.new(self._signing_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected_sig, sig_hex)

    def verify_request(self, headers: Mapping[str, str], cookie_header: str | None = None) -> bool:
        if not self.is_pin_enabled():
            return True
        return self.is_authenticated(headers, cookie_header=cookie_header)

    def is_authenticated(self, headers: Mapping[str, str], cookie_header: str | None = None) -> bool:
        auth_header = _header_get(headers, "Authorization").strip()
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
            if self.verify_token(token):
                return True
        raw_cookie = cookie_header if cookie_header is not None else _header_get(headers, "Cookie")
        cookie_token = _extract_cookie_value(raw_cookie, SESSION_COOKIE_NAME)
        if cookie_token and self.verify_token(cookie_token):
            return True
        return False

    def check_csrf_origin(self, headers: Mapping[str, str], host_header: str) -> bool:
        origin = _header_get(headers, "Origin").strip()
        if origin:
            return _origin_matches_host(origin, host_header)
        referer = _header_get(headers, "Referer").strip()
        if referer:
            return _origin_matches_host(referer, host_header)
        return True
