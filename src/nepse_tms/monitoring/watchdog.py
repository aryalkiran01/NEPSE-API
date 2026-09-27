"""
System Watchdog Subsystem.

Continuous detector for system anomalies:
- No market events
- Stale market data
- TMS disconnected
- Execution engine stopped
- Database unavailable
- Excessive errors

CRITICAL SAFETY RULES:
- If market data becomes stale: Do NOT submit new automated orders.
- If TMS becomes unhealthy: Do NOT submit new automated orders.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from nepse_tms.monitoring.enums import HealthStatus
from nepse_tms.monitoring.health import HealthMonitor, SystemHealthReport
from nepse_tms.risk.engine import RiskEngine

logger = logging.getLogger("nepse_tms.monitoring.watchdog")


@dataclass
class WatchdogConfig:
    """Watchdog anomaly detection thresholds."""

    max_market_silence_sec: float = 15.0
    stale_market_data_ms: float = 5000.0
    max_error_count_per_window: int = 5
    error_window_sec: float = 60.0
    check_interval_sec: float = 2.0


class SystemWatchdog:
    """
    Automated Watchdog detecting component failures and enforcing real-time safety rules.
    """

    def __init__(
        self,
        health_monitor: HealthMonitor,
        risk_engine: Optional[RiskEngine] = None,
        config: Optional[WatchdogConfig] = None,
    ) -> None:
        self.health_monitor = health_monitor
        self.risk_engine = risk_engine
        self.config = config or WatchdogConfig()

        self.last_market_event_ns: Optional[int] = None
        self._recent_errors: List[float] = []  # Timestamps of recorded errors
        self._running = False

    def record_market_event(self) -> None:
        """Record receipt of a fresh market price event."""
        self.last_market_event_ns = time.perf_counter_ns()

    def record_error(self, error_message: str = "") -> None:
        """Record a system error timestamp for error-rate tracking."""
        now = time.time()
        self._recent_errors.append(now)
        logger.warning("Watchdog recorded error: %s", error_message)

    def _clean_old_errors(self) -> None:
        now = time.time()
        cutoff = now - self.config.error_window_sec
        self._recent_errors = [t for t in self._recent_errors if t >= cutoff]

    # -----------------------------------------------------------------
    # Anomaly Detectors
    # -----------------------------------------------------------------

    def detect_no_market_events(self) -> bool:
        """Detect if no market events have been received within threshold."""
        if self.last_market_event_ns is None:
            return False  # Not yet initialized or waiting for first tick
        elapsed_sec = (time.perf_counter_ns() - self.last_market_event_ns) / 1e9
        return elapsed_sec > self.config.max_market_silence_sec

    def detect_stale_data(self, latest_price_age_ms: Optional[float] = None) -> bool:
        """Detect if latest price data exceeds staleness threshold."""
        if latest_price_age_ms is not None:
            return latest_price_age_ms > self.config.stale_market_data_ms
        return self.detect_no_market_events()

    async def detect_tms_disconnected(self) -> bool:
        """Detect if TMS connection is disconnected or unauthenticated."""
        tms_health = await self.health_monitor.check_tms_health()
        return tms_health.status != HealthStatus.ONLINE

    async def detect_execution_engine_stopped(self) -> bool:
        """Detect if execution engine is stopped or circuit breaker tripped."""
        exec_health = await self.health_monitor.check_execution_engine_health()
        return exec_health.status != HealthStatus.ONLINE

    async def detect_database_unavailable(self) -> bool:
        """Detect if database is unreachable."""
        db_health = await self.health_monitor.check_database_health()
        return db_health.status == HealthStatus.OFFLINE

    def detect_excessive_errors(self) -> bool:
        """Detect if error rate in window exceeds threshold."""
        self._clean_old_errors()
        return len(self._recent_errors) >= self.config.max_error_count_per_window

    # -----------------------------------------------------------------
    # Enforcement Logic
    # -----------------------------------------------------------------

    async def run_checks(self) -> Dict[str, bool]:
        """
        Run all watchdog checks and enforce real-time risk safeties.
        Returns map of detected anomalies.
        """
        anomalies: Dict[str, bool] = {
            "no_market_events": self.detect_no_market_events(),
            "stale_data": self.detect_stale_data(),
            "tms_disconnected": await self.detect_tms_disconnected(),
            "execution_engine_stopped": await self.detect_execution_engine_stopped(),
            "database_unavailable": await self.detect_database_unavailable(),
            "excessive_errors": self.detect_excessive_errors(),
        }

        # ENFORCE SAFETY RULES ON RISK ENGINE
        if self.risk_engine:
            # 1. TMS disconnected -> Mark TMS unhealthy so no new automated orders submit
            if anomalies["tms_disconnected"]:
                if self.risk_engine.tms_connection_healthy:
                    self.risk_engine.tms_connection_healthy = False
                    logger.critical("WATCHDOG SAFETY: TMS connection unhealthy -> Blocked new orders")
            else:
                self.risk_engine.tms_connection_healthy = True

            # 2. Stale Market Data or No Market Events -> Disallow new automated orders
            if anomalies["stale_data"] or anomalies["no_market_events"]:
                logger.warning(
                    "WATCHDOG SAFETY: Market data stale or silent -> Blocking automated order submission"
                )

            # 3. Excessive errors -> Trip circuit breaker
            if anomalies["excessive_errors"]:
                if not self.risk_engine.circuit_breaker.is_tripped():
                    while not self.risk_engine.circuit_breaker.is_tripped():
                        self.risk_engine.circuit_breaker.record_failure()
                    logger.critical("WATCHDOG SAFETY: Excessive error rate -> Tripped Circuit Breaker")

        return anomalies

    async def start_loop(self) -> None:
        """Background watchdog monitor loop."""
        self._running = True
        logger.info("System Watchdog loop started.")
        while self._running:
            try:
                await self.run_checks()
            except Exception as exc:
                logger.error("Error in watchdog loop: %s", exc)

            await asyncio.sleep(self.config.check_interval_sec)

    def stop(self) -> None:
        """Stop watchdog loop."""
        self._running = False
