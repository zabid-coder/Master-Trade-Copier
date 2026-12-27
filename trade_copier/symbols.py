from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .models import SymbolSpec


DEFAULT_GOLD_ALIASES = {
    "GOLD": "XAUUSD",
    "XAU": "XAUUSD",
    "XAUUSD": "XAUUSD",
    "XAU/USD": "XAUUSD",
}


def _build_default_specs() -> list[SymbolSpec]:
    return [
        # Metals
        SymbolSpec(
            canonical_symbol="XAUUSD",
            aliases=("GOLD", "XAUUSD", "XAU/USD", "XAU"),
            asset_class="metals",
            max_spread=0.80,
            entry_tolerance=1.00,
            max_wait_deviation=8.00,
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=1.0,
        ),
        SymbolSpec(
            canonical_symbol="XAGUSD",
            aliases=("SILVER", "XAGUSD", "XAG/USD", "XAG"),
            asset_class="metals",
            max_spread=0.05,
            entry_tolerance=0.08,
            max_wait_deviation=0.60,
            digits=3,
            point=0.001,
            tick_size=0.001,
            tick_value=5.0,
        ),
        # Major Forex (non-JPY)
        SymbolSpec(
            canonical_symbol="EURUSD",
            aliases=("EURUSD", "EUR/USD"),
            asset_class="fx",
            max_spread=0.00035,
            entry_tolerance=0.0005,
            max_wait_deviation=0.0040,
            digits=5,
            point=0.00001,
            tick_size=0.00001,
            tick_value=1.0,
        ),
        SymbolSpec(
            canonical_symbol="GBPUSD",
            aliases=("GBPUSD", "GBP/USD"),
            asset_class="fx",
            max_spread=0.00035,
            entry_tolerance=0.0005,
            max_wait_deviation=0.0040,
            digits=5,
            point=0.00001,
            tick_size=0.00001,
            tick_value=1.0,
        ),
        SymbolSpec(
            canonical_symbol="AUDUSD",
            aliases=("AUDUSD", "AUD/USD"),
            asset_class="fx",
            max_spread=0.00035,
            entry_tolerance=0.0005,
            max_wait_deviation=0.0040,
            digits=5,
            point=0.00001,
            tick_size=0.00001,
            tick_value=1.0,
        ),
        SymbolSpec(
            canonical_symbol="USDCAD",
            aliases=("USDCAD", "USD/CAD"),
            asset_class="fx",
            max_spread=0.00035,
            entry_tolerance=0.0005,
            max_wait_deviation=0.0040,
            digits=5,
            point=0.00001,
            tick_size=0.00001,
            tick_value=1.0,
        ),
        SymbolSpec(
            canonical_symbol="USDCHF",
            aliases=("USDCHF", "USD/CHF"),
            asset_class="fx",
            max_spread=0.00035,
            entry_tolerance=0.0005,
            max_wait_deviation=0.0040,
            digits=5,
            point=0.00001,
            tick_size=0.00001,
            tick_value=1.0,
        ),
        # Major Forex (JPY)
        SymbolSpec(
            canonical_symbol="USDJPY",
            aliases=("USDJPY", "USD/JPY"),
            asset_class="fx",
            max_spread=0.035,
            entry_tolerance=0.05,
            max_wait_deviation=0.40,
            digits=3,
            point=0.001,
            tick_size=0.001,
            tick_value=0.67,
        ),
        SymbolSpec(
            canonical_symbol="GBPJPY",
            aliases=("GBPJPY", "GBP/JPY"),
            asset_class="fx",
            max_spread=0.035,
            entry_tolerance=0.05,
            max_wait_deviation=0.40,
            digits=3,
            point=0.001,
            tick_size=0.001,
            tick_value=0.67,
        ),
        # Indices
        SymbolSpec(
            canonical_symbol="US30",
            aliases=("US30", "DOW", "DJ30"),
            asset_class="indices",
            max_spread=5.0,
            entry_tolerance=10.0,
            max_wait_deviation=60.0,
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=0.01,
        ),
        SymbolSpec(
            canonical_symbol="NAS100",
            aliases=("NAS100", "NASDAQ", "USTEC", "NDX"),
            asset_class="indices",
            max_spread=4.0,
            entry_tolerance=8.0,
            max_wait_deviation=50.0,
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=0.01,
        ),
        SymbolSpec(
            canonical_symbol="SPX500",
            aliases=("SPX500", "US500", "SP500"),
            asset_class="indices",
            max_spread=1.5,
            entry_tolerance=3.0,
            max_wait_deviation=20.0,
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=0.01,
        ),
        SymbolSpec(
            canonical_symbol="GER40",
            aliases=("GER40", "DAX", "DE40"),
            asset_class="indices",
            max_spread=3.0,
            entry_tolerance=6.0,
            max_wait_deviation=40.0,
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=0.01,
        ),
        # Crypto
        SymbolSpec(
            canonical_symbol="BTCUSD",
            aliases=("BTCUSD", "BTC/USD", "BITCOIN", "BTC"),
            asset_class="crypto",
            max_spread=60.0,
            entry_tolerance=100.0,
            max_wait_deviation=600.0,
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=0.01,
        ),
        SymbolSpec(
            canonical_symbol="ETHUSD",
            aliases=("ETHUSD", "ETH/USD", "ETHEREUM", "ETH"),
            asset_class="crypto",
            max_spread=5.0,
            entry_tolerance=10.0,
            max_wait_deviation=60.0,
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=0.01,
        ),
    ]


