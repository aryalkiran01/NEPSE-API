"""
Latency Analytics Manager.

CRITICAL NON-BLOCKING RULE:
Latency persistence must NOT block the hot path.
Metrics are recorded in-memory O(1) and stored asynchronously.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Any, Dict, List, Optional

from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.latency.stats import LatencyStats, calculate_stats
from nepse_tms.latency.tracker import FullLatencyMetrics

logger = logging.getLogger("nepse_tms.latency.analytics")


class LatencyAnalytics:
    """
    Central Latency Analytics Engine.

    Aggregates full lifecycle latency metrics across execution intents,
    computes percentiles (average, P50, P95, P99, min, max), and persists
    events asynchronously.
    """

    def __init__(
        self,
        capacity: int = 10000,
        db_writer: Optional[AsyncDatabaseWriter] = None,
    ) -> None:
        self._capacity = capacity
        self.db_writer = db_writer
        self._metrics_buffer: deque[FullLatencyMetrics] = deque(maxlen=capacity)

    def record_metrics(self, metrics: FullLatencyMetrics) -> None:
        """
        Record completed FullLatencyMetrics instance into buffer.
        Validates timestamp ordering and dispatches non-blocking persistence.
        """
        if not metrics.validate_ordering():
            logger.warning(
                "Latency metrics for execution %s failed strict timestamp ordering validation!",
                metrics.execution_id,
            )

        self._metrics_buffer.append(metrics)

        # Async background persistence if DB writer attached
        if self.db_writer:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._persist_async(metrics))
            except RuntimeError:
                logger.debug("No active loop to dispatch async latency persistence.")

    async def _persist_async(self, metrics: FullLatencyMetrics) -> None:
        """Asynchronously write latency event to SQLite database."""
        if not self.db_writer:
            return

        try:
            await self.db_writer.record_latency_event(
                execution_id=metrics.execution_id,
                trigger_timestamp_ns=metrics.t1_trigger_ns,
                risk_completion_ns=metrics.t2_risk_done_ns,
                request_timestamp_ns=metrics.t3_req_start_ns,
                response_timestamp_ns=metrics.t4_resp_recv_ns,
                total_hot_path_ns=metrics.total_latency_ns,
                total_hot_path_ms=metrics.total_latency_ms,
                prep_latency_ns=metrics.decision_latency_ns,
                network_latency_ns=metrics.api_network_latency_ns,
            )
        except Exception as exc:
            logger.warning("Failed to persist latency event %s: %s", metrics.execution_id, exc)

    # -----------------------------------------------------------------
    # Query & Percentile Statistics
    # -----------------------------------------------------------------

    def get_metrics() -> List[FullLatencyMetrics]:
        return list(self._metrics_buffer)

    def get_detection_stats(self, unit: str = "ms") -> LatencyStats:
        samples = [
            m.detection_latency_ms if unit == "ms" else float(m.detection_latency_ns)
            for m in self._metrics_buffer
        ]
        return calculate_stats(samples)

    def get_decision_stats(self, unit: str = "ms") -> LatencyStats:
        samples = [
            m.decision_latency_ms if unit == "ms" else float(m.decision_latency_ns)
            for m in self._metrics_buffer
        ]
        return calculate_stats(samples)

    def get_api_network_stats(self, unit: str = "ms") -> LatencyStats:
        samples = [
            m.api_network_latency_ms if unit == "ms" else float(m.api_network_latency_ns)
            for m in self._metrics_buffer
        ]
        return calculate_stats(samples)

    def get_tms_response_stats(self, unit: str = "ms") -> LatencyStats:
        samples = [
            m.tms_response_latency_ms if unit == "ms" else float(m.tms_response_latency_ns)
            for m in self._metrics_buffer
        ]
        return calculate_stats(samples)

    def get_order_confirmation_stats(self, unit: str = "ms") -> LatencyStats:
        samples = [
            m.order_confirmation_latency_ms if unit == "ms" else float(m.order_confirmation_latency_ns)
            for m in self._metrics_buffer
            if m.order_confirmation_latency_ns is not None
        ]
        return calculate_stats(samples)

    def get_fill_stats(self, unit: str = "ms") -> LatencyStats:
        samples = [
            m.fill_latency_ms if unit == "ms" else float(m.fill_latency_ns)
            for m in self._metrics_buffer
            if m.fill_latency_ns is not None
        ]
        return calculate_stats(samples)

    def get_total_latency_stats(self, unit: str = "ms") -> LatencyStats:
        samples = [
            m.total_latency_ms if unit == "ms" else float(m.total_latency_ns)
            for m in self._metrics_buffer
        ]
        return calculate_stats(samples)

    def get_full_summary(self, unit: str = "ms") -> Dict[str, Dict[str, float]]:
        """
        Return comprehensive summary stats across all measured latency dimensions.
        """
        return {
            "detection": self.get_detection_stats(unit).to_dict(),
            "decision": self.get_decision_stats(unit).to_dict(),
            "api_network": self.get_api_network_stats(unit).to_dict(),
            "tms_response": self.get_tms_response_stats(unit).to_dict(),
            "order_confirmation": self.get_order_confirmation_stats(unit).to_dict(),
            "fill": self.get_fill_stats(unit).to_dict(),
            "total": self.get_total_latency_stats(unit).to_dict(),
        }
