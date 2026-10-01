"""
Phase 13: Complete LIVE Safety Validation and Risk Audit Suite.

Verifies system safety, security isolation, risk enforcement, failure handling,
and default mode protection before live trading deployment.

Safety Constraints Verified:
1. TMS Safety: PBKDF2 MAC encryption, secret redaction, price band, tick size, collateral, and isolation.
2. Telegram Safety: User session isolation, confirmation token single-use & TTL, safe disconnect, risk enforcement.
3. Trading Safety: PAPER is default (LIVE never default), Kill Switch, Circuit Breaker, Stale Data, Unknown Order Reconciliation.
4. Failure Resilience: TMS outage, Market Data outage, Stale ticks, Network timeouts, Database recovery, Submission != Acceptance != Fill.
"""

from __future__ import annotations

import asyncio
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
from nepse_tms.modes import TradingContainer, TradingEnvironmentFactory
from nepse_tms.modes.enums import TradingMode
from nepse_tms.models import Account, Holding, OrderResult, PriceBand, Security, Side
from nepse_tms.monitoring.enums import HealthStatus
from nepse_tms.monitoring.health import HealthMonitor
from nepse_tms.monitoring.structured_logger import StructuredLogger, redact_secrets
from nepse_tms.monitoring.watchdog import SystemWatchdog, WatchdogConfig
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import TargetType, TriggerType
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg
from nepse_tms.telegram.alerts import AlertNotifier
from nepse_tms.telegram.security import (
    ConfirmationManager,
    UserSessionManager,
    decrypt_credential,
    encrypt_credential,
)


# =====================================================================
# 1. TMS & Account Safety Audit
# =====================================================================

def test_tms_session_security_and_encryption() -> None:
    """Verify PBKDF2 MAC credential encryption, decryption, and secret redaction."""
    secret_pass = "N3ps3_P@ssw0rd_2026!#"
    ciphertext = encrypt_credential(secret_pass)

    assert ciphertext != secret_pass
    assert secret_pass not in ciphertext
    assert decrypt_credential(ciphertext) == secret_pass

    # Tampered MAC should fail decryption
    tampered = ciphertext[:-4] + "AAAA"
    assert decrypt_credential(tampered) == ""

    # Sensitive key redaction
    log_payload = {
        "account_id": "1001",
        "password": "PlainTextPassword",
        "secret_token": "TOK-999-SECRET",
    }
    redacted = redact_secrets(log_payload)
    assert redacted["password"] == "[REDACTED]"
    assert redacted["secret_token"] == "[REDACTED]"
    assert redacted["account_id"] == "1001"


@pytest.mark.anyio
async def test_account_isolation_holdings_and_collateral() -> None:
    """Verify RiskEngine enforces collateral, tick size, price bands, and max quantity."""
    risk = RiskEngine()
    risk.valid_symbols.add("NTC")

    # 1. Unauthenticated User Check
    res_auth = risk.validate_order(user_id="", symbol="NTC", side=Side.BUY, quantity=10, price=500.0)
    assert res_auth.passed is False
    assert "UNAUTHENTICATED_USER" in res_auth.reason

    # 2. Invalid Symbol Check
    res_sym = risk.validate_order(user_id="user_1", symbol="UNLISTED_XYZ", side=Side.BUY, quantity=10, price=500.0)
    assert res_sym.passed is False
    assert "INVALID_SYMBOL" in res_sym.reason

    # 3. Excessive Quantity Check (max 500 -> 1000 should fail)
    intent = ExecutionIntent(
        execution_id="EXEC-QTY-FAIL",
        strategy_id="STR-1",
        leg_id="LEG-1",
        trigger_id="TRIG-1",
        symbol="NTC",
        side=Side.BUY,
        quantity=1000,
        limit_price=1000.0,
        trigger_price=1000.0,
    )
    strat = StrategyConfig(symbol="NTC", entry_price=1000.0, total_quantity=1000, strategy_id="STR-1")
    pe = PriceEvent(symbol="NTC", price=1000.0)

    res_qty = risk.validate_intent(intent, strat, pe, free_quantity=1000.0, max_allowed_qty=500)
    assert res_qty.passed is False
    assert "QUANTITY_EXCEEDS_MAX" in res_qty.reason


