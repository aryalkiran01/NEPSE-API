"""
Market data events.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(frozen=True)
class PriceEvent:
    """
    Normalized market price tick event.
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
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def age_ns(self) -> int:
        """Nanoseconds elapsed since event creation."""
        return time.perf_counter_ns() - self.timestamp_ns

    @property
    def age_ms(self) -> float:
        """Milliseconds elapsed since event creation."""
        return self.age_ns / 1_000_000.0

    def is_stale(self, max_age_ms: float = 5000.0) -> bool:
        """True if the price event exceeds the maximum allowable age."""
        return self.age_ms > max_age_ms
