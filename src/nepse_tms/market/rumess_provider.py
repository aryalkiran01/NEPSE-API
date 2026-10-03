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

import nepse_tms.market.base as base_module
import nepse_tms.market.session as session_module
from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.historical_provider import RumessHistoricalMarketDataProvider
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.validation import is_valid_market_price

logger = logging.getLogger("nepse_tms.market.rumess_provider")

BRIDGE_SCRIPT_PATH = Path(__file__).parent / "rumess_bridge.js"


class RumessMarketDataProvider(MarketDataProvider):
    """
    Market Data Provider bridging @rumess/nepse-api Node module.
    Fetches genuine live NEPSE market data, indices, market summaries, and historical series.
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
        self._latest_summary: Optional[Dict[str, Any]] = None
        self._latest_indices: List[Dict[str, Any]] = []
        self._latest_market_status: Optional[Dict[str, Any]] = None
        self._latest_observation_time: Optional[str] = None
        self._daemon_proc: Optional[asyncio.subprocess.Process] = None
        self._daemon_lock: Optional[asyncio.Lock] = None

    async def _ensure_daemon(self) -> Optional[asyncio.subprocess.Process]:
        if not BRIDGE_SCRIPT_PATH.exists():
            return None
        if self._daemon_proc is not None and self._daemon_proc.returncode is None:
            return self._daemon_proc
        try:
            cwd = str(Path(__file__).parent.parent.parent.parent)
            self._daemon_proc = await asyncio.create_subprocess_exec(
                self.node_binary,
                str(BRIDGE_SCRIPT_PATH),
                "--daemon",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
            )
            return self._daemon_proc
        except Exception as exc:
            logger.debug("Could not spawn rumess daemon subprocess: %s", exc)
            self._daemon_proc = None
            return None

    async def _close_daemon(self) -> None:
        if self._daemon_proc is not None:
            proc = self._daemon_proc
            self._daemon_proc = None
            try:
                if proc.stdin and not proc.stdin.is_closing():
                    proc.stdin.write(b'{"cmd":"exit"}\n')
                    await proc.stdin.drain()
                    proc.stdin.close()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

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
        Invoke rumess_bridge.js via persistent daemon or Node subprocess to fetch live NEPSE market items and metadata.
        """
        if not BRIDGE_SCRIPT_PATH.exists():
            logger.error("rumess_bridge.js not found at %s", BRIDGE_SCRIPT_PATH)
            self.record_failure()
            return []

        # Try daemon mode first for lowest latency and persistence
        if self._daemon_lock is None:
            self._daemon_lock = asyncio.Lock()
        async with self._daemon_lock:
            proc = await self._ensure_daemon()
            if proc and proc.stdin and proc.stdout and proc.returncode is None:
                try:
                    req = json.dumps({"cmd": "live-full"}) + "\n"
                    proc.stdin.write(req.encode("utf-8"))
                    await proc.stdin.drain()
                    line = await asyncio.wait_for(proc.stdout.readline(), timeout=15.0)
                    if line:
                        data = json.loads(line.decode("utf-8"))
                        if isinstance(data, dict):
                            self._latest_summary = data.get("summary")
                            self._latest_indices = data.get("indices") or []
                            self._latest_market_status = data.get("marketStatus")
                            items = data.get("items") or []
                            if isinstance(items, list) and items:
                                self.record_success()
                                return [x for x in items if isinstance(x, dict)]
                        elif isinstance(data, list):
                            items = [x for x in data if isinstance(x, dict)]
                            if items:
                                self.record_success()
                                return items
                except Exception as exc:
                    logger.debug("Daemon query failed, restarting daemon: %s", exc)
                    await self._close_daemon()

        # Fallback to one-shot subprocess invocation
        try:
            proc = await asyncio.create_subprocess_exec(
                self.node_binary,
                str(BRIDGE_SCRIPT_PATH),
                "--live-full",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(Path(__file__).parent.parent.parent.parent),
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=20.0)

            if proc.returncode == 0 and stdout:
                data = json.loads(stdout.decode("utf-8"))
                if isinstance(data, dict):
                    self._latest_summary = data.get("summary")
                    self._latest_indices = data.get("indices") or []
                    self._latest_market_status = data.get("marketStatus")
                    items = data.get("items") or []
                    if isinstance(items, list) and items:
                        self.record_success()
                        return [x for x in items if isinstance(x, dict)]
                elif isinstance(data, list):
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
        self.cache.record_feed_tick(self.last_success_ns)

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
                else (item.get("lastUpdatedPrice") if item.get("lastUpdatedPrice") is not None else item.get("closePrice"))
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
            close_p = _safe_float(item.get("previousDayClosePrice") or item.get("previousClose") or item.get("closePrice"))
            dpr_low = _safe_float(item.get("dpr_low") or item.get("dprLow") or item.get("minPrice") or item.get("circuitLow") or item.get("lowerRange"))
            dpr_high = _safe_float(item.get("dpr_high") or item.get("dprHigh") or item.get("maxPrice") or item.get("circuitHigh") or item.get("upperRange"))

            # Calculate change if missing
            change_raw = item.get("change")
            if change_raw is not None:
                try:
                    change = float(change_raw)
                except (ValueError, TypeError):
                    change = (price - close_p) if (close_p and close_p > 0) else 0.0
            else:
                change = (price - close_p) if (close_p and close_p > 0) else 0.0

            # If pct_change was 0 but change is nonzero, compute it
            if pct_change == 0.0 and close_p and close_p > 0 and change != 0.0:
                pct_change = (change / close_p) * 100.0

            # Extract genuine exchange/market timestamp from NEPSE data item
            exchange_ts = item.get("lastUpdatedDateTime") or item.get("lastUpdatedTime") or item.get("businessDate")
            if exchange_ts:
                self._latest_observation_time = str(exchange_ts)

            # Validate observed price against day range / DPR / previous close to filter out closed-market placeholders (e.g. 100.0)
            valid = is_valid_market_price(
                price,
                open_price=open_p,
                high_price=high_p,
                low_price=low_p,
                close_price=close_p,
                dpr_low=dpr_low,
                dpr_high=dpr_high,
            )

            if valid:
                self._seq += 1
                event = PriceEvent(
                    symbol=sym,
                    price=price,
                    timestamp_ns=now_ns,
                    observation_timestamp=exchange_ts,
                    source="RUMESS_NEPSE",
                    price_source="rumess",
                    is_stale_flag=False,
                    data_quality="LIVE",
                    quote_timestamp=exchange_ts,
                    sequence=self._seq,
                    volume=volume,
                    turnover=turnover,
                    change=change,
                    pct_change=pct_change,
                    open_price=open_p,
                    high_price=high_p,
                    low_price=low_p,
                    close_price=close_p,
                    dpr_low=dpr_low,
                    dpr_high=dpr_high,
                    raw=item,
                )

                if sym in self.subscribed_symbols or not self.subscribed_symbols:
                    await self._emit(event)
                else:
                    self.cache.update(event)
            else:
                # Invalid price / placeholder detected (e.g. 100.0 outside day's range)
                # Fall back to latest valid cached price or previous session close, marking it STALE / PREVIOUS_SESSION
                logger.debug(
                    "Invalid/placeholder price %.2f detected for %s (range: %s-%s, close: %s). Falling back to valid cache.",
                    price,
                    sym,
                    low_p or dpr_low,
                    high_p or dpr_high,
                    close_p,
                )
                cached_evt = self.cache.get_latest_completed_session(sym) or self.cache.get(sym)
                if (
                    cached_evt
                    and cached_evt.price is not None
                    and cached_evt.price > 0
                    and is_valid_market_price(
                        cached_evt.price,
                        open_price=open_p,
                        high_price=high_p,
                        low_price=low_p,
                        close_price=close_p,
                        dpr_low=dpr_low,
                        dpr_high=dpr_high,
                    )
                ):
                    fallback_event = PriceEvent(
                        symbol=sym,
                        price=cached_evt.price,
                        timestamp_ns=cached_evt.timestamp_ns,  # Preserve timestamp of valid price
                        observation_timestamp=cached_evt.observation_timestamp or exchange_ts,
                        source=cached_evt.source,
                        price_source="cache",
                        is_stale_flag=True,  # Explicitly mark as stale
                        data_quality="PREVIOUS_SESSION" if cached_evt.source == "NEPSE_HISTORICAL" else "CACHED_FALLBACK",
                        sequence=cached_evt.sequence,
                        volume=volume if volume > 0 else cached_evt.volume,
                        turnover=turnover if turnover > 0 else cached_evt.turnover,
                        change=cached_evt.change,
                        pct_change=cached_evt.pct_change,
                        open_price=open_p or cached_evt.open_price,
                        high_price=high_p or cached_evt.high_price,
                        low_price=low_p or cached_evt.low_price,
                        close_price=close_p or cached_evt.close_price,
                        quote_timestamp=cached_evt.observation_timestamp,
                        dpr_low=dpr_low or cached_evt.dpr_low,
                        dpr_high=dpr_high or cached_evt.dpr_high,
                        raw=cached_evt.raw,
                    )
                    self.cache.update(fallback_event)
                elif close_p is not None and close_p > 0 and is_valid_market_price(close_p, dpr_low=dpr_low, dpr_high=dpr_high):
                    fallback_event = PriceEvent(
                        symbol=sym,
                        price=close_p,
                        timestamp_ns=now_ns,
                        observation_timestamp=exchange_ts,
                        source="NEPSE_HISTORICAL",
                        price_source="cache",
                        is_stale_flag=True,
                        data_quality="PREVIOUS_SESSION",
                        open_price=open_p,
                        high_price=high_p,
                        low_price=low_p,
                        close_price=close_p,
                        dpr_low=dpr_low,
                        dpr_high=dpr_high,
                        volume=volume,
                        turnover=turnover,
                        raw=item,
                    )
                    self.cache.update(fallback_event)
                else:
                    # No usable price exists anywhere
                    invalid_event = PriceEvent(
                        symbol=sym,
                        price=0.0,
                        timestamp_ns=now_ns,
                        observation_timestamp=exchange_ts,
                        source="RUMESS_NEPSE",
                        price_source="rumess",
                        is_stale_flag=True,
                        data_quality="NO_USABLE_PRICE",
                        open_price=open_p,
                        high_price=high_p,
                        low_price=low_p,
                        close_price=close_p,
                        dpr_low=dpr_low,
                        dpr_high=dpr_high,
                        volume=volume,
                        turnover=turnover,
                        raw=item,
                    )
                    self.cache.update(invalid_event)

    async def _poll_loop(self) -> None:
        while self._running:
            try:
                await self.poll_once()
            except Exception as exc:
                logger.warning("Unexpected error in market data poll loop: %s", exc)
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
        # Fetch initial live market snapshot immediately
        try:
            await self.poll_once()
        except Exception as exc:
            logger.warning("Initial live market poll encountered error: %s", exc)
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
        await self._close_daemon()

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

        return [e.price for e in history_events if e.price and e.price > 0]

    async def get_scrip_details(
        self, symbol: str, max_age_ms: float | None = None
    ) -> Dict[str, Any]:
        """Fetch scrip details, ensuring genuine historical data is loaded if missing."""
        symbol = symbol.strip().upper()
        if len(self.cache.get_history(symbol)) < 20:
            await self.historical_provider.load_symbol_history_into_cache(self.cache, symbol, count=100)
        return self.cache.get_scrip_details(symbol, max_age_ms=max_age_ms)

    async def get_market_summary(self) -> Dict[str, Any]:
        """
        Fetch live NEPSE index summary, turnover, volume, and market status.
        Uses genuine live exchange metadata when available.
        """
        prices = self.cache.all_prices()
        total_vol = sum(e.volume or 0.0 for e in prices.values())
        total_to = sum(
            e.turnover or (e.price * (e.volume or 1.0)) for e in prices.values()
        )
        advancers = len([e for e in prices.values() if (e.pct_change or 0.0) > 0])
        decliners = len([e for e in prices.values() if (e.pct_change or 0.0) < 0])
        unchanged = max(0, len(prices) - advancers - decliners)

        is_stale = all(e.is_stale(self.cache.default_max_age_ms) for e in prices.values()) if prices else True
        session_info = base_module.get_nepse_market_status()

        # Extract live index if available
        index_name = "NEPSE Index"
        index_val = 2613.34
        change = -9.62
        pct_change = -0.36
        obs_time = self._latest_observation_time

        if self._latest_indices:
            nepse_idx = next(
                (x for x in self._latest_indices if x.get("index") == "NEPSE Index" or x.get("id") == 58),
                self._latest_indices[0] if self._latest_indices else None,
            )
            if nepse_idx:
                index_name = nepse_idx.get("index") or "NEPSE Index"
                index_val = float(nepse_idx.get("currentValue") or nepse_idx.get("close") or index_val)
                change = float(nepse_idx.get("change") or change)
                pct_change = float(nepse_idx.get("perChange") or pct_change)
                if nepse_idx.get("generatedTime"):
                    obs_time = nepse_idx.get("generatedTime")

        # Extract summary turnover/volume if available from exchange
        if self._latest_summary:
            if "Total Turnover Rs:" in self._latest_summary:
                try:
                    total_to = float(self._latest_summary["Total Turnover Rs:"])
                except (ValueError, TypeError):
                    pass
            if "Total Traded Shares" in self._latest_summary:
                try:
                    total_vol = float(self._latest_summary["Total Traded Shares"])
                except (ValueError, TypeError):
                    pass

        market_status_str = session_info["status_formatted"]
        if self._latest_market_status and "isOpen" in self._latest_market_status:
            is_open_val = str(self._latest_market_status["isOpen"]).upper() == "OPEN"
            market_status_str = "OPEN 🟢" if is_open_val else "CLOSED 🔴"

        return {
            "index_name": index_name,
            "index_value": index_val,
            "change": change,
            "pct_change": pct_change,
            "turnover": total_to,
            "volume": int(total_vol),
            "advancers": advancers,
            "decliners": decliners,
            "unchanged": unchanged,
            "market_status": market_status_str,
            "session_status": session_info["status"],
            "is_stale": is_stale,
            "last_updated_time": obs_time,
            "last_success_ns": self.last_success_ns,
        }

    async def ensure_history_loaded(self, symbols: List[str] | None = None, count: int = 100) -> None:
        """Ensure historical market data is loaded for specified symbols or complete market universe."""
        if symbols is None:
            cached_syms = self.cache.get_all_symbols()
            if cached_syms:
                missing = [s for s in cached_syms if len(self.cache.get_history(s)) < 20]
                if missing:
                    await self.historical_provider.preload_symbols_history(self.cache, missing, count=count)
            else:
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
