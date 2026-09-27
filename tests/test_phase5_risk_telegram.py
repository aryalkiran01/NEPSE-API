import pytest
import time
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.rumess_provider import RumessMarketDataProvider
from nepse_tms.models import Side
from nepse_tms.modes import TradingMode
from nepse_tms.risk.engine import RiskEngine, RiskConfig
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg
from nepse_tms.strategy.enums import TargetType, TriggerType
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message

def test_risk_engine_validate_order_buy_sell():
    risk = RiskEngine()
    risk.valid_symbols.add("AHPC")

    t_now = time.perf_counter_ns()
    fresh_event = PriceEvent(symbol="AHPC", price=300.0, timestamp_ns=t_now)

    # 1. Valid BUY order
    res_buy = risk.validate_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.BUY,
        quantity=100,
        price=305.0,
        price_event=fresh_event,
        available_collateral=50000.0,
    )
    assert res_buy.passed is True

    # 2. Insufficient collateral
    res_collateral = risk.validate_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.BUY,
        quantity=1000,
        price=305.0,
        price_event=fresh_event,
        available_collateral=10000.0,
    )
    assert res_collateral.passed is False
    assert "INSUFFICIENT_COLLATERAL" in res_collateral.reason

    # 3. Valid SELL order & reservation
    res_sell = risk.validate_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.SELL,
        quantity=100,
        price=295.0,
        price_event=fresh_event,
        free_quantity=150.0,
    )
    assert res_sell.passed is True

    # 4. Insufficient free quantity after reservation (remaining 50)
    res_sell_exceed = risk.validate_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.SELL,
        quantity=100,
        price=295.0,
        price_event=fresh_event,
        free_quantity=150.0,
    )
    assert res_sell_exceed.passed is False
    assert "INSUFFICIENT_FREE_QUANTITY" in res_sell_exceed.reason


def test_stale_market_data_and_price_band():
    risk = RiskEngine(config=RiskConfig(max_price_age_ms=100.0))

    # Stale price event (1 sec old)
    t_past = time.perf_counter_ns() - 1_000_000_000
    stale_event = PriceEvent(symbol="AHPC", price=300.0, timestamp_ns=t_past)

    res_stale = risk.validate_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.BUY,
        quantity=10,
        price=300.0,
        price_event=stale_event,
    )
    assert res_stale.passed is False
    assert "MARKET_DATA_STALE" in res_stale.reason

    # Price outside circuit band (LTP 300, order price 400 > 10% upper band)
    fresh_event = PriceEvent(symbol="AHPC", price=300.0, timestamp_ns=time.perf_counter_ns())
    res_band = risk.validate_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.BUY,
        quantity=10,
        price=400.0,
        price_event=fresh_event,
    )
    assert res_band.passed is False
    assert "PRICE_OUTSIDE_CIRCUIT_BAND" in res_band.reason


def test_user_isolation_and_quantity_reservation():
    risk = RiskEngine()
    fresh_event = PriceEvent(symbol="AHPC", price=300.0, timestamp_ns=time.perf_counter_ns())

    # User A reserves 300 out of 500 free shares
    res_a = risk.validate_order(
        user_id="user_A",
        symbol="AHPC",
        side=Side.SELL,
        quantity=300,
        price=300.0,
        price_event=fresh_event,
        free_quantity=500.0,
    )
    assert res_a.passed is True

    # User A tries to reserve 300 more -> fails (only 200 free left for User A)
    res_a2 = risk.validate_order(
        user_id="user_A",
        symbol="AHPC",
        side=Side.SELL,
        quantity=300,
        price=300.0,
        price_event=fresh_event,
        free_quantity=500.0,
    )
    assert res_a2.passed is False

    # User B has their own 500 free shares -> User A's reservation does NOT block User B
    res_b = risk.validate_order(
        user_id="user_B",
        symbol="AHPC",
        side=Side.SELL,
        quantity=300,
        price=300.0,
        price_event=fresh_event,
        free_quantity=500.0,
    )
    assert res_b.passed is True


@pytest.mark.anyio
async def test_telegram_order_flow_through_risk_engine():
    risk = RiskEngine()
    provider = RumessMarketDataProvider()
    bot = TelegramControlBot(risk_engine=risk, market_provider=provider, mode=TradingMode.PAPER)

    # 1. Initiate /buy review
    cmd_buy = parse_telegram_message("/buy AHPC 100 300.0", "123", "user_1")
    review_resp = await bot.process_command(cmd_buy)
    assert "REVIEW ORDER" in review_resp
    assert "/confirm_order" in review_resp

    # Extract token id
    token_id = bot.confirmation_manager._tokens.popitem()[1].token_id
    bot.confirmation_manager._tokens[token_id] = bot.confirmation_manager.create_token(
        user_id="user_1", action="BUY", symbol="AHPC", side="BUY", quantity=100, price=300.0
    )

    # Confirm order -> passes Risk Engine
    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", "123", "user_1")
    confirm_resp = await bot.process_command(cmd_confirm)
    assert "PAPER BUY EXECUTED" in confirm_resp or "ORDER SUBMITTED" in confirm_resp

    # Now trip Kill Switch
    risk.set_kill_switch(KillSwitchState.DISABLED)

    # Create new order & confirm -> blocked by Risk Engine
    tok2 = bot.confirmation_manager.create_token(
        user_id="user_1", action="BUY", symbol="AHPC", side="BUY", quantity=100, price=300.0
    )
    cmd_confirm2 = parse_telegram_message(f"/confirm_order {tok2.token_id}", "123", "user_1")
    blocked_resp = await bot.process_command(cmd_confirm2)
    assert "ORDER REJECTED" in blocked_resp or "ORDER BLOCKED BY RISK ENGINE" in blocked_resp
    assert "KILL_SWITCH_DISABLED" in blocked_resp


@pytest.mark.anyio
async def test_kill_and_resume_flow():
    risk = RiskEngine()
    bot = TelegramControlBot(risk_engine=risk)

    # /kill command
    cmd_kill = parse_telegram_message("/kill", "123", "user_1")
    kill_resp = await bot.process_command(cmd_kill)
    assert "GLOBAL KILL SWITCH ACTIVATED" in kill_resp
    assert risk.kill_switch_state == KillSwitchState.DISABLED

    # /resume command
    cmd_resume = parse_telegram_message("/resume", "123", "user_1")
    resume_resp = await bot.process_command(cmd_resume)
    assert "GLOBAL KILL SWITCH RESUMED" in resume_resp
    assert risk.kill_switch_state == KillSwitchState.ENABLED
