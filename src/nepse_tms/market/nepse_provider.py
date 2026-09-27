"""
Public NEPSE REST Market Data Provider.
Polls public NEPSE endpoints or HTTP market tickers without requiring broker credentials.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Iterable

import httpx

from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache

logger = logging.getLogger("nepse_tms.market.nepse_provider")


class NepseMarketDataProvider(MarketDataProvider):
    """
    Public market data provider polling NEPSE public ticker endpoints.
    """

    def __init__(
        self,
        base_url: str = "https://nepalstock.com.np",
        cache: PriceCache | None = None,
        poll_interval: float = 3.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(cache=cache)
        self.base_url = base_url.rstrip("/")
        self.poll_interval = poll_interval
        self.http = httpx.AsyncClient(timeout=15.0, transport=transport, follow_redirects=True)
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

    async def fetch_live_prices(self) -> dict[str, float]:
        """
        HTTP call to public NEPSE live prices. Returns mapping of symbol -> LTP float.
        """
        try:
            resp = await self.http.get(f"{self.base_url}/api/nots/live-market")
            if resp.status_code == 200 and "json" in resp.headers.get("content-type", ""):
                data = resp.json()
                prices = {}
                for item in data:
                    sym = item.get("symbol") or item.get("securityName")
                    price = item.get("lastTradedPrice") or item.get("closePrice")
                    if sym and price is not None:
                        prices[str(sym).upper()] = float(price)
                return prices
        except Exception as exc:
            logger.debug("NepseMarketDataProvider fetch failed: %s", exc)
        return {}

    async def poll_once(self) -> None:
        if not self.subscribed_symbols:
            return
        live_prices = await self.fetch_live_prices()
        now_ns = time.perf_counter_ns()
        for symbol in list(self.subscribed_symbols):
            if symbol in live_prices:
                self._seq += 1
                event = PriceEvent(
                    symbol=symbol,
                    price=live_prices[symbol],
                    timestamp_ns=now_ns,
                    source="NEPSE_PUBLIC",
                    sequence=self._seq,
                )
                await self._emit(event)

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
        await self.http.aclose()

    async def health(self) -> dict[str, Any]:
        return {
            "provider": "NepseMarketDataProvider",
            "running": self._running,
            "subscribed_symbols_count": len(self.subscribed_symbols),
            "cached_symbols_count": len(self.cache.all_prices()),
            "poll_interval": self.poll_interval,
        }
