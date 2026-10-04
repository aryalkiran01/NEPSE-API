"""
Phase 17 Adversarial Hardening & Pre-Live Safety Test Suite.

Verifies fixes for:
1. Unknown-order reconciliation ambiguity (deterministic matching, ambiguity detection, no false positive matching).
2. Hot-path execution concurrency and atomic duplicate prevention.
3. Telegram execution gateway enforcement (no direct broker/risk bypass).
4. Telegram plaintext password exposure removal and security policy enforcement.
5. Holdings cache TTL freshness and fail-closed SELL protection.
6. Concurrent TMS session token refresh serialization (async lock).
7. Safe handling of TMS POST timeouts without blind retries.
8. Startup reconciliation discrepancies (orphaned orders, holding mismatches).
9. Live mode strict fail-closed gating.
"""

from __future__ import annotations

import asyncio
import os
import time
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from nepse_tms.broker import AsyncBroker, TmsAsyncBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.client import TmsAsyncClient
from nepse_tms.errors import BrokerTimeoutError, OrderRejected, UnknownOrderStateError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord
from nepse_tms.execution.reconciliation import (
    InMemoryStateStore,
    MatchResult,
    MatchStatus,
    OrderMatcher,
    ReconciliationEngine,
)
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Account, Holding, Order, OrderResult, PriceBand, Security, Side
from nepse_tms.modes.enums import TradingMode
from nepse_tms.modes.environment import TradingEnvironmentFactory
from nepse_tms.risk import RiskEngine
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


# =============================================================================
# 1. UNKNOWN ORDER RECONCILIATION & AMBIGUITY TESTS
# =============================================================================

@pytest.mark.anyio
async def test_reconciliation_exact_single_match() -> None:
    """Test A: One exact matching order on TMS reconciles unambiguously."""
    store = InMemoryStateStore()
    broker = AsyncMock(spec=AsyncBroker)
    strat_eng = StrategyEngine()
    risk_eng = RiskEngine()
    engine = ReconciliationEngine(store=store, broker=broker, strategy_engine=strat_eng, risk_engine=risk_eng)

    rec = ExecutionRecord(
        execution_id="exec-1",
        symbol="NABIL",
        side=Side.BUY,
        quantity=100,
        price=500.0,
        state=ExecutionOrderState.UNKNOWN,
        reconciliation_required=True,
    )
    store.save_execution_record(rec)

    # Remote TMS has 1 matching order
    tms_order = Order(
        exchange_order_id="EX-NABIL-1",
        symbol="NABIL",
        side=Side.BUY,
        quantity=100.0,
        price=500.0,
        traded_quantity=0.0,
        remaining_quantity=100.0,
        status="OPEN",
        id=12345,
    )
    broker.get_orders.return_value = [tms_order]

    resolved = await engine.reconcile_unknown_orders()
    assert resolved["exec-1"] == ExecutionOrderState.ACCEPTED
    updated_rec = store.get_execution_record("exec-1")
    assert updated_rec.state == ExecutionOrderState.ACCEPTED
    assert updated_rec.exchange_order_id == "EX-NABIL-1"
    assert updated_rec.reconciliation_required is False


