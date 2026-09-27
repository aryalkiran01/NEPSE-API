"""
TMS Market Data Provider.
Polls TMS validation/LTP endpoints for subscribed scrips via AsyncBroker.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Iterable

from nepse_tms.broker import AsyncBroker
from nepse_tms.errors import StalePrice, TmsError
from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache

logger = logging.getLogger("nepse_tms.market.tms_provider")


class TmsMarketDataProvider(MarketDataProvider):
    """
    Market data provider that polls TMS endpoints for subscribed symbols.
    """

    def __init__(
        self,
        broker: AsyncBroker,
        cache: PriceCache | None = None,
        poll_interval: float = 2.0,
    ) -> None:
        super().__init__(cache=cache)
        self.broker = broker
        self.poll_interval = poll_interval
        self._running = False
        self._task: asyncio.Task | None = None
        self._seq = 0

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

    async def poll_once(self) -> None:
        if not self.subscribed_symbols:
            return
        for symbol in list(self.subscribed_symbols):
            try:
                ltp = await self.broker.get_ltp(symbol)
                self._seq += 1
                event = PriceEvent(
                    symbol=symbol,
                    price=ltp,
                    timestamp_ns=time.perf_counter_ns(),
                    source="TMS",
                    sequence=self._seq,
                )
                await self._emit(event)
            except (StalePrice, TmsError) as exc:
                logger.debug("TMS price poll skipped for %s: %s", symbol, exc)
            except Exception as exc:
                logger.error("Error polling TMS LTP for %s: %s", symbol, exc)

    async def _poll_loop(self) -> None:
        while self._running:
            await self.poll_once()
            await asyncio.sleep(self.poll_interval)

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._poll_loop())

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
        healthy = self._running
        return {
            "provider": "TmsMarketDataProvider",
            "running": self._running,
            "healthy": healthy,
            "subscribed_symbols_count": len(self.subscribed_symbols),
            "cached_symbols_count": len(self.cache.all_prices()),
            "poll_interval": self.poll_interval,
        }
