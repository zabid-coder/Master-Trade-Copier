from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from .models import NormalizedSignal

if TYPE_CHECKING:
    from .storage import Storage


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class DuplicateGuard:
    window_seconds: int = 3600
    _seen: dict[str, datetime] = field(default_factory=dict)

    def is_duplicate(self, signal: NormalizedSignal, now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        self._expire(now)
        return signal.fingerprint() in self._seen

    def remember(self, signal: NormalizedSignal, now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        self._expire(now)
        self._seen[signal.fingerprint()] = now

    def check_and_remember(self, signal: NormalizedSignal, now: datetime | None = None) -> bool:
        duplicate = self.is_duplicate(signal, now)
        if not duplicate:
            self.remember(signal, now)
        return duplicate

    def _expire(self, now: datetime) -> None:
        cutoff = now - timedelta(seconds=self.window_seconds)
        expired = [key for key, seen_at in self._seen.items() if seen_at < cutoff]
        for key in expired:
            del self._seen[key]


class SQLiteDuplicateGuard:
    """SQLite-backed duplicate guard matching DuplicateGuard's public interface."""

    def __init__(self, storage: Storage, window_seconds: int = 3600) -> None:
        self.storage = storage
        self.window_seconds = int(window_seconds)

    def _cutoff_iso(self, now: datetime) -> str:
        return (_ensure_utc(now) - timedelta(seconds=self.window_seconds)).strftime(
            "%Y-%m-%dT%H:%M:%S.%f+00:00"
        )

    def is_duplicate(self, signal: NormalizedSignal, now: datetime | None = None) -> bool:
        current = _ensure_utc(now or datetime.now(timezone.utc))
        cutoff = self._cutoff_iso(current)
        lock = getattr(self.storage, "_lock", None)
        with lock if lock is not None else nullcontext():
            self.storage.dedupe_expire(cutoff)
            return self.storage.dedupe_is_seen(signal.fingerprint(), cutoff)

    def remember(self, signal: NormalizedSignal, now: datetime | None = None) -> None:
        current = _ensure_utc(now or datetime.now(timezone.utc))
        cutoff = self._cutoff_iso(current)
        seen_iso = current.strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")
        lock = getattr(self.storage, "_lock", None)
        with lock if lock is not None else nullcontext():
            self.storage.dedupe_expire(cutoff)
            self.storage.dedupe_remember(signal.fingerprint(), signal.provider_id, seen_iso)

    def check_and_remember(self, signal: NormalizedSignal, now: datetime | None = None) -> bool:
        current = _ensure_utc(now or datetime.now(timezone.utc))
        cutoff = self._cutoff_iso(current)
        seen_iso = current.strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")
        fingerprint = signal.fingerprint()
        lock = getattr(self.storage, "_lock", None)
        with lock if lock is not None else nullcontext():
            self.storage.dedupe_expire(cutoff)
            duplicate = self.storage.dedupe_is_seen(fingerprint, cutoff)
            if not duplicate:
                self.storage.dedupe_remember(fingerprint, signal.provider_id, seen_iso)
            return duplicate


