"""
Replay Market Data Provider for backtesting & strategy verification.
Feeds historical or synthetic price events into registered handlers.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Iterable, List, Optional

from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache

logger = logging.getLogger("nepse_tms.market.replay_provider")


class ReplayMarketDataProvider(MarketDataProvider):
    """
    Replay provider that streams synthetic or historical price series.
    """

    def __init__(
        self,
        events: List[PriceEvent] | None = None,
        cache: PriceCache | None = None,
        speed_factor: float = 1.0,
        loop: bool = False,
    ) -> None:
        super().__init__(cache=cache)
        self.events: List[PriceEvent] = list(events) if events else []
        self.speed_factor = max(0.0, speed_factor)
        self.loop = loop
        self._running = False
        self._task: asyncio.Task | None = None
        self._index = 0

    def add_event(
        self,
        symbol: str,
        price: float,
        delay_sec: float = 0.0,
        volume: Optional[float] = None,
        turnover: Optional[float] = None,
        change: Optional[float] = None,
        pct_change: Optional[float] = None,
        open_price: Optional[float] = None,
        high_price: Optional[float] = None,
        low_price: Optional[float] = None,
        close_price: Optional[float] = None,
    ) -> None:
        """Add a synthetic event to the replay sequence."""
        event = PriceEvent(
            symbol=symbol.strip().upper(),
            price=price,
            timestamp_ns=time.perf_counter_ns(),
            source="REPLAY",
            sequence=len(self.events) + 1,
            volume=volume,
            turnover=turnover or (price * (volume or 1.0)),
            change=change,
            pct_change=pct_change,
            open_price=open_price,
            high_price=high_price,
            low_price=low_price,
            close_price=close_price,
            raw={"delay_sec": delay_sec},
        )
        self.events.append(event)
        self.cache.update(event)

    async def subscribe(self, symbols: Iterable[str] | str) -> None:
        if isinstance(symbols, str):
            symbols = [symbols]
        for sym in symbols:
            self.subscribed_symbols.add(sym.strip().upper())

    async def unsubscribe(self, symbols: Iterable[str] | str) -> None:
        if isinstance(symbols, str):
            symbols = [symbols]
        for sym in symbols:
            self.subscribed_symbols.discard(sym.strip().upper())

    async def step(self) -> Optional[PriceEvent]:
        """Process and emit the next single event in the replay sequence."""
        if self._index >= len(self.events):
            if self.loop and self.events:
                self._index = 0
            else:
                return None

        orig_event = self.events[self._index]
        self._index += 1

        # Check if the symbol is subscribed
        if self.subscribed_symbols and orig_event.symbol not in self.subscribed_symbols:
            return None

        # Re-timestamp event to present nanoseconds
        fresh_event = PriceEvent(
            symbol=orig_event.symbol,
            price=orig_event.price,
            timestamp_ns=time.perf_counter_ns(),
            source=orig_event.source,
            sequence=orig_event.sequence,
            volume=orig_event.volume,
            turnover=orig_event.turnover,
            change=orig_event.change,
            pct_change=orig_event.pct_change,
            open_price=orig_event.open_price,
            high_price=orig_event.high_price,
            low_price=orig_event.low_price,
            close_price=orig_event.close_price,
            raw=orig_event.raw,
        )

        await self._emit(fresh_event)
        return fresh_event

    async def _replay_loop(self) -> None:
        while self._running and (self._index < len(self.events) or self.loop):
            event = await self.step()
            if event and self.speed_factor > 0:
                delay = float(event.raw.get("delay_sec", 0.01)) / self.speed_factor
                if delay > 0:
                    await asyncio.sleep(delay)
            elif not event:
                await asyncio.sleep(0.01)

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._replay_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def health(self) -> dict[str, Any]:
        return {
            "provider": "ReplayMarketDataProvider",
            "running": self._running,
            "total_events": len(self.events),
            "current_index": self._index,
            "speed_factor": self.speed_factor,
            "subscribed_symbols_count": len(self.subscribed_symbols),
        }
