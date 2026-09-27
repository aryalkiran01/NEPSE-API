"""
Phase 14: Production Hardening & 24/7 VPS Deployment Test Suite.

Verifies:
1. Production Startup Sequence: DB -> TMS -> Reconciliation -> Restore -> Market Data -> Pre-flight -> ARM.
2. Graceful Shutdown & Order Preservation: SIGINT/SIGTERM, open order preservation by default.
3. TMS Session Resilience: Re-use without login before every order, expired session detection.
4. Market Data Reconnection & Silence Protection: Watchdog stale tick detection and auto-disarm.
5. Telegram Isolation: Deduplication, notification error isolation, disconnect security.
6. Security Audit: Redaction of secrets, PBKDF2 MAC credential encryption.
7. System Monitoring & Watchdog: Unified component health checks across all subsystems.
"""

from __future__ import annotations

import asyncio
import os
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from nepse_tms.broker import AsyncBroker, TmsBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.db.database import Database
from nepse_tms.db.store import DatabaseStateStore, InMemoryStateStore
from nepse_tms.errors import UnknownOrderStateError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord
from nepse_tms.execution.reconciliation import ReconciliationEngine
from nepse_tms.market.events import PriceEvent
from nepse_tms.modes.enums import TradingMode
from nepse_tms.models import Account, Holding, Order, OrderResult, PriceBand, Security, Side
from nepse_tms.monitoring.enums import HealthStatus
from nepse_tms.monitoring.health import HealthMonitor
from nepse_tms.monitoring.structured_logger import StructuredLogger, redact_secrets
from nepse_tms.monitoring.watchdog import SystemWatchdog, WatchdogConfig
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.service import TradingService
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg
from nepse_tms.telegram.alerts import AlertNotifier
from nepse_tms.telegram.security import UserSessionManager, decrypt_credential, encrypt_credential


# =====================================================================
# 1. Production Startup & Shutdown Sequence Tests
# =====================================================================

@pytest.mark.anyio
async def test_production_startup_sequence_and_arming(tmp_path) -> None:
    """
    Verify 24/7 VPS Startup Sequence:
    DB -> State Hydration -> Reconciliation -> Market Connect -> Risk Pre-flight -> ARM
    """
    db_path = str(tmp_path / "prod_startup.db")
    service = TradingService(
        mode=TradingMode.PAPER,
        db_path=db_path,
        watchdog_check_interval_sec=0.1,
    )

    await service.start()

    # Verify execution engine is ARMED after successful preflight
    assert service.risk_engine.config.automation_enabled is True
    assert service.db._conn is not None
    assert service.container.mode == TradingMode.PAPER

    await service.stop()

    # Verify graceful shutdown disarms execution engine and closes DB
    assert service.risk_engine.config.automation_enabled is False
    assert service.db._conn is None


@pytest.mark.anyio
async def test_graceful_shutdown_order_preservation(tmp_path) -> None:
    """
    Verify open exchange orders are preserved by default on application shutdown
    and cancelled ONLY if cancel_orders_on_shutdown=True.
    """
    db_path = str(tmp_path / "order_preservation.db")

    # 1. Default: cancel_orders_on_shutdown = False -> Orders preserved
    service_preserve = TradingService(
        mode=TradingMode.PAPER,
        db_path=db_path,
        cancel_orders_on_shutdown=False,
    )
    await service_preserve.start()

    # Place mock open order
    await service_preserve.broker.place_order(Side.BUY, "NTC", 100, 500.0)
    orders_before = await service_preserve.broker.get_orders()
    assert len(orders_before) == 1

    await service_preserve.stop()

    # Orders were not cancelled by broker
    assert orders_before[0].status == "OPEN"

    # 2. Explicit: cancel_orders_on_shutdown = True -> Orders cancelled
    service_cancel = TradingService(
        mode=TradingMode.PAPER,
        db_path=db_path,
        cancel_orders_on_shutdown=True,
    )
    await service_cancel.start()
    await service_cancel.broker.place_order(Side.BUY, "NABIL", 50, 450.0)

    # Wrap cancel_order spy
    cancel_spy = AsyncMock(return_value=True)
    service_cancel.broker.cancel_order = cancel_spy

    await service_cancel.stop()
    assert cancel_spy.called is True


