"""
Execution Data Models and In-Memory Hot Path Metrics.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.models import Side
from nepse_tms.strategy.models import ExecutionIntent


@dataclass(frozen=True)
class HotPathMetrics:
    """Nanosecond instrumentation across the hot path pipeline."""

    trigger_timestamp_ns: int
    risk_completion_timestamp_ns: int
    request_timestamp_ns: int
    response_timestamp_ns: int

    @property
    def total_hot_path_ns(self) -> int:
        return max(0, self.response_timestamp_ns - self.trigger_timestamp_ns)

    @property
    def total_hot_path_ms(self) -> float:
        return round(self.total_hot_path_ns / 1_000_000.0, 3)

    @property
    def risk_latency_ms(self) -> float:
        return round(max(0, self.risk_completion_timestamp_ns - self.trigger_timestamp_ns) / 1_000_000.0, 3)

    @property
    def broker_latency_ms(self) -> float:
        return round(max(0, self.response_timestamp_ns - self.request_timestamp_ns) / 1_000_000.0, 3)


@dataclass
class ExecutionRecord:
    """Execution record tracking order state and hot path performance metrics."""

    execution_id: str
    symbol: str
    state: ExecutionOrderState
    user_id: str = "default_user"
    strategy_id: Optional[str] = None
    leg_id: Optional[str] = None
    side: Optional[Side] = None
    quantity: int = 0
    price: float = 0.0
    filled_quantity: int = 0
    exchange_order_id: Optional[str] = None
    intent: Optional[ExecutionIntent] = None
    metrics: Optional[HotPathMetrics] = None
    reconciliation_required: bool = False
    message: Optional[str] = None
    broker_response: Optional[Dict[str, Any]] = None
    order_mode: str = "NORMAL"
    timestamp_ns: int = field(default_factory=time.perf_counter_ns)

    @property
    def order_id(self) -> Optional[str]:
        return self.exchange_order_id
