"""
Nanosecond High-Resolution Latency Tracker.

Timestamps measured:
T0 = market event received
T1 = trigger detected
T2 = risk check completed
T3 = TMS request started
T4 = TMS response received
T5 = order observed
T6 = fill observed

Calculates:
- Detection latency (T1 - T0)
- Decision latency (T2 - T1)
- API / network latency (T4 - T3)
- TMS response latency (T4 - T3)
- Order confirmation latency (T5 - T4)
- Fill latency (T6 - T5)
- Total latency (T6 - T0 or T4 - T0)

DISCLAIMER: No guaranteed execution latency is claimed or implied.
Timing metrics are empirical measurements captured via time.perf_counter_ns().
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class FullLatencyMetrics:
    """
    Complete nanosecond timestamp lifecycle for a single order execution intent.
    """

    execution_id: str
    t0_market_recv_ns: int
    t1_trigger_ns: int
    t2_risk_done_ns: int
    t3_req_start_ns: int
    t4_resp_recv_ns: int
    t5_order_obs_ns: Optional[int] = None
    t6_fill_obs_ns: Optional[int] = None

    def validate_ordering(self) -> bool:
        """
        Validate strict timestamp ordering: T0 <= T1 <= T2 <= T3 <= T4 (<= T5 <= T6).
        """
        stamps = [
            self.t0_market_recv_ns,
            self.t1_trigger_ns,
            self.t2_risk_done_ns,
            self.t3_req_start_ns,
            self.t4_resp_recv_ns,
        ]
        if self.t5_order_obs_ns is not None:
            stamps.append(self.t5_order_obs_ns)
        if self.t6_fill_obs_ns is not None:
            stamps.append(self.t6_fill_obs_ns)

        for i in range(len(stamps) - 1):
            if stamps[i] > stamps[i + 1]:
                return False
        return True

    # -----------------------------------------------------------------
    # Nanosecond Derived Latencies
    # -----------------------------------------------------------------

    @property
    def detection_latency_ns(self) -> int:
        """T1 - T0: Market data ingest to strategy trigger detection."""
        return self.t1_trigger_ns - self.t0_market_recv_ns

    @property
    def decision_latency_ns(self) -> int:
        """T2 - T1: Strategy trigger to risk engine evaluation completion."""
        return self.t2_risk_done_ns - self.t1_trigger_ns

    @property
    def api_network_latency_ns(self) -> int:
        """T4 - T3: HTTP request dispatch to HTTP response receipt."""
        return self.t4_resp_recv_ns - self.t3_req_start_ns

    @property
    def tms_response_latency_ns(self) -> int:
        """T4 - T3: TMS portal roundtrip time."""
        return self.t4_resp_recv_ns - self.t3_req_start_ns

    @property
    def order_confirmation_latency_ns(self) -> Optional[int]:
        """T5 - T4: TMS HTTP response to order observed in order book."""
        if self.t5_order_obs_ns is None:
            return None
        return self.t5_order_obs_ns - self.t4_resp_recv_ns

    @property
    def fill_latency_ns(self) -> Optional[int]:
        """T6 - T5: Order observed to fill execution observed."""
        if self.t6_fill_obs_ns is None or self.t5_order_obs_ns is None:
            return None
        return self.t6_fill_obs_ns - self.t5_order_obs_ns

    @property
    def total_latency_ns(self) -> int:
        """Total lifecycle latency from market event ingest to final observed event."""
        end_stamp = self.t6_fill_obs_ns or self.t5_order_obs_ns or self.t4_resp_recv_ns
        return end_stamp - self.t0_market_recv_ns

    # -----------------------------------------------------------------
    # Millisecond Helpers
    # -----------------------------------------------------------------

    @property
    def detection_latency_ms(self) -> float:
        return self.detection_latency_ns / 1_000_000.0

    @property
    def decision_latency_ms(self) -> float:
        return self.decision_latency_ns / 1_000_000.0

    @property
    def api_network_latency_ms(self) -> float:
        return self.api_network_latency_ns / 1_000_000.0

    @property
    def tms_response_latency_ms(self) -> float:
        return self.tms_response_latency_ns / 1_000_000.0

    @property
    def order_confirmation_latency_ms(self) -> Optional[float]:
        l = self.order_confirmation_latency_ns
        return l / 1_000_000.0 if l is not None else None

    @property
    def fill_latency_ms(self) -> Optional[float]:
        l = self.fill_latency_ns
        return l / 1_000_000.0 if l is not None else None

    @property
    def total_latency_ms(self) -> float:
        return self.total_latency_ns / 1_000_000.0


class LatencyTracker:
    """
    In-memory builder for constructing FullLatencyMetrics instances step by step.
    """

    def __init__(self, execution_id: str, t0_market_recv_ns: Optional[int] = None) -> None:
        self.execution_id = execution_id
        self.t0_market_recv_ns: int = t0_market_recv_ns or time.perf_counter_ns()
        self.t1_trigger_ns: Optional[int] = None
        self.t2_risk_done_ns: Optional[int] = None
        self.t3_req_start_ns: Optional[int] = None
        self.t4_resp_recv_ns: Optional[int] = None
        self.t5_order_obs_ns: Optional[int] = None
        self.t6_fill_obs_ns: Optional[int] = None

    def mark_t1_trigger(self, stamp_ns: Optional[int] = None) -> None:
        self.t1_trigger_ns = stamp_ns or time.perf_counter_ns()

    def mark_t2_risk_done(self, stamp_ns: Optional[int] = None) -> None:
        self.t2_risk_done_ns = stamp_ns or time.perf_counter_ns()

    def mark_t3_req_start(self, stamp_ns: Optional[int] = None) -> None:
        self.t3_req_start_ns = stamp_ns or time.perf_counter_ns()

    def mark_t4_resp_recv(self, stamp_ns: Optional[int] = None) -> None:
        self.t4_resp_recv_ns = stamp_ns or time.perf_counter_ns()

    def mark_t5_order_observed(self, stamp_ns: Optional[int] = None) -> None:
        self.t5_order_obs_ns = stamp_ns or time.perf_counter_ns()

    def mark_t6_fill_observed(self, stamp_ns: Optional[int] = None) -> None:
        self.t6_fill_obs_ns = stamp_ns or time.perf_counter_ns()

    def build(self) -> FullLatencyMetrics:
        """Build FullLatencyMetrics object."""
        now = time.perf_counter_ns()
        return FullLatencyMetrics(
            execution_id=self.execution_id,
            t0_market_recv_ns=self.t0_market_recv_ns,
            t1_trigger_ns=self.t1_trigger_ns or self.t0_market_recv_ns,
            t2_risk_done_ns=self.t2_risk_done_ns or self.t1_trigger_ns or self.t0_market_recv_ns,
            t3_req_start_ns=self.t3_req_start_ns or self.t2_risk_done_ns or self.t0_market_recv_ns,
            t4_resp_recv_ns=self.t4_resp_recv_ns or self.t3_req_start_ns or self.t0_market_recv_ns,
            t5_order_obs_ns=self.t5_order_obs_ns,
            t6_fill_obs_ns=self.t6_fill_obs_ns,
        )