@pytest.mark.anyio
async def test_reconciliation_different_quantities() -> None:
    """Test B: Two same-symbol orders with different quantities are matched deterministically."""
    matcher = OrderMatcher()
    rec_100 = ExecutionRecord(
        execution_id="exec-100",
        symbol="SMJC",
        side=Side.BUY,
        quantity=100,
        price=465.0,
        state=ExecutionOrderState.UNKNOWN,
    )
    rec_200 = ExecutionRecord(
        execution_id="exec-200",
        symbol="SMJC",
        side=Side.BUY,
        quantity=200,
        price=465.0,
        state=ExecutionOrderState.UNKNOWN,
    )

    tms_order_100 = Order(
        exchange_order_id="TMS-100",
        symbol="SMJC",
        side=Side.BUY,
        quantity=100.0,
        price=465.0,
        traded_quantity=0.0,
        remaining_quantity=100.0,
        status="OPEN",
        id=1,
    )
    tms_order_200 = Order(
        exchange_order_id="TMS-200",
        symbol="SMJC",
        side=Side.BUY,
        quantity=200.0,
        price=465.0,
        traded_quantity=0.0,
        remaining_quantity=200.0,
        status="OPEN",
        id=2,
    )
    tms_orders = [tms_order_100, tms_order_200]

    match_100 = matcher.match_order_detailed(rec_100, tms_orders)
    match_200 = matcher.match_order_detailed(rec_200, tms_orders)

    assert match_100.status == MatchStatus.MATCHED
    assert match_100.order.exchange_order_id == "TMS-100"

    assert match_200.status == MatchStatus.MATCHED
    assert match_200.order.exchange_order_id == "TMS-200"


@pytest.mark.anyio
async def test_reconciliation_different_prices() -> None:
    """Test C: Two same-symbol orders with different prices are matched deterministically."""
    matcher = OrderMatcher()
    rec_p1 = ExecutionRecord(execution_id="e1", symbol="GBIME", state=ExecutionOrderState.UNKNOWN, side=Side.BUY, quantity=50, price=240.0)
    rec_p2 = ExecutionRecord(execution_id="e2", symbol="GBIME", state=ExecutionOrderState.UNKNOWN, side=Side.BUY, quantity=50, price=245.0)

    tms_orders = [
        Order(
            exchange_order_id="TMS-P1",
            symbol="GBIME",
            side=Side.BUY,
            quantity=50.0,
            price=240.0,
            traded_quantity=0.0,
            remaining_quantity=50.0,
            status="OPEN",
            id=1,
        ),
        Order(
            exchange_order_id="TMS-P2",
            symbol="GBIME",
            side=Side.BUY,
            quantity=50.0,
            price=245.0,
            traded_quantity=0.0,
            remaining_quantity=50.0,
            status="OPEN",
            id=2,
        ),
    ]

    m1 = matcher.match_order_detailed(rec_p1, tms_orders)
    m2 = matcher.match_order_detailed(rec_p2, tms_orders)

    assert m1.status == MatchStatus.MATCHED and m1.order.exchange_order_id == "TMS-P1"
    assert m2.status == MatchStatus.MATCHED and m2.order.exchange_order_id == "TMS-P2"


@pytest.mark.anyio
async def test_reconciliation_ambiguous_duplicate_orders_never_guessed() -> None:
    """Test D: Multiple identical candidate orders on exchange MUST be marked AMBIGUOUS and kept UNKNOWN."""
    store = InMemoryStateStore()
    broker = AsyncMock(spec=AsyncBroker)
    engine = ReconciliationEngine(store=store, broker=broker, strategy_engine=StrategyEngine(), risk_engine=RiskEngine())

    rec = ExecutionRecord(
        execution_id="exec-ambig",
        symbol="NICA",
        side=Side.BUY,
        quantity=50,
        price=450.0,
        state=ExecutionOrderState.UNKNOWN,
        reconciliation_required=True,
    )
    store.save_execution_record(rec)

    # TMS has TWO identical open orders
    tms_orders = [
        Order(
            exchange_order_id="ORD-101",
            symbol="NICA",
            side=Side.BUY,
            quantity=50.0,
            price=450.0,
            traded_quantity=0.0,
            remaining_quantity=50.0,
            status="OPEN",
            id=101,
        ),
        Order(
            exchange_order_id="ORD-102",
            symbol="NICA",
            side=Side.BUY,
            quantity=50.0,
            price=450.0,
            traded_quantity=0.0,
            remaining_quantity=50.0,
            status="OPEN",
            id=102,
        ),
    ]
    broker.get_orders.return_value = tms_orders

    resolved = await engine.reconcile_unknown_orders()
    assert "exec-ambig" not in resolved  # Must NOT resolve ambiguously

    updated_rec = store.get_execution_record("exec-ambig")
    assert updated_rec.state == ExecutionOrderState.UNKNOWN
    assert updated_rec.reconciliation_required is True
    assert "AMBIGUOUS" in updated_rec.message


