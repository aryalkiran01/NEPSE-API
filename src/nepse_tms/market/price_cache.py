"""
High-performance in-memory price cache with stale-data protection and history buffers.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Dict, List, Optional

from nepse_tms.market.events import PriceEvent

logger = logging.getLogger("nepse_tms.market.price_cache")


class PriceCache:
    """
    In-memory price cache for ultra-fast hot path reads without DB overhead.
    """

    def __init__(self, default_max_age_ms: float = 5000.0, history_len: int = 200) -> None:
        self.default_max_age_ms = default_max_age_ms
        self.history_len = history_len
        self._cache: Dict[str, PriceEvent] = {}
        self._history: Dict[str, deque[PriceEvent]] = {}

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

        if symbol not in self._history:
            self._history[symbol] = deque(maxlen=self.history_len)
        self._history[symbol].append(event)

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

    def get_history(self, symbol: str, count: int = 50) -> List[PriceEvent]:
        """Fetch historical price events for technical analysis."""
        symbol = symbol.strip().upper()
        history_deque = self._history.get(symbol)
        if not history_deque:
            return []
        items = list(history_deque)
        return items[-count:]

    def get_top_turnover(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Return top turnover securities from cache."""
        events = list(self._cache.values())
        sorted_events = sorted(
            events, key=lambda e: (e.turnover or (e.price * (e.volume or 1.0))), reverse=True
        )
        result: List[Dict[str, Any]] = []
        for e in sorted_events[:limit]:
            to = e.turnover or (e.price * (e.volume or 1.0))
            result.append({
                "symbol": e.symbol,
                "price": e.price,
                "pct_change": e.pct_change or 0.0,
                "volume": e.volume or 0.0,
                "turnover": to,
                "timestamp_ns": e.timestamp_ns,
                "is_stale": e.is_stale(self.default_max_age_ms),
            })
        return result

    def get_top_gainers(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Return top gainers sorted by % change."""
        events = list(self._cache.values())
        sorted_events = sorted(events, key=lambda e: e.pct_change or 0.0, reverse=True)
        result: List[Dict[str, Any]] = []
        for e in sorted_events[:limit]:
            result.append({
                "symbol": e.symbol,
                "price": e.price,
                "pct_change": e.pct_change or 0.0,
                "volume": e.volume or 0.0,
                "timestamp_ns": e.timestamp_ns,
                "is_stale": e.is_stale(self.default_max_age_ms),
            })
        return result

    def get_top_losers(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Return top losers sorted by % change."""
        events = list(self._cache.values())
        sorted_events = sorted(events, key=lambda e: e.pct_change or 0.0)
        result: List[Dict[str, Any]] = []
        for e in sorted_events[:limit]:
            result.append({
                "symbol": e.symbol,
                "price": e.price,
                "pct_change": e.pct_change or 0.0,
                "volume": e.volume or 0.0,
                "timestamp_ns": e.timestamp_ns,
                "is_stale": e.is_stale(self.default_max_age_ms),
            })
        return result

    def get_scrip_details(
        self, symbol: str, max_age_ms: Optional[float] = None
    ) -> Dict[str, Any]:
        """Fetch scrip details with freshness indicator."""
        symbol = symbol.strip().upper()
        event = self.get(symbol)
        max_age = max_age_ms if max_age_ms is not None else self.default_max_age_ms

        if event is None:
            return {
                "symbol": symbol,
                "status": "NOT_FOUND",
                "is_stale": True,
                "error": "MARKET_DATA_STALE",
            }

        stale = event.is_stale(max_age)
        to = event.turnover or (event.price * (event.volume or 1.0))

        return {
            "symbol": event.symbol,
            "ltp": event.price,
            "change": event.change or 0.0,
            "pct_change": event.pct_change or 0.0,
            "volume": event.volume or 0.0,
            "turnover": to,
            "open_price": event.open_price,
            "high_price": event.high_price,
            "low_price": event.low_price,
            "close_price": event.close_price,
            "market_status": "CLOSED" if stale else "OPEN",
            "last_update_timestamp_ns": event.timestamp_ns,
            "age_ms": round(event.age_ms, 2),
            "is_stale": stale,
            "status": "STALE" if stale else "OK",
        }

    def clear(self) -> None:
        """Clear all cached price entries and history."""
        self._cache.clear()
        self._history.clear()
