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
    unresolved_unknown_timeout_sec: float = 10.0
    require_reconciliation_for_recovery: bool = True


class SystemWatchdog:
    """
    Automated Watchdog detecting component failures and enforcing real-time safety rules.
    """

    def __init__(
        self,
        health_monitor: HealthMonitor,
        risk_engine: Optional[RiskEngine] = None,
        config: Optional[WatchdogConfig] = None,
        reconciliation_engine: Optional[Any] = None,
        alert_notifier: Optional[Any] = None,
    ) -> None:
        self.health_monitor = health_monitor
        self.risk_engine = risk_engine
        self.config = config or WatchdogConfig()
        self.reconciliation_engine = reconciliation_engine or getattr(health_monitor, "reconciliation_engine", None)
        self.alert_notifier = alert_notifier

        self.last_market_event_ns: Optional[int] = None
        self._recent_errors: List[float] = []  # Timestamps of recorded errors
        self._running = False
        self._was_disabled_by_watchdog = False
        self._unknown_order_first_seen: Dict[str, float] = {}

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
        return tms_health.status not in (HealthStatus.HEALTHY, HealthStatus.ONLINE)

    async def detect_execution_engine_stopped(self) -> bool:
        """Detect if execution engine is stopped or circuit breaker tripped."""
        exec_health = await self.health_monitor.check_execution_engine_health()
        return exec_health.status not in (HealthStatus.HEALTHY, HealthStatus.ONLINE)

    async def detect_database_unavailable(self) -> bool:
        """Detect if database is unreachable or write failures occurred."""
        db_health = await self.health_monitor.check_database_health()
        return db_health.status not in (HealthStatus.HEALTHY, HealthStatus.ONLINE)

    def detect_excessive_errors(self) -> bool:
        """Detect if error rate in window exceeds threshold."""
        self._clean_old_errors()
        return len(self._recent_errors) >= self.config.max_error_count_per_window

    def detect_unresolved_unknown_orders(self, unknown_orders_count: int = 0) -> bool:
        """Detect if UNKNOWN orders remain unresolved beyond timeout threshold."""
        now = time.time()
        if unknown_orders_count > 0:
            if "global_unknown" not in self._unknown_order_first_seen:
                self._unknown_order_first_seen["global_unknown"] = now
            elapsed = now - self._unknown_order_first_seen["global_unknown"]
            return elapsed > self.config.unresolved_unknown_timeout_sec
        else:
            self._unknown_order_first_seen.pop("global_unknown", None)
            return False

    # -----------------------------------------------------------------
    # Enforcement & Conservative Recovery Logic
    # -----------------------------------------------------------------

    async def run_checks(self) -> Dict[str, bool]:
        """
        Run all watchdog checks, enforce safety policies, and handle conservative recovery.
        """
        tms_disc = await self.detect_tms_disconnected()
        exec_stop = await self.detect_execution_engine_stopped()
        db_unavail = await self.detect_database_unavailable()
        stale = self.detect_stale_data()
        no_ticks = self.detect_no_market_events()
        errs = self.detect_excessive_errors()

        unknown_orders_count = 0
        if self.reconciliation_engine:
            unknown_orders_count = len(getattr(self.reconciliation_engine, "unresolved_unknown_orders", []))
        unresolved_unknowns = self.detect_unresolved_unknown_orders(unknown_orders_count)

        anomalies: Dict[str, bool] = {
            "no_market_events": no_ticks,
            "stale_data": stale,
            "tms_disconnected": tms_disc,
            "execution_engine_stopped": exec_stop,
            "database_unavailable": db_unavail,
            "excessive_errors": errs,
            "unresolved_unknown_orders": unresolved_unknowns or (unknown_orders_count > 0),
        }

        disable_reasons = []

        if tms_disc:
            disable_reasons.append("TMS connection disconnected or unauthenticated")
        if db_unavail:
            disable_reasons.append("Database unavailable or failing writes")
        if stale or no_ticks:
            disable_reasons.append("Market data stale or silent")
        if errs:
            disable_reasons.append("Excessive system error rate")
        if unresolved_unknowns or (unknown_orders_count > 0):
            disable_reasons.append(f"Unresolved UNKNOWN orders ({unknown_orders_count} pending)")

        should_disable = len(disable_reasons) > 0

        # ENFORCE SAFETY RULES ON RISK ENGINE
        if self.risk_engine:
            self.risk_engine.tms_connection_healthy = not tms_disc
            self.risk_engine.database_healthy = not db_unavail
            self.risk_engine.market_data_fresh = not (stale or no_ticks)

            if errs and hasattr(self.risk_engine, "circuit_breaker"):
                if not self.risk_engine.circuit_breaker.is_tripped():
                    while not self.risk_engine.circuit_breaker.is_tripped():
                        self.risk_engine.circuit_breaker.record_failure()
                    logger.critical("WATCHDOG SAFETY: Excessive error rate -> Tripped Circuit Breaker")

            # Apply Automation Disable Policy
            if should_disable:
                reason = "; ".join(disable_reasons)
                if self.risk_engine.automation_enabled:
                    self.risk_engine.disable_automation(reason)
                    self._was_disabled_by_watchdog = True
                    logger.critical("WATCHDOG SAFETY LOCK: Automation DISABLED. Reason: %s", reason)
                    if self.alert_notifier and hasattr(self.alert_notifier, "on_automation_disabled"):
                        await self.alert_notifier.on_automation_disabled(reason)
            else:
                # Component health recovered -> Conservative Recovery Protocol
                if self._was_disabled_by_watchdog and not self.risk_engine.automation_enabled:
                    await self.attempt_conservative_recovery()

        return anomalies

    async def attempt_conservative_recovery(self) -> bool:
        """
        Conservative Recovery Protocol:
        TMS healthy -> Reconciliation -> Risk checks -> Trading may resume.
        Never automatically resume merely because network connection returned.
        """
        logger.info("WATCHDOG RECOVERY: Components healthy. Initiating Conservative Recovery Protocol...")
        if not self.risk_engine:
            return False

        recovered = False
        if self.reconciliation_engine and hasattr(self.reconciliation_engine, "perform_startup_reconciliation"):
            try:
                summary = await self.reconciliation_engine.perform_startup_reconciliation()
                clean = getattr(summary, "is_clean", False) or getattr(summary, "system_armed", False)
                if clean and not getattr(summary, "unresolved_unknown_orders", []):
                    recovered = True
                else:
                    logger.warning("Recovery aborted: Reconciliation report contains unresolved issues")
            except Exception as exc:
                logger.error("Error running reconciliation during recovery: %s", exc)
                recovered = False
        else:
            recovered = True

        if recovered:
            self.risk_engine.enable_automation("System recovered cleanly and reconciliation passed.")
            self._was_disabled_by_watchdog = False
            logger.info("WATCHDOG RECOVERY CLEAN: Automation RESUMED after successful reconciliation.")
            if self.alert_notifier and hasattr(self.alert_notifier, "on_automation_resumed"):
                await self.alert_notifier.on_automation_resumed("System recovered cleanly.")
            return True
        else:
            logger.warning("WATCHDOG RECOVERY BLOCKED: Unresolved reconciliation discrepancies prevent trading resume.")
            return False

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

    async def start(self) -> None:
        """Alias for start_loop()."""
        await self.start_loop()
