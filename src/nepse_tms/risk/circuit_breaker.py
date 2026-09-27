"""
Configurable Circuit Breaker for Execution Failures.
"""

from __future__ import annotations

import time
from typing import List


class CircuitBreaker:
    """
    Monitors execution failures over a sliding time window and trips (opens)
    if the failure threshold is exceeded.
    """

    def __init__(self, failure_threshold: int = 5, window_seconds: float = 60.0) -> None:
        self.failure_threshold = failure_threshold
        self.window_seconds = window_seconds
        self._failures: List[float] = []

    def record_failure(self) -> bool:
        """Record an execution failure and return True if circuit breaker trips."""
        now = time.time()
        self._failures.append(now)
        self._cleanup(now)
        return len(self._failures) >= self.failure_threshold

    def record_success(self) -> None:
        """Clean old failures upon successful execution."""
        self._cleanup(time.time())

    def is_tripped(self) -> bool:
        """Check if circuit breaker is currently tripped."""
        self._cleanup(time.time())
        return len(self._failures) >= self.failure_threshold

    def reset(self) -> None:
        """Manually reset the circuit breaker."""
        self._failures.clear()

    def _cleanup(self, now: float) -> None:
        cutoff = now - self.window_seconds
        self._failures = [t for t in self._failures if t >= cutoff]
