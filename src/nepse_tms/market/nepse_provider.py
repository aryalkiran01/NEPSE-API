"""
Public NEPSE REST Market Data Provider.
Polls public NEPSE endpoints or HTTP market tickers without requiring broker credentials.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Iterable, List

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
        self.consecutive_failures = 0
        self.total_errors = 0
        self.last_success_ns: int | None = None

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

    async def fetch_live_items(self) -> List[Dict[str, Any]]:
        """
        HTTP call to public NEPSE live prices. Returns list of raw item dicts.
        """
        try:
            resp = await self.http.get(f"{self.base_url}/api/nots/live-market")
            if resp.status_code == 200:
                data = resp.json() if "json" in resp.headers.get("content-type", "") else []
                self.consecutive_failures = 0
                self.last_success_ns = time.perf_counter_ns()
                return data if isinstance(data, list) else []
            else:
                self.consecutive_failures += 1
                self.total_errors += 1
        except Exception as exc:
            self.record_failure()
            logger.debug("NepseMarketDataProvider fetch failed: %s", exc)
        return []

    def record_success(self) -> None:
        """Record a successful data fetch."""
        self.consecutive_failures = 0
        self.last_success_ns = time.perf_counter_ns()

    def record_failure(self) -> None:
        """Record a failed data fetch attempt."""
        self.consecutive_failures += 1
        self.total_errors += 1


    async def poll_once(self) -> None:
        items = await self.fetch_live_items()
        if not items:
            return

        now_ns = time.perf_counter_ns()
        for item in items:
            sym = str(item.get("symbol") or item.get("securityName") or "").upper()
            if not sym:
                continue

            price = float(item.get("lastTradedPrice") or item.get("closePrice") or 0.0)
            if price <= 0:
                continue

            volume = float(item.get("totalTradedQuantity") or item.get("volume") or 0.0)
            turnover = float(item.get("totalTradedValue") or item.get("turnover") or (price * volume))
            change = float(item.get("change") or 0.0)
            pct_change = float(item.get("percentageChange") or item.get("pctChange") or 0.0)

            open_p = float(item.get("openPrice")) if item.get("openPrice") is not None else None
            high_p = float(item.get("highPrice")) if item.get("highPrice") is not None else None
            low_p = float(item.get("lowPrice")) if item.get("lowPrice") is not None else None
            close_p = float(item.get("closePrice")) if item.get("closePrice") is not None else None

            self._seq += 1
            event = PriceEvent(
                symbol=sym,
                price=price,
                timestamp_ns=now_ns,
                source="NEPSE_PUBLIC",
                sequence=self._seq,
                volume=volume,
                turnover=turnover,
                change=change,
                pct_change=pct_change,
                open_price=open_p,
                high_price=high_p,
                low_price=low_p,
                close_price=close_p,
                raw=item,
            )

            # Update cache for all symbols, emit for subscribed
            self.cache.update(event)
            if sym in self.subscribed_symbols or not self.subscribed_symbols:
                for handler in self._handlers:
                    res = handler(event)
                    if hasattr(res, "__await__"):
                        await res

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
        healthy = self.consecutive_failures < 3
        return {
            "provider": "NepseMarketDataProvider",
            "running": self._running,
            "healthy": healthy,
            "subscribed_symbols_count": len(self.subscribed_symbols),
            "cached_symbols_count": len(self.cache.all_prices()),
            "poll_interval": self.poll_interval,
            "consecutive_failures": self.consecutive_failures,
            "total_errors": self.total_errors,
            "last_success_timestamp_ns": self.last_success_ns,
        }