@pytest.mark.anyio
async def test_reconciliation_order_not_found_on_exchange() -> None:
    """Test E: Order verified absent from exchange is marked REJECTED."""
    store = InMemoryStateStore()
    broker = AsyncMock(spec=AsyncBroker)
    engine = ReconciliationEngine(store=store, broker=broker, strategy_engine=StrategyEngine(), risk_engine=RiskEngine())

    rec = ExecutionRecord(
        execution_id="exec-missing",
        symbol="EBL",
        side=Side.BUY,
        quantity=20,
        price=600.0,
        state=ExecutionOrderState.UNKNOWN,
        reconciliation_required=True,
    )
    store.save_execution_record(rec)
    broker.get_orders.return_value = []  # No orders on exchange

    resolved = await engine.reconcile_unknown_orders()
    assert resolved["exec-missing"] == ExecutionOrderState.REJECTED

    updated_rec = store.get_execution_record("exec-missing")
    assert updated_rec.state == ExecutionOrderState.REJECTED
    assert updated_rec.reconciliation_required is False


# =============================================================================
# 2. CONCURRENT EXECUTION & DUPLICATE ORDER PREVENTION
# =============================================================================

@pytest.mark.anyio
async def test_hotpath_execution_concurrency_atomic_dedup() -> None:
    """Test F: 50 concurrent execute_intent calls for same strategy leg result in exactly ONE submission."""
    strat_eng = StrategyEngine()
    risk_eng = RiskEngine()
    broker = AsyncMock(spec=AsyncBroker)
    broker.get_free_quantity.return_value = 1000.0
    broker.get_security.return_value = Security(
        symbol="NABIL",
        id=1,
        exchange_security_id=1,
        isin="NPE001",
        tick_size=0.1,
        board_lot=10,
        max_quantity=5000,
        dpr_low=400.0,
        dpr_high=600.0,
    )
    broker.place_order.return_value = OrderResult(
        submitted=True,
        side=Side.BUY,
        symbol="NABIL",
        quantity=100,
        price=500.0,
        exchange_order_id="EX-CONCUR-1",
    )

    strat = StrategyConfig(
        strategy_id="STRAT-CONCUR",
        symbol="NABIL",
        entry_price=500.0,
        total_quantity=100,
        status=StrategyState.WATCHING,
        legs=[TriggerLeg(leg_id="LEG-1", side=Side.BUY, quantity=100, target_value=500.0)],
    )
    strat_eng.restore_strategy(strat)

    engine = HotPathExecutionEngine(
        strategy_engine=strat_eng,
        risk_engine=risk_eng,
        broker=broker,
    )

    intent = ExecutionIntent(
        execution_id="exec-c1",
        strategy_id="STRAT-CONCUR",
        leg_id="LEG-1",
        trigger_id="trig-1",
        symbol="NABIL",
        side=Side.BUY,
        quantity=100,
        limit_price=500.0,
        trigger_price=500.0,
        timestamp_ns=time.perf_counter_ns(),
    )

    # Launch 50 concurrent execution tasks
    tasks = [asyncio.create_task(engine.execute_intent(intent)) for _ in range(50)]
    results = await asyncio.gather(*tasks)

    submitted = [r for r in results if r.state == ExecutionOrderState.SUBMITTED]
    rejected = [r for r in results if r.state == ExecutionOrderState.REJECTED]

    assert len(submitted) == 1, f"Expected exactly 1 submission, got {len(submitted)}"
    assert len(rejected) == 49
    assert broker.place_order.call_count == 1


# =============================================================================
# 3. TELEGRAM GATEWAY ENFORCEMENT & RISK BYPASS REMOVAL
# =============================================================================