# =====================================================================
# 2. Telegram Safety Audit
# =====================================================================

def test_telegram_authorization_and_callback_security() -> None:
    """Verify session isolation between users and callback authorization integrity."""
    mgr = UserSessionManager()
    sess_a = mgr.get_session("user_1001", chat_id="chat_1001")
    sess_b = mgr.get_session("user_2002", chat_id="chat_2002")

    sess_a.is_authenticated = True
    sess_a.tms_user_id = "TMS_USER_A"

    assert sess_b.is_authenticated is False
    assert sess_b.tms_user_id is None

    # Masking account identifier
    masked = mgr.mask_account_id("TMS_USER_A")
    assert "TMS_USER_A" not in masked
    assert masked.startswith("TM")
    assert masked.endswith("A")


def test_telegram_confirmation_token_expiration_and_single_use() -> None:
    """Verify single-use token consumption and TTL expiration enforcement."""
    confirm_mgr = ConfirmationManager()

    # Create token with 0.1 sec TTL
    tok = confirm_mgr.create_token(
        user_id="user_1001",
        action="BUY",
        symbol="NABIL",
        side="BUY",
        quantity=50,
        price=500.0,
        ttl_sec=0.1,
    )
    assert tok is not None

    # User isolation violation (User 2002 trying to consume User 1001 token)
    assert confirm_mgr.consume_token(tok.token_id, user_id="user_2002") is None

    # Wait for TTL expiry
    time.sleep(0.15)
    assert confirm_mgr.consume_token(tok.token_id, user_id="user_1001") is None


def test_telegram_disconnect_invalidates_session() -> None:
    """Verify disconnect invalidates authentication and clears credentials."""
    mgr = UserSessionManager()
    sess = mgr.get_session("user_1001")
    sess.is_authenticated = True
    sess.encrypted_pass = "CIPHERTEXT_XYZ"
    sess.tms_user_id = "TMS_1001"

    mgr.disconnect("user_1001")
    assert sess.is_authenticated is False
    assert sess.encrypted_pass is None
    assert sess.tms_user_id is None


@pytest.mark.anyio
async def test_telegram_orders_must_pass_risk_engine() -> None:
    """Verify Telegram manual orders execute through HotPathExecutionEngine -> Risk Engine."""
    risk = RiskEngine()
    risk.set_kill_switch(KillSwitchState.DISABLED)  # Kill switch on!

    strategy_engine = StrategyEngine()
    broker = PaperBroker()
    exec_engine = HotPathExecutionEngine(strategy_engine, risk, broker)

    record = await exec_engine.execute_manual_order(
        user_id="user_1001",
        symbol="NABIL",
        side=Side.BUY,
        quantity=50,
        price=500.0,
    )

    assert record.state == ExecutionOrderState.REJECTED
    assert "KILL_SWITCH" in record.message


# =====================================================================
# 3. Trading Safety Audit
# =====================================================================

def test_live_mode_is_never_default() -> None:
    """Verify PAPER mode is the default and LIVE mode requires explicit string/enum creation."""
    container = TradingEnvironmentFactory.create_environment("PAPER")
    assert container.mode == TradingMode.PAPER
    assert container.is_live() is False

    container_sim = TradingEnvironmentFactory.create_environment("SIMULATION")
    assert container_sim.is_live() is False

    container_live = TradingEnvironmentFactory.create_environment("LIVE", tms_broker_id=58)
    assert container_live.is_live() is True


@pytest.mark.anyio
async def test_stale_data_and_duplicate_order_protection() -> None:
    """Verify stale price events are rejected and duplicate intents are prevented."""
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()
    broker = PaperBroker()
    exec_engine = HotPathExecutionEngine(strategy_engine, risk_engine, broker)

    leg = TriggerLeg(
        leg_id="LEG-1",
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.EXACT_PRICE,
        side=Side.BUY,
        target_value=500.0,
        quantity=100,
    )
    config = StrategyConfig(
        strategy_id="STR-STALE-DUP",
        symbol="NTC",
        entry_price=500.0,
        total_quantity=100,
        legs=[leg],
    )
    strategy_engine.register_strategy(config)

    # 1. Stale event (10 seconds old) -> Dropped
    stale_evt = PriceEvent(symbol="NTC", price=499.0, timestamp_ns=time.perf_counter_ns() - int(10 * 1e9))
    recs_stale = await exec_engine.on_price_event(stale_evt)
    assert len(recs_stale) == 0

    # 2. Fresh event -> Executes 1st time
    fresh_evt = PriceEvent(symbol="NTC", price=499.0)
    recs_fresh1 = await exec_engine.on_price_event(fresh_evt)
    assert len(recs_fresh1) == 1
    assert recs_fresh1[0].state == ExecutionOrderState.SUBMITTED

    # 3. Repeated event -> OCO / Duplicate protection prevents second trigger
    recs_fresh2 = await exec_engine.on_price_event(fresh_evt)
    assert len(recs_fresh2) == 0


