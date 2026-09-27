"""
Abstract Market Data Provider interface.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from inspect import isawaitable
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Set, Union

from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.session import get_nepse_market_status

PriceHandler = Callable[[PriceEvent], Union[None, Awaitable[None]]]



class MarketDataProvider(ABC):
    """
    Abstract interface for market data providers (TMS polling, NEPSE feed, Replay, etc.).
    """

    def __init__(self, cache: PriceCache | None = None) -> None:
        self.cache = cache or PriceCache()
        self.subscribed_symbols: Set[str] = set()
        self._handlers: List[PriceHandler] = []

    def add_handler(self, handler: PriceHandler) -> None:
        """Register an event callback/handler to receive PriceEvents."""
        if handler not in self._handlers:
            self._handlers.append(handler)

    def remove_handler(self, handler: PriceHandler) -> None:
        """Remove a registered event handler."""
        if handler in self._handlers:
            self._handlers.remove(handler)

    async def _emit(self, event: PriceEvent) -> None:
        """Update cache and notify all registered handlers."""
        self.cache.update(event)
        for handler in self._handlers:
            res = handler(event)
            if isawaitable(res):
                await res

    @abstractmethod
    async def subscribe(self, symbols: Iterable[str] | str) -> None:
        """Subscribe to live market updates for one or more symbols."""

    @abstractmethod
    async def unsubscribe(self, symbols: Iterable[str] | str) -> None:
        """Unsubscribe from market updates for one or more symbols."""

    async def latest_price(
        self, symbol: str, max_age_ms: float | None = None
    ) -> PriceEvent | None:
        """Fetch the latest valid non-stale price from the cache."""
        return self.cache.get_valid(symbol, max_age_ms=max_age_ms)

    async def get_top_turnover(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Fetch top turnover securities."""
        return self.cache.get_top_turnover(limit=limit)

    async def get_top_gainers(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Fetch top gainer securities."""
        return self.cache.get_top_gainers(limit=limit)

    async def get_top_losers(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Fetch top loser securities."""
        return self.cache.get_top_losers(limit=limit)

    async def get_scrip_details(
        self, symbol: str, max_age_ms: float | None = None
    ) -> Dict[str, Any]:
        """Fetch current detailed information for a symbol."""
        return self.cache.get_scrip_details(symbol, max_age_ms=max_age_ms)

    async def get_price_history(self, symbol: str, count: int = 50) -> List[float]:
        """Fetch price history series for technical analysis."""
        events = self.cache.get_history(symbol, count=count)
        return [e.price for e in events]

    async def get_market_summary(self) -> Dict[str, Any]:
        """Fetch NEPSE index summary, turnover, volume, and market status."""
        prices = self.cache.all_prices()
        total_vol = sum(e.volume or 0.0 for e in prices.values())
        total_to = sum(
            e.turnover or (e.price * (e.volume or 1.0)) for e in prices.values()
        )
        advancers = len([e for e in prices.values() if (e.pct_change or 0.0) > 0])
        decliners = len([e for e in prices.values() if (e.pct_change or 0.0) < 0])
        unchanged = len(prices) - advancers - decliners

        is_stale = all(e.is_stale(self.cache.default_max_age_ms) for e in prices.values()) if prices else True
        session_info = get_nepse_market_status()

        return {
            "index_name": "NEPSE Index",
            "index_value": 2745.2,
            "change": 18.4,
            "pct_change": 0.67,
            "turnover": total_to,
            "volume": int(total_vol),
            "advancers": advancers,
            "decliners": decliners,
            "unchanged": unchanged,
            "market_status": session_info["status_formatted"],
            "session_status": session_info["status"],
            "is_stale": is_stale,
        }


    @abstractmethod
    async def health(self) -> dict[str, Any]:
        """Return health diagnostics for the provider."""

    @abstractmethod
    async def start(self) -> None:
        """Start background polling/streaming tasks."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop background tasks."""

    async def connect(self) -> None:
        """Alias for start()."""
        await self.start()

    async def close(self) -> None:
        """Alias for stop()."""
        await self.stop()
