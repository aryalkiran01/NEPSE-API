"""
Integration and Unit Tests for Unified LIVE RiskEngine & Portfolio TMS Data Paths.

Validates the 5 required test cases:
TEST 1: Mock TMS collateral = Rs. 50,000 -> BUY PCIL 10 @ Rs. 640 does NOT return INSUFFICIENT_COLLATERAL.
TEST 2: Mock TMS PCIL free quantity = 10 -> SELL PCIL 10 does NOT return INSUFFICIENT_FREE_QUANTITY.
TEST 3: Mock TMS PCIL free quantity = 5 -> SELL PCIL 10 is rejected with INSUFFICIENT_FREE_QUANTITY.
TEST 4: TMS account API unavailable -> LIVE order rejects safely (Fail-Closed).
TEST 5: PAPER mode continues using PaperBroker and local simulated portfolio.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock
import pytest

from nepse_tms.broker import AsyncBroker, TmsAsyncBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.errors import BrokerConnectionError, TmsApiError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.models import Account, AccountSnapshot, Holding, OrderResult, Security, Side
from nepse_tms.modes.enums import TradingMode
from nepse_tms.risk.engine import RiskConfig, RiskEngine
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


def _create_pcil_security() -> Security:
    return Security(
        symbol="PCIL",
        id=201,
        exchange_security_id=201,
        isin="NPE201",
        tick_size=0.1,
        board_lot=1,
        max_quantity=100000,
        dpr_low=100.0,
        dpr_high=1000.0,
    )


# ---------------------------------------------------------------------------
# TEST 1: Mock TMS collateral = Rs. 50,000 -> BUY PCIL 10 @ Rs. 640 passes RiskEngine
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_buy_with_sufficient_collateral_passes_risk_engine():
    """
    Mock TMS collateral = Rs. 50,000.
    BUY PCIL 10 @ Rs. 640 (Total value Rs. 6,400 <= Rs. 50,000).
    RiskEngine must NOT return INSUFFICIENT_COLLATERAL.
    """
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)
    
    # Account snapshot returning 50,000 available collateral
    snapshot = AccountSnapshot(
        available_collateral=50000.0,
        total_collateral=50000.0,
        utilized_collateral=0.0,
        holdings=[
            Holding(symbol="PCIL", total_quantity=10.0, free_quantity=10.0, raw={"wacc": 600.0}),
            Holding(symbol="NBF3", total_quantity=100.0, free_quantity=100.0, raw={"wacc": 10.0}),
        ],
        timestamp=time.time(),
        authenticated=True,
    )
    mock_broker.get_account_snapshot.return_value = snapshot
    mock_broker.get_account.return_value = Account(
        client_id=12345,
        user_id=50660,
        member_code="58",
        collateral=50000.0,
        utilized_collateral=0.0,
    )
    mock_broker.get_positions.return_value = snapshot.holdings
    mock_broker.place_order.return_value = OrderResult(
        submitted=True,
        exchange_order_id="TMS-BUY-PCIL-101",
        side=Side.BUY,
        symbol="PCIL",
        quantity=10.0,
        price=640.0,
    )
    mock_broker.get_security.return_value = _create_pcil_security()

    risk_cfg = RiskConfig(
        market_open=True,
        enforce_market_hours=False,
        max_daily_loss=100000.0,
        max_order_value=500000.0,
        max_trades_per_day=50,
    )
    risk_engine = RiskEngine(config=risk_cfg)

    # Market price event near 640
    price_evt = PriceEvent(
        symbol="PCIL",
        price=640.0,
        timestamp_ns=time.perf_counter_ns(),
    )
    mock_market = MagicMock()
    mock_cache = PriceCache()
    mock_cache.update(price_evt)
    mock_market.cache = mock_cache
    mock_market.latest_price = AsyncMock(side_effect=lambda sym: PriceEvent(symbol=sym, price=640.0, timestamp_ns=time.perf_counter_ns()))

    exec_engine = HotPathExecutionEngine(
        broker=mock_broker,
        risk_engine=risk_engine,
        strategy_engine=StrategyEngine(),
    )

    bot = TelegramControlBot(
        broker=mock_broker,
        risk_engine=risk_engine,
        execution_engine=exec_engine,
        market_provider=mock_market,
        mode=TradingMode.LIVE,
    )
    session = bot.session_manager.get_session("user_1")
    session.is_authenticated = True

    # 1. Draft BUY order
    cmd_buy = parse_telegram_message("/buy PCIL 10 640.0", chat_id="100", user_id="user_1")
    resp_buy = await bot.process_command(cmd_buy)
    assert "REVIEW ORDER" in resp_buy
    assert "PCIL" in resp_buy
    token_id = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    # 2. Confirm order
    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", chat_id="100", user_id="user_1")
    resp_confirm = await bot.process_command(cmd_confirm)

    # Must NOT fail with INSUFFICIENT_COLLATERAL
    assert "INSUFFICIENT_COLLATERAL" not in resp_confirm
    assert "ORDER SUBMITTED TO TMS" in resp_confirm
    assert "PCIL" in resp_confirm
    assert "Rs 640.00" in resp_confirm


# ---------------------------------------------------------------------------
# TEST 2: Mock TMS PCIL free quantity = 10 -> SELL PCIL 10 passes RiskEngine
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_sell_with_sufficient_free_qty_passes_risk_engine():
    """
    Mock TMS PCIL free quantity = 10.
    SELL PCIL 10.
    RiskEngine must NOT return INSUFFICIENT_FREE_QUANTITY.
    """
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)

    snapshot = AccountSnapshot(
        available_collateral=50000.0,
        total_collateral=50000.0,
        utilized_collateral=0.0,
        holdings=[
            Holding(symbol="PCIL", total_quantity=10.0, free_quantity=10.0, raw={"wacc": 600.0}),
            Holding(symbol="NBF3", total_quantity=100.0, free_quantity=100.0, raw={"wacc": 10.0}),
        ],
        timestamp=time.time(),
        authenticated=True,
    )
    mock_broker.get_account_snapshot.return_value = snapshot
    mock_broker.get_account.return_value = Account(
        client_id=12345,
        user_id=50660,
        member_code="58",
        collateral=50000.0,
    )
    mock_broker.get_positions.return_value = snapshot.holdings
    mock_broker.place_order.return_value = OrderResult(
        submitted=True,
        exchange_order_id="TMS-SELL-PCIL-202",
        side=Side.SELL,
        symbol="PCIL",
        quantity=10.0,
        price=640.0,
    )
    mock_broker.get_security.return_value = _create_pcil_security()

    risk_cfg = RiskConfig(
        market_open=True,
        enforce_market_hours=False,
        max_daily_loss=100000.0,
        max_order_value=500000.0,
        max_trades_per_day=50,
    )
    risk_engine = RiskEngine(config=risk_cfg)

    price_evt = PriceEvent(
        symbol="PCIL",
        price=640.0,
        timestamp_ns=time.perf_counter_ns(),
    )
    mock_market = MagicMock()
    mock_cache = PriceCache()
    mock_cache.update(price_evt)
    mock_market.cache = mock_cache
    mock_market.latest_price = AsyncMock(return_value=price_evt)

    exec_engine = HotPathExecutionEngine(
        broker=mock_broker,
        risk_engine=risk_engine,
        strategy_engine=StrategyEngine(),
    )

    bot = TelegramControlBot(
        broker=mock_broker,
        risk_engine=risk_engine,
        execution_engine=exec_engine,
        market_provider=mock_market,
        mode=TradingMode.LIVE,
    )
    session = bot.session_manager.get_session("user_1")
    session.is_authenticated = True

    # 1. Draft SELL order
    cmd_sell = parse_telegram_message("/sell PCIL 10 640.0", chat_id="100", user_id="user_1")
    resp_sell = await bot.process_command(cmd_sell)
    assert "REVIEW ORDER" in resp_sell
    assert "PCIL" in resp_sell
    token_id = resp_sell.split("<code>/confirm_order ")[1].split("</code>")[0]

    # 2. Confirm order
    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", chat_id="100", user_id="user_1")
    resp_confirm = await bot.process_command(cmd_confirm)

    # Must NOT fail with INSUFFICIENT_FREE_QUANTITY
    assert "INSUFFICIENT_FREE_QUANTITY" not in resp_confirm
    assert "ORDER SUBMITTED TO TMS" in resp_confirm
    assert "PCIL" in resp_confirm


# ---------------------------------------------------------------------------
# TEST 3: Mock TMS PCIL free quantity = 5 -> SELL PCIL 10 rejected by RiskEngine
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_sell_with_insufficient_free_qty_rejected_by_risk_engine():
    """
    Mock TMS PCIL free quantity = 5.
    SELL PCIL 10.
    RiskEngine MUST reject with INSUFFICIENT_FREE_QUANTITY.
    """
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)

    # Holding reports only 5 free shares of PCIL
    snapshot = AccountSnapshot(
        available_collateral=50000.0,
        total_collateral=50000.0,
        utilized_collateral=0.0,
        holdings=[
            Holding(symbol="PCIL", total_quantity=5.0, free_quantity=5.0, raw={"wacc": 600.0}),
        ],
        timestamp=time.time(),
        authenticated=True,
    )
    mock_broker.get_account_snapshot.return_value = snapshot
    mock_broker.get_account.return_value = Account(
        client_id=12345,
        user_id=50660,
        member_code="58",
        collateral=50000.0,
    )
    mock_broker.get_positions.return_value = snapshot.holdings
    mock_broker.get_security.return_value = _create_pcil_security()

    risk_cfg = RiskConfig(
        market_open=True,
        enforce_market_hours=False,
        max_daily_loss=100000.0,
        max_order_value=500000.0,
        max_trades_per_day=50,
    )
    risk_engine = RiskEngine(config=risk_cfg)

    price_evt = PriceEvent(
        symbol="PCIL",
        price=640.0,
        timestamp_ns=time.perf_counter_ns(),
    )
    mock_market = MagicMock()
    mock_cache = PriceCache()
    mock_cache.update(price_evt)
    mock_market.cache = mock_cache
    mock_market.latest_price = AsyncMock(return_value=price_evt)

    exec_engine = HotPathExecutionEngine(
        broker=mock_broker,
        risk_engine=risk_engine,
        strategy_engine=StrategyEngine(),
    )

    bot = TelegramControlBot(
        broker=mock_broker,
        risk_engine=risk_engine,
        execution_engine=exec_engine,
        market_provider=mock_market,
        mode=TradingMode.LIVE,
    )
    session = bot.session_manager.get_session("user_1")
    session.is_authenticated = True

    # 1. Draft SELL order for 10 shares
    cmd_sell = parse_telegram_message("/sell PCIL 10 640.0", chat_id="100", user_id="user_1")
    resp_sell = await bot.process_command(cmd_sell)
    token_id = resp_sell.split("<code>/confirm_order ")[1].split("</code>")[0]

    # 2. Confirm order
    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", chat_id="100", user_id="user_1")
    resp_confirm = await bot.process_command(cmd_confirm)

    # Must be REJECTED due to INSUFFICIENT_FREE_QUANTITY (Available 5, Requested 10)
    assert "ORDER REJECTED" in resp_confirm
    assert "INSUFFICIENT_FREE_QUANTITY" in resp_confirm
    # Ensure real order was never placed
    mock_broker.place_order.assert_not_called()


# ---------------------------------------------------------------------------
# TEST 4: TMS Account API Unavailable -> LIVE Order Must Reject Safely (Fail-Closed)
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_order_rejects_safely_when_tms_api_unavailable():
    """
    TMS account API is unreachable / raises network exception.
    LIVE order MUST be rejected safely without bypassing RiskEngine (Fail-Closed).
    """
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)
    # Raising network failure on snapshot
    mock_broker.get_account_snapshot.side_effect = BrokerConnectionError("TMS gateway timeout")
    mock_broker.get_account.side_effect = BrokerConnectionError("TMS gateway timeout")
    mock_broker.get_positions.side_effect = BrokerConnectionError("TMS gateway timeout")

    risk_cfg = RiskConfig(
        market_open=True,
        enforce_market_hours=False,
        max_daily_loss=100000.0,
        max_order_value=500000.0,
        max_trades_per_day=50,
    )
    risk_engine = RiskEngine(config=risk_cfg)

    price_evt = PriceEvent(
        symbol="PCIL",
        price=640.0,
        timestamp_ns=time.perf_counter_ns(),
    )
    mock_market = MagicMock()
    mock_cache = PriceCache()
    mock_cache.update(price_evt)
    mock_market.cache = mock_cache
    mock_market.latest_price = AsyncMock(return_value=price_evt)

    bot = TelegramControlBot(
        broker=mock_broker,
        risk_engine=risk_engine,
        market_provider=mock_market,
        mode=TradingMode.LIVE,
    )
    session = bot.session_manager.get_session("user_1")
    session.is_authenticated = True

    # 1. Draft BUY order
    cmd_buy = parse_telegram_message("/buy PCIL 10 640.0", chat_id="100", user_id="user_1")
    resp_buy = await bot.process_command(cmd_buy)
    token_id = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    # 2. Confirm order
    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", chat_id="100", user_id="user_1")
    resp_confirm = await bot.process_command(cmd_confirm)

    # Must reject safely with error message
    assert "RISK VALIDATION FAILED" in resp_confirm or "ORDER REJECTED" in resp_confirm
    assert "TMS gateway timeout" in resp_confirm or "Fail-Closed" in resp_confirm
    mock_broker.place_order.assert_not_called()


# ---------------------------------------------------------------------------
# TEST 5: PAPER Mode Continues Using PaperBroker
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_paper_mode_continues_using_paper_broker():
    """
    PAPER mode continues using PaperBroker and local simulated portfolio.
    Never calls real TMS endpoints or live broker methods.
    """
    paper_broker = PaperBroker(
        account=Account(
            client_id=9999,
            user_id=8888,
            member_code="58",
            collateral=200000.0,
            utilized_collateral=0.0,
        ),
        holdings=[
            Holding(
                symbol="PCIL",
                total_quantity=25.0,
                free_quantity=25.0,
                raw={"wacc": 620.0},
            )
        ],
    )

    risk_cfg = RiskConfig(
        market_open=True,
        enforce_market_hours=False,
        max_daily_loss=100000.0,
        max_order_value=500000.0,
        max_trades_per_day=50,
    )
    risk_engine = RiskEngine(config=risk_cfg)

    price_evt = PriceEvent(
        symbol="PCIL",
        price=640.0,
        timestamp_ns=time.perf_counter_ns(),
    )
    mock_market = MagicMock()
    mock_cache = PriceCache()
    mock_cache.update(price_evt)
    mock_market.cache = mock_cache
    mock_market.latest_price = AsyncMock(return_value=price_evt)

    exec_engine = HotPathExecutionEngine(
        broker=paper_broker,
        risk_engine=risk_engine,
        strategy_engine=StrategyEngine(),
    )

    bot = TelegramControlBot(
        broker=paper_broker,
        risk_engine=risk_engine,
        execution_engine=exec_engine,
        market_provider=mock_market,
        mode=TradingMode.PAPER,
    )

    # 1. Test /portfolio in PAPER mode
    cmd_port = parse_telegram_message("/portfolio", chat_id="100", user_id="user_1")
    resp_port = await bot.process_command(cmd_port)
    assert "PORTFOLIO (PAPER 📝)" in resp_port
    assert "Available Cash:</b> Rs. 200,000.00" in resp_port
    assert "PCIL" in resp_port
    assert "25 shares (Free: 25)" in resp_port

    # 2. Test PAPER BUY
    cmd_buy = parse_telegram_message("/buy PCIL 5 640.0", chat_id="100", user_id="user_1")
    resp_buy = await bot.process_command(cmd_buy)
    token_id = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", chat_id="100", user_id="user_1")
    resp_confirm = await bot.process_command(cmd_confirm)

    assert "PAPER BUY EXECUTED" in resp_confirm
    assert "PCIL" in resp_confirm
    assert "5" in resp_confirm
    assert "PaperBroker" in resp_confirm

    # 3. Test PAPER SELL
    cmd_sell = parse_telegram_message("/sell PCIL 10 645.0", chat_id="100", user_id="user_1")
    resp_sell = await bot.process_command(cmd_sell)
    token_sell_id = resp_sell.split("<code>/confirm_order ")[1].split("</code>")[0]

    cmd_confirm_sell = parse_telegram_message(f"/confirm_order {token_sell_id}", chat_id="100", user_id="user_1")
    resp_confirm_sell = await bot.process_command(cmd_confirm_sell)

    assert "PAPER SELL EXECUTED" in resp_confirm_sell
    assert "PCIL" in resp_confirm
    assert "10" in resp_confirm_sell
    assert "PaperBroker" in resp_confirm
