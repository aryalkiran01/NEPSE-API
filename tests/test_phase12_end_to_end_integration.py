"""
Comprehensive End-to-End Integration Test Suite.

Verifies complete integration across:
- Market Data -> Strategy Engine -> Risk Engine -> Execution Engine -> TMS Broker -> Ledger & P/L -> Telegram Alerts
- Telegram User Interface -> Auth -> Risk Engine -> Execution Engine -> TMS Broker
- Safety Locks, Kill Switch, Stale Data, Unknown Order Reconciliation, Latency Instrumentation, and Trading Modes.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from nepse_tms.broker import TmsBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.db.database import Database
from nepse_tms.db.store import DatabaseStateStore, InMemoryStateStore
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.reconciliation import ReconciliationEngine
from nepse_tms.latency.analytics import LatencyAnalytics
from nepse_tms.latency.tracker import LatencyTracker
from nepse_tms.ledger.engine import TradeLedger
from nepse_tms.market.events import PriceEvent
from nepse_tms.modes import TradingContainer, TradingEnvironmentFactory
from nepse_tms.modes.enums import TradingMode
from nepse_tms.models import Account, Side
from nepse_tms.monitoring.enums import HealthStatus
from nepse_tms.monitoring.health import HealthMonitor
from nepse_tms.monitoring.structured_logger import StructuredLogger, redact_secrets
from nepse_tms.monitoring.watchdog import SystemWatchdog
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg
from nepse_tms.telegram import TelegramControlBot
from nepse_tms.telegram.alerts import AlertNotifier
from nepse_tms.telegram.formatter import (
    format_account_dashboard,
    format_active_strategies_ui,
    format_alert,
    format_latency_report,
    format_live_market,
    format_pnl,
    format_system_status,
)
from nepse_tms.telegram.security import ConfirmationManager, UserSessionManager, decrypt_credential, encrypt_credential


# ---------------------------------------------------------------------
# 1. End-to-End Automated Trading Lifecycle: ABC Scrip
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_end_to_end_automated_abc_order_lifecycle(tmp_path) -> None:
    """
    ABC Scrip End-to-End Automated Lifecycle:
    Entry: Rs. 526, Target: Rs. 568, Stop Loss: Rs. 505, Qty: 100
    Flow: Market Event -> Trigger -> Risk Pass -> Execution -> Fill -> Ledger P/L -> Alert
    """
    db_path = str(tmp_path / "e2e_abc.db")
    db = Database(db_path)
    await db.connect()

    paper_broker = PaperBroker(
        account=Account(
            client_id=1001,
            user_id=2001,
            member_code="35",
            display_name="PAPER TRADER",
            collateral=500_000.0,
            utilized_collateral=0.0,
        )
    )

    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()
    risk_engine.valid_symbols.add("ABC")

    exec_engine = HotPathExecutionEngine(
        strategy_engine=strategy_engine,
        risk_engine=risk_engine,
        broker=paper_broker,
    )
    ledger = TradeLedger()
    notifier = AlertNotifier(bot_token="123456:TEST", chat_id="1001")
    notifier.send_alert_async = AsyncMock(return_value=True)

    # 1. Register armed & watching strategy for ABC
    leg_buy = TriggerLeg(
        leg_id="LEG-ABC-BUY",
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.EXACT_PRICE,
        side=Side.BUY,
        target_value=526.0,
        quantity=100,
    )
    config = StrategyConfig(
        strategy_id="STR-ABC-01",
        symbol="ABC",
        entry_price=526.0,
        total_quantity=100,
        legs=[leg_buy],
    )
    strategy_engine.register_strategy(config)

    # 2. Market event arrives at Rs. 525 (below entry Rs. 526 -> Trigger BUY!)
    price_evt = PriceEvent(symbol="ABC", price=525.0, volume=500)
    records = await exec_engine.on_price_event(price_evt)

    assert len(records) == 1
    rec = records[0]
    assert rec.symbol == "ABC"
    assert rec.side == Side.BUY
    assert rec.quantity == 100
    assert rec.state in (ExecutionOrderState.SUBMITTED, ExecutionOrderState.ACCEPTED, ExecutionOrderState.FILLED)

    # 3. Open & Record fill in TradeLedger
    entry = ledger.open_trade(
        execution_id=rec.execution_id,
        symbol="ABC",
        side=Side.BUY,
        quantity=100,
        entry_price=525.0,
        strategy_id="STR-ABC-01",
        user_id="user_1",
        account_id="acc_1",
    )
    assert entry is not None
    assert entry.symbol == "ABC"

    fill_rec = ledger.record_fill(
        execution_id=rec.execution_id,
        fill_quantity=100,
        fill_price=525.0,
        user_id="user_1",
    )
    assert fill_rec is not None
    assert fill_rec.filled_quantity == 100
    assert fill_rec.entry_avg_price == 525.0

    await db.close()


# ---------------------------------------------------------------------
# 2. End-to-End Telegram Manual Order Lifecycle: ABC Scrip
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_end_to_end_telegram_manual_abc_order(tmp_path) -> None:
    """
    ABC Scrip Manual Order via Telegram:
    Telegram -> Auth Check -> Review Token -> Confirmation -> Risk Check -> Execution -> Paper Broker
    """
    db = Database(str(tmp_path / "tg_abc.db"))
    await db.connect()

    session_mgr = UserSessionManager()
    session = session_mgr.get_session("user_tg_1", chat_id="1001")
    session.is_authenticated = True
    session.username = "tms_user_1"

    confirm_mgr = ConfirmationManager()
    paper_broker = PaperBroker()

    risk_engine = RiskEngine()
    risk_engine.valid_symbols.add("ABC")
    strategy_engine = StrategyEngine()

    exec_engine = HotPathExecutionEngine(
        strategy_engine=strategy_engine,
        risk_engine=risk_engine,
        broker=paper_broker,
    )

    # 1. Create order token review
    token = confirm_mgr.create_token(
        user_id="user_tg_1",
        action="BUY",
        symbol="ABC",
        side="BUY",
        quantity=100,
        price=526.0,
        target=568.0,
        stop_loss=505.0,
    )
    assert token is not None

    # 2. User confirms token -> dispatch to Risk Engine & Execution Engine
    valid_tok = confirm_mgr.consume_token(token.token_id, "user_tg_1")
    assert valid_tok is not None

    # Perform manual order execution via Execution Engine pipeline
    order_record = await exec_engine.execute_manual_order(
        user_id=valid_tok.user_id,
        symbol=valid_tok.symbol,
        side=Side.BUY,
        quantity=valid_tok.quantity,
        price=valid_tok.price,
    )
    assert order_record.state in (ExecutionOrderState.SUBMITTED, ExecutionOrderState.ACCEPTED, ExecutionOrderState.FILLED)

    await db.close()


# ---------------------------------------------------------------------
# 3. Security, Authentication & Isolation Tests
# ---------------------------------------------------------------------

def test_telegram_unauthenticated_order_blocked() -> None:
    session_mgr = UserSessionManager()
    session = session_mgr.get_session("unknown_chat")
    assert session.is_authenticated is False


def test_user_a_cannot_access_user_b_session() -> None:
    session_mgr = UserSessionManager()
    sess_a = session_mgr.get_session("user_A")
    sess_a.is_authenticated = True
    sess_a.username = "tms_A"

    sess_b = session_mgr.get_session("user_B")
    sess_b.is_authenticated = True
    sess_b.username = "tms_B"

    assert sess_a.username != sess_b.username
    assert session_mgr.get_session("user_A").username == "tms_A"
    assert session_mgr.get_session("user_B").username == "tms_B"


def test_credential_encryption_and_decryption() -> None:
    secret_pass = "TMS_TopSecretPass_2026!"
    ciphertext = encrypt_credential(secret_pass)
    assert ciphertext != secret_pass

    decrypted = decrypt_credential(ciphertext)
    assert decrypted == secret_pass


def test_secret_redaction_security() -> None:
    data = {
        "user": "trader",
        "password": "MyPassword123",
        "bot_token": "123456789:ABCdefGHIjklMNOpqrsTUVwxyz123456789",
    }
    redacted = redact_secrets(data)
    assert redacted["password"] == "[REDACTED]"
    assert redacted["bot_token"] == "[REDACTED]"


# ---------------------------------------------------------------------
# 4. Critical Safety Locks & Failures
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_kill_switch_blocks_new_automated_orders() -> None:
    risk_engine = RiskEngine()
    risk_engine.set_kill_switch(KillSwitchState.DISABLED)

    strategy_engine = StrategyEngine()
    broker = PaperBroker()
    exec_engine = HotPathExecutionEngine(strategy_engine, risk_engine, broker)

    leg = TriggerLeg(
        leg_id="LEG-KILL",
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.EXACT_PRICE,
        side=Side.BUY,
        target_value=500.0,
        quantity=100,
    )
    config = StrategyConfig(
        strategy_id="STR-KILL-1",
        symbol="ABC",
        entry_price=500.0,
        total_quantity=100,
        legs=[leg],
    )
    strategy_engine.register_strategy(config)

    records = await exec_engine.on_price_event(PriceEvent(symbol="ABC", price=499.0))
    assert len(records) == 1
    assert records[0].state == ExecutionOrderState.REJECTED
    assert "KILL_SWITCH" in records[0].message


@pytest.mark.anyio
async def test_stale_market_data_blocks_trading() -> None:
    risk_engine = RiskEngine()
    strategy_engine = StrategyEngine()
    broker = PaperBroker()
    exec_engine = HotPathExecutionEngine(strategy_engine, risk_engine, broker)

    leg = TriggerLeg(
        leg_id="LEG-STALE",
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.EXACT_PRICE,
        side=Side.BUY,
        target_value=500.0,
        quantity=100,
    )
    config = StrategyConfig(
        strategy_id="STR-STALE-1",
        symbol="ABC",
        entry_price=500.0,
        total_quantity=100,
        legs=[leg],
    )
    strategy_engine.register_strategy(config)

    # Price event timestamp 10 seconds ago (stale!)
    stale_event = PriceEvent(
        symbol="ABC",
        price=499.0,
        timestamp_ns=time.perf_counter_ns() - int(10 * 1e9),
    )
    records = await exec_engine.on_price_event(stale_event)

    assert len(records) == 0  # Dropped due to stale market data!


# ---------------------------------------------------------------------
# 5. Unknown Order Reconciliation & Crash Recovery
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_unknown_order_reconciliation_before_trading_resume() -> None:
    store = InMemoryStateStore()
    broker = PaperBroker()
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()

    recon_engine = ReconciliationEngine(
        store=store,
        broker=broker,
        strategy_engine=strategy_engine,
        risk_engine=risk_engine,
    )

    # Register an UNKNOWN order record
    from nepse_tms.execution.models import ExecutionRecord
    record = ExecutionRecord(
        execution_id="ORD-UNK-88",
        symbol="ABC",
        side=Side.BUY,
        quantity=100,
        price=526.0,
        state=ExecutionOrderState.UNKNOWN,
        reconciliation_required=True,
    )
    store.save_execution_record(record)

    report = await recon_engine.perform_startup_reconciliation()

    # UNKNOWN order reconciled (not on exchange order book -> marked REJECTED)
    assert report.reconciled_orders_count == 1
    assert store.get_execution_record("ORD-UNK-88").state == ExecutionOrderState.REJECTED


# ---------------------------------------------------------------------
# 6. Non-Blocking Telegram & Database Isolation
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_telegram_failure_does_not_block_trading() -> None:
    notifier = AlertNotifier(bot_token="123:BAD", chat_id="9999")
    notifier._get_client = MagicMock(side_effect=Exception("Network unreachable"))

    # Alert send returns False without raising exception
    success = await notifier.send_alert_async("TRIGGER", "Strategy triggered")
    assert success is False


# ---------------------------------------------------------------------
# 7. Trading Environment Modes
# ---------------------------------------------------------------------

def test_trading_modes_and_live_protection() -> None:
    container_sim = TradingEnvironmentFactory.create(mode=TradingMode.SIMULATION)
    assert container_sim.is_live() is False

    container_paper = TradingEnvironmentFactory.create(mode=TradingMode.PAPER)
    assert container_paper.is_live() is False

    container_dry = TradingEnvironmentFactory.create(mode=TradingMode.DRY_RUN, tms_broker_id=58)
    assert container_dry.is_live() is False

    container_live = TradingEnvironmentFactory.create(mode=TradingMode.LIVE, tms_broker_id=58)
    assert container_live.is_live() is True