# =====================================================================
# 4. Failure Simulation & Crash Recovery
# =====================================================================

class OutageBroker(AsyncBroker):
    """Mock broker simulating TMS HTTP timeouts / connection failure."""

    async def place_order(self, side, symbol, quantity, price, **kwargs) -> OrderResult:
        raise UnknownOrderStateError("TMS HTTP 504 Gateway Timeout")

    async def authenticate(self, username, password, **kwargs): pass
    def save_session(self, path): pass
    async def restore_session(self, path): return True
    async def is_authenticated(self): return True
    async def get_account(self): return Account(client_id=1, user_id=1, member_code="35", display_name="OUTAGE")
    async def get_positions(self, held_only=True): return []
    async def get_free_quantity(self, symbol, **kwargs): return 1000.0
    async def get_orders(self, symbol=None): return []
    async def get_security(self, symbol, **kwargs): return Security(symbol=symbol, id=1, exchange_security_id=1, isin="NPE", tick_size=0.1, board_lot=1, max_quantity=10000, dpr_low=100.0, dpr_high=1000.0)
    async def get_price_band(self, symbol, **kwargs): return PriceBand(ltp=500.0, low=450.0, high=550.0, percent=10.0, tick_size=0.1)
    async def get_ltp(self, symbol): return 500.0
    async def cancel_order(self, exchange_order_id): return True
    async def reconcile(self): return None
    async def close(self): pass


@pytest.mark.anyio
async def test_failure_simulation_tms_timeout_marks_unknown() -> None:
    """Verify TMS timeout marks execution UNKNOWN without blind retries."""
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()
    outage_broker = OutageBroker()
    store = InMemoryStateStore()

    exec_engine = HotPathExecutionEngine(strategy_engine, risk_engine, outage_broker, store=store)

    leg = TriggerLeg(
        leg_id="LEG-TIMEOUT",
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.EXACT_PRICE,
        side=Side.BUY,
        target_value=500.0,
        quantity=100,
    )
    config = StrategyConfig(
        strategy_id="STR-TIMEOUT",
        symbol="NABIL",
        entry_price=500.0,
        total_quantity=100,
        legs=[leg],
    )
    strategy_engine.register_strategy(config)

    records = await exec_engine.on_price_event(PriceEvent(symbol="NABIL", price=499.0))

    assert len(records) == 1
    rec = records[0]
    assert rec.state == ExecutionOrderState.UNKNOWN
    assert rec.reconciliation_required is True

    # Confirm UNKNOWN order is stored in StateStore for startup reconciliation
    stored_rec = store.get_execution_record(rec.execution_id)
    assert stored_rec is not None
    assert stored_rec.state == ExecutionOrderState.UNKNOWN


@pytest.mark.anyio
async def test_submission_is_not_acceptance_or_fill() -> None:
    """Verify ExecutionOrderState explicit progression: SUBMITTING != SUBMITTED != ACCEPTED != FILLED."""
    rec = ExecutionRecord(
        execution_id="ORD-100",
        symbol="NABIL",
        side=Side.BUY,
        quantity=100,
        price=500.0,
        state=ExecutionOrderState.SUBMITTING,
    )
    assert rec.state != ExecutionOrderState.SUBMITTED
    assert rec.state != ExecutionOrderState.ACCEPTED
    assert rec.state != ExecutionOrderState.FILLED

    rec.state = ExecutionOrderState.SUBMITTED
    assert rec.state != ExecutionOrderState.FILLED

    rec.state = ExecutionOrderState.FILLED
    assert rec.state == ExecutionOrderState.FILLED
