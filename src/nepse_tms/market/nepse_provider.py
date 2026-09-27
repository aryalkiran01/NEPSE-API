"""
Public NEPSE REST Market Data Provider.
Polls public NEPSE endpoints or HTTP market tickers without requiring broker credentials.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Iterable, List, Sequence

import httpx

from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache

logger = logging.getLogger("nepse_tms.market.nepse_provider")


class NepseMarketDataProvider(MarketDataProvider):
    """
    Public market data provider polling NEPSE public ticker endpoints.
    """

    DEFAULT_ENDPOINTS = (
        "/api/nots/nepse-data/today-price?page=0&size=500",
        "/api/nots/nepse-data/today-price",
        "/api/nots/live-market",
    )

    def __init__(
        self,
        base_url: str = "https://nepalstock.com.np",
        cache: PriceCache | None = None,
        poll_interval: float = 3.0,
        transport: httpx.AsyncBaseTransport | None = None,
        endpoints: Iterable[str] | str | None = None,
    ) -> None:
        super().__init__(cache=cache)
        self.base_url = base_url.rstrip("/")
        self.poll_interval = poll_interval

        if endpoints is None:
            self.endpoints = list(self.DEFAULT_ENDPOINTS)
        elif isinstance(endpoints, str):
            self.endpoints = [endpoints]
        else:
            self.endpoints = list(endpoints)

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": f"{self.base_url}/",
            "Origin": self.base_url,
        }

        self.http = httpx.AsyncClient(
            timeout=15.0,
            transport=transport,
            follow_redirects=True,
            headers=headers,
        )
        self._running = False
        self._task: asyncio.Task | None = None
        self._seq = 0
        self.consecutive_failures = 0
        self.total_errors = 0
        self.last_success_ns: int | None = None
        self.active_endpoint: str | None = None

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
        Tries candidate endpoints, handling 404/401/errors gracefully.
        """
        for ep in self.endpoints:
            url = ep if ep.startswith("http") else f"{self.base_url}{ep}"
            try:
                resp = await self.http.get(url)
                if resp.status_code == 200:
                    data: Any = None
                    ct = resp.headers.get("content-type", "").lower()
                    if "json" in ct or resp.text.strip().startswith(("{", "[")):
                        try:
                            data = resp.json()
                        except Exception:
                            data = None

                    items: List[Dict[str, Any]] = []
                    if isinstance(data, list):
                        items = [x for x in data if isinstance(x, dict)]
                    elif isinstance(data, dict):
                        raw_list = (
                            data.get("content")
                            or data.get("data")
                            or data.get("items")
                            or data.get("todayPrices")
                        )
                        if isinstance(raw_list, list):
                            items = [x for x in raw_list if isinstance(x, dict)]

                    if items:
                        self.active_endpoint = ep
                        self.record_success()
                        return items
                else:
                    logger.debug("NEPSE endpoint %s returned status %d", url, resp.status_code)
            except Exception as exc:
                logger.debug("NEPSE fetch error for %s: %s", url, exc)

        # All candidate endpoints failed or returned empty data
        self.record_failure()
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
            sym = str(
                item.get("symbol")
                or item.get("securityName")
                or item.get("scrip")
                or ""
            ).strip().upper()
            if not sym:
                continue

            price_raw = (
                item.get("lastTradedPrice")
                if item.get("lastTradedPrice") is not None
                else (
                    item.get("closePrice")
                    if item.get("closePrice") is not None
                    else item.get("ltp")
                )
            )
            try:
                price = float(price_raw or 0.0)
            except (ValueError, TypeError):
                price = 0.0

            if price <= 0:
                continue

            volume_raw = item.get("totalTradedQuantity") or item.get("volume") or item.get("quantity") or 0.0
            turnover_raw = (
                item.get("totalTradedValue")
                or item.get("turnover")
                or item.get("amount")
                or (price * float(volume_raw or 0.0))
            )
            change_raw = item.get("change") or item.get("pointChange") or 0.0
            pct_change_raw = item.get("percentageChange") or item.get("pctChange") or item.get("percentChange") or 0.0

            try:
                volume = float(volume_raw)
            except (ValueError, TypeError):
                volume = 0.0

            try:
                turnover = float(turnover_raw)
            except (ValueError, TypeError):
                turnover = price * volume

            try:
                change = float(change_raw)
            except (ValueError, TypeError):
                change = 0.0

            try:
                pct_change = float(pct_change_raw)
            except (ValueError, TypeError):
                pct_change = 0.0

            def _safe_float(val: Any) -> float | None:
                if val is None:
                    return None
                try:
                    return float(val)
                except (ValueError, TypeError):
                    return None

            open_p = _safe_float(item.get("openPrice") or item.get("open"))
            high_p = _safe_float(item.get("highPrice") or item.get("high"))
            low_p = _safe_float(item.get("lowPrice") or item.get("low"))
            close_p = _safe_float(item.get("closePrice") or item.get("close") or item.get("previousClose"))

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
            if sym in self.subscribed_symbols or not self.subscribed_symbols:
                await self._emit(event)
            else:
                self.cache.update(event)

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
            "active_endpoint": self.active_endpoint,
        }
