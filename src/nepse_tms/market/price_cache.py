"""
High-performance in-memory price cache with stale-data protection.
"""

from __future__ import annotations

import logging
from typing import Dict, Optional

from nepse_tms.market.events import PriceEvent

logger = logging.getLogger("nepse_tms.market.price_cache")


class PriceCache:
    """
    In-memory price cache for ultra-fast hot path reads without DB overhead.
    """

    def __init__(self, default_max_age_ms: float = 5000.0) -> None:
        self.default_max_age_ms = default_max_age_ms
        self._cache: Dict[str, PriceEvent] = {}

    def update(self, event: PriceEvent) -> None:
        """Store or update the latest price event for a symbol."""
        symbol = event.symbol.strip().upper()
        existing = self._cache.get(symbol)
        if existing and event.sequence is not None and existing.sequence is not None:
            if event.sequence < existing.sequence:
                logger.debug(
                    "Dropping out-of-order event for %s (seq %s < %s)",
                    symbol,
                    event.sequence,
                    existing.sequence,
                )
                return
        self._cache[symbol] = event

    def get(self, symbol: str) -> Optional[PriceEvent]:
        """Fetch the latest cached price event regardless of age."""
        return self._cache.get(symbol.strip().upper())

    def get_valid(
        self, symbol: str, max_age_ms: Optional[float] = None
    ) -> Optional[PriceEvent]:
        """
        Fetch the latest price event ONLY if it is not stale.
        Returns None if missing or stale.
        """
        event = self.get(symbol)
        if event is None:
            return None
        max_age = max_age_ms if max_age_ms is not None else self.default_max_age_ms
        if event.is_stale(max_age):
            logger.warning(
                "Stale price detected for %s (age %.2f ms > max %.2f ms)",
                symbol,
                event.age_ms,
                max_age,
            )
            return None
        return event

    def is_stale(self, symbol: str, max_age_ms: Optional[float] = None) -> bool:
        """Check if the cached price for a symbol is stale or missing."""
        event = self.get(symbol)
        if event is None:
            return True
        max_age = max_age_ms if max_age_ms is not None else self.default_max_age_ms
        return event.is_stale(max_age)

    def all_prices(self) -> Dict[str, PriceEvent]:
        """Return a copy of all current cached prices."""
        return dict(self._cache)

    def clear(self) -> None:
        """Clear all cached price entries."""
        self._cache.clear()