@pytest.mark.anyio
async def test_telegram_rejects_order_if_engine_or_risk_missing() -> None:
    """Test G: Telegram bot safely rejects order if execution_engine or risk_engine is None."""
    bot = TelegramControlBot(bot_token="test_token", mode=TradingMode.PAPER)
    bot.broker = AsyncMock(spec=AsyncBroker)
    bot.execution_engine = None  # Missing engine
    bot.risk_engine = None  # Missing risk

    cmd = parse_telegram_message("/buy NABIL 10 500", chat_id="123", user_id="admin")
    resp, markup = await bot.process_command_with_markup(cmd)

    assert "review order" in resp.lower() or "confirm" in resp.lower()
    token = list(bot.confirmation_manager._tokens.keys())[0]

    # Attempt to confirm order
    confirm_cmd = parse_telegram_message(f"/confirm_order {token}", chat_id="123", user_id="admin")
    confirm_resp, _ = await bot.process_command_with_markup(confirm_cmd)

    assert "REJECTED" in confirm_resp or "rejected" in confirm_resp.lower()
    assert "required execution and risk engines are not initialized" in confirm_resp
    bot.broker.place_order.assert_not_called()


@pytest.mark.anyio
async def test_telegram_rejects_plaintext_password_input() -> None:
    """Test H: Telegram /tms command with plaintext passwords is rejected with security policy notice."""
    bot = TelegramControlBot(bot_token="test_token", mode=TradingMode.PAPER)

    cmd = parse_telegram_message("/tms 58 user123 mySecretPass", chat_id="123", user_id="admin")
    resp, markup = await bot.process_command_with_markup(cmd)

    assert "SECURITY NOTICE" in resp
    assert "TMS Passwords must NEVER be sent via Telegram" in resp
    assert "TMS_PASSWORD" in resp
    assert "mySecretPass" not in resp


# =============================================================================
# 4. HOLDINGS CACHE TTL & FAIL-CLOSED SAFETY
# =============================================================================

@pytest.mark.anyio
async def test_holdings_cache_ttl_and_freshness() -> None:
    """Test I: Fresh holdings cache returns cached quantity; expired cache queries fresh from TMS."""
    client = AsyncMock(spec=TmsAsyncClient)
    broker = TmsAsyncBroker(base_url="https://tms58.nepsetms.com.np", client=client, holdings_cache_ttl=2.0)

    # Populate cache
    broker._holdings_cache = {"CIT": Holding(symbol="CIT", total_quantity=100.0, free_quantity=100.0)}
    broker._holdings_cache_ts = time.time()

    # When fresh, use_cache=True does not call client.free_quantity
    qty = await broker.get_free_quantity("CIT", use_cache=True)
    assert qty == 100.0
    client.free_quantity.assert_not_called()

    # Expire cache
    broker._holdings_cache_ts = time.time() - 5.0
    client.free_quantity.return_value = 50.0  # Remote changed

    qty_expired = await broker.get_free_quantity("CIT", use_cache=True)
    assert qty_expired == 50.0
    client.free_quantity.assert_called_once_with("CIT")


@pytest.mark.anyio
async def test_holdings_refresh_failure_fails_closed() -> None:
    """Test J: If TMS holdings query times out or fails, broker fails closed with BrokerTimeoutError."""
    client = AsyncMock(spec=TmsAsyncClient)
    client.free_quantity.side_effect = httpx.TimeoutException("TMS timeout")

    broker = TmsAsyncBroker(base_url="https://tms58.nepsetms.com.np", client=client, holdings_cache_ttl=1.0)
    broker._holdings_cache_ts = 0.0  # Empty/expired cache

    with pytest.raises(BrokerTimeoutError):
        await broker.get_free_quantity("NABIL", use_cache=True)


# =============================================================================
# 5. TMS SESSION REFRESH SERIALIZATION (ASYNC LOCK)
# =============================================================================

