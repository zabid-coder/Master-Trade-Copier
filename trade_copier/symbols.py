from __future__ import annotations

import re
from dataclasses import dataclass, field


DEFAULT_GOLD_ALIASES = {
    "GOLD": "XAUUSD",
    "XAU": "XAUUSD",
    "XAUUSD": "XAUUSD",
    "XAU/USD": "XAUUSD",
}


@dataclass
class SymbolMapper:
    provider_aliases: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_GOLD_ALIASES))
    broker_symbols: dict[str, str] = field(default_factory=lambda: {"XAUUSD": "XAUUSD"})

    def canonical_from_text(self, text: str) -> str | None:
        upper = text.upper()
        aliases = sorted(self.provider_aliases, key=len, reverse=True)
        for alias in aliases:
            pattern = r"(?<![A-Z0-9/])" + re.escape(alias) + r"(?![A-Z0-9/])"
            if re.search(pattern, upper):
                return self.provider_aliases[alias]
        return None

    def broker_symbol(self, canonical_symbol: str) -> str | None:
        return self.broker_symbols.get(canonical_symbol)

    def supports(self, canonical_symbol: str | None) -> bool:
        return bool(canonical_symbol and canonical_symbol in self.broker_symbols)

