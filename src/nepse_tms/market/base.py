"""
Abstract Market Data Provider interface.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, Iterable, List, Set, Union

from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache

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
            if hasattr(res, "__await__"):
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

    @abstractmethod
    async def health(self) -> dict[str, Any]:
        """Return health diagnostics for the provider."""

    @abstractmethod
    async def start(self) -> None:
        """Start background polling/streaming tasks."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop background tasks."""