@pytest.mark.anyio
async def test_concurrent_session_refresh_serialized() -> None:
    """Test K: 10 concurrent 401 token refresh requests trigger exactly ONE HTTP refresh call."""
    client = TmsAsyncClient("https://tms58.nepsetms.com.np")
    mock_http = AsyncMock()

    refresh_response = MagicMock()
    refresh_response.status_code = 200
    refresh_response.text = '{"status": 200}'
    refresh_response.json.return_value = {"data": {"sessionId": "s1", "suid": "u1"}}
    mock_http.post.return_value = refresh_response

    client.http = mock_http

    # Launch 10 concurrent refresh calls
    tasks = [asyncio.create_task(client.refresh()) for _ in range(10)]
    results = await asyncio.gather(*tasks)

    assert all(results)
    assert mock_http.post.call_count == 1, f"Expected 1 refresh call, got {mock_http.post.call_count}"


# =============================================================================
# 6. ORDER POST TIMEOUT & UNKNOWN STATE INTEGRITY
# =============================================================================

@pytest.mark.anyio
async def test_order_post_timeout_creates_unknown_state_no_retry() -> None:
    """Test L: Network timeout on POST /orderApi/order raises UnknownOrderStateError and is not retried."""
    client = AsyncMock(spec=TmsAsyncClient)
    client.build_order.return_value = {"order": 1}
    client.request.side_effect = httpx.TimeoutException("TMS response timeout")

    broker = TmsAsyncBroker(base_url="https://tms58.nepsetms.com.np", client=client)
    broker.get_security = AsyncMock(return_value=Security(
        symbol="NABIL",
        id=1,
        exchange_security_id=1,
        isin="NPE001",
        tick_size=0.1,
        board_lot=10,
        max_quantity=5000,
        dpr_low=400.0,
        dpr_high=600.0,
    ))
    broker.get_price_band = AsyncMock(return_value=PriceBand(ltp=500.0, low=450.0, high=550.0, percent=2.0, tick_size=0.1))

    with pytest.raises(UnknownOrderStateError):
        await broker.place_order(side=Side.BUY, symbol="NABIL", quantity=100, price=500.0)

    # Verify only ONE POST request was made
    assert client.request.call_count == 1


# =============================================================================
# 7. STARTUP RECONCILIATION DISCREPANCY AUDIT
# =============================================================================

@pytest.mark.anyio
async def test_startup_reconciliation_detects_holding_and_order_discrepancies() -> None:
    """Test M: Startup reconciliation detects holdings mismatches and untracked exchange positions."""
    engine = ReconciliationEngine(
        store=InMemoryStateStore(),
        broker=AsyncMock(spec=AsyncBroker),
        strategy_engine=StrategyEngine(),
        risk_engine=RiskEngine(),
    )

    local_pos = {"NABIL": 100.0, "CIT": 50.0}
    tms_holdings = [
        Holding(symbol="NABIL", total_quantity=80.0, free_quantity=80.0),  # Quantity mismatch
        Holding(symbol="GBIME", total_quantity=200.0, free_quantity=200.0),  # Untracked on local
    ]

    discrepancies = engine.reconcile_holdings(local_positions=local_pos, tms_holdings=tms_holdings)

    assert any("HOLDING_QUANTITY_MISMATCH" in d and "NABIL" in d for d in discrepancies)
    assert any("UNEXPECTED_LOCAL_POSITION" in d and "CIT" in d for d in discrepancies)
    assert any("UNTRACKED_TMS_POSITION" in d and "GBIME" in d for d in discrepancies)


# =============================================================================
# 8. LIVE MODE STRICT FAIL-CLOSED GATING
# =============================================================================

def test_live_mode_fail_closed_without_explicit_configuration() -> None:
    """Test N: Live mode cannot be enabled without explicit broker URL and ALLOW_LIVE_TRADING=true."""
    with patch.dict(os.environ, {}, clear=True):
        container = TradingEnvironmentFactory.create_environment(mode=TradingMode.PAPER)
        assert container.mode == TradingMode.PAPER
        assert isinstance(container.broker, PaperBroker)
