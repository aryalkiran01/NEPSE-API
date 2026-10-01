"""
High-performance in-memory price cache with stale-data protection and history buffers.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Dict, List, Optional

import nepse_tms.market.base as base_module
import nepse_tms.market.session as session_module
from nepse_tms.market.events import MAX_PRICE_AGE_MS, PriceEvent
from nepse_tms.market.validation import is_valid_market_price

logger = logging.getLogger("nepse_tms.market.price_cache")


class PriceCache:
    """
    In-memory price cache for ultra-fast hot path reads without DB overhead.
    Strictly isolates current live market snapshot (_cache) from historical daily series (_history).
    """

    def __init__(self, default_max_age_ms: float = MAX_PRICE_AGE_MS, history_len: int = 200) -> None:
        self.default_max_age_ms = default_max_age_ms
        self.history_len = history_len
        self._cache: Dict[str, PriceEvent] = {}
        self._history: Dict[str, deque[PriceEvent]] = {}
        self._duplicate_counts: Dict[str, int] = {}
        self._last_feed_update_ns: Optional[int] = None
        self._last_feed_progression_ns: Optional[int] = None
        self._last_total_turnover: float = 0.0
        self._frozen_override: Optional[bool] = None

    def update(self, event: PriceEvent) -> None:
        """Store or update the latest price event for a symbol."""
        symbol = event.symbol.strip().upper()
        existing = self._cache.get(symbol)
        if existing and event.sequence is not None and existing.sequence is not None:
            if event.sequence < existing.sequence:
                logger.debug(
                    "Dropping out-of-order event for %s (seq %s < %s)",
                    symbol,
                    event.sequence,
                    existing.sequence,
                )
                return

        valid_price = is_valid_market_price(
            event.price,
            open_price=event.open_price,
            high_price=event.high_price,
            low_price=event.low_price,
            close_price=event.close_price,
            dpr_low=event.dpr_low,
            dpr_high=event.dpr_high,
        )

        # Do not allow invalid placeholder prices (e.g. 100.0 outside day range) to overwrite valid cached prices
        if not valid_price and event.data_quality not in ("PREVIOUS_SESSION", "CACHED_FALLBACK"):
            if existing and is_valid_market_price(
                existing.price,
                open_price=event.open_price or existing.open_price,
                high_price=event.high_price or existing.high_price,
                low_price=event.low_price or existing.low_price,
                close_price=event.close_price or existing.close_price,
                dpr_low=event.dpr_low or existing.dpr_low,
                dpr_high=event.dpr_high or existing.dpr_high,
            ):
                return

        # If incoming event is historical/fallback but we already have a fresh live event in _cache, do not overwrite _cache
        if existing and existing.source != "NEPSE_HISTORICAL" and event.source == "NEPSE_HISTORICAL":
            pass  # preserve live observation in _cache
        else:
            self._cache[symbol] = event

        if not valid_price:
            return

        if symbol not in self._history:
            self._history[symbol] = deque(maxlen=self.history_len)
            self._history[symbol].append(event)
            self._duplicate_counts[symbol] = 0
            return

        last = self._history[symbol][-1]
        is_new_obs = (
            event.price != last.price
            or event.volume != last.volume
            or event.turnover != last.turnover
        )
        if not is_new_obs:
            evt_obs = event.observation_timestamp
            last_obs = last.observation_timestamp
            # Genuine exchange observation timestamp changing is considered a new observation ONLY if
            # it is present on both, distinct from local polling time (timestamp_ns), and changed.
            if (
                evt_obs is not None
                and last_obs is not None
                and evt_obs != event.timestamp_ns
                and evt_obs != last_obs
            ):
                is_new_obs = True

        if is_new_obs:
            self._history[symbol].append(event)
        else:
            self._duplicate_counts[symbol] = self._duplicate_counts.get(symbol, 0) + 1

    def merge_historical_events(self, symbol: str, historical_events: List[PriceEvent]) -> None:
        """
        Merge historical PriceEvents into _history[symbol] ensuring strict chronological order (oldest -> newest),
        deduplicating identical session dates/snapshots and preserving genuine newer live observations.
        """
        symbol = symbol.strip().upper()
        if not historical_events:
            return

        existing_events = list(self._history.get(symbol, []))
        all_events = list(historical_events) + existing_events

        # Helper to extract a sortable chronological key (date string or epoch ns)
        def _chronological_key(evt: PriceEvent) -> tuple[str, int]:
            obs_str = str(evt.observation_timestamp or "")
            return (obs_str, evt.timestamp_ns)

        sorted_events = sorted(all_events, key=_chronological_key)

        # Deduplicate sorted events
        deduped_events: List[PriceEvent] = []
        dup_count = 0
        for evt in sorted_events:
            if not deduped_events:
                deduped_events.append(evt)
                continue
            last = deduped_events[-1]
            is_new = (
                evt.price != last.price
                or evt.volume != last.volume
                or evt.turnover != last.turnover
            )
            if not is_new:
                last_obs = last.observation_timestamp
                evt_obs = evt.observation_timestamp
                if (
                    evt_obs is not None
                    and last_obs is not None
                    and evt_obs != evt.timestamp_ns
                    and evt_obs != last_obs
                ):
                    is_new = True

            if is_new:
                deduped_events.append(evt)
            else:
                dup_count += 1

        self._history[symbol] = deque(deduped_events[-self.history_len:], maxlen=self.history_len)
        self._duplicate_counts[symbol] = dup_count

        # Ensure latest event is set in _cache only if _cache is empty or was historical
        cached = self._cache.get(symbol)
        if cached is None or cached.source == "NEPSE_HISTORICAL":
            if deduped_events:
                self._cache[symbol] = deduped_events[-1]

    def get(self, symbol: str) -> Optional[PriceEvent]:
        """Fetch the latest cached price event regardless of age."""
        return self._cache.get(symbol.strip().upper())

    get_latest = get

    def get_ltp(self, symbol: str) -> Optional[float]:
        """Fetch the latest last traded price directly as float."""
        evt = self.get(symbol)
        return float(evt.price) if evt and evt.price is not None else None

    def get_latest_completed_session(self, symbol: str) -> Optional[PriceEvent]:
        """
        Fetch the PriceEvent representing the latest completed trading session for a symbol.
        Searches backwards in chronological history for genuine historical session observations.
        Excludes closed-market placeholder events (e.g. LTP 100.0).
        """
        symbol = symbol.strip().upper()
        history_deque = self._history.get(symbol)
        if history_deque:
            for evt in reversed(history_deque):
                # Check for explicit historical data source
                if evt.source == "NEPSE_HISTORICAL":
                    if evt.close_price is not None and evt.close_price > 0:
                        return evt
                    if evt.price is not None and evt.price > 0:
                        return evt
                # Check if event has a completed session close_price
                elif evt.close_price is not None and evt.close_price > 0 and evt.close_price != 100.0:
                    return evt
                # If event has a genuine observation date and is not a closed placeholder 100.0
                elif evt.observation_timestamp and evt.price is not None and evt.price > 0 and evt.price != 100.0:
                    return evt

        # Fallback to _cache if it contains historical close data
        cached = self._cache.get(symbol)
        if cached:
            if cached.source == "NEPSE_HISTORICAL":
                if cached.close_price is not None and cached.close_price > 0:
                    return cached
                if cached.price is not None and cached.price > 0:
                    return cached
            elif cached.close_price is not None and cached.close_price > 0 and cached.close_price != 100.0:
                return cached

        return None

    def get_previous_close(self, symbol: str) -> Optional[float]:
        """
        Retrieve the genuine previous trading session close price for a symbol.
        Returns None if missing or unavailable (fail-closed).
        """
        symbol = symbol.strip().upper()
        cached = self._cache.get(symbol)
        if cached and cached.close_price is not None and cached.close_price > 0 and cached.close_price != 100.0:
            return float(cached.close_price)

        evt = self.get_latest_completed_session(symbol)
        if evt is None:
            return None
        price = evt.close_price if evt.close_price is not None and evt.close_price > 0 else evt.price
        return float(price) if price and price > 0 else None

    def get_amo_price_range(self, symbol: str) -> Optional[tuple[float, float, float]]:
        """
        Calculate the acceptable AMO price range for a symbol based on previous completed session close:
        amo_low = round(previous_close * 0.85, 2)
        amo_high = round(previous_close * 1.15, 2)
        Returns (previous_close, amo_low, amo_high) or None if previous close is missing.
        """
        prev = self.get_previous_close(symbol)
        if prev is None or prev <= 0:
            return None
        amo_low = round(prev * 0.85, 2)
        amo_high = round(prev * 1.15, 2)
        return (prev, amo_low, amo_high)

    def get_valid(
        self, symbol: str, max_age_ms: Optional[float] = None
    ) -> Optional[PriceEvent]:
        """
        Fetch the latest price event ONLY if it is not stale, has a valid price, and is not a closed-market placeholder.
        Returns None if missing, stale, or invalid.
        """
        event = self.get(symbol)
        if event is None or event.price is None or event.price <= 0:
            return None
        if event.data_quality in ("INVALID", "NO_USABLE_PRICE"):
            return None
        if not is_valid_market_price(
            event.price,
            open_price=event.open_price,
            high_price=event.high_price,
            low_price=event.low_price,
            close_price=event.close_price,
            dpr_low=event.dpr_low,
            dpr_high=event.dpr_high,
        ):
            return None
        max_age = max_age_ms if max_age_ms is not None else self.default_max_age_ms
        if event.is_stale(max_age):
            logger.warning(
                "Stale price detected for %s (age %.2f ms > max %.2f ms, quality: %s)",
                symbol,
                event.age_ms,
                max_age,
                event.data_quality,
            )
            return None
        return event

    def is_stale(self, symbol: str, max_age_ms: Optional[float] = None) -> bool:
        """Check if the cached price for a symbol is stale or missing."""
        event = self.get(symbol)
        if event is None:
            return True
        max_age = max_age_ms if max_age_ms is not None else self.default_max_age_ms
        return event.is_stale(max_age)

    def all_prices(self) -> Dict[str, PriceEvent]:
        """Return a copy of all current cached prices."""
        return dict(self._cache)

    def get_all_symbols(self) -> List[str]:
        """Return a unique list of all symbols present in cache or history."""
        symbols = set(self._cache.keys()) | set(self._history.keys())
        return sorted(symbols)

    def get_history(self, symbol: str, count: int = 50) -> List[PriceEvent]:
        """Fetch historical price events for technical analysis."""
        symbol = symbol.strip().upper()
        history_deque = self._history.get(symbol)
        if not history_deque:
            return []
        items = list(history_deque)
        return items[-count:]

    def get_top_turnover(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Return top turnover securities from cache."""
        events = list(self._cache.values())
        sorted_events = sorted(
            events, key=lambda e: (e.turnover or (e.price * (e.volume or 1.0))), reverse=True
        )
        result: List[Dict[str, Any]] = []
        for e in sorted_events[:limit]:
            to = e.turnover or (e.price * (e.volume or 1.0))
            result.append({
                "symbol": e.symbol,
                "price": e.price,
                "pct_change": e.pct_change or 0.0,
                "volume": e.volume or 0.0,
                "turnover": to,
                "timestamp_ns": e.timestamp_ns,
                "is_stale": e.is_stale(self.default_max_age_ms),
            })
        return result

    def get_top_gainers(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Return top gainers sorted by % change."""
        events = list(self._cache.values())
        sorted_events = sorted(events, key=lambda e: e.pct_change or 0.0, reverse=True)
        result: List[Dict[str, Any]] = []
        for e in sorted_events[:limit]:
            result.append({
                "symbol": e.symbol,
                "price": e.price,
                "pct_change": e.pct_change or 0.0,
                "volume": e.volume or 0.0,
                "timestamp_ns": e.timestamp_ns,
                "is_stale": e.is_stale(self.default_max_age_ms),
            })
        return result

    def get_top_losers(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Return top losers sorted by % change."""
        events = list(self._cache.values())
        sorted_events = sorted(events, key=lambda e: e.pct_change or 0.0)
        result: List[Dict[str, Any]] = []
        for e in sorted_events[:limit]:
            result.append({
                "symbol": e.symbol,
                "price": e.price,
                "pct_change": e.pct_change or 0.0,
                "volume": e.volume or 0.0,
                "timestamp_ns": e.timestamp_ns,
                "is_stale": e.is_stale(self.default_max_age_ms),
            })
        return result

    def get_scrip_details(
        self, symbol: str, max_age_ms: Optional[float] = None
    ) -> Dict[str, Any]:
        """Fetch scrip details with freshness indicator."""
        symbol = symbol.strip().upper()
        event = self.get(symbol)
        max_age = max_age_ms if max_age_ms is not None else self.default_max_age_ms

        if event is None:
            return {
                "symbol": symbol,
                "status": "NOT_FOUND",
                "is_stale": True,
                "error": "MARKET_DATA_STALE",
            }

        stale = event.is_stale(max_age)
        to = event.turnover or (event.price * (event.volume or 1.0))
        session_info = base_module.get_nepse_market_status()
        prev_close = self.get_previous_close(symbol)

        return {
            "symbol": event.symbol,
            "ltp": event.price,
            "change": event.change or 0.0,
            "pct_change": event.pct_change or 0.0,
            "volume": event.volume or 0.0,
            "turnover": to,
            "open_price": event.open_price,
            "high_price": event.high_price,
            "low_price": event.low_price,
            "close_price": event.close_price,
            "previous_close": prev_close,
            "source": event.source,
            "price_source": event.price_source or event.source,
            "data_quality": event.data_quality,
            "dpr_low": event.dpr_low,
            "dpr_high": event.dpr_high,
            "observation_timestamp": event.observation_timestamp,
            "market_status": session_info["status_formatted"],
            "session_status": session_info["status"],
            "last_update_timestamp_ns": event.timestamp_ns,
            "age_ms": round(event.age_ms, 2),
            "is_stale": stale,
            "status": "STALE" if stale else "OK",
        }

    def get_observation_diagnostics(self, symbol: str) -> Dict[str, Any]:
        """
        Return observation diagnostics for a symbol:
        - symbol
        - history_count
        - unique_observation_count
        - duplicate_count
        - first_timestamp
        - last_timestamp
        """
        symbol = symbol.strip().upper()
        history = self._history.get(symbol)
        duplicates = self._duplicate_counts.get(symbol, 0)

        if not history:
            return {
                "symbol": symbol,
                "history_count": 0,
                "unique_observation_count": 0,
                "duplicate_count": duplicates,
                "first_timestamp": None,
                "last_timestamp": None,
            }

        first_ts = history[0].observation_timestamp or history[0].timestamp_ns
        last_ts = history[-1].observation_timestamp or history[-1].timestamp_ns

        return {
            "symbol": symbol,
            "history_count": len(history),
            "unique_observation_count": len(history),
            "duplicate_count": duplicates,
            "first_timestamp": first_ts,
            "last_timestamp": last_ts,
        }

    def record_feed_tick(
        self,
        timestamp_ns: Optional[int] = None,
        items_count: int = 0,
        total_turnover: Optional[float] = None,
    ) -> None:
        """Record an incoming market feed tick from provider to track feed health and progression."""
        now_ns = timestamp_ns if timestamp_ns is not None else time.perf_counter_ns()
        self._last_feed_update_ns = now_ns
        if total_turnover is not None and total_turnover > self._last_total_turnover:
            self._last_total_turnover = total_turnover
            self._last_feed_progression_ns = now_ns
        elif items_count > 0 and self._last_feed_progression_ns is None:
            self._last_feed_progression_ns = now_ns

    def is_feed_frozen(self, timeout_sec: float = 15.0, require_market_open: bool = True) -> bool:
        """
        Detect if the market data feed is frozen during active market hours.
        Returns True if market session is OPEN but no feed updates have arrived within timeout_sec,
        or if feed has stopped progressing.
        """
        if self._frozen_override is not None:
            return self._frozen_override

        if require_market_open:
            session_info = session_module.get_nepse_market_status()
            if not session_info.get("is_open", False):
                return False

        if self._last_feed_update_ns is None:
            return True

        elapsed_sec = (time.perf_counter_ns() - self._last_feed_update_ns) / 1_000_000_000.0
        return elapsed_sec > timeout_sec

    def set_frozen_override(self, frozen: Optional[bool]) -> None:
        """Override frozen status for testing or manual intervention."""
        self._frozen_override = frozen

    def clear(self) -> None:
        """Clear all cached price entries and history."""
        self._cache.clear()
        self._history.clear()
        self._duplicate_counts.clear()
        self._last_feed_update_ns = None
        self._last_feed_progression_ns = None
        self._last_total_turnover = 0.0
        self._frozen_override = None
