"""
Unit Tests for Monitoring, Health Check, Watchdog, and Structured Logging.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from nepse_tms.broker_paper import PaperBroker
from nepse_tms.db.database import Database
from nepse_tms.monitoring.enums import HealthStatus, StructuredEventType
from nepse_tms.monitoring.health import HealthMonitor
from nepse_tms.monitoring.structured_logger import StructuredLogger
from nepse_tms.monitoring.watchdog import SystemWatchdog, WatchdogConfig
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.strategy.engine import StrategyEngine


# ---------------------------------------------------------------------
# Health Monitor Tests
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_health_monitor_subsystems() -> None:
    broker = PaperBroker()
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()

    mock_exec_engine = MagicMock()
    mock_exec_engine.risk_engine = risk_engine

    monitor = HealthMonitor(
        broker=broker,
        strategy_engine=strategy_engine,
        execution_engine=mock_exec_engine,
    )

    tms_h = await monitor.check_tms_health()
    assert tms_h.status == HealthStatus.ONLINE

    strat_h = await monitor.check_strategy_engine_health()
    assert strat_h.status == HealthStatus.ONLINE

    exec_h = await monitor.check_execution_engine_health()
    assert exec_h.status == HealthStatus.ONLINE

    report = await monitor.get_system_health()
    # Market Data, Database, Telegram not attached -> OFFLINE
    assert report.subsystems["tms"].status == HealthStatus.ONLINE
    assert report.subsystems["strategy_engine"].status == HealthStatus.ONLINE


# ---------------------------------------------------------------------
# System Watchdog Tests & Safety Enforcement
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_watchdog_detect_and_enforce_safeties() -> None:
    broker = PaperBroker()
    risk_engine = RiskEngine()

    monitor = HealthMonitor(broker=broker)
    watchdog = SystemWatchdog(
        health_monitor=monitor,
        risk_engine=risk_engine,
        config=WatchdogConfig(max_market_silence_sec=0.1, max_error_count_per_window=3),
    )

    # Initial checks (no market events recorded)
    watchdog.record_market_event()
    assert watchdog.detect_no_market_events() is False

    # Sleep beyond silence threshold
    time.sleep(0.15)
    assert watchdog.detect_no_market_events() is True

    # Run checks and test safety enforcement
    anomalies = await watchdog.run_checks()
    assert anomalies["no_market_events"] is True

    # Test error-rate anomaly
    watchdog.record_error("Err 1")
    watchdog.record_error("Err 2")
    watchdog.record_error("Err 3")
    assert watchdog.detect_excessive_errors() is True

    # Run checks to ensure circuit breaker trips on excessive errors
    await watchdog.run_checks()
    assert risk_engine.circuit_breaker.is_tripped() is True


@pytest.mark.anyio
async def test_watchdog_tms_disconnected_blocks_orders() -> None:
    risk_engine = RiskEngine()
    risk_engine.tms_connection_healthy = True

    # Mock health monitor returning OFFLINE for TMS
    mock_monitor = MagicMock()
    mock_tms_health = MagicMock()
    mock_tms_health.status = HealthStatus.OFFLINE
    mock_monitor.check_tms_health = AsyncMock(return_value=mock_tms_health)
    mock_monitor.check_execution_engine_health = AsyncMock(return_value=mock_tms_health)
    mock_monitor.check_database_health = AsyncMock(return_value=mock_tms_health)

    watchdog = SystemWatchdog(health_monitor=mock_monitor, risk_engine=risk_engine)

    anomalies = await watchdog.run_checks()
    assert anomalies["tms_disconnected"] is True
    # Safety rule check: TMS connection marked unhealthy in RiskEngine
    assert risk_engine.tms_connection_healthy is False


# ---------------------------------------------------------------------
# Structured Logger Tests (14 Event Types & Non-Blocking)
# ---------------------------------------------------------------------

def test_structured_logger_all_event_types() -> None:
    slog = StructuredLogger(buffer_capacity=100)

    # Log all 14 required structured events
    e1 = slog.log_login("trader1", True, 1001)
    e2 = slog.log_session_refresh(True, 45.2)
    e3 = slog.log_market_event("NTC", 850.0)
    e4 = slog.log_trigger("STR-1", "NTC", 860.0, "TAKE_PROFIT")
    e5 = slog.log_risk_pass("EXEC-1", "STR-1", "NTC")
    e6 = slog.log_risk_fail("EXEC-2", "STR-1", "NTC", "MAX_ORDER_VALUE_EXCEEDED")
    e7 = slog.log_order_submit("EXEC-1", "NTC", "SELL", 100, 860.0)
    e8 = slog.log_order_response("EXEC-1", "EX-100", "ACCEPTED")
    e9 = slog.log_order_reject("EXEC-2", "NTC", "Price outside DPR")
    e10 = slog.log_order_fill("EXEC-1", "NTC", 100, 860.0)
    e11 = slog.log_order_cancel("EXEC-3", "NTC", "Cancelled by user")
    e12 = slog.log_reconciliation("State reconciled", [])
    e13 = slog.log_kill_switch("DISABLED", "Watchdog alert")
    e14 = slog.log_circuit_breaker(5, True)

    assert e1.event_type == StructuredEventType.LOGIN
    assert e3.event_type == StructuredEventType.MARKET_EVENT
    assert e7.event_type == StructuredEventType.ORDER_SUBMIT
    assert e10.event_type == StructuredEventType.ORDER_FILL
    assert e14.event_type == StructuredEventType.CIRCUIT_BREAKER

    events = slog.get_buffered_events()
    assert len(events) == 14

    # Verify JSON serialization
    json_str = e10.to_json()
    assert "ORDER_FILL" in json_str
    assert "NTC" in json_str


@pytest.mark.anyio
async def test_structured_logger_flush() -> None:
    slog = StructuredLogger()
    slog.log_market_event("NTC", 850.0)
    slog.log_trigger("STR-1", "NTC", 860.0, "TAKE_PROFIT")

    assert len(slog.get_buffered_events()) == 2
    flushed_count = await slog.flush()
    assert flushed_count == 2
    assert len(slog.get_buffered_events()) == 0
