"""
Latency Statistical Analytics.

Calculates:
- Average (mean)
- Median / P50
- P90
- P95
- P99
- Minimum
- Maximum
- Sample sufficiency check
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass(frozen=True)
class LatencyStats:
    """Summary statistical distribution for a set of latency samples."""

    count: int
    average: float
    median: float  # P50
    p90: float
    p95: float
    p99: float
    minimum: float
    maximum: float
    has_sufficient_samples: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "count": float(self.count),
            "average": round(self.average, 4),
            "median": round(self.median, 4),
            "p90": round(self.p90, 4),
            "p95": round(self.p95, 4),
            "p99": round(self.p99, 4),
            "minimum": round(self.minimum, 4),
            "maximum": round(self.maximum, 4),
            "has_sufficient_samples": self.has_sufficient_samples,
        }


def calculate_stats(samples: List[float], min_samples: int = 5) -> LatencyStats:
    """
    Calculate average, P50 (median), P90, P95, P99, min, max for numerical samples.
    If sample count is below min_samples, has_sufficient_samples is set to False.
    """
    if not samples:
        return LatencyStats(
            count=0,
            average=0.0,
            median=0.0,
            p90=0.0,
            p95=0.0,
            p99=0.0,
            minimum=0.0,
            maximum=0.0,
            has_sufficient_samples=False,
        )

    sorted_samples = sorted(samples)
    n = len(sorted_samples)
    sufficient = n >= min_samples

    avg = sum(sorted_samples) / n
    min_val = sorted_samples[0]
    max_val = sorted_samples[-1]

    def _percentile(p: float) -> float:
        if n == 1:
            return sorted_samples[0]
        k = (n - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return sorted_samples[int(k)]
        return sorted_samples[f] * (c - k) + sorted_samples[c] * (k - f)

    p50 = _percentile(0.50)
    p90 = _percentile(0.90)
    p95 = _percentile(0.95)
    p99 = _percentile(0.99)

    return LatencyStats(
        count=n,
        average=avg,
        median=p50,
        p90=p90,
        p95=p95,
        p99=p99,
        minimum=min_val,
        maximum=max_val,
        has_sufficient_samples=sufficient,
    )
