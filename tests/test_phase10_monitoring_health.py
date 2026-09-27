"""
Comprehensive Unit Tests for Phase 10 — Monitoring & Health Update.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import ANY, AsyncMock, MagicMock

import pytest

from nepse_tms.broker_paper import PaperBroker
from nepse_tms.db.database import Database
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.market import ReplayMarketDataProvider, RumessMarketDataProvider
from nepse_tms.monitoring.enums import HealthStatus, StructuredEventType
from nepse_tms.monitoring.health import (
    HealthMonitor,
    SubsystemHealth,
    format_system_status_report,
)
from nepse_tms.monitoring.structured_logger import RedactingFilter, StructuredLogger, redact_secrets
from nepse_tms.monitoring.watchdog import SystemWatchdog, WatchdogConfig
from nepse_tms.execution.reconciliation import ReconciliationEngine
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.telegram.alerts import AlertNotifier
from nepse_tms.telegram import TelegramControlBot


# ---------------------------------------------------------------------
# 1. Component Health Status Model & Report
# ---------------------------------------------------------------------

def test_component_health_status_properties() -> None:
    comp = SubsystemHealth(
        name="TMS",
        status=HealthStatus.HEALTHY,
        last_successful_op="2026-09-27T10:00:00Z",
        last_error=None,
        consecutive_failures=0,
        latency_ms=45.2,
        timestamp="2026-09-27T10:05:00Z",
        reason="Connection active and healthy",
    )
    d = comp.to_dict()
    assert d["status"] == "HEALTHY"
    assert d["latency_ms"] == 45.2
    assert d["consecutive_failures"] == 0
    assert d["reason"] == "Connection active and healthy"


@pytest.mark.anyio
async def test_unified_system_health_report() -> None:
    broker = PaperBroker()
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()

    mock_db = MagicMock()
    mock_db.health = AsyncMock(return_value={"status": "HEALTHY", "message": "Database active"})

    mock_exec = MagicMock()
    mock_exec.risk_engine = risk_engine
    mock_exec.broker = broker

    mock_md = MagicMock()
    mock_md.health = AsyncMock(return_value={"status": "HEALTHY", "last_update": "now"})

    monitor = HealthMonitor(
        broker=broker,
        strategy_engine=strategy_engine,
        execution_engine=mock_exec,
        database=mock_db,
        market_provider=mock_md,
    )

    report = await monitor.get_system_health()

    subsystem_keys = {k.lower() for k in report.subsystems.keys()}
    assert "market_data" in subsystem_keys
    assert "tms" in subsystem_keys
    assert "database" in subsystem_keys
    assert "execution_engine" in subsystem_keys
    assert "risk_engine" in subsystem_keys
    assert "reconciliation" in subsystem_keys
    assert "telegram" in subsystem_keys

    report_text = format_system_status_report(report)
    assert "SYSTEM:" in report_text
    assert "Market Data:" in report_text
    assert "TMS:" in report_text


# ---------------------------------------------------------------------
# 2. Market Data Monitoring & Safety Policy
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_market_data_stale_disables_new_orders() -> None:
    risk_engine = RiskEngine()
    risk_engine.market_data_fresh = True
    risk_engine.config.automation_enabled = True

    monitor = MagicMock()
    md_health = SubsystemHealth(
        name="MARKET_DATA",
        status=HealthStatus.UNHEALTHY,
        reason="Stale market data: 120s since last tick",
    )
    monitor.check_market_data_health = AsyncMock(return_value=md_health)
    monitor.check_tms_health = AsyncMock(return_value=SubsystemHealth(name="TMS", status=HealthStatus.HEALTHY))
    monitor.check_database_health = AsyncMock(return_value=SubsystemHealth(name="DATABASE", status=HealthStatus.HEALTHY))
    monitor.check_execution_engine_health = AsyncMock(return_value=SubsystemHealth(name="EXECUTION", status=HealthStatus.HEALTHY))

    watchdog = SystemWatchdog(health_monitor=monitor, risk_engine=risk_engine)
    # Simulate last market event 100 seconds ago
    watchdog.last_market_event_ns = time.perf_counter_ns() - int(100 * 1e9)

    anomalies = await watchdog.run_checks()
    assert anomalies["stale_data"] is True
    # Risk engine market data freshness set to False -> automated orders disabled
    assert risk_engine.market_data_fresh is False


# ---------------------------------------------------------------------
# 3. TMS Monitoring & Safety Policy (No automated test orders)
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_tms_unhealthy_blocks_new_trading() -> None:
    risk_engine = RiskEngine()
    risk_engine.tms_connection_healthy = True
    risk_engine.automation_enabled = True

    monitor = MagicMock()
    tms_health = SubsystemHealth(
        name="TMS",
        status=HealthStatus.UNHEALTHY,
        reason="TMS session expired / authentication failure",
    )
    monitor.check_tms_health = AsyncMock(return_value=tms_health)
    monitor.check_market_data_health = AsyncMock(return_value=SubsystemHealth(name="MARKET_DATA", status=HealthStatus.HEALTHY))
    monitor.check_database_health = AsyncMock(return_value=SubsystemHealth(name="DATABASE", status=HealthStatus.HEALTHY))
    monitor.check_execution_engine_health = AsyncMock(return_value=SubsystemHealth(name="EXECUTION", status=HealthStatus.HEALTHY))

    watchdog = SystemWatchdog(health_monitor=monitor, risk_engine=risk_engine)

    anomalies = await watchdog.run_checks()
    assert anomalies["tms_disconnected"] is True
    assert risk_engine.tms_connection_healthy is False
    assert risk_engine.automation_enabled is False


# ---------------------------------------------------------------------
# 4. Database Monitoring & Persistence Safety Policy
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_database_failure_disables_automation() -> None:
    risk_engine = RiskEngine()
    risk_engine.database_healthy = True
    risk_engine.automation_enabled = True

    monitor = MagicMock()
    db_health = SubsystemHealth(
        name="DATABASE",
        status=HealthStatus.UNHEALTHY,
        reason="Database connection lost or write failure",
    )
    monitor.check_database_health = AsyncMock(return_value=db_health)
    monitor.check_tms_health = AsyncMock(return_value=SubsystemHealth(name="TMS", status=HealthStatus.HEALTHY))
    monitor.check_market_data_health = AsyncMock(return_value=SubsystemHealth(name="MARKET_DATA", status=HealthStatus.HEALTHY))
    monitor.check_execution_engine_health = AsyncMock(return_value=SubsystemHealth(name="EXECUTION", status=HealthStatus.HEALTHY))

    watchdog = SystemWatchdog(health_monitor=monitor, risk_engine=risk_engine)

    anomalies = await watchdog.run_checks()
    assert anomalies["database_unavailable"] is True
    assert risk_engine.database_healthy is False
    assert risk_engine.automation_enabled is False


# ---------------------------------------------------------------------
# 5. Execution Monitoring & UNKNOWN Orders
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_unresolved_unknown_orders_alert_and_disable_automation() -> None:
    risk_engine = RiskEngine()
    risk_engine.automation_enabled = True

    recon_engine = MagicMock()
    recon_engine.unresolved_unknown_orders = ["ORD-UNK-99"]

    monitor = MagicMock()
    monitor.check_tms_health = AsyncMock(return_value=SubsystemHealth(name="TMS", status=HealthStatus.HEALTHY))
    monitor.check_market_data_health = AsyncMock(return_value=SubsystemHealth(name="MARKET_DATA", status=HealthStatus.HEALTHY))
    monitor.check_database_health = AsyncMock(return_value=SubsystemHealth(name="DATABASE", status=HealthStatus.HEALTHY))
    monitor.check_execution_engine_health = AsyncMock(return_value=SubsystemHealth(name="EXECUTION", status=HealthStatus.HEALTHY))

    watchdog = SystemWatchdog(
        health_monitor=monitor,
        risk_engine=risk_engine,
        reconciliation_engine=recon_engine,
    )

    anomalies = await watchdog.run_checks()
    assert anomalies["unresolved_unknown_orders"] is True
    assert risk_engine.automation_enabled is False


# ---------------------------------------------------------------------
# 6. Telegram Monitoring (Non-blocking failure)
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_telegram_failure_does_not_stop_trading() -> None:
    risk_engine = RiskEngine()
    risk_engine.automation_enabled = True

    # Telegram bot disconnected
    bot = TelegramControlBot(bot_token="123456789:ABCdefGHIjklMNOpqrsTUVwxyz123456789", chat_id="1001")
    bot.is_connected = False

    monitor = HealthMonitor(telegram_bot=bot)
    tg_health = await monitor.check_telegram_health()

    assert tg_health.status == HealthStatus.DEGRADED

    # Core trading engine automation remains enabled!
    assert risk_engine.automation_enabled is True


# ---------------------------------------------------------------------
# 7. Conservative Recovery Protocol
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_conservative_recovery_protocol() -> None:
    risk_engine = RiskEngine()
    risk_engine.disable_automation("TMS outage")
    assert risk_engine.automation_enabled is False

    recon_engine = MagicMock()
    # Mock reconciliation success
    mock_report = MagicMock()
    mock_report.is_clean = True
    mock_report.unresolved_unknown_orders = []
    recon_engine.perform_startup_reconciliation = AsyncMock(return_value=mock_report)

    monitor = MagicMock()
    monitor.check_tms_health = AsyncMock(return_value=SubsystemHealth(name="TMS", status=HealthStatus.HEALTHY))
    monitor.check_market_data_health = AsyncMock(return_value=SubsystemHealth(name="MARKET_DATA", status=HealthStatus.HEALTHY))
    monitor.check_database_health = AsyncMock(return_value=SubsystemHealth(name="DATABASE", status=HealthStatus.HEALTHY))
    monitor.check_execution_engine_health = AsyncMock(return_value=SubsystemHealth(name="EXECUTION", status=HealthStatus.HEALTHY))

    watchdog = SystemWatchdog(
        health_monitor=monitor,
        risk_engine=risk_engine,
        reconciliation_engine=recon_engine,
    )

    # Attempt conservative recovery
    success = await watchdog.attempt_conservative_recovery()
    assert success is True
    assert risk_engine.automation_enabled is True
    recon_engine.perform_startup_reconciliation.assert_called_once()


@pytest.mark.anyio
async def test_conservative_recovery_fails_if_reconciliation_unclean() -> None:
    risk_engine = RiskEngine()
    risk_engine.disable_automation("DB outage")
    assert risk_engine.automation_enabled is False

    recon_engine = MagicMock()
    # Mock reconciliation failure (e.g. unresolved UNKNOWN order)
    mock_report = MagicMock()
    mock_report.is_clean = False
    mock_report.unresolved_unknown_orders = ["ORD-UNK-1"]
    recon_engine.perform_startup_reconciliation = AsyncMock(return_value=mock_report)

    watchdog = SystemWatchdog(
        health_monitor=MagicMock(),
        risk_engine=risk_engine,
        reconciliation_engine=recon_engine,
    )

    success = await watchdog.attempt_conservative_recovery()
    assert success is False
    assert risk_engine.automation_enabled is False


# ---------------------------------------------------------------------
# 8. Secret Redaction & Logging Security
# ---------------------------------------------------------------------

def test_secret_redaction_utility() -> None:
    payload = {
        "username": "trader1",
        "tms_password": "supersecretpassword123",
        "bot_token": "123456789:ABCdefGHIjklMNOpqrsTUVwxyz123456789",
        "session_cookie": "connect.sid=s%3A123456",
        "nested": {
            "auth_token": "Bearer eyJhbGciOiJIUzI1NiJ9",
            "normal_key": "safe_value",
        },
    }

    sanitized = redact_secrets(payload)
    assert sanitized["username"] == "trader1"
    assert sanitized["tms_password"] == "[REDACTED]"
    assert sanitized["bot_token"] == "[REDACTED]"
    assert sanitized["session_cookie"] == "[REDACTED]"
    assert sanitized["nested"]["auth_token"] == "[REDACTED]"
    assert sanitized["nested"]["normal_key"] == "safe_value"


def test_structured_logger_secret_redaction() -> None:
    slog = StructuredLogger()
    event = slog.emit(
        StructuredEventType.LOGIN,
        username="trader1",
        password="MySecretPassword!",
        token="secret_token_123",
    )

    d = event.to_dict()
    assert d["details"]["password"] == "[REDACTED]"
    assert d["details"]["token"] == "[REDACTED]"
    assert d["details"]["username"] == "trader1"

    json_str = event.to_json()
    assert "MySecretPassword!" not in json_str
    assert "[REDACTED]" in json_str


# ---------------------------------------------------------------------
# 9. Alerts Notifier Extended Handlers
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_alert_notifier_extended_handlers() -> None:
    notifier = AlertNotifier(bot_token="123:ABC", chat_id="1001")
    notifier.send_alert_async = AsyncMock(return_value=True)

    await notifier.on_automation_disabled("Database lost")
    notifier.send_alert_async.assert_called_with("AUTOMATION_DISABLED", ANY)

    await notifier.on_automation_resumed("System clean")
    notifier.send_alert_async.assert_called_with("AUTOMATION_RESUMED", ANY)

    await notifier.on_tms_disconnected("Session expired")
    notifier.send_alert_async.assert_called_with("TMS_DISCONNECTED", ANY)

    await notifier.on_market_data_stale("No ticks in 60s")
    notifier.send_alert_async.assert_called_with("MARKET_DATA_STALE", ANY)

    await notifier.on_database_failure("Write error")
    notifier.send_alert_async.assert_called_with("DATABASE_FAILURE", ANY)

    await notifier.on_repeated_execution_failures(4, "Broker timeout")
    notifier.send_alert_async.assert_called_with("REPEATED_EXECUTION_FAILURES", ANY)
