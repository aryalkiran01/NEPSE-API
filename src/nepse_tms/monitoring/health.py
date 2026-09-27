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

logger = logging.getLogger("nepse_tms.monitoring.health")


@dataclass
class SubsystemHealth:
    """Health status representation for a single subsystem."""

    name: str
    status: HealthStatus
    message: str = "OK"
    last_check_timestamp_ns: int = field(default_factory=time.perf_counter_ns)
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SystemHealthReport:
    """Aggregated health report for the entire system."""

    overall_status: HealthStatus
    subsystems: Dict[str, SubsystemHealth]
    timestamp_ns: int = field(default_factory=time.perf_counter_ns)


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
    ) -> None:
        self.market_provider = market_provider
        self.broker = broker
        self.database = database
        self.telegram_bot = telegram_bot
        self.strategy_engine = strategy_engine
        self.execution_engine = execution_engine

    async def check_market_data_health(self) -> SubsystemHealth:
        """Check Market Data subsystem health."""
        if not self.market_provider:
            return SubsystemHealth(
                name="Market Data",
                status=HealthStatus.OFFLINE,
                message="Market data provider not attached",
            )

        try:
            if hasattr(self.market_provider, "health"):
                res = await self.market_provider.health()
                healthy = res.get("healthy", False) if isinstance(res, dict) else bool(res)
                msg = res.get("message", "Provider responding") if isinstance(res, dict) else "Provider healthy"
                status = HealthStatus.ONLINE if healthy else HealthStatus.DEGRADED
                return SubsystemHealth(name="Market Data", status=status, message=msg, details=res if isinstance(res, dict) else {})
            return SubsystemHealth(name="Market Data", status=HealthStatus.ONLINE, message="Market data active")
        except Exception as exc:
            logger.warning("Market data health check error: %s", exc)
            return SubsystemHealth(name="Market Data", status=HealthStatus.OFFLINE, message=f"Health check failed: {exc}")

    async def check_tms_health(self) -> SubsystemHealth:
        """Check TMS execution adapter health."""
        if not self.broker:
            return SubsystemHealth(name="TMS", status=HealthStatus.OFFLINE, message="TMS broker not attached")

        try:
            authenticated = False
            if hasattr(self.broker, "is_authenticated"):
                authenticated = await self.broker.is_authenticated()

            if not authenticated:
                return SubsystemHealth(name="TMS", status=HealthStatus.DEGRADED, message="TMS unauthenticated or session expired")

            return SubsystemHealth(name="TMS", status=HealthStatus.ONLINE, message="TMS authenticated and connected")
        except Exception as exc:
            logger.warning("TMS health check error: %s", exc)
            return SubsystemHealth(name="TMS", status=HealthStatus.OFFLINE, message=f"TMS connection error: {exc}")

    async def check_database_health(self) -> SubsystemHealth:
        """Check Database subsystem health."""
        if not self.database:
            return SubsystemHealth(name="Database", status=HealthStatus.OFFLINE, message="Database connection not attached")

        try:
            if hasattr(self.database, "fetch_one"):
                res = await self.database.fetch_one("SELECT 1")
                if res:
                    return SubsystemHealth(name="Database", status=HealthStatus.ONLINE, message="Database responding")
                return SubsystemHealth(name="Database", status=HealthStatus.DEGRADED, message="Query returned empty response")
            elif hasattr(self.database, "db"):
                res = await self.database.db.fetch_one("SELECT 1")
                if res:
                    return SubsystemHealth(name="Database", status=HealthStatus.ONLINE, message="Database responding")

            return SubsystemHealth(name="Database", status=HealthStatus.ONLINE, message="Database attached")
        except Exception as exc:
            logger.warning("Database health check error: %s", exc)
            return SubsystemHealth(name="Database", status=HealthStatus.OFFLINE, message=f"Database unreachable: {exc}")

    async def check_telegram_health(self) -> SubsystemHealth:
        """Check Telegram control plane health."""
        if not self.telegram_bot:
            return SubsystemHealth(name="Telegram", status=HealthStatus.OFFLINE, message="Telegram control bot not attached")

        try:
            if not getattr(self.telegram_bot, "bot_token", None):
                return SubsystemHealth(name="Telegram", status=HealthStatus.OFFLINE, message="Bot token not configured")
            return SubsystemHealth(name="Telegram", status=HealthStatus.ONLINE, message="Telegram control plane ready")
        except Exception as exc:
            return SubsystemHealth(name="Telegram", status=HealthStatus.DEGRADED, message=f"Telegram warning: {exc}")

    async def check_strategy_engine_health(self) -> SubsystemHealth:
        """Check Strategy Engine health."""
        if not self.strategy_engine:
            return SubsystemHealth(name="Strategy Engine", status=HealthStatus.OFFLINE, message="Strategy engine not attached")

        try:
            count = len(getattr(self.strategy_engine, "strategies", {}))
            return SubsystemHealth(
                name="Strategy Engine",
                status=HealthStatus.ONLINE,
                message=f"Strategy engine active ({count} strategies registered)",
                details={"strategy_count": count},
            )
        except Exception as exc:
            return SubsystemHealth(name="Strategy Engine", status=HealthStatus.OFFLINE, message=f"Engine failure: {exc}")

    async def check_execution_engine_health(self) -> SubsystemHealth:
        """Check Hot-Path Execution Engine health."""
        if not self.execution_engine:
            return SubsystemHealth(name="Execution Engine", status=HealthStatus.OFFLINE, message="Execution engine not attached")

        try:
            risk_engine = getattr(self.execution_engine, "risk_engine", None)
            cb_tripped = risk_engine.circuit_breaker.is_tripped() if risk_engine else False

            if cb_tripped:
                return SubsystemHealth(
                    name="Execution Engine",
                    status=HealthStatus.DEGRADED,
                    message="Circuit breaker TRIPPED",
                    details={"circuit_breaker_tripped": True},
                )

            return SubsystemHealth(
                name="Execution Engine",
                status=HealthStatus.ONLINE,
                message="Execution engine operational",
                details={"circuit_breaker_tripped": False},
            )
        except Exception as exc:
            return SubsystemHealth(name="Execution Engine", status=HealthStatus.OFFLINE, message=f"Execution error: {exc}")

    async def get_system_health(self) -> SystemHealthReport:
        """
        Aggregate full system health report across all 6 subsystems.
        """
        market_h = await self.check_market_data_health()
        tms_h = await self.check_tms_health()
        db_h = await self.check_database_health()
        tg_h = await self.check_telegram_health()
        strat_h = await self.check_strategy_engine_health()
        exec_h = await self.check_execution_engine_health()

        subsystems = {
            "market_data": market_h,
            "tms": tms_h,
            "database": db_h,
            "telegram": tg_h,
            "strategy_engine": strat_h,
            "execution_engine": exec_h,
        }

        statuses = [s.status for s in subsystems.values()]
        if any(st == HealthStatus.OFFLINE for st in statuses):
            overall = HealthStatus.OFFLINE
        elif any(st == HealthStatus.DEGRADED for st in statuses):
            overall = HealthStatus.DEGRADED
        else:
            overall = HealthStatus.ONLINE

        return SystemHealthReport(overall_status=overall, subsystems=subsystems)
