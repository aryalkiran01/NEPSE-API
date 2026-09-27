"""
Health Monitoring Subsystem.

Monitors health status across:
- Market Data
- TMS
- Database
- Telegram
- Strategy Engine
- Execution Engine

Exposes states: ONLINE, DEGRADED, OFFLINE.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from nepse_tms.monitoring.enums import HealthStatus

from datetime import datetime, timezone

logger = logging.getLogger("nepse_tms.monitoring.health")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass
class SubsystemHealth:
    """Health status representation for a single subsystem."""

    name: str
    status: HealthStatus
    message: str = "OK"
    last_successful_op: Optional[str] = None
    last_error: Optional[str] = None
    consecutive_failures: int = 0
    latency_ms: Optional[float] = None
    timestamp: str = field(default_factory=_now_iso)
    details: Dict[str, Any] = field(default_factory=dict)
    reason: Optional[str] = None

    def __post_init__(self) -> None:
        if self.reason is not None and self.message == "OK":
            self.message = self.reason
        elif self.reason is None:
            self.reason = self.message

    @property
    def last_check_timestamp_ns(self) -> int:
        return time.perf_counter_ns()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "message": self.message,
            "reason": self.reason or self.message,
            "last_successful_op": self.last_successful_op,
            "last_error": self.last_error,
            "consecutive_failures": self.consecutive_failures,
            "latency_ms": self.latency_ms,
            "timestamp": self.timestamp,
            "details": self.details,
        }


@dataclass
class SystemHealthReport:
    """Aggregated health report for the entire system."""

    overall_status: HealthStatus
    subsystems: Dict[str, SubsystemHealth]
    automation_enabled: bool = True
    automation_disable_reason: Optional[str] = None
    timestamp: str = field(default_factory=_now_iso)
    timestamp_ns: int = field(default_factory=time.perf_counter_ns)


def format_system_status_report(
    report: SystemHealthReport,
    automation_enabled: bool = True,
    disable_reason: Optional[str] = None,
) -> str:
    """
    Format a clean, structured system status report string.
    """
    overall_str = report.overall_status.value
    auto_status = "🟢 ENABLED" if (automation_enabled and report.automation_enabled) else "🔴 DISABLED"
    reason_str = disable_reason or report.automation_disable_reason or "System safety lock active"

    emoji_map = {
        HealthStatus.HEALTHY: "🟢 HEALTHY",
        HealthStatus.ONLINE: "🟢 HEALTHY",
        HealthStatus.DEGRADED: "🟡 DEGRADED",
        HealthStatus.UNHEALTHY: "🔴 UNHEALTHY",
        HealthStatus.OFFLINE: "🔴 UNHEALTHY",
    }

    sub_lines = []
    names = [
        ("market_data", "Market Data"),
        ("tms", "TMS"),
        ("database", "Database"),
        ("execution_engine", "Execution"),
        ("risk_engine", "Risk"),
        ("reconciliation", "Reconciliation"),
        ("telegram", "Telegram"),
    ]

    for key, display_name in names:
        sub = report.subsystems.get(key)
        if sub:
            em = emoji_map.get(sub.status, str(sub.status.value))
            sub_lines.append(f"{display_name}: {em}")

    lines = [
        f"SYSTEM: {overall_str}",
        "",
        "\n".join(sub_lines),
        "",
        f"Automation: {auto_status}",
    ]

    if not (automation_enabled and report.automation_enabled):
        lines.append(f"Reason: {reason_str}")

    return "\n".join(lines)


class HealthMonitor:
    """
    Central Health Monitor inspecting all trading system components.
    """

    def __init__(
        self,
        market_provider: Optional[Any] = None,
        broker: Optional[Any] = None,
        database: Optional[Any] = None,
        telegram_bot: Optional[Any] = None,
        strategy_engine: Optional[Any] = None,
        execution_engine: Optional[Any] = None,
        risk_engine: Optional[Any] = None,
        reconciliation_engine: Optional[Any] = None,
    ) -> None:
        self.market_provider = market_provider
        self.broker = broker
        self.database = database
        self.telegram_bot = telegram_bot
        self.strategy_engine = strategy_engine
        self.execution_engine = execution_engine
        self.risk_engine = risk_engine or getattr(execution_engine, "risk_engine", None)
        self.reconciliation_engine = reconciliation_engine

        self._consecutive_failures: Dict[str, int] = {}
        self._last_success: Dict[str, str] = {}
        self._last_error: Dict[str, str] = {}

    async def check_market_data_health(self) -> SubsystemHealth:
        """Check Market Data subsystem health."""
        key = "market_data"
        if not self.market_provider:
            return SubsystemHealth(
                name="Market Data",
                status=HealthStatus.UNHEALTHY,
                message="Market data provider not attached",
                consecutive_failures=self._consecutive_failures.get(key, 0),
            )

        try:
            is_stale = getattr(self.market_provider, "is_stale", False)
            if hasattr(self.market_provider, "health"):
                res = await self.market_provider.health()
                healthy = res.get("healthy", False) if isinstance(res, dict) else bool(res)
                msg = res.get("message", "Provider responding") if isinstance(res, dict) else "Provider healthy"
                if is_stale:
                    status = HealthStatus.DEGRADED
                    msg = "MARKET_DATA_STALE: Market price data is outdated."
                else:
                    status = HealthStatus.HEALTHY if healthy else HealthStatus.DEGRADED
                self._last_success[key] = _now_iso()
                self._consecutive_failures[key] = 0
                return SubsystemHealth(
                    name="Market Data",
                    status=status,
                    message=msg,
                    last_successful_op=self._last_success.get(key),
                    consecutive_failures=0,
                    details=res if isinstance(res, dict) else {},
                )

            status = HealthStatus.DEGRADED if is_stale else HealthStatus.HEALTHY
            msg = "Market data stale" if is_stale else "Market data active"
            self._last_success[key] = _now_iso()
            self._consecutive_failures[key] = 0
            return SubsystemHealth(
                name="Market Data",
                status=status,
                message=msg,
                last_successful_op=self._last_success.get(key),
            )
        except Exception as exc:
            logger.warning("Market data health check error: %s", exc)
            self._consecutive_failures[key] = self._consecutive_failures.get(key, 0) + 1
            self._last_error[key] = str(exc)
            return SubsystemHealth(
                name="Market Data",
                status=HealthStatus.UNHEALTHY,
                message=f"Health check failed: {exc}",
                last_error=str(exc),
                consecutive_failures=self._consecutive_failures[key],
            )

    async def check_tms_health(self) -> SubsystemHealth:
        """Check TMS execution adapter health."""
        key = "tms"
        if not self.broker:
            return SubsystemHealth(
                name="TMS",
                status=HealthStatus.UNHEALTHY,
                message="TMS broker not attached",
                consecutive_failures=self._consecutive_failures.get(key, 0),
            )

        try:
            authenticated = False
            if hasattr(self.broker, "is_authenticated"):
                authenticated = await self.broker.is_authenticated()

            if not authenticated:
                self._consecutive_failures[key] = self._consecutive_failures.get(key, 0) + 1
                self._last_error[key] = "Session unauthenticated or expired"
                return SubsystemHealth(
                    name="TMS",
                    status=HealthStatus.DEGRADED,
                    message="TMS unauthenticated or session expired",
                    last_error=self._last_error.get(key),
                    consecutive_failures=self._consecutive_failures[key],
                )

            self._last_success[key] = _now_iso()
            self._consecutive_failures[key] = 0
            return SubsystemHealth(
                name="TMS",
                status=HealthStatus.HEALTHY,
                message="TMS authenticated and connected",
                last_successful_op=self._last_success.get(key),
                consecutive_failures=0,
            )
        except Exception as exc:
            logger.warning("TMS health check error: %s", exc)
            self._consecutive_failures[key] = self._consecutive_failures.get(key, 0) + 1
            self._last_error[key] = str(exc)
            return SubsystemHealth(
                name="TMS",
                status=HealthStatus.UNHEALTHY,
                message=f"TMS connection error: {exc}",
                last_error=str(exc),
                consecutive_failures=self._consecutive_failures[key],
            )

    async def check_database_health(self) -> SubsystemHealth:
        """Check Database subsystem health."""
        key = "database"
        if not self.database:
            return SubsystemHealth(
                name="Database",
                status=HealthStatus.UNHEALTHY,
                message="Database connection not attached",
                consecutive_failures=self._consecutive_failures.get(key, 0),
            )

        try:
            db_obj = getattr(self.database, "db", self.database)
            if hasattr(db_obj, "fetch_one"):
                res = await db_obj.fetch_one("SELECT 1")
                if res:
                    self._last_success[key] = _now_iso()
                    self._consecutive_failures[key] = 0
                    return SubsystemHealth(
                        name="Database",
                        status=HealthStatus.HEALTHY,
                        message="Database responding",
                        last_successful_op=self._last_success.get(key),
                    )

            self._last_success[key] = _now_iso()
            self._consecutive_failures[key] = 0
            return SubsystemHealth(
                name="Database",
                status=HealthStatus.HEALTHY,
                message="Database attached",
                last_successful_op=self._last_success.get(key),
            )
        except Exception as exc:
            logger.warning("Database health check error: %s", exc)
            self._consecutive_failures[key] = self._consecutive_failures.get(key, 0) + 1
            self._last_error[key] = str(exc)
            return SubsystemHealth(
                name="Database",
                status=HealthStatus.UNHEALTHY,
                message=f"Database unreachable: {exc}",
                last_error=str(exc),
                consecutive_failures=self._consecutive_failures[key],
            )

    async def check_telegram_health(self) -> SubsystemHealth:
        """Check Telegram control plane health."""
        key = "telegram"
        if not self.telegram_bot:
            return SubsystemHealth(
                name="Telegram",
                status=HealthStatus.UNHEALTHY,
                message="Telegram control bot not attached",
            )

        try:
            if not getattr(self.telegram_bot, "bot_token", None):
                return SubsystemHealth(
                    name="Telegram",
                    status=HealthStatus.UNHEALTHY,
                    message="Bot token not configured",
                )
            if hasattr(self.telegram_bot, "is_connected") and not self.telegram_bot.is_connected:
                return SubsystemHealth(
                    name="Telegram",
                    status=HealthStatus.DEGRADED,
                    message="Telegram bot disconnected or polling paused",
                )
            self._last_success[key] = _now_iso()
            return SubsystemHealth(
                name="Telegram",
                status=HealthStatus.HEALTHY,
                message="Telegram control plane ready",
                last_successful_op=self._last_success.get(key),
            )
        except Exception as exc:
            self._last_error[key] = str(exc)
            return SubsystemHealth(
                name="Telegram",
                status=HealthStatus.DEGRADED,
                message=f"Telegram warning: {exc}",
                last_error=str(exc),
            )

    async def check_strategy_engine_health(self) -> SubsystemHealth:
        """Check Strategy Engine health."""
        if not self.strategy_engine:
            return SubsystemHealth(
                name="Strategy Engine",
                status=HealthStatus.UNHEALTHY,
                message="Strategy engine not attached",
            )

        try:
            count = len(getattr(self.strategy_engine, "strategies", {}))
            return SubsystemHealth(
                name="Strategy Engine",
                status=HealthStatus.HEALTHY,
                message=f"Strategy engine active ({count} strategies registered)",
                details={"strategy_count": count},
            )
        except Exception as exc:
            return SubsystemHealth(
                name="Strategy Engine",
                status=HealthStatus.UNHEALTHY,
                message=f"Engine failure: {exc}",
            )

    async def check_execution_engine_health(self) -> SubsystemHealth:
        """Check Hot-Path Execution Engine health."""
        key = "execution_engine"
        if not self.execution_engine:
            return SubsystemHealth(
                name="Execution Engine",
                status=HealthStatus.UNHEALTHY,
                message="Execution engine not attached",
            )

        try:
            risk_engine = self.risk_engine or getattr(self.execution_engine, "risk_engine", None)
            cb_tripped = risk_engine.circuit_breaker.is_tripped() if (risk_engine and hasattr(risk_engine, "circuit_breaker")) else False

            if cb_tripped:
                return SubsystemHealth(
                    name="Execution Engine",
                    status=HealthStatus.DEGRADED,
                    message="Circuit breaker TRIPPED",
                    details={"circuit_breaker_tripped": True},
                )

            self._last_success[key] = _now_iso()
            return SubsystemHealth(
                name="Execution Engine",
                status=HealthStatus.HEALTHY,
                message="Execution engine operational",
                last_successful_op=self._last_success.get(key),
                details={"circuit_breaker_tripped": False},
            )
        except Exception as exc:
            self._last_error[key] = str(exc)
            return SubsystemHealth(
                name="Execution Engine",
                status=HealthStatus.UNHEALTHY,
                message=f"Execution error: {exc}",
                last_error=str(exc),
            )

    async def check_risk_engine_health(self) -> SubsystemHealth:
        """Check Risk Engine status & locks."""
        key = "risk_engine"
        if not self.risk_engine:
            return SubsystemHealth(
                name="Risk Engine",
                status=HealthStatus.UNHEALTHY,
                message="Risk engine not attached",
            )

        try:
            ks_val = getattr(self.risk_engine, "kill_switch_state", "ENABLED")
            ks_str = ks_val.value if hasattr(ks_val, "value") else str(ks_val)

            cb_tripped = False
            if hasattr(self.risk_engine, "circuit_breaker"):
                cb_tripped = self.risk_engine.circuit_breaker.is_tripped()

            auto_enabled = getattr(self.risk_engine.config, "automation_enabled", True) if hasattr(self.risk_engine, "config") else True

            status = HealthStatus.HEALTHY
            msg = "Risk Engine normal"
            if ks_str == "DISABLED":
                status = HealthStatus.UNHEALTHY
                msg = "Kill Switch is ACTIVATED (DISABLED)"
            elif cb_tripped:
                status = HealthStatus.DEGRADED
                msg = "Circuit Breaker is TRIPPED"
            elif not auto_enabled:
                status = HealthStatus.DEGRADED
                msg = "Automation is DISABLED"

            self._last_success[key] = _now_iso()
            return SubsystemHealth(
                name="Risk Engine",
                status=status,
                message=msg,
                last_successful_op=self._last_success.get(key),
                details={
                    "kill_switch": ks_str,
                    "circuit_breaker_tripped": cb_tripped,
                    "automation_enabled": auto_enabled,
                    "daily_loss": getattr(self.risk_engine, "current_daily_loss", 0.0),
                    "daily_trade_count": getattr(self.risk_engine, "daily_trade_count", 0),
                },
            )
        except Exception as exc:
            self._last_error[key] = str(exc)
            return SubsystemHealth(
                name="Risk Engine",
                status=HealthStatus.UNHEALTHY,
                message=f"Risk check error: {exc}",
                last_error=str(exc),
            )

    async def check_reconciliation_health(self) -> SubsystemHealth:
        """Check Reconciliation Engine health."""
        key = "reconciliation"
        if not self.reconciliation_engine:
            return SubsystemHealth(
                name="Reconciliation",
                status=HealthStatus.HEALTHY,
                message="Reconciliation engine ready",
            )

        try:
            armed = getattr(self.reconciliation_engine, "system_armed", True)
            completed = getattr(self.reconciliation_engine, "reconciliation_complete", False)
            if not armed:
                return SubsystemHealth(
                    name="Reconciliation",
                    status=HealthStatus.DEGRADED,
                    message="Reconciliation detected discrepancies (System Disarmed)",
                    details={"reconciliation_complete": completed, "system_armed": armed},
                )

            self._last_success[key] = _now_iso()
            return SubsystemHealth(
                name="Reconciliation",
                status=HealthStatus.HEALTHY,
                message="Reconciliation clean & system armed",
                last_successful_op=self._last_success.get(key),
                details={"reconciliation_complete": completed, "system_armed": armed},
            )
        except Exception as exc:
            self._last_error[key] = str(exc)
            return SubsystemHealth(
                name="Reconciliation",
                status=HealthStatus.UNHEALTHY,
                message=f"Reconciliation error: {exc}",
                last_error=str(exc),
            )

    async def get_system_health(self) -> SystemHealthReport:
        """
        Aggregate full system health report across all 8 subsystems.
        """
        market_h = await self.check_market_data_health()
        tms_h = await self.check_tms_health()
        db_h = await self.check_database_health()
        exec_h = await self.check_execution_engine_health()
        risk_h = await self.check_risk_engine_health()
        recon_h = await self.check_reconciliation_health()
        tg_h = await self.check_telegram_health()
        strat_h = await self.check_strategy_engine_health()

        subsystems = {
            "market_data": market_h,
            "tms": tms_h,
            "database": db_h,
            "execution_engine": exec_h,
            "risk_engine": risk_h,
            "reconciliation": recon_h,
            "telegram": tg_h,
            "strategy_engine": strat_h,
        }

        statuses = [s.status for s in subsystems.values()]
        if any(st == HealthStatus.UNHEALTHY for st in statuses):
            overall = HealthStatus.UNHEALTHY
        elif any(st == HealthStatus.DEGRADED for st in statuses):
            overall = HealthStatus.DEGRADED
        else:
            overall = HealthStatus.HEALTHY

        auto_enabled = True
        disable_reason = None

        if self.risk_engine:
            auto_enabled = getattr(self.risk_engine.config, "automation_enabled", True) if hasattr(self.risk_engine, "config") else True

        if not auto_enabled:
            disable_reason = getattr(self.risk_engine, "disabled_reason", None) or "Safety policy lock active"

        return SystemHealthReport(
            overall_status=overall,
            subsystems=subsystems,
            automation_enabled=auto_enabled,
            automation_disable_reason=disable_reason,
        )
