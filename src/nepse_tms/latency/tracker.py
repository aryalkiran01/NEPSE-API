"""
Nanosecond High-Resolution Latency Tracker.

Timestamps measured (T0 - T8):
T0 = market event received (t0_market_recv_ns)
T1 = trigger detected (t1_trigger_ns)
T2 = strategy decision completed (t2_strategy_done_ns)
T3 = risk validation completed (t3_risk_done_ns)
T4 = execution started (t4_exec_start_ns)
T5 = TMS request sent (t5_tms_req_ns)
T6 = TMS response received (t6_tms_resp_ns)
T7 = order state confirmed (t7_order_confirmed_ns)
T8 = fill observed (t8_fill_obs_ns)

Calculates:
- Detection latency (T1 - T0)
- Strategy latency (T2 - T1)
- Risk latency (T3 - T2)
- Execution preparation (T4 - T3)
- Network/TMS request latency (T6 - T5)
- Order confirmation latency (T7 - T6)
- Fill latency (T8 - T7)
- Total market to fill (T8 - T0)
- Total application latency (T6 - T0 or T5 - T0)

DISCLAIMER: No guaranteed execution latency is claimed or implied.
Timing metrics are empirical measurements captured via time.perf_counter_ns().
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional


@dataclass
class FullLatencyMetrics:
    """
    Complete nanosecond timestamp lifecycle for a single order execution intent.
    Supports T0 through T8 timestamp definitions and outcome tracking.
    """

    execution_id: str
    t0_market_recv_ns: int
    t1_trigger_ns: Optional[int] = None
    t2_strategy_done_ns: Optional[int] = None
    t3_risk_done_ns: Optional[int] = None
    t4_exec_start_ns: Optional[int] = None
    t5_tms_req_ns: Optional[int] = None
    t6_tms_resp_ns: Optional[int] = None
    t7_order_confirmed_ns: Optional[int] = None
    t8_fill_obs_ns: Optional[int] = None

    # Metadata & Categorization
    symbol: Optional[str] = None
    provider: Optional[str] = None
    broker: Optional[str] = None
    trading_mode: str = "LIVE"
    side: Optional[str] = None
    order_type: Optional[str] = None
    outcome: str = "SUCCESS"  # SUCCESS, REJECTED, TIMEOUT, CONNECTION_ERROR, AUTH_FAILURE, UNKNOWN
    fill_source: str = "WEBSOCKET"  # WEBSOCKET, POLLING, RECONCILIATION

    # Backwards compatibility properties / aliases
    @property
    def t2_risk_done_ns(self) -> int:
        return self.t3_risk_done_ns if self.t3_risk_done_ns is not None else (self.t2_strategy_done_ns or self.t0_market_recv_ns)

    @t2_risk_done_ns.setter
    def t2_risk_done_ns(self, val: int) -> None:
        self.t3_risk_done_ns = val

    @property
    def t3_req_start_ns(self) -> int:
        return self.t5_tms_req_ns if self.t5_tms_req_ns is not None else (self.t4_exec_start_ns or self.t0_market_recv_ns)

    @t3_req_start_ns.setter
    def t3_req_start_ns(self, val: int) -> None:
        self.t5_tms_req_ns = val

    @property
    def t4_resp_recv_ns(self) -> int:
        return self.t6_tms_resp_ns if self.t6_tms_resp_ns is not None else (self.t5_tms_req_ns or self.t0_market_recv_ns)

    @t4_resp_recv_ns.setter
    def t4_resp_recv_ns(self, val: int) -> None:
        self.t6_tms_resp_ns = val

    @property
    def t5_order_obs_ns(self) -> Optional[int]:
        return self.t7_order_confirmed_ns

    @t5_order_obs_ns.setter
    def t5_order_obs_ns(self, val: Optional[int]) -> None:
        self.t7_order_confirmed_ns = val

    @property
    def t6_fill_obs_ns(self) -> Optional[int]:
        return self.t8_fill_obs_ns

    @t6_fill_obs_ns.setter
    def t6_fill_obs_ns(self, val: Optional[int]) -> None:
        self.t8_fill_obs_ns = val

    def validate_ordering(self) -> bool:
        """
        Validate monotonic timestamp ordering: T0 <= T1 <= T2 <= T3 <= T4 <= T5 <= T6 <= T7 <= T8.
        Ignoring None values.
        """
        raw_stamps = [
            self.t0_market_recv_ns,
            self.t1_trigger_ns,
            self.t2_strategy_done_ns,
            self.t3_risk_done_ns,
            self.t4_exec_start_ns,
            self.t5_tms_req_ns,
            self.t6_tms_resp_ns,
            self.t7_order_confirmed_ns,
            self.t8_fill_obs_ns,
        ]
        stamps = [s for s in raw_stamps if s is not None]
        for i in range(len(stamps) - 1):
            if stamps[i] > stamps[i + 1]:
                return False
        return True

    # -----------------------------------------------------------------
    # Segment Latencies (Nanoseconds)
    # -----------------------------------------------------------------

    @property
    def detection_latency_ns(self) -> int:
        """T1 - T0: Market data receive to trigger detection."""
        if self.t1_trigger_ns is None:
            return 0
        return self.t1_trigger_ns - self.t0_market_recv_ns

    @property
    def strategy_latency_ns(self) -> int:
        """T2 - T1: Trigger detection to strategy decision completion."""
        if self.t2_strategy_done_ns is None or self.t1_trigger_ns is None:
            return 0
        return self.t2_strategy_done_ns - self.t1_trigger_ns

    @property
    def risk_latency_ns(self) -> int:
        """T3 - T2: Strategy decision to risk validation completion."""
        if self.t3_risk_done_ns is None or self.t2_strategy_done_ns is None:
            return 0
        return self.t3_risk_done_ns - self.t2_strategy_done_ns

    @property
    def decision_latency_ns(self) -> int:
        """Backwards compatibility: Combined strategy & risk validation time."""
        t_end = self.t3_risk_done_ns or self.t2_strategy_done_ns
        t_start = self.t1_trigger_ns or self.t0_market_recv_ns
        return (t_end - t_start) if t_end and t_start else 0

    @property
    def exec_prep_latency_ns(self) -> int:
        """T4 - T3: Risk validation completion to execution start."""
        if self.t4_exec_start_ns is None or self.t3_risk_done_ns is None:
            return 0
        return self.t4_exec_start_ns - self.t3_risk_done_ns

    @property
    def tms_network_latency_ns(self) -> int:
        """T6 - T5: TMS HTTP/API request dispatch to response receipt."""
        if self.t6_tms_resp_ns is None or self.t5_tms_req_ns is None:
            return 0
        return self.t6_tms_resp_ns - self.t5_tms_req_ns

    @property
    def api_network_latency_ns(self) -> int:
        """Alias for tms_network_latency_ns."""
        return self.tms_network_latency_ns

    @property
    def tms_response_latency_ns(self) -> int:
        """Alias for tms_network_latency_ns."""
        return self.tms_network_latency_ns

    @property
    def order_confirmation_latency_ns(self) -> Optional[int]:
        """T7 - T6: TMS response to order state confirmed in order book."""
        if self.t7_order_confirmed_ns is None or self.t6_tms_resp_ns is None:
            return None
        return self.t7_order_confirmed_ns - self.t6_tms_resp_ns

    @property
    def fill_latency_ns(self) -> Optional[int]:
        """T8 - T7: Order state confirmed to fill observed."""
        if self.t8_fill_obs_ns is None or self.t7_order_confirmed_ns is None:
            return None
        return self.t8_fill_obs_ns - self.t7_order_confirmed_ns

    @property
    def market_to_fill_latency_ns(self) -> Optional[int]:
        """T8 - T0: Market event receive to fill observed."""
        if self.t8_fill_obs_ns is None:
            return None
        return self.t8_fill_obs_ns - self.t0_market_recv_ns

    @property
    def total_latency_ns(self) -> int:
        """Total application latency (T6 - T0 or latest available timestamp - T0)."""
        end_stamp = (
            self.t6_tms_resp_ns
            or self.t5_tms_req_ns
            or self.t4_exec_start_ns
            or self.t3_risk_done_ns
            or self.t2_strategy_done_ns
            or self.t1_trigger_ns
            or self.t0_market_recv_ns
        )
        return end_stamp - self.t0_market_recv_ns

    # -----------------------------------------------------------------
    # Millisecond Helpers
    # -----------------------------------------------------------------

    @property
    def detection_latency_ms(self) -> float:
        return self.detection_latency_ns / 1_000_000.0

    @property
    def strategy_latency_ms(self) -> float:
        return self.strategy_latency_ns / 1_000_000.0

    @property
    def risk_latency_ms(self) -> float:
        return self.risk_latency_ns / 1_000_000.0

    @property
    def decision_latency_ms(self) -> float:
        return self.decision_latency_ns / 1_000_000.0

    @property
    def exec_prep_latency_ms(self) -> float:
        return self.exec_prep_latency_ns / 1_000_000.0

    @property
    def tms_network_latency_ms(self) -> float:
        return self.tms_network_latency_ns / 1_000_000.0

    @property
    def api_network_latency_ms(self) -> float:
        return self.api_network_latency_ns / 1_000_000.0

    @property
    def tms_response_latency_ms(self) -> float:
        return self.tms_response_latency_ms

    @property
    def order_confirmation_latency_ms(self) -> Optional[float]:
        l = self.order_confirmation_latency_ns
        return l / 1_000_000.0 if l is not None else None

    @property
    def fill_latency_ms(self) -> Optional[float]:
        l = self.fill_latency_ns
        return l / 1_000_000.0 if l is not None else None

    @property
    def market_to_fill_latency_ms(self) -> Optional[float]:
        l = self.market_to_fill_latency_ns
        return l / 1_000_000.0 if l is not None else None

    @property
    def total_latency_ms(self) -> float:
        return self.total_latency_ns / 1_000_000.0


class LatencyTracker:
    """
    In-memory builder for constructing FullLatencyMetrics instances step by step (T0 - T8).
    """

    def __init__(
        self,
        execution_id: str,
        t0_market_recv_ns: Optional[int] = None,
        trading_mode: str = "LIVE",
        symbol: Optional[str] = None,
        provider: Optional[str] = None,
        broker: Optional[str] = None,
    ) -> None:
        self.execution_id = execution_id
        self.t0_market_recv_ns: int = t0_market_recv_ns or time.perf_counter_ns()
        self.t1_trigger_ns: Optional[int] = None
        self.t2_strategy_done_ns: Optional[int] = None
        self.t3_risk_done_ns: Optional[int] = None
        self.t4_exec_start_ns: Optional[int] = None
        self.t5_tms_req_ns: Optional[int] = None
        self.t6_tms_resp_ns: Optional[int] = None
        self.t7_order_confirmed_ns: Optional[int] = None
        self.t8_fill_obs_ns: Optional[int] = None

        self.symbol = symbol
        self.provider = provider
        self.broker = broker
        self.trading_mode = trading_mode
        self.side: Optional[str] = None
        self.order_type: Optional[str] = None
        self.outcome: str = "SUCCESS"
        self.fill_source: str = "WEBSOCKET"

    def mark_t1_trigger(self, stamp_ns: Optional[int] = None) -> None:
        self.t1_trigger_ns = stamp_ns or time.perf_counter_ns()

    def mark_t2_strategy_done(self, stamp_ns: Optional[int] = None) -> None:
        self.t2_strategy_done_ns = stamp_ns or time.perf_counter_ns()

    def mark_t2_risk_done(self, stamp_ns: Optional[int] = None) -> None:
        # Backwards compatibility helper
        self.t3_risk_done_ns = stamp_ns or time.perf_counter_ns()

    def mark_t3_risk_done(self, stamp_ns: Optional[int] = None) -> None:
        self.t3_risk_done_ns = stamp_ns or time.perf_counter_ns()

    def mark_t3_req_start(self, stamp_ns: Optional[int] = None) -> None:
        # Backwards compatibility helper
        self.t5_tms_req_ns = stamp_ns or time.perf_counter_ns()

    def mark_t4_exec_start(self, stamp_ns: Optional[int] = None) -> None:
        self.t4_exec_start_ns = stamp_ns or time.perf_counter_ns()

    def mark_t4_resp_recv(self, stamp_ns: Optional[int] = None) -> None:
        # Backwards compatibility helper
        self.t6_tms_resp_ns = stamp_ns or time.perf_counter_ns()

    def mark_t5_tms_req(self, stamp_ns: Optional[int] = None) -> None:
        self.t5_tms_req_ns = stamp_ns or time.perf_counter_ns()

    def mark_t5_order_observed(self, stamp_ns: Optional[int] = None) -> None:
        # Backwards compatibility helper
        self.t7_order_confirmed_ns = stamp_ns or time.perf_counter_ns()

    def mark_t6_tms_resp(self, stamp_ns: Optional[int] = None) -> None:
        self.t6_tms_resp_ns = stamp_ns or time.perf_counter_ns()

    def mark_t6_fill_observed(self, stamp_ns: Optional[int] = None) -> None:
        # Backwards compatibility helper
        self.t8_fill_obs_ns = stamp_ns or time.perf_counter_ns()

    def mark_t7_order_confirmed(self, stamp_ns: Optional[int] = None) -> None:
        self.t7_order_confirmed_ns = stamp_ns or time.perf_counter_ns()

    def mark_t8_fill_obs(self, stamp_ns: Optional[int] = None, source: str = "WEBSOCKET") -> None:
        self.t8_fill_obs_ns = stamp_ns or time.perf_counter_ns()
        self.fill_source = source

    def set_outcome(self, outcome: str) -> None:
        self.outcome = outcome.upper()

    def build(self) -> FullLatencyMetrics:
        t1 = self.t1_trigger_ns or self.t0_market_recv_ns
        t2 = self.t2_strategy_done_ns or t1
        t3 = self.t3_risk_done_ns or t2
        t4 = self.t4_exec_start_ns or t3
        t5 = self.t5_tms_req_ns or t4
        t6 = self.t6_tms_resp_ns or t5

        return FullLatencyMetrics(
            execution_id=self.execution_id,
            t0_market_recv_ns=self.t0_market_recv_ns,
            t1_trigger_ns=t1,
            t2_strategy_done_ns=t2,
            t3_risk_done_ns=t3,
            t4_exec_start_ns=t4,
            t5_tms_req_ns=t5,
            t6_tms_resp_ns=t6,
            t7_order_confirmed_ns=self.t7_order_confirmed_ns,
            t8_fill_obs_ns=self.t8_fill_obs_ns,
            symbol=self.symbol,
            provider=self.provider,
            broker=self.broker,
            trading_mode=self.trading_mode,
            side=self.side,
            order_type=self.order_type,
            outcome=self.outcome,
            fill_source=self.fill_source,
        )
