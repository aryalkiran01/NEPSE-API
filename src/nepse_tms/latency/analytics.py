"""
Latency Analytics Manager.

CRITICAL NON-BLOCKING RULE:
Latency persistence must NOT block the hot path.
Metrics are recorded in-memory O(1) and stored asynchronously.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Dict, List, Optional, Set

from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.latency.stats import LatencyStats, calculate_stats
from nepse_tms.latency.tracker import FullLatencyMetrics

logger = logging.getLogger("nepse_tms.latency.analytics")


class TelegramLatencyTracker:
    """
    Separate latency instrumentation for Telegram user commands.
    Measures: request_recv -> parsed -> risk_validated -> executed -> response_sent.
    DOES NOT affect or contaminate automated market-trigger hot-path statistics.
    """

    def __init__(self, command: str, chat_id: str) -> None:
        self.command = command
        self.chat_id = chat_id
        self.t_recv_ns: int = time.perf_counter_ns()
        self.t_parse_ns: Optional[int] = None
        self.t_risk_ns: Optional[int] = None
        self.t_exec_ns: Optional[int] = None
        self.t_resp_ns: Optional[int] = None

    def mark_parsed(self) -> None:
        self.t_parse_ns = time.perf_counter_ns()

    def mark_risk_validated(self) -> None:
        self.t_risk_ns = time.perf_counter_ns()

    def mark_executed(self) -> None:
        self.t_exec_ns = time.perf_counter_ns()

    def mark_response_sent(self) -> None:
        self.t_resp_ns = time.perf_counter_ns()

    @property
    def total_duration_ms(self) -> float:
        end = self.t_resp_ns or time.perf_counter_ns()
        return (end - self.t_recv_ns) / 1_000_000.0


class LatencyAnalytics:
    """
    Central Latency Analytics Engine.

    Aggregates full lifecycle latency metrics across execution intents,
    computes percentiles (average, P50, P90, P95, P99, min, max), and persists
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
        self._telegram_buffer: deque[TelegramLatencyTracker] = deque(maxlen=capacity)
        self._recorded_ids: Set[str] = set()

    def record_metrics(self, metrics: FullLatencyMetrics) -> None:
        """
        Record completed FullLatencyMetrics instance into buffer.
        Deduplicates by execution_id and dispatches non-blocking persistence.
        """
        if metrics.execution_id in self._recorded_ids:
            logger.debug("Latency metrics for execution %s already recorded; skipping duplicate.", metrics.execution_id)
            return

        if not metrics.validate_ordering():
            logger.warning(
                "Latency metrics for execution %s failed strict timestamp ordering validation!",
                metrics.execution_id,
            )

        self._recorded_ids.add(metrics.execution_id)
        if len(self._recorded_ids) > self._capacity:
            self._recorded_ids.pop()

        self._metrics_buffer.append(metrics)

        # Async background persistence if DB writer attached
        if self.db_writer:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._persist_async(metrics))
            except RuntimeError:
                logger.debug("No active loop to dispatch async latency persistence.")

    def record_telegram_latency(self, tracker: TelegramLatencyTracker) -> None:
        """Record Telegram command latency metrics separately."""
        self._telegram_buffer.append(tracker)

    async def _persist_async(self, metrics: FullLatencyMetrics) -> None:
        """Asynchronously write latency event to SQLite database."""
        if not self.db_writer:
            return

        try:
            await self.db_writer.record_latency_event(
                execution_id=metrics.execution_id,
                trigger_timestamp_ns=metrics.t1_trigger_ns,
                risk_completion_ns=metrics.t3_risk_done_ns or metrics.t2_strategy_done_ns,
                request_timestamp_ns=metrics.t5_tms_req_ns or metrics.t4_exec_start_ns,
                response_timestamp_ns=metrics.t6_tms_resp_ns,
                total_hot_path_ns=metrics.total_latency_ns,
                total_hot_path_ms=metrics.total_latency_ms,
                prep_latency_ns=metrics.exec_prep_latency_ns,
                network_latency_ns=metrics.tms_network_latency_ns,
                symbol=metrics.symbol,
                trading_mode=metrics.trading_mode,
                provider=metrics.provider,
                broker=metrics.broker,
                outcome=metrics.outcome,
            )
        except Exception as exc:
            logger.warning("Failed to persist latency event %s: %s", metrics.execution_id, exc)

    # -----------------------------------------------------------------
    # Filtered Statistics & Percentile Queries
    # -----------------------------------------------------------------

    def _filter_metrics(
        self,
        trading_mode: Optional[str] = None,
        symbol: Optional[str] = None,
        outcome: Optional[str] = None,
    ) -> List[FullLatencyMetrics]:
        res = list(self._metrics_buffer)
        if trading_mode:
            res = [m for m in res if m.trading_mode.upper() == trading_mode.upper()]
        if symbol:
            res = [m for m in res if m.symbol and m.symbol.upper() == symbol.upper()]
        if outcome:
            res = [m for m in res if m.outcome.upper() == outcome.upper()]
        return res

    def get_summary(
        self,
        trading_mode: Optional[str] = None,
        symbol: Optional[str] = None,
        unit: str = "ms",
        min_samples: int = 5,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Compute full statistical summary (min, max, avg, P50, P90, P95, P99)
        across latency segments for a given trading mode or symbol.
        """
        items = self._filter_metrics(trading_mode=trading_mode, symbol=symbol)

        detection_samples = [m.detection_latency_ms if unit == "ms" else float(m.detection_latency_ns) for m in items if m.t1_trigger_ns]
        strategy_samples = [m.strategy_latency_ms if unit == "ms" else float(m.strategy_latency_ns) for m in items if m.t2_strategy_done_ns]
        risk_samples = [m.risk_latency_ms if unit == "ms" else float(m.risk_latency_ns) for m in items if m.t3_risk_done_ns]
        exec_prep_samples = [m.exec_prep_latency_ms if unit == "ms" else float(m.exec_prep_latency_ns) for m in items if m.t4_exec_start_ns]
        tms_network_samples = [m.tms_network_latency_ms if unit == "ms" else float(m.tms_network_latency_ns) for m in items if m.t6_tms_resp_ns]
        order_conf_samples = [
            m.order_confirmation_latency_ms if unit == "ms" else float(m.order_confirmation_latency_ns)
            for m in items
            if m.order_confirmation_latency_ns is not None
        ]
        fill_samples = [
            m.fill_latency_ms if unit == "ms" else float(m.fill_latency_ns)
            for m in items
            if m.fill_latency_ns is not None
        ]
        total_samples = [m.total_latency_ms if unit == "ms" else float(m.total_latency_ns) for m in items]

        decision_samples = [m.decision_latency_ms if unit == "ms" else float(m.decision_latency_ns) for m in items if m.decision_latency_ns]

        return {
            "detection": calculate_stats(detection_samples, min_samples).to_dict(),
            "strategy": calculate_stats(strategy_samples, min_samples).to_dict(),
            "decision": calculate_stats(decision_samples, min_samples).to_dict(),
            "risk": calculate_stats(risk_samples, min_samples).to_dict(),
            "exec_prep": calculate_stats(exec_prep_samples, min_samples).to_dict(),
            "tms_network": calculate_stats(tms_network_samples, min_samples).to_dict(),
            "api_network": calculate_stats(tms_network_samples, min_samples).to_dict(),
            "order_confirmation": calculate_stats(order_conf_samples, min_samples).to_dict(),
            "fill": calculate_stats(fill_samples, min_samples).to_dict(),
            "total": calculate_stats(total_samples, min_samples).to_dict(),
        }

    def get_full_summary(
        self, unit: str = "ms", trading_mode: Optional[str] = None
    ) -> Dict[str, Dict[str, Any]]:
        """Backwards compatible alias for get_summary."""
        return self.get_summary(trading_mode=trading_mode, unit=unit)

    def check_latency_alerts(
        self,
        max_p95_tms_ms: float = 500.0,
        max_p95_app_ms: float = 1000.0,
        trading_mode: str = "LIVE",
    ) -> List[Dict[str, Any]]:
        """
        Check if measured P95 latency exceeds degradation thresholds.
        Returns list of alert anomaly objects if thresholds are exceeded.
        """
        summary = self.get_summary(trading_mode=trading_mode, unit="ms", min_samples=3)
        alerts = []

        tms_stats = summary.get("tms_network", {})
        if tms_stats.get("has_sufficient_samples") and tms_stats.get("p95", 0.0) > max_p95_tms_ms:
            alerts.append({
                "alert_type": "LATENCY_DEGRADED",
                "segment": "TMS_NETWORK",
                "p95_ms": tms_stats["p95"],
                "threshold_ms": max_p95_tms_ms,
                "message": f"TMS P95 latency degraded ({tms_stats['p95']:.1f}ms > {max_p95_tms_ms:.1f}ms)",
            })

        app_stats = summary.get("total", {})
        if app_stats.get("has_sufficient_samples") and app_stats.get("p95", 0.0) > max_p95_app_ms:
            alerts.append({
                "alert_type": "LATENCY_DEGRADED",
                "segment": "TOTAL_APPLICATION",
                "p95_ms": app_stats["p95"],
                "threshold_ms": max_p95_app_ms,
                "message": f"Total Application P95 latency degraded ({app_stats['p95']:.1f}ms > {max_p95_app_ms:.1f}ms)",
            })

        return alerts
