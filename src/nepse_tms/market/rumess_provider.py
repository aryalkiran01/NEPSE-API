"""
Market Data Provider backed by @rumess/nepse-api via Node bridge.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.historical_provider import RumessHistoricalMarketDataProvider
from nepse_tms.market.price_cache import PriceCache

logger = logging.getLogger("nepse_tms.market.rumess_provider")

BRIDGE_SCRIPT_PATH = Path(__file__).parent / "rumess_bridge.js"


class RumessMarketDataProvider(MarketDataProvider):
    """
    Market Data Provider bridging @rumess/nepse-api Node module.
    Computes WASM authorization tokens dynamically to fetch current NEPSE market data.
    """

    def __init__(
        self,
        cache: PriceCache | None = None,
        poll_interval: float = 3.0,
        node_binary: str = "node",
    ) -> None:
        super().__init__(cache=cache)
        self.poll_interval = poll_interval
        self.node_binary = node_binary
        self.historical_provider = RumessHistoricalMarketDataProvider(node_binary=node_binary)
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._seq = 0
        self.consecutive_failures = 0
        self.total_errors = 0
        self.last_success_ns: Optional[int] = None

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
        Invoke rumess_bridge.js via Node subprocess to fetch live NEPSE market items.
        """
        if not BRIDGE_SCRIPT_PATH.exists():
            logger.error("rumess_bridge.js not found at %s", BRIDGE_SCRIPT_PATH)
            self.record_failure()
            return []

        try:
            proc = await asyncio.create_subprocess_exec(
                self.node_binary,
                str(BRIDGE_SCRIPT_PATH),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(Path(__file__).parent.parent.parent.parent),
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15.0)

            if proc.returncode == 0 and stdout:
                data = json.loads(stdout.decode("utf-8"))
                if isinstance(data, list):
                    items = [x for x in data if isinstance(x, dict)]
                    if items:
                        self.record_success()
                        return items
            else:
                logger.warning(
                    "rumess_bridge process exited with code %s: %s",
                    proc.returncode,
                    stderr.decode("utf-8").strip() if stderr else "empty stderr",
                )
        except Exception as exc:
            logger.warning("Error executing rumess_bridge.js: %s", exc)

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
                else item.get("closePrice")
            )
            try:
                price = float(price_raw or 0.0)
            except (ValueError, TypeError):
                price = 0.0

            if price <= 0:
                continue

            volume_raw = (
                item.get("totalTradeQuantity")
                or item.get("totalTradedQuantity")
                or item.get("volume")
                or 0.0
            )
            turnover_raw = (
                item.get("totalTradeValue")
                or item.get("totalTradedValue")
                or item.get("turnover")
                or (price * float(volume_raw or 0.0))
            )
            pct_change_raw = (
                item.get("percentageChange")
                or item.get("pctChange")
                or 0.0
            )

            try:
                volume = float(volume_raw)
            except (ValueError, TypeError):
                volume = 0.0

            try:
                turnover = float(turnover_raw)
            except (ValueError, TypeError):
                turnover = price * volume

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

            open_p = _safe_float(item.get("openPrice"))
            high_p = _safe_float(item.get("highPrice"))
            low_p = _safe_float(item.get("lowPrice"))
            close_p = _safe_float(item.get("previousClose") or item.get("closePrice"))

            # Derived point change if not provided directly
            change = float(item.get("change") or (price - close_p if close_p else 0.0))

            # Extract genuine exchange/market timestamp from NEPSE data item
            # timestamp_ns represents received_at (local application polling time)
            # observation_timestamp represents genuine exchange update time
            exchange_ts = item.get("lastUpdatedDateTime") or item.get("lastUpdatedTime")

            self._seq += 1
            event = PriceEvent(
                symbol=sym,
                price=price,
                timestamp_ns=now_ns,
                observation_timestamp=exchange_ts,
                source="RUMESS_NEPSE",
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

            if sym in self.subscribed_symbols or not self.subscribed_symbols:
                await self._emit(event)
            else:
                self.cache.update(event)

    async def _poll_loop(self) -> None:
        while self._running:
            await self.poll_once()
            await asyncio.sleep(self.poll_interval)

    async def _init_universe_history(self) -> None:
        try:
            await self.historical_provider.preload_universe_history(self.cache, count=100)
        except Exception as exc:
            logger.warning("Error preloading universe history on startup: %s", exc)

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        asyncio.create_task(self._init_universe_history())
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

    async def get_price_history(self, symbol: str, count: int = 50) -> List[float]:
        """
        Fetch price history series for technical analysis.
        Loads historical market data if cache contains insufficient observations.
        """
        symbol = symbol.strip().upper()
        history_events = self.cache.get_history(symbol, count=count)
        if len(history_events) < 20:
            await self.historical_provider.load_symbol_history_into_cache(
                self.cache, symbol, count=max(count, 100)
            )
            history_events = self.cache.get_history(symbol, count=count)

        return [e.price for e in history_events]

    async def get_scrip_details(
        self, symbol: str, max_age_ms: float | None = None
    ) -> Dict[str, Any]:
        """Fetch scrip details, ensuring genuine historical data is loaded if missing."""
        symbol = symbol.strip().upper()
        if len(self.cache.get_history(symbol)) < 20:
            await self.historical_provider.load_symbol_history_into_cache(self.cache, symbol, count=100)
        return self.cache.get_scrip_details(symbol, max_age_ms=max_age_ms)

    async def ensure_history_loaded(self, symbols: List[str] | None = None, count: int = 100) -> None:
        """Ensure historical market data is loaded for specified symbols or complete market universe."""
        if symbols is None:
            await self.historical_provider.preload_universe_history(self.cache, count=count)
        else:
            missing = [s for s in symbols if len(self.cache.get_history(s)) < 20]
            if missing:
                await self.historical_provider.preload_symbols_history(self.cache, missing, count=count)

    async def health(self) -> dict[str, Any]:
        healthy = self.consecutive_failures < 3
        return {
            "provider": "RumessMarketDataProvider",
            "running": self._running,
            "healthy": healthy,
            "subscribed_symbols_count": len(self.subscribed_symbols),
            "cached_symbols_count": len(self.cache.all_prices()),
            "poll_interval": self.poll_interval,
            "consecutive_failures": self.consecutive_failures,
            "total_errors": self.total_errors,
            "last_success_timestamp_ns": self.last_success_ns,
        }