@dataclass
class SymbolMapper:
    provider_aliases: dict[str, str] | None = None
    broker_symbols: dict[str, str] | None = None
    specs: dict[str, SymbolSpec] | None = None
    broker_suffix: str = ""
    _overrides: dict[str, str] = field(default_factory=dict, init=False, repr=False)
    _custom_broker_symbols: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        catalog = dict(self.specs) if self.specs is not None else self.default_catalog()
        self.specs = catalog

        if self.provider_aliases is None:
            aliases: dict[str, str] = {}
            for canonical, spec in catalog.items():
                for alias in spec.aliases:
                    aliases[alias.upper()] = canonical
            self.provider_aliases = aliases
        else:
            self.provider_aliases = {k.upper(): v for k, v in self.provider_aliases.items()}

        if self.broker_symbols is not None:
            self._custom_broker_symbols = True
            self.broker_symbols = dict(self.broker_symbols)
            for canonical, broker_sym in self.broker_symbols.items():
                if broker_sym != canonical:
                    self._overrides[canonical] = broker_sym
                if canonical in catalog:
                    catalog[canonical] = replace(catalog[canonical], broker_symbol=broker_sym)
        else:
            self.broker_symbols = {}
            expected_suffix = self.broker_suffix.strip()
            for canonical, spec in catalog.items():
                expected = f"{canonical}{expected_suffix}" if expected_suffix else canonical
                if spec.broker_symbol != canonical and spec.broker_symbol != expected:
                    self._overrides[canonical] = spec.broker_symbol
            if self.broker_suffix:
                self.set_broker_suffix(self.broker_suffix)
            else:
                self._sync_broker_symbols()

    @classmethod
    def default_catalog(cls) -> dict[str, SymbolSpec]:
        return {spec.canonical_symbol: spec for spec in _build_default_specs()}

    def get_spec(self, canonical: str) -> SymbolSpec | None:
        assert self.specs is not None
        return self.specs.get(canonical.upper())

    def all_specs(self) -> list[SymbolSpec]:
        assert self.specs is not None
        return list(self.specs.values())

    def set_broker_suffix(self, suffix: str) -> None:
        assert self.specs is not None
        self.broker_suffix = suffix.strip()
        for canonical, spec in list(self.specs.items()):
            if canonical in self._overrides:
                continue
            mapped = f"{canonical}{self.broker_suffix}" if self.broker_suffix else canonical
            self.specs[canonical] = replace(spec, broker_symbol=mapped)
        self._sync_broker_symbols()

    def set_symbol_override(self, canonical: str, broker_symbol: str | None) -> None:
        assert self.specs is not None
        key = canonical.upper()
        cleaned = (broker_symbol or "").strip()
        if cleaned:
            self._overrides[key] = cleaned
            mapped = cleaned
        else:
            self._overrides.pop(key, None)
            mapped = f"{key}{self.broker_suffix}" if self.broker_suffix else key
        if key in self.specs:
            self.specs[key] = replace(self.specs[key], broker_symbol=mapped)
        self._sync_broker_symbols()

    def set_symbol_enabled(self, canonical: str, enabled: bool) -> None:
        assert self.specs is not None
        key = canonical.upper()
        if key in self.specs:
            self.specs[key] = replace(self.specs[key], enabled=enabled)
        self._sync_broker_symbols()

    def _sync_broker_symbols(self) -> None:
        assert self.specs is not None
        if self._custom_broker_symbols and self.broker_symbols is not None:
            for canonical, spec in self.specs.items():
                if canonical in self.broker_symbols:
                    self.broker_symbols[canonical] = spec.broker_symbol
            return
        self.broker_symbols = {
            canonical: spec.broker_symbol
            for canonical, spec in self.specs.items()
            if spec.enabled
        }

    def canonical_from_text(self, text: str) -> str | None:
        assert self.provider_aliases is not None
        upper = text.upper()
        aliases = sorted(self.provider_aliases, key=len, reverse=True)
        for alias in aliases:
            pattern = r"(?<![A-Z0-9/])" + re.escape(alias) + r"(?![A-Z0-9/])"
            if re.search(pattern, upper):
                return self.provider_aliases[alias]
        return None

    def broker_symbol(self, canonical_symbol: str) -> str | None:
        assert self.specs is not None
        assert self.broker_symbols is not None
        key = canonical_symbol.upper()
        if self._custom_broker_symbols:
            return self.broker_symbols.get(key)
        spec = self.specs.get(key)
        if spec is not None:
            return spec.broker_symbol
        return self.broker_symbols.get(key)

    def supports(self, canonical_symbol: str | None) -> bool:
        if not canonical_symbol:
            return False
        assert self.specs is not None
        assert self.broker_symbols is not None
        key = canonical_symbol.upper()
        if self._custom_broker_symbols:
            if key not in self.broker_symbols:
                return False
            spec = self.specs.get(key)
            return spec.enabled if spec is not None else True
        spec = self.specs.get(key)
        return bool(spec is not None and spec.enabled)
