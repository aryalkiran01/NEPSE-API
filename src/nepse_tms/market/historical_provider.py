"""
Historical Market Data Provider for NEPSE Fast Trader.
Fetches genuine historical price and volume series via @rumess/nepse-api Node bridge,
caches records locally on disk, and populates PriceCache with chronological PriceEvents.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache

logger = logging.getLogger("nepse_tms.market.historical_provider")

BRIDGE_SCRIPT_PATH = Path(__file__).parent / "rumess_bridge.js"
DEFAULT_CACHE_DIR = Path(__file__).parent.parent.parent.parent / "data"
DEFAULT_CACHE_FILE = DEFAULT_CACHE_DIR / "historical_prices.json"


class RumessHistoricalMarketDataProvider:
    """
    Fetches and manages genuine historical market data from NEPSE via @rumess/nepse-api.
    Maintains a local disk cache to avoid redundant API downloads.
    """

    def __init__(
        self,
        cache_file_path: Path | None = None,
        node_binary: str = "node",
    ) -> None:
        self.cache_file_path = cache_file_path or DEFAULT_CACHE_FILE
        self.node_binary = node_binary
        self._memory_cache: Dict[str, List[Dict[str, Any]]] = {}
        self._last_loaded_at: Optional[float] = None
        self._load_disk_cache()

    def _load_disk_cache(self) -> None:
        """Load historical data from local disk cache if available."""
        if not self.cache_file_path.exists():
            return
        try:
            with open(self.cache_file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    self._memory_cache = data.get("symbols", {})
                    self._last_loaded_at = data.get("fetched_at_epoch")
                    logger.info(
                        "Loaded historical disk cache for %d symbols from %s",
                        len(self._memory_cache),
                        self.cache_file_path,
                    )
        except Exception as exc:
            logger.warning("Failed to load historical disk cache: %s", exc)

    def _save_disk_cache(self) -> None:
        """Save memory cache to local disk file."""
        try:
            self.cache_file_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "fetched_at": datetime.now().isoformat(),
                "fetched_at_epoch": time.time(),
                "symbols": self._memory_cache,
            }
            with open(self.cache_file_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            logger.debug("Saved historical disk cache to %s", self.cache_file_path)
        except Exception as exc:
            logger.warning("Failed to save historical disk cache: %s", exc)

    async def fetch_symbol_raw_history(
        self, symbol: str, count: int = 100, force_refresh: bool = False
    ) -> List[Dict[str, Any]]:
        """
        Fetch raw historical items for a single symbol.
        """
        symbol = symbol.strip().upper()
        if not force_refresh and symbol in self._memory_cache:
            items = self._memory_cache[symbol]
            if len(items) >= min(count, 20):
                return items

        if not BRIDGE_SCRIPT_PATH.exists():
            logger.error("rumess_bridge.js not found at %s", BRIDGE_SCRIPT_PATH)
            return self._memory_cache.get(symbol, [])

        try:
            proc = await asyncio.create_subprocess_exec(
                self.node_binary,
                str(BRIDGE_SCRIPT_PATH),
                "--history",
                symbol,
                str(count),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(Path(__file__).parent.parent.parent.parent),
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=20.0)

            if proc.returncode == 0 and stdout:
                res = json.loads(stdout.decode("utf-8"))
                if isinstance(res, dict) and "content" in res:
                    items = res["content"]
                    if isinstance(items, list) and items:
                        self._memory_cache[symbol] = items
                        self._save_disk_cache()
                        return items
            else:
                err_msg = stderr.decode("utf-8").strip() if stderr else "empty stderr"
                logger.warning("Failed to fetch history for %s: %s", symbol, err_msg)
        except Exception as exc:
            logger.warning("Error calling rumess_bridge.js for history of %s: %s", symbol, exc)

        return self._memory_cache.get(symbol, [])

    def get_latest_completed_session_item(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Return the raw dictionary item for the latest completed trading session from cache."""
        symbol = symbol.strip().upper()
        items = self._memory_cache.get(symbol)
        if not items:
            return None
        def _get_date_key(item: Dict[str, Any]) -> str:
            return str(item.get("businessDate") or item.get("lastUpdatedTime") or "")
        sorted_items = sorted(items, key=_get_date_key)
        for item in reversed(sorted_items):
            close_p = float(item.get("closePrice") or item.get("lastTradedPrice") or 0.0)
            if close_p > 0:
                return item
        return None

    def get_previous_close(self, symbol: str) -> Optional[float]:
        """Return the previous completed trading session close price from historical cache."""
        item = self.get_latest_completed_session_item(symbol)
        if not item:
            return None
        close_p = float(item.get("closePrice") or item.get("lastTradedPrice") or 0.0)
        return close_p if close_p > 0 else None

    async def fetch_all_universe_raw_history(
        self, count: int = 100, force_refresh: bool = False
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Fetch historical records for the entire eligible NEPSE market universe.
        """
        if not force_refresh and len(self._memory_cache) >= 50:
            return self._memory_cache

        if not BRIDGE_SCRIPT_PATH.exists():
            logger.error("rumess_bridge.js not found at %s", BRIDGE_SCRIPT_PATH)
            return self._memory_cache

        try:
            logger.info("Fetching complete historical market data universe via rumess_bridge.js...")
            proc = await asyncio.create_subprocess_exec(
                self.node_binary,
                str(BRIDGE_SCRIPT_PATH),
                "--history-all",
                str(count),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(Path(__file__).parent.parent.parent.parent),
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60.0)

            if proc.returncode == 0 and stdout:
                res = json.loads(stdout.decode("utf-8"))
                if isinstance(res, dict):
                    loaded_count = 0
                    for sym, items in res.items():
                        if isinstance(items, list) and items:
                            self._memory_cache[sym.strip().upper()] = items
                            loaded_count += 1
                    self._save_disk_cache()
                    logger.info("Successfully loaded historical universe for %d symbols.", loaded_count)
            else:
                err_msg = stderr.decode("utf-8").strip() if stderr else "empty stderr"
                logger.warning("Failed to fetch universe history: %s", err_msg)
        except Exception as exc:
            logger.warning("Error calling rumess_bridge.js --history-all: %s", exc)

        return self._memory_cache

    async def fetch_multi_symbols_raw_history(
        self, symbols: List[str], count: int = 100, force_refresh: bool = False
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Fetch raw history for multiple symbols in batch mode.
        """
        symbols = [s.strip().upper() for s in symbols if s.strip()]
        needed = [s for s in symbols if force_refresh or s not in self._memory_cache]

        if not needed:
            return {s: self._memory_cache[s] for s in symbols if s in self._memory_cache}

        try:
            symbols_arg = ",".join(needed)
            proc = await asyncio.create_subprocess_exec(
                self.node_binary,
                str(BRIDGE_SCRIPT_PATH),
                "--history-multi",
                symbols_arg,
                str(count),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(Path(__file__).parent.parent.parent.parent),
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)

            if proc.returncode == 0 and stdout:
                res = json.loads(stdout.decode("utf-8"))
                if isinstance(res, dict):
                    for sym, items in res.items():
                        if isinstance(items, list) and items:
                            self._memory_cache[sym.strip().upper()] = items
                    self._save_disk_cache()
        except Exception as exc:
            logger.warning("Error calling rumess_bridge.js --history-multi: %s", exc)

        return {s: self._memory_cache.get(s, []) for s in symbols if s in self._memory_cache}

    def convert_raw_to_events(self, symbol: str, raw_items: List[Dict[str, Any]]) -> List[PriceEvent]:
        """
        Convert raw historical items into a list of PriceEvents.
        Items are ordered chronologically (oldest date first -> newest date last).
        """
        events: List[PriceEvent] = []
        symbol = symbol.strip().upper()

        def _get_date_key(item: Dict[str, Any]) -> str:
            return str(item.get("businessDate") or item.get("lastUpdatedTime") or "")

        sorted_items = sorted(raw_items, key=_get_date_key)

        for item in sorted_items:
            biz_date = item.get("businessDate") or str(item.get("lastUpdatedTime") or "").split()[0]
            if not biz_date:
                continue

            try:
                dt = datetime.strptime(biz_date, "%Y-%m-%d")
                ts_ns = int(dt.timestamp() * 1e9)
            except Exception:
                ts_ns = time.perf_counter_ns()

            close_p = float(item.get("closePrice") or item.get("lastTradedPrice") or 0.0)
            if close_p <= 0:
                continue

            prev_close = float(item.get("previousDayClosePrice") or item.get("previousClose") or close_p)
            change = close_p - prev_close
            pct_change = ((change) / prev_close * 100.0) if prev_close > 0 else 0.0

            vol = float(item.get("totalTradedQuantity") or item.get("totalTradeQuantity") or 0.0)
            to = float(item.get("totalTradedValue") or item.get("totalTradeValue") or (close_p * vol))

            def _safe_float(val: Any) -> float | None:
                if val is None:
                    return None
                try:
                    return float(val)
                except (ValueError, TypeError):
                    return None

            event = PriceEvent(
                symbol=symbol,
                price=close_p,
                timestamp_ns=ts_ns,
                observation_timestamp=biz_date,
                source="NEPSE_HISTORICAL",
                volume=vol,
                turnover=to,
                change=change,
                pct_change=pct_change,
                open_price=_safe_float(item.get("openPrice")),
                high_price=_safe_float(item.get("highPrice")),
                low_price=_safe_float(item.get("lowPrice")),
                close_price=close_p,
                raw=item,
            )
            events.append(event)

        return events

    async def load_symbol_history_into_cache(
        self, price_cache: PriceCache, symbol: str, count: int = 100, force_refresh: bool = False
    ) -> int:
        """
        Fetch historical records for a symbol and merge chronologically into PriceCache.
        """
        symbol = symbol.strip().upper()
        raw_items = await self.fetch_symbol_raw_history(symbol, count=count, force_refresh=force_refresh)
        if not raw_items:
            return 0

        events = self.convert_raw_to_events(symbol, raw_items)
        price_cache.merge_historical_events(symbol, events)

        diag = price_cache.get_observation_diagnostics(symbol)
        return diag.get("history_count", 0)

    async def preload_symbols_history(
        self, price_cache: PriceCache, symbols: List[str], count: int = 100
    ) -> None:
        """
        Preload historical data for a list of symbols into PriceCache with chronological merging.
        """
        symbols = [s.strip().upper() for s in symbols if s.strip()]
        if not symbols:
            return

        raw_map = await self.fetch_multi_symbols_raw_history(symbols, count=count)
        for sym, raw_items in raw_map.items():
            if raw_items:
                events = self.convert_raw_to_events(sym, raw_items)
                price_cache.merge_historical_events(sym, events)

    async def preload_universe_history(
        self, price_cache: PriceCache, count: int = 100, force_refresh: bool = False
    ) -> int:
        """
        Preload historical data for the complete NEPSE security universe into PriceCache.
        """
        raw_map = await self.fetch_all_universe_raw_history(count=count, force_refresh=force_refresh)
        loaded_count = 0
        for sym, raw_items in raw_map.items():
            if raw_items:
                events = self.convert_raw_to_events(sym, raw_items)
                price_cache.merge_historical_events(sym, events)
                loaded_count += 1
        return loaded_count
