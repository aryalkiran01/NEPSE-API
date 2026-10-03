"""
Market data events.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional


MAX_PRICE_AGE_MS: float = 1000.0


@dataclass(frozen=True)
class PriceEvent:
    """
    Normalized market price tick event.

    Data Quality Indicators:
    - 'LIVE': Successfully received from live polling provider feed (HTTP polling, not exchange WebSocket push).
    - 'PREVIOUS_SESSION': Historical or previous trading day closing price.
    - 'CACHED_FALLBACK': Retained previous valid tick used when current poll has placeholder/invalid data.
    - 'INVALID' / 'STALE' / 'NO_USABLE_PRICE': Unusable quote; blocked by risk engine from execution.
    """

    symbol: str
    price: float
    timestamp_ns: int = field(default_factory=time.perf_counter_ns)
    observation_timestamp: Optional[int | float | str] = None
    source: str = "unknown"
    sequence: Optional[int] = None


    volume: Optional[float] = None
    change: Optional[float] = None
    pct_change: Optional[float] = None
    turnover: Optional[float] = None
    open_price: Optional[float] = None
    high_price: Optional[float] = None
    low_price: Optional[float] = None
    close_price: Optional[float] = None
    price_source: Optional[str] = None
    is_stale_flag: Optional[bool] = None
    quote_timestamp: Optional[int | float | str] = None
    session: Optional[str] = None
    data_quality: str = "LIVE"
    dpr_low: Optional[float] = None
    dpr_high: Optional[float] = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def age_ns(self) -> int:
        """Nanoseconds elapsed since event creation."""
        return time.perf_counter_ns() - self.timestamp_ns

    @property
    def age_ms(self) -> float:
        """Milliseconds elapsed since event creation."""
        return self.age_ns / 1_000_000.0

    def is_stale(self, max_age_ms: float = MAX_PRICE_AGE_MS) -> bool:
        """True if the price event exceeds the maximum allowable age (1000ms) or is explicitly marked stale/invalid."""
        if self.is_stale_flag is True or self.data_quality in (
            "PREVIOUS_SESSION",
            "CACHED_FALLBACK",
            "INVALID",
            "STALE",
            "NO_USABLE_PRICE",
        ):
            return True
        return self.age_ms > max_age_ms