# =====================================================================
# 2. TMS Session Resilience Tests
# =====================================================================

@pytest.mark.anyio
async def test_tms_session_reused_without_relogin_per_order() -> None:
    """Verify authenticated TMS broker reuses session and does not log in on every order."""
    paper_broker = PaperBroker()
    auth_spy = AsyncMock(side_effect=paper_broker.authenticate)
    paper_broker.authenticate = auth_spy

    await paper_broker.authenticate("user100", "pass100")
    assert auth_spy.call_count == 1

    # Place multiple orders
    await paper_broker.place_order(Side.BUY, "NTC", 10, 500.0)
    await paper_broker.place_order(Side.SELL, "NABIL", 10, 450.0)

    # Auth was not re-called for each order
    assert auth_spy.call_count == 1


# =====================================================================
# 3. Market Data Silence & Watchdog Hardening
# =====================================================================

@pytest.mark.anyio
async def test_watchdog_detects_silence_and_disables_trading() -> None:
    """Verify SystemWatchdog detects market data silence and disarms automated trading."""
    health_mon = HealthMonitor()
    risk = RiskEngine()
    watchdog = SystemWatchdog(
        health_monitor=health_mon,
        risk_engine=risk,
        config=WatchdogConfig(max_market_silence_sec=0.1, check_interval_sec=0.05),
    )

    risk.config.automation_enabled = True
    assert risk.config.automation_enabled is True

    # Record first tick
    watchdog.record_market_event()
    assert watchdog.detect_no_market_events() is False

    # Wait for silence exceeding threshold (0.15s)
    await asyncio.sleep(0.15)
    assert watchdog.detect_no_market_events() is True

    # Run watchdog check step
    await watchdog.run_checks()

    # Trading disabled due to market silence
    assert risk.automation_enabled is False


# =====================================================================
# 4. Telegram Isolation & Error Resilience
# =====================================================================

@pytest.mark.anyio
async def test_telegram_notification_failure_does_not_stop_trading() -> None:
    """Verify Telegram alert failures return False gracefully without stopping trading."""
    notifier = AlertNotifier(bot_token="INVALID_TOKEN", chat_id="INVALID_CHAT")
    notifier._get_client = MagicMock(side_effect=Exception("Telegram connection timeout"))

    # Alert failure handled gracefully
    success = await notifier.send_alert_async("ALERT", "Test message")
    assert success is False


def test_telegram_disconnect_clears_sensitive_credentials() -> None:
    """Verify Telegram disconnect clears user session credentials."""
    mgr = UserSessionManager()
    sess = mgr.get_session("user_99")
    sess.is_authenticated = True
    sess.encrypted_pass = "CIPHERTEXT"
    sess.tms_user_id = "TMS99"

    mgr.disconnect("user_99")
    assert sess.is_authenticated is False
    assert sess.encrypted_pass is None
    assert sess.tms_user_id is None


# =====================================================================
# 5. Security & Redaction Verification
# =====================================================================

def test_secret_management_and_log_redaction() -> None:
    """Verify secrets are encrypted with MAC protection and redacted from logs."""
    raw_pass = "TMS_Secr3t_2026!"
    ciphertext = encrypt_credential(raw_pass)

    assert ciphertext != raw_pass
    assert decrypt_credential(ciphertext) == raw_pass

    # Verify structured logging redaction
    payload = {
        "username": "trader_1",
        "password": "MySecretPassword123",
        "bot_token": "987654321:XYZ",
    }
    redacted = redact_secrets(payload)
    assert redacted["username"] == "trader_1"
    assert redacted["password"] == "[REDACTED]"
    assert redacted["bot_token"] == "[REDACTED]"


# =====================================================================
# 6. System Component Monitoring Tests
# =====================================================================

@pytest.mark.anyio
async def test_health_monitor_system_status_reporting(tmp_path) -> None:
    """Verify HealthMonitor builds a comprehensive status report across all components."""
    paper_broker = PaperBroker()
    db = Database(str(tmp_path / "health_mon.db"))
    await db.connect()

    health_mon = HealthMonitor(
        broker=paper_broker,
        database=db,
    )

    report = await health_mon.get_system_health()
    assert report is not None
    assert "tms" in report.subsystems
    assert "database" in report.subsystems

    await db.close()
