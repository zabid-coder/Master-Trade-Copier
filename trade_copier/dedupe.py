from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .models import NormalizedSignal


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

