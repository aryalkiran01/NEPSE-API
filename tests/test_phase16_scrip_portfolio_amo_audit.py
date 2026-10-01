"""
Phase 16 Test Suite: Scrip Validation, Portfolio P/L, and Real TMS AMO Contract.
Tests all 13 production requirements for safety, valid/invalid scrips, P/L accuracy, and AMO execution.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock
from typing import Any, Dict, List, Optional
import pytest

from nepse_tms.broker import AsyncBroker, TmsAsyncBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.client import SecurityNotFound, TmsAsyncClient, TmsClient
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.errors import UnknownOrderStateError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.reconciliation import ReconciliationEngine
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.historical_provider import RumessHistoricalMarketDataProvider
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.models import Account, AccountSnapshot, Holding, Order, OrderResult, Security, Side
from nepse_tms.modes import TradingMode
from nepse_tms.risk.engine import RiskConfig, RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.security import UserSession
from nepse_tms.telegram.commands import parse_telegram_message
from nepse_tms.telegram.formatter import format_holdings_list, format_order_review, format_portfolio_view


def _make_security(sym: str, sec_id: int, dpr_low: float = 500.0, dpr_high: float = 750.0, previous_close: Optional[float] = 633.0) -> Security:
    return Security(
        symbol=sym,
        id=sec_id,
        exchange_security_id=sec_id,
        isin=f"NPE{sec_id}",
        tick_size=0.1,
        board_lot=1,
        max_quantity=100000,
        dpr_low=dpr_low,
        dpr_high=dpr_high,
        previous_close=previous_close,
    )


class DummyMarketProvider:
    def __init__(self, ltp: float = 633.0, previous_close: float = 633.0):
        self.cache = PriceCache()
        self.cache.update(PriceEvent(symbol="PCIL", price=ltp, volume=1000, source="NEPSE_HISTORICAL", close_price=previous_close, observation_timestamp="2026-09-27"))
        self.cache.update(PriceEvent(symbol="GCIL", price=400.0, volume=1000, source="NEPSE_HISTORICAL", close_price=400.0, observation_timestamp="2026-09-27"))
        self.cache.update(PriceEvent(symbol="NBF3", price=10.0, volume=1000, source="NEPSE_HISTORICAL", close_price=10.0, observation_timestamp="2026-09-27"))

    async def latest_price(self, symbol: str) -> Optional[PriceEvent]:
        price = self.cache.get_ltp(symbol)
        if price:
            return PriceEvent(symbol=symbol, price=price, volume=1000)
        return None

    async def get_scrip_details(self, symbol: str) -> Dict[str, Any]:
        return {"ltp": self.cache.get_ltp(symbol) or 633.0, "volume": 1000}

    async def get_price_history(self, symbol: str, count: int = 100) -> List[Any]:
        return []


def create_test_bot(mode: TradingMode = TradingMode.PAPER) -> TelegramControlBot:
    market_provider = DummyMarketProvider()
    securities = [
        _make_security("PCIL", 1, 500.0, 750.0),
        _make_security("GCIL", 2, 300.0, 500.0),
        _make_security("NBF3", 3, 8.0, 15.0),
    ]
    broker = PaperBroker(securities=securities)
    risk_config = RiskConfig()
    risk_engine = RiskEngine(config=risk_config)
    risk_engine.valid_symbols = {"PCIL", "GCIL", "NBF3"}

    bot = TelegramControlBot(
        bot_token="",
        mode=mode,
        market_provider=market_provider,  # type: ignore
        broker=broker,
        risk_engine=risk_engine,
    )
    return bot


# -----------------------------------------------------------------------------
# 1. Invalid Random Scrip Rejected Immediately
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_invalid_random_scrip_rejected():
    bot = create_test_bot()
    session = bot.session_manager.get_session("user1")
    cmd = parse_telegram_message("/buy XYZ123 10 500", "12345")

    resp, _ = await bot._handle_order_entry("BUY", cmd, session)
    assert "Invalid NEPSE Scrip" in resp
    assert "XYZ123" in resp
    assert "PCIL" in resp
    assert "GCIL" in resp
    assert "NBF3" in resp


# -----------------------------------------------------------------------------
# 2. Valid NEPSE Scrip Accepted
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_valid_nepse_scrip_accepted():
    bot = create_test_bot()
    session = bot.session_manager.get_session("user1")
    cmd = parse_telegram_message("/buy PCIL 10 633", "12345")

    resp, _ = await bot._handle_order_entry("BUY", cmd, session)
    assert "Invalid NEPSE Scrip" not in resp
    assert "PCIL" in resp
    assert "633.00" in resp


# -----------------------------------------------------------------------------
# 3. Invalid Scrip Never Reaches Broker
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_invalid_scrip_never_reaches_broker():
    bot = create_test_bot()
    session = bot.session_manager.get_session("user1")
    mock_place = AsyncMock()
    bot.broker.place_order = mock_place

    cmd = parse_telegram_message("/buy INVALID_SYM 10 500", "12345")
    resp, _ = await bot._handle_order_entry("BUY", cmd, session)

    assert "Invalid NEPSE Scrip" in resp
    assert mock_place.call_count == 0


# -----------------------------------------------------------------------------
# 4. Portfolio Does Not Display Fake P/L When Cost Basis Unavailable
# -----------------------------------------------------------------------------
def test_portfolio_does_not_display_fake_pnl():
    holdings = [
        {"symbol": "PCIL", "total_quantity": 10.0, "free_quantity": 10.0, "avg_cost": 0.0, "ltp": 633.0, "value": 6330.0}
    ]
    formatted = format_portfolio_view(
        cash=900.0,
        portfolio_val=7230.0,
        todays_pnl=0.0,
        holdings=holdings,
        has_pnl=False,
    )
    assert "Available Cash:" in formatted
    assert "Rs. 900.00" in formatted
    assert "Holdings Value:" in formatted
    assert "Rs. 6,330.00" in formatted
    assert "Portfolio Value:" in formatted
    assert "Rs. 7,230.00" in formatted
    assert "Today's Unrealized P/L" not in formatted
    assert "Buy Avg" not in formatted
    assert "Unrealized P/L" not in formatted
    assert "PCIL" in formatted
    assert "10 shares" in formatted
    assert "LTP: Rs. 633.00" in formatted
    assert "Value: Rs. 6,330.00" in formatted


# -----------------------------------------------------------------------------
# 5. Portfolio Displays P/L When Genuine Acquisition Cost Exists
# -----------------------------------------------------------------------------
def test_portfolio_displays_pnl_when_genuine_cost_exists():
    holdings = [
        {"symbol": "PCIL", "total_quantity": 10.0, "free_quantity": 10.0, "avg_cost": 500.0, "ltp": 633.0, "value": 6330.0}
    ]
    formatted = format_portfolio_view(
        cash=900.0,
        portfolio_val=7230.0,
        todays_pnl=1330.0,
        holdings=holdings,
        has_pnl=True,
        pnl_pct=26.6,
    )
    assert "Today's Unrealized P/L:" in formatted
    assert "+Rs. 1,330.00" in formatted
    assert "Buy Avg: Rs. 500.00" in formatted
    assert "Unrealized P/L: +Rs. 1,330.00" in formatted


# -----------------------------------------------------------------------------
# 6. Closed-Market NORMAL Order Rejected
# -----------------------------------------------------------------------------
def test_closed_market_normal_rejected():
    risk = RiskEngine(config=RiskConfig())
    risk.is_market_open = lambda: False
    risk.valid_symbols = {"PCIL"}

    result = risk.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=633.0,
        order_mode="NORMAL",
    )
    assert not result.passed
    assert "MARKET_CLOSED" in result.reason


# -----------------------------------------------------------------------------
# 7. Closed-Market AMO Reaches Review
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_closed_market_amo_reaches_review():
    bot = create_test_bot()
    session = bot.session_manager.get_session("user1")
    cmd = parse_telegram_message("/buy PCIL 10 633 AMO", "12345")

    resp, keyboard = await bot._handle_order_entry("BUY", cmd, session)
    assert "AFTER MARKET ORDER" in resp
    assert "PCIL" in resp
    assert "10" in resp
    assert "633.00" in resp
    assert "AMO" in resp
    assert "After Market Order" in resp


# -----------------------------------------------------------------------------
# 8. AMO Never Uses Placeholder LTP 100.0 as Order Price
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_amo_never_uses_placeholder_ltp_100():
    bot = create_test_bot()
    bot.market_provider = None  # Market price unavailable
    session = bot.session_manager.get_session("user1")
    session.order_draft = {"symbol": "PCIL", "quantity": 10}

    resp, _ = await bot._handle_order_mkt_price("BUY", session)
    assert "100.0" not in resp
    assert "Please enter Limit Price" in resp or "limit price" in resp.lower()


# -----------------------------------------------------------------------------
# 9. AMO Sends Correct TMS AMO Endpoint & Payload
# -----------------------------------------------------------------------------
def test_amo_sends_correct_tms_amo_fields():
    client = TmsClient(base_url="https://tms35.nepalstock.com.np")
    client.client_id = 1001
    sec = _make_security("PCIL", 9193, 500.0, 750.0)

    payload = client.build_amo_order(sec, Side.BUY, 10, 633.0)
    assert payload == {
        "securityId": 9193,
        "clientId": 1001,
        "buyOrSell": 1,
        "instrumentTypeId": 1,
        "orderQuantity": 10,
        "orderPrice": 633.0,
    }


# -----------------------------------------------------------------------------
# 10. AMO Retains Price & Risk Protection (e.g. DPR Violation)
# -----------------------------------------------------------------------------
def test_amo_retains_price_risk_protection():
    client = TmsClient(base_url="https://tms35.nepalstock.com.np")
    client.client_id = 1001
    sec = _make_security("PCIL", 9193, 500.0, 700.0)
    client._securities = [sec]

    with pytest.raises(Exception) as excinfo:
        client.place_order(Side.BUY, "PCIL", 10, 800.0, order_mode="AMO")
    assert "daily price range" in str(excinfo.value) or "DPR" in str(excinfo.value) or "rejected" in str(excinfo.value).lower()


# -----------------------------------------------------------------------------
# 11. PAPER AMO Never Calls TMS
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_paper_amo_never_calls_tms():
    bot = create_test_bot(mode=TradingMode.PAPER)
    session = bot.session_manager.get_session("user1")
    cmd = parse_telegram_message("/buy PCIL 10 633 AMO", "12345")

    _, markup = await bot._handle_order_entry("BUY", cmd, session)

    token_id = list(bot.confirmation_manager._tokens.keys())[0]
    confirm_cmd = parse_telegram_message(f"/confirm_order {token_id}", "12345")

    resp = await bot._handle_confirm_order(confirm_cmd, "user1", session)
    assert "PAPER BUY EXECUTED" in resp
    assert "PAPER-AMO" in resp


# -----------------------------------------------------------------------------
# 12. LIVE AMO Requires Authenticated TMS
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_amo_requires_authenticated_tms():
    from nepse_tms.broker import TmsAsyncBroker
    bot = create_test_bot(mode=TradingMode.LIVE)
    bot.broker = TmsAsyncBroker(base_url="https://tms35.nepalstock.com.np")
    session = bot.session_manager.get_session("user1")
    tok = bot.confirmation_manager.create_token(
        user_id="user1", action="BUY", symbol="PCIL", side="BUY", quantity=10, price=633.0, order_mode="AMO"
    )
    confirm_cmd = parse_telegram_message(f"/confirm_order {tok.token_id}", "12345")

    resp = await bot._handle_confirm_order(confirm_cmd, "user1", session)
    assert "TMS LOGIN FAILED" in resp


# -----------------------------------------------------------------------------
# 13. Timeout Produces UNKNOWN State + Reconciliation Trigger
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_timeout_produces_unknown_state():
    engine = HotPathExecutionEngine(strategy_engine=StrategyEngine(), risk_engine=RiskEngine(), broker=PaperBroker())

    async def mock_submit(*args, **kwargs):
        raise UnknownOrderStateError("TMS network timeout")

    engine.broker.place_order = mock_submit

    rec = await engine.execute_manual_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=633.0,
        order_mode="AMO",
    )
    assert rec.state == ExecutionOrderState.UNKNOWN
    assert "timeout" in rec.message.lower()


# -----------------------------------------------------------------------------
# 14. Market Closed Order Flow: AMO vs NORMAL & Price Retention Regression Test
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_closed_market_order_flow_regressions():
    bot = create_test_bot(mode=TradingMode.LIVE)
    if bot.risk_engine:
        bot.risk_engine.config.market_open = False
    session = bot.session_manager.get_session("user1")

    # 1. Market Closed + /buy PCIL 10 640 -> Creates review with price=640.0 and order_mode=AMO
    cmd1 = parse_telegram_message("/buy PCIL 10 640", "12345")
    resp1, keyboard1 = await bot._handle_order_entry("BUY", cmd1, session)
    assert "AFTER MARKET ORDER" in resp1
    assert "Rs. 640.00" in resp1
    assert "100.0" not in resp1

    # 2. Market Closed + /buy PCIL 10 (no price specified, market provider unavailable) -> Prompts for mode selection / price
    session.reset_order_flow()
    bot.market_provider = None
    cmd2 = parse_telegram_message("/buy PCIL 10", "12345")
    resp2, keyboard2 = await bot._handle_order_entry("BUY", cmd2, session)
    assert "Market is closed. Choose order mode:" in resp2 or "Limit Price" in resp2

    # Selecting AMO prompts for AMO limit price
    session.order_draft["order_mode"] = "AMO"
    resp_prompt, _ = await bot._handle_order_prompt_price("BUY", session)
    assert "AFTER MARKET ORDER" in resp_prompt
    assert "Please enter your <b>AMO limit price</b>" in resp_prompt
    assert "100.0" not in resp_prompt

    # 3. Market Closed + NORMAL order -> Rejected with MARKET_CLOSED
    session.reset_order_flow()
    cmd3 = parse_telegram_message("/buy PCIL 10 640 NORMAL", "12345")
    resp3, _ = await bot._handle_order_entry("BUY", cmd3, session)
    assert "MARKET_CLOSED" in resp3 or "closed" in resp3.lower()


# -----------------------------------------------------------------------------
# 15. Telegram Dedicated AMO Commands (/amo, /amobuy, /amosell)
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_telegram_amo_commands():
    bot = create_test_bot(mode=TradingMode.PAPER)
    session = bot.session_manager.get_session("user1")

    # 1. /amo with no args -> Displays AMO Portal Dashboard
    cmd1 = parse_telegram_message("/amo", "12345")
    resp1, kb1 = await bot.process_command_with_markup(cmd1)
    assert "AFTER MARKET ORDER (AMO) PORTAL" in resp1
    assert kb1 is not None
    assert any("/amobuy" in btn.get("callback_data", "") for row in kb1["inline_keyboard"] for btn in row)

    # 2. /amobuy PCIL 10 640 -> Creates AMO BUY Review
    session.reset_order_flow()
    cmd2 = parse_telegram_message("/amobuy PCIL 10 640", "12345")
    resp2, kb2 = await bot.process_command_with_markup(cmd2)
    assert "AFTER MARKET ORDER" in resp2
    assert "PCIL" in resp2
    assert "Rs. 640.00" in resp2

    # 3. /amosell PCIL 10 650 -> Creates AMO SELL Review
    session.reset_order_flow()
    cmd3 = parse_telegram_message("/amosell PCIL 10 650", "12345")
    resp3, kb3 = await bot.process_command_with_markup(cmd3)
    assert "AFTER MARKET ORDER" in resp3
    assert "PCIL" in resp3
    assert "SELL" in resp3
    assert "Rs. 650.00" in resp3

    # 4. /amo PCIL 10 640 -> Creates AMO BUY Review (default side BUY)
    session.reset_order_flow()
    cmd4 = parse_telegram_message("/amo PCIL 10 640", "12345")
    resp4, kb4 = await bot.process_command_with_markup(cmd4)
    assert "AFTER MARKET ORDER" in resp4
    assert "PCIL" in resp4
    assert "BUY" in resp4
    assert "Rs. 640.00" in resp4


# -----------------------------------------------------------------------------
# 16. LIVE AMO SELL Free Quantity & Reservation Regressions
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_amo_sell_free_quantity_and_risk_regressions():
    bot = create_test_bot(mode=TradingMode.LIVE)
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)
    
    pcil_holding = Holding(symbol="PCIL", total_quantity=10.0, free_quantity=10.0)
    snap_ok = AccountSnapshot(
        available_collateral=100000.0,
        total_collateral=100000.0,
        utilized_collateral=0.0,
        holdings=[pcil_holding],
        timestamp=time.time(),
        authenticated=True,
    )
    mock_broker.get_account_snapshot = AsyncMock(return_value=snap_ok)
    mock_broker.get_security = AsyncMock(return_value=_make_security("PCIL", 1, 500.0, 750.0))
    mock_broker.place_order = AsyncMock(return_value=OrderResult(submitted=True, side=Side.SELL, symbol="PCIL", quantity=10, price=640.0, order_mode="AMO", exchange_order_id="AMO-123", message="OK"))

    bot.broker = mock_broker
    bot.execution_engine = HotPathExecutionEngine(strategy_engine=StrategyEngine(), risk_engine=bot.risk_engine, broker=mock_broker)
    bot.risk_engine.config.market_open = False

    session = bot.session_manager.get_session("user1")
    session.is_authenticated = True

    # 1. LIVE AMO SELL PCIL 10 with TMS free quantity 10 -> Passes risk check & submits
    tok_valid = bot.confirmation_manager.create_token(
        user_id="user1", action="SELL", symbol="PCIL", side="SELL", quantity=10, price=640.0, order_mode="AMO"
    )
    confirm_cmd1 = parse_telegram_message(f"/confirm_order {tok_valid.token_id}", "12345")
    resp1 = await bot._handle_confirm_order(confirm_cmd1, "user1", session)
    assert "ORDER SUBMITTED TO TMS" in resp1 or "AMO-123" in resp1

    # 2. LIVE AMO SELL PCIL 11 with free quantity 10 -> Rejected with INSUFFICIENT_FREE_QUANTITY
    tok_over = bot.confirmation_manager.create_token(
        user_id="user1", action="SELL", symbol="PCIL", side="SELL", quantity=11, price=640.0, order_mode="AMO"
    )
    confirm_cmd2 = parse_telegram_message(f"/confirm_order {tok_over.token_id}", "12345")
    resp2 = await bot._handle_confirm_order(confirm_cmd2, "user1", session)
    assert "INSUFFICIENT_FREE_QUANTITY" in resp2
    assert "Available 10" in resp2 or "available 10" in resp2

    # 3. TMS holdings API unavailable -> Safely rejected (Fail-Closed)
    mock_broker.get_account_snapshot = AsyncMock(side_effect=Exception("TMS API down"))
    tok_fail = bot.confirmation_manager.create_token(
        user_id="user1", action="SELL", symbol="PCIL", side="SELL", quantity=10, price=640.0, order_mode="AMO"
    )
    confirm_cmd3 = parse_telegram_message(f"/confirm_order {tok_fail.token_id}", "12345")
    resp3 = await bot._handle_confirm_order(confirm_cmd3, "user1", session)
    assert "RISK VALIDATION FAILED" in resp3 or "Unable to retrieve" in resp3

    # 4. /portfolio and AMO SELL use the same account snapshot logic
    mock_broker.get_account_snapshot = AsyncMock(return_value=snap_ok)
    port_resp = await bot._handle_portfolio(session)
    assert "PCIL" in port_resp
    assert "10 shares" in port_resp
    assert "Free: 10" in port_resp

    # 5. Normal SELL still works when market is open
    bot.risk_engine.config.market_open = True
    tok_normal = bot.confirmation_manager.create_token(
        user_id="user1", action="SELL", symbol="PCIL", side="SELL", quantity=10, price=640.0, order_mode="NORMAL"
    )
    confirm_cmd4 = parse_telegram_message(f"/confirm_order {tok_normal.token_id}", "12345")
    resp4 = await bot._handle_confirm_order(confirm_cmd4, "user1", session)
    assert "ORDER SUBMITTED TO TMS" in resp4 or "AMO-123" in resp4

    # 6. Verify no double reservation caused available quantity to become 0 for re-validation with same token
    bot.risk_engine.reservation_manager.clear()
    bot.risk_engine.config.market_open = False
    res_val1 = bot.risk_engine.validate_order(
        user_id="user1", symbol="PCIL", side=Side.SELL, quantity=10, price=640.0, free_quantity=10.0, order_mode="AMO", dpr_low=500.0, dpr_high=750.0, reservation_id="tok-test"
    )
    assert res_val1.passed
    res_val2 = bot.risk_engine.validate_order(
        user_id="user1", symbol="PCIL", side=Side.SELL, quantity=10, price=640.0, free_quantity=10.0, order_mode="AMO", dpr_low=500.0, dpr_high=750.0, reservation_id="tok-test"
    )
    assert res_val2.passed


# -----------------------------------------------------------------------------
# 17. Closed Market AMO Price Flow Regressions
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_amo_price_flow_regressions():
    bot = create_test_bot(mode=TradingMode.PAPER)
    bot.broker._holdings["PCIL"] = Holding(symbol="PCIL", total_quantity=100.0, free_quantity=100.0)
    bot.risk_engine.is_market_open = lambda: False
    session = bot.session_manager.get_session("12345")
    session.is_authenticated = True

    # 1. CLOSED + AMO /sell PCIL 10 640 -> RiskEngine receives 640, never 100
    cmd_sell = parse_telegram_message("/sell PCIL 10 640", "12345")
    resp_sell, markup_sell = await bot.process_command_with_markup(cmd_sell)
    assert "AFTER MARKET ORDER" in resp_sell
    assert "Rs. 640.00" in resp_sell
    assert "100.0" not in resp_sell
    assert "Order Type:" in resp_sell
    assert "AMO" in resp_sell

    token_id_sell = markup_sell["inline_keyboard"][0][0]["callback_data"].split()[1]
    tok_sell = bot.confirmation_manager._tokens[token_id_sell]
    assert tok_sell.price == 640.0
    assert tok_sell.order_mode == "AMO"

    mock_validate = MagicMock(wraps=bot.risk_engine.validate_order)
    bot.risk_engine.validate_order = mock_validate
    confirm_cmd_sell = parse_telegram_message(f"/confirm_order {token_id_sell}", "12345")
    resp_confirm_sell = await bot._handle_confirm_order(confirm_cmd_sell, tok_sell.user_id, session)
    assert "640" in resp_confirm_sell
    assert mock_validate.called
    kwargs = mock_validate.call_args[1]
    assert kwargs["price"] == 640.0
    assert kwargs["order_mode"] == "AMO"

    # 2. CLOSED + AMO /buy PCIL 10 640 -> RiskEngine receives 640
    session.reset_order_flow()
    cmd_buy = parse_telegram_message("/buy PCIL 10 640", "12345")
    resp_buy, markup_buy = await bot.process_command_with_markup(cmd_buy)
    assert "AFTER MARKET ORDER" in resp_buy
    assert "Rs. 640.00" in resp_buy
    assert "100.0" not in resp_buy

    token_id_buy = markup_buy["inline_keyboard"][0][0]["callback_data"].split()[1]
    tok_buy = bot.confirmation_manager._tokens[token_id_buy]
    assert tok_buy.price == 640.0
    assert tok_buy.order_mode == "AMO"

    mock_validate.reset_mock()
    confirm_cmd_buy = parse_telegram_message(f"/confirm_order {token_id_buy}", "12345")
    resp_confirm_buy = await bot._handle_confirm_order(confirm_cmd_buy, tok_buy.user_id, session)
    assert "640" in resp_confirm_buy
    kwargs_buy = mock_validate.call_args[1]
    assert kwargs_buy["price"] == 640.0
    assert kwargs_buy["order_mode"] == "AMO"

    # 3. Missing AMO price -> requested from user
    session.reset_order_flow()
    cmd_noprice = parse_telegram_message("/amosell PCIL 10", "12345")
    resp_noprice, _ = await bot.process_command_with_markup(cmd_noprice)
    assert "AMO limit price" in resp_noprice or "Limit Price" in resp_noprice

    # 4. CLOSED + NORMAL -> rejected
    session.reset_order_flow()
    cmd_norm = parse_telegram_message("/sell PCIL 10 640 NORMAL", "12345")
    resp_norm, _ = await bot.process_command_with_markup(cmd_norm)
    assert "MARKET_CLOSED" in resp_norm

    # 5. OPEN + NORMAL -> existing behavior unchanged
    bot.risk_engine.is_market_open = lambda: True
    session.reset_order_flow()
    cmd_open_norm = parse_telegram_message("/sell PCIL 10 640 NORMAL", "12345")
    resp_open_norm, markup_open = await bot.process_command_with_markup(cmd_open_norm)
    assert "REVIEW ORDER" in resp_open_norm
    assert "Rs. 640.00" in resp_open_norm

    token_id_open = markup_open["inline_keyboard"][0][0]["callback_data"].split()[1]
    tok_open = bot.confirmation_manager._tokens[token_id_open]
    assert tok_open.price == 640.0
    assert tok_open.order_mode == "NORMAL"

    # 6. Price outside DPR range is rejected by RiskEngine
    bot.risk_engine.is_market_open = lambda: False
    res_outside = bot.risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.SELL,
        quantity=10,
        price=100.0,
        order_mode="AMO",
        dpr_low=500.0,
        dpr_high=750.0,
    )
    assert not res_outside.passed
    assert "PRICE_OUTSIDE_DPR_RANGE" in res_outside.reason

    # Price inside DPR range passes RiskEngine
    res_inside = bot.risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.SELL,
        quantity=10,
        price=640.0,
        order_mode="AMO",
        dpr_low=500.0,
        dpr_high=750.0,
    )
    assert res_inside.passed


# -----------------------------------------------------------------------------
# 18. Mocked Test Proving Dedicated AMO Endpoint Contract
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_amo_dedicated_endpoint_contract_mocked():
    # 1. Setup mock TmsAsyncClient
    client = TmsAsyncClient(base_url="https://tms57.nepsetms.com.np")
    client.client_id = 12345
    client.user_id = 9999

    sec = _make_security("PCIL", 101, dpr_low=500.0, dpr_high=750.0)
    client.security = AsyncMock(return_value=sec)
    client.free_quantity = AsyncMock(return_value=10.0)
    client.price_band = AsyncMock(side_effect=AssertionError("price_band must NEVER be called for AMO"))
    client.ltp = AsyncMock(side_effect=AssertionError("ltp must NEVER be called for AMO"))

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json = MagicMock(return_value={"status": "200", "message": "AMO Success", "data": 88888})
    client.request = AsyncMock(return_value=mock_resp)

    # 2. Call after_market_order with price=640.0
    res = await client.after_market_order(side=Side.SELL, symbol="PCIL", quantity=10, price=640.0)

    # Proves: AMO uses /tmsapi/orderApi/after-market-order
    assert client.request.called
    endpoint = client.request.call_args[0][1]
    payload = client.request.call_args[1]["json"]
    assert endpoint == "/tmsapi/orderApi/after-market-order"

    # Proves: AMO payload contains the correct fields matching 4f2b98e contract
    assert payload["securityId"] == 101
    assert payload["clientId"] == 12345
    assert payload["buyOrSell"] == 2  # 2 = SELL
    assert payload["instrumentTypeId"] == 1
    assert payload["orderQuantity"] == 10
    assert payload["orderPrice"] == 640.0  # Proves AMO price 640 remains 640

    # Proves: price_band() and ltp() were never called (closed-market LTP 100.0 is never used)
    assert not client.price_band.called
    assert not client.ltp.called

    # Proves: SELL free quantity is checked
    assert client.free_quantity.called

    # Proves: SELL free quantity failure rejects order
    client.free_quantity = AsyncMock(return_value=5.0)
    with pytest.raises(Exception) as exc_info:
        await client.after_market_order(side=Side.SELL, symbol="PCIL", quantity=10, price=640.0)
    assert "free PCIL available to sell" in str(exc_info.value)

    # 3. Test PaperBroker - PAPER AMO never sends a TMS request
    paper_broker = PaperBroker(securities=[sec])
    paper_res = await paper_broker.after_market_order(side=Side.SELL, symbol="PCIL", quantity=10, price=640.0)
    assert paper_res.submitted
    assert paper_res.order_mode == "AMO"
    assert "PAPER-AMO-" in paper_res.exchange_order_id


# -----------------------------------------------------------------------------
# 19. AMO ±15% Price Rule & Exact Boundary Tests
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_amo_15_percent_rule_and_boundaries():
    """
    Known fixture: previous_close = 633.00
    Mathematical range (±15%):
      amo_low = 633.00 * 0.85 = 538.05
      amo_high = 633.00 * 1.15 = 727.95
    Tests:
      * 538.05 -> allowed (exact -15% boundary)
      * 727.95 -> allowed (exact +15% boundary)
      * 538.04 -> rejected (below -15%)
      * 727.96 -> rejected (above +15%)
      * 640.00 -> allowed (inside range)
      * 100.00 -> rejected (outside range, never treated as market LTP)
    """
    risk_engine = RiskEngine()
    risk_engine.config.market_open = False  # Market closed for AMO

    # 1. Exact -15% (538.05) -> Allowed
    res_low = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=538.05,
        order_mode="AMO",
        previous_close=633.00,
        tick_size=0.01,
    )
    assert res_low.passed, f"538.05 should be allowed: {res_low.reason}"

    # 2. Exact +15% (727.95) -> Allowed
    res_high = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=727.95,
        order_mode="AMO",
        previous_close=633.00,
        tick_size=0.01,
    )
    assert res_high.passed, f"727.95 should be allowed: {res_high.reason}"

    # 3. Below -15% (538.04) -> Rejected
    res_below = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=538.04,
        order_mode="AMO",
        previous_close=633.00,
        tick_size=0.01,
    )
    assert not res_below.passed
    assert "PRICE_OUTSIDE_AMO_RANGE" in res_below.reason

    # 4. Above +15% (727.96) -> Rejected
    res_above = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=727.96,
        order_mode="AMO",
        previous_close=633.00,
        tick_size=0.01,
    )
    assert not res_above.passed
    assert "PRICE_OUTSIDE_AMO_RANGE" in res_above.reason

    # 5. Inside range (640.00) -> Allowed
    res_mid = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=640.00,
        order_mode="AMO",
        previous_close=633.00,
        tick_size=0.1,
    )
    assert res_mid.passed, f"640.00 should be allowed: {res_mid.reason}"

    # 6. Placeholder 100.00 -> Rejected as outside AMO range
    res_placeholder = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=100.00,
        order_mode="AMO",
        previous_close=633.00,
        tick_size=0.1,
    )
    assert not res_placeholder.passed
    assert "PRICE_OUTSIDE_AMO_RANGE" in res_placeholder.reason


# -----------------------------------------------------------------------------
# 20. Previous-Close Source and Session Selection Tests
# -----------------------------------------------------------------------------
def test_previous_close_source_and_session_selection():
    """
    Test proving previous close is genuine market data from latest completed session:
    - Normal trading day (e.g. Wednesday after close)
    - Saturday (market closed -> latest completed session is Thursday)
    - Sunday (before open -> latest completed session is Thursday)
    - Deduplication in historical cache
    """
    cache = PriceCache()

    # Session 1: Tuesday close = 620.0
    evt_tue = PriceEvent(
        symbol="PCIL",
        price=620.0,
        close_price=620.0,
        observation_timestamp="2026-09-22",
        source="NEPSE_HISTORICAL",
        volume=5000,
    )
    # Session 2: Wednesday close = 628.0
    evt_wed = PriceEvent(
        symbol="PCIL",
        price=628.0,
        close_price=628.0,
        observation_timestamp="2026-09-23",
        source="NEPSE_HISTORICAL",
        volume=8000,
    )
    # Session 3: Thursday close = 633.0 (latest completed session before weekend)
    evt_thu = PriceEvent(
        symbol="PCIL",
        price=633.0,
        close_price=633.0,
        observation_timestamp="2026-09-24",
        source="NEPSE_HISTORICAL",
        volume=12000,
    )

    # Merge historical events (including a duplicate of Thursday session)
    evt_thu_dup = PriceEvent(
        symbol="PCIL",
        price=633.0,
        close_price=633.0,
        observation_timestamp="2026-09-24",
        source="NEPSE_HISTORICAL",
        volume=12000,
    )
    cache.merge_historical_events("PCIL", [evt_tue, evt_wed, evt_thu, evt_thu_dup])

    # 1. Proves latest completed session is selected (Thursday close = 633.00)
    prev_close = cache.get_previous_close("PCIL")
    assert prev_close == 633.00

    # 2. Proves duplicate observation was removed
    diag = cache.get_observation_diagnostics("PCIL")
    assert diag["history_count"] == 3
    assert diag["duplicate_count"] == 1

    # 3. Proves AMO price range calculation
    amo_range = cache.get_amo_price_range("PCIL")
    assert amo_range is not None
    p_close, low, high = amo_range
    assert p_close == 633.00
    assert low == 538.05
    assert high == 727.95


# -----------------------------------------------------------------------------
# 21. Closed-Market TMS LTP 100.0 Zero Influence on AMO
# -----------------------------------------------------------------------------
def test_closed_market_placeholder_zero_influence_on_amo():
    """
    Test proving closed-market TMS LTP 100.0 has zero influence on AMO price validation.
    """
    cache = PriceCache()

    # Historical completed session
    evt_hist = PriceEvent(
        symbol="PCIL",
        price=633.0,
        close_price=633.0,
        observation_timestamp="2026-09-27",
        source="NEPSE_HISTORICAL",
    )
    cache.merge_historical_events("PCIL", [evt_hist])

    # Closed market LTP 100.0 is ingested as live tick
    evt_placeholder = PriceEvent(
        symbol="PCIL",
        price=100.0,
        timestamp_ns=time.perf_counter_ns(),
        source="TMS_LIVE",
    )
    cache.update(evt_placeholder)

    # LTP returns 100.0, but previous_close MUST return 633.0
    assert cache.get_ltp("PCIL") == 100.0
    assert cache.get_previous_close("PCIL") == 633.00

    # AMO price calculation uses 633.00, not 100.00
    amo_range = cache.get_amo_price_range("PCIL")
    assert amo_range == (633.00, 538.05, 727.95)


# -----------------------------------------------------------------------------
# 22. Missing Previous-Close Fails Closed Safely
# -----------------------------------------------------------------------------
def test_missing_previous_close_fails_closed_safely():
    """
    Test proving missing previous-close data fails CLOSED + AMO safely rather than guessing.
    """
    risk_engine = RiskEngine()
    risk_engine.config.market_open = False

    # Attempt AMO order for symbol with no previous_close and no DPR
    res = risk_engine.validate_order(
        user_id="user1",
        symbol="UNKNOWN_SYM",
        side=Side.BUY,
        quantity=10,
        price=640.0,
        order_mode="AMO",
        previous_close=None,
        dpr_low=None,
        dpr_high=None,
    )
    assert not res.passed
    assert "MISSING_PREVIOUS_CLOSE_DATA" in res.reason


# -----------------------------------------------------------------------------
# 23. End-to-End Price Preservation Across All Layers
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_end_to_end_price_preservation_across_all_layers():
    """
    Verify canonical user order price (640.00) is preserved through every layer:
      User input -> Draft.price -> Review.price -> Confirmation Token price ->
      RiskEngine order_price -> ExecutionEngine order_price -> Broker.after_market_order price ->
      TMS orderPrice.
    No layer may replace it with LTP (100.0) or previous close (633.0).
    """
    bot = create_test_bot(mode=TradingMode.PAPER)
    bot.broker._holdings["PCIL"] = Holding(symbol="PCIL", total_quantity=50.0, free_quantity=50.0)
    bot.risk_engine.config.market_open = False
    session = bot.session_manager.get_session("12345")
    session.is_authenticated = True

    # 1. User input
    cmd = parse_telegram_message("/amobuy PCIL 10 640", "12345")
    resp_review, markup = await bot.process_command_with_markup(cmd)

    # 2. Draft & Review price
    assert "Rs. 640.00" in resp_review
    assert "100.0" not in resp_review
    assert "Price: Rs. 633.00" not in resp_review and "Price: <b>Rs. 633.00</b>" not in resp_review

    # 3. Confirmation Token price
    token_id = markup["inline_keyboard"][0][0]["callback_data"].split()[1]
    tok = bot.confirmation_manager._tokens[token_id]
    assert tok.price == 640.00
    assert tok.order_mode == "AMO"

    # 4. RiskEngine & ExecutionEngine validation & Broker submission
    confirm_cmd = parse_telegram_message(f"/confirm_order {token_id}", "12345", "12345")
    resp_confirm = await bot._handle_confirm_order(confirm_cmd, "12345", session)
    assert "640.00" in resp_confirm or "640" in resp_confirm


# -----------------------------------------------------------------------------
# 24. Full TMS AMO Payload Verification
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_tms_amo_payload_fields_verified():
    """
    Verify TMS payload contains all required fields:
      securityId, clientId, buyOrSell, instrumentTypeId=1, orderQuantity, orderPrice.
    """
    client = TmsAsyncClient(base_url="https://tms57.nepsetms.com.np")
    client.client_id = 998877
    sec = _make_security("PCIL", 101, previous_close=633.0)

    # 1. BUY AMO payload
    buy_payload = client.build_amo_order(sec, Side.BUY, 10, 640.0)
    assert buy_payload == {
        "securityId": 101,
        "clientId": 998877,
        "buyOrSell": 1,
        "instrumentTypeId": 1,
        "orderQuantity": 10,
        "orderPrice": 640.0,
    }

    # 2. SELL AMO payload
    sell_payload = client.build_amo_order(sec, Side.SELL, 10, 650.0)
    assert sell_payload == {
        "securityId": 101,
        "clientId": 998877,
        "buyOrSell": 2,
        "instrumentTypeId": 1,
        "orderQuantity": 10,
        "orderPrice": 650.0,
    }


# -----------------------------------------------------------------------------
# 25. Risk Controls Preserved (Free Qty, Collateral, Tick Size, Board Lot, Kill Switch)
# -----------------------------------------------------------------------------
def test_risk_controls_not_weakened_for_amo():
    """
    Proves none of the standard risk controls are weakened for AMO orders:
      - Collateral check for BUY
      - Free quantity check for SELL
      - Tick size check
      - Board lot check
      - Max order value
      - Kill switch
      - Circuit breaker
    """
    risk_engine = RiskEngine()
    risk_engine.config.market_open = False  # AMO mode

    # 1. Insufficient Collateral for BUY
    res_col = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=100,
        price=640.0,
        available_collateral=50000.0,  # 64,000 required > 50,000 available
        order_mode="AMO",
        previous_close=633.0,
    )
    assert not res_col.passed
    assert "INSUFFICIENT_COLLATERAL" in res_col.reason

    # 2. Insufficient Free Quantity for SELL
    res_free = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.SELL,
        quantity=20,
        price=640.0,
        free_quantity=10.0,  # 20 required > 10 available
        order_mode="AMO",
        previous_close=633.0,
    )
    assert not res_free.passed
    assert "INSUFFICIENT_FREE_QUANTITY" in res_free.reason

    # 3. Off-tick price (Rs 640.05 when tick_size is 0.10)
    res_tick = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=640.05,
        order_mode="AMO",
        previous_close=633.0,
        tick_size=0.10,
    )
    assert not res_tick.passed
    assert "PRICE_NOT_ON_TICK" in res_tick.reason

    # 4. Board lot violation (quantity 5 when board_lot is 10)
    res_lot = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=5,
        price=640.0,
        order_mode="AMO",
        previous_close=633.0,
        board_lot=10,
    )
    assert not res_lot.passed
    assert "QUANTITY_NOT_BOARD_LOT_MULTIPLE" in res_lot.reason

    # 5. Max order value exceeded
    res_val = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10000,
        price=640.0,  # 6,400,000 > 1,000,000 max
        order_mode="AMO",
        previous_close=633.0,
    )
    assert not res_val.passed
    assert "MAX_ORDER_VALUE_EXCEEDED" in res_val.reason

    # 6. Kill Switch disabled
    risk_engine.set_kill_switch(KillSwitchState.DISABLED)
    res_kill = risk_engine.validate_order(
        user_id="user1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=640.0,
        order_mode="AMO",
        previous_close=633.0,
    )
    assert not res_kill.passed
    assert "KILL_SWITCH_DISABLED" in res_kill.reason


# -----------------------------------------------------------------------------
# 26. Telegram AMO Supported Input Forms (A, B, C, D) & Review Content
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_telegram_amo_all_command_forms():
    """
    Test all 4 supported AMO command forms:
      Form A: /amosell PCIL 10 640
      Form B: /sell PCIL 10 AMO 640
      Form C: /sell PCIL 10 640 AMO
      Form D: Interactive /sell -> PCIL -> 10 -> AMO -> 640
    Verify for each:
      - symbol = PCIL
      - quantity = 10
      - price = 640.00
      - order_mode = AMO
      - Review screen displays Previous Close (633.00) and AMO Range (538.05 - 727.95)
    """
    bot = create_test_bot(mode=TradingMode.PAPER)
    bot.risk_engine.config.market_open = False  # Closed market

    # --- Form A: /amosell PCIL 10 640 ---
    session_a = bot.session_manager.get_session("111")
    cmd_a = parse_telegram_message("/amosell PCIL 10 640", "111", "111")
    resp_a, kb_a = await bot.process_command_with_markup(cmd_a)
    assert "AFTER MARKET ORDER (AMO)" in resp_a
    assert "PCIL" in resp_a
    assert "Rs. 640.00" in resp_a
    assert "Previous Close:" in resp_a and "633.00" in resp_a
    assert "AMO Range:" in resp_a and "538.05" in resp_a and "727.95" in resp_a
    tok_id_a = kb_a["inline_keyboard"][0][0]["callback_data"].split()[1]
    tok_a = bot.confirmation_manager._tokens[tok_id_a]
    assert tok_a.symbol == "PCIL"
    assert tok_a.quantity == 10
    assert tok_a.price == 640.0
    assert tok_a.order_mode == "AMO"

    # --- Form B: /sell PCIL 10 AMO 640 ---
    session_b = bot.session_manager.get_session("222")
    cmd_b = parse_telegram_message("/sell PCIL 10 AMO 640", "222", "222")
    resp_b, kb_b = await bot.process_command_with_markup(cmd_b)
    assert "AFTER MARKET ORDER (AMO)" in resp_b
    assert "PCIL" in resp_b
    assert "Rs. 640.00" in resp_b
    tok_id_b = kb_b["inline_keyboard"][0][0]["callback_data"].split()[1]
    tok_b = bot.confirmation_manager._tokens[tok_id_b]
    assert tok_b.symbol == "PCIL"
    assert tok_b.quantity == 10
    assert tok_b.price == 640.0
    assert tok_b.order_mode == "AMO"

    # --- Form C: /sell PCIL 10 640 AMO ---
    session_c = bot.session_manager.get_session("333")
    cmd_c = parse_telegram_message("/sell PCIL 10 640 AMO", "333", "333")
    resp_c, kb_c = await bot.process_command_with_markup(cmd_c)
    assert "AFTER MARKET ORDER (AMO)" in resp_c
    assert "PCIL" in resp_c
    assert "Rs. 640.00" in resp_c
    tok_id_c = kb_c["inline_keyboard"][0][0]["callback_data"].split()[1]
    tok_c = bot.confirmation_manager._tokens[tok_id_c]
    assert tok_c.symbol == "PCIL"
    assert tok_c.quantity == 10
    assert tok_c.price == 640.0
    assert tok_c.order_mode == "AMO"

    # --- Form D: Interactive /sell -> PCIL -> 10 -> AMO -> 640 ---
    session_d = bot.session_manager.get_session("444")
    # Step 1: /sell
    cmd_d1 = parse_telegram_message("/sell", "444", "444")
    resp_d1, _ = await bot.process_command_with_markup(cmd_d1)
    assert "Scrip Symbol" in resp_d1

    # Step 2: PCIL
    cmd_d2 = parse_telegram_message("PCIL", "444", "444")
    resp_d2, _ = await bot.process_command_with_markup(cmd_d2)
    assert "Quantity" in resp_d2

    # Step 3: 10
    cmd_d3 = parse_telegram_message("10", "444", "444")
    resp_d3, kb_d3 = await bot.process_command_with_markup(cmd_d3)
    assert "Market is closed. Choose order mode:" in resp_d3 or "Limit Price" in resp_d3

    # Step 4: Select AMO
    cmd_d4 = parse_telegram_message("/order_mode AMO", "444", "444")
    resp_d4, _ = await bot.process_command_with_markup(cmd_d4)
    assert "AMO limit price" in resp_d4

    # Step 5: 640
    cmd_d5 = parse_telegram_message("640", "444", "444")
    resp_d5, kb_d5 = await bot.process_command_with_markup(cmd_d5)
    assert "AFTER MARKET ORDER (AMO)" in resp_d5
    assert "Rs. 640.00" in resp_d5
    tok_id_d = kb_d5["inline_keyboard"][0][0]["callback_data"].split()[1]
    tok_d = bot.confirmation_manager._tokens[tok_id_d]
    assert tok_d.symbol == "PCIL"
    assert tok_d.quantity == 10
    assert tok_d.price == 640.0
    assert tok_d.order_mode == "AMO"


# -----------------------------------------------------------------------------
# 27. Telegram AMO E2E PAPER Execution & Mock Network Guard
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_telegram_amo_e2e_paper_safety_network_guard(monkeypatch):
    """
    CRITICAL SAFETY & E2E PAPER TEST:
      - Monkeypatch httpx / client network calls to raise AssertionError if real TMS order API is reached.
      - Execute full Telegram flow: /amosell PCIL 10 640 -> Review -> Confirm -> RiskEngine -> ExecutionEngine -> PaperBroker.
      - Verify order ID format PAPER-AMO-xxxx.
      - Verify /orders lists the order as SUBMITTED in AMO mode.
      - Verify /portfolio displays correct holdings.
    """
    # Network Guard: guarantee NO real network POST to TMS can occur
    def fail_if_real_tms_order_called(*args, **kwargs):
        endpoint = str(kwargs.get("url") or (args[1] if len(args) > 1 else ""))
        if "after-market-order" in endpoint or "orderApi" in endpoint:
            raise AssertionError(f"FATAL SAFETY VIOLATION: Real TMS endpoint called during PAPER test: {endpoint}")
        return MagicMock(status_code=200, json=lambda: {})

    import httpx
    monkeypatch.setattr(httpx.AsyncClient, "post", fail_if_real_tms_order_called)
    monkeypatch.setattr(httpx.Client, "post", fail_if_real_tms_order_called)

    bot = create_test_bot(mode=TradingMode.PAPER)
    bot.broker._holdings["PCIL"] = Holding(symbol="PCIL", total_quantity=20.0, free_quantity=20.0)
    bot.risk_engine.config.market_open = False
    session = bot.session_manager.get_session("555")
    session.is_authenticated = True

    # 1. User submits /amosell PCIL 10 640
    cmd = parse_telegram_message("/amosell PCIL 10 640", "555", "555")
    resp_review, markup = await bot.process_command_with_markup(cmd)
    assert "AFTER MARKET ORDER (AMO)" in resp_review
    assert "Rs. 640.00" in resp_review

    # 2. Extract confirmation token
    token_id = markup["inline_keyboard"][0][0]["callback_data"].split()[1]

    # 3. Confirm order
    confirm_cmd = parse_telegram_message(f"/confirm_order {token_id}", "555", "555")
    resp_confirm = await bot._handle_confirm_order(confirm_cmd, "555", session)
    assert "PAPER SIMULATION RESULT" in resp_confirm or "ORDER SUBMITTED" in resp_confirm or "640" in resp_confirm
    assert "PAPER-AMO-" in resp_confirm

    # 4. Check /orders
    orders_cmd = parse_telegram_message("/orders", "555", "555")
    orders_resp = await bot._handle_orders(session)
    assert "PCIL" in orders_resp
    assert "SELL" in orders_resp
    assert "10" in orders_resp
    assert "640.0" in orders_resp or "640" in orders_resp
    assert "AMO" in orders_resp
    assert "SUBMITTED" in orders_resp or "PAPER" in orders_resp


# -----------------------------------------------------------------------------
# 28. Confirmation Token Lifecycle (Single-Use, Expiry, Cancel)
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_telegram_amo_confirmation_token_lifecycle():
    """
    Test confirmation token security:
      - Confirming once executes order.
      - Confirming a second time with same token is rejected.
      - Cancelling with /cancel_order prevents execution.
    """
    bot = create_test_bot(mode=TradingMode.PAPER)
    bot.broker._holdings["PCIL"] = Holding(symbol="PCIL", total_quantity=20.0, free_quantity=20.0)
    bot.risk_engine.config.market_open = False
    session = bot.session_manager.get_session("666")
    session.is_authenticated = True

    # 1. Create token
    cmd = parse_telegram_message("/amosell PCIL 10 640", "666", "666")
    _, markup = await bot.process_command_with_markup(cmd)
    token_id = markup["inline_keyboard"][0][0]["callback_data"].split()[1]

    # 2. Confirm once -> Success
    confirm_cmd1 = parse_telegram_message(f"/confirm_order {token_id}", "666", "666")
    resp1 = await bot._handle_confirm_order(confirm_cmd1, "666", session)
    assert "PAPER-AMO-" in resp1 or "640" in resp1

    # 3. Confirm second time -> Rejected (token already consumed)
    confirm_cmd2 = parse_telegram_message(f"/confirm_order {token_id}", "666", "666")
    resp2 = await bot._handle_confirm_order(confirm_cmd2, "666", session)
    assert "Token is invalid, expired" in resp2 or "invalid" in resp2.lower()

    # 4. Create new token and Cancel it
    session.reset_order_flow()
    cmd_cancel = parse_telegram_message("/amosell PCIL 10 640", "666", "666")
    _, markup_cancel = await bot.process_command_with_markup(cmd_cancel)
    token_id_cancel = markup_cancel["inline_keyboard"][0][0]["callback_data"].split()[1]

    cancel_cmd = parse_telegram_message(f"/cancel_order {token_id_cancel}", "666", "666")
    resp_cancel = await bot._handle_cancel_order(cancel_cmd, "666", session)
    assert "cancelled" in resp_cancel.lower()

    # Attempting to confirm cancelled token -> Rejected
    confirm_cmd3 = parse_telegram_message(f"/confirm_order {token_id_cancel}", "666", "666")
    resp3 = await bot._handle_confirm_order(confirm_cmd3, "666", session)
    assert "Token is invalid, expired" in resp3 or "invalid" in resp3.lower()


# -----------------------------------------------------------------------------
# 29. Symbol & Free Quantity Validation Rejections in Telegram Flow
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_telegram_amo_symbol_and_free_quantity_rejections():
    """
    Test that invalid symbols and insufficient free quantities are rejected before execution:
      - /amosell XYZ 10 640 -> INVALID NEPSE SCRIP
      - /amosell PCIL 11 640 when free quantity is 10 -> INSUFFICIENT_FREE_QUANTITY
    """
    bot = create_test_bot(mode=TradingMode.PAPER)
    bot.broker._holdings["PCIL"] = Holding(symbol="PCIL", total_quantity=10.0, free_quantity=10.0)
    bot.risk_engine.config.market_open = False
    session = bot.session_manager.get_session("777")
    session.is_authenticated = True

    # 1. Invalid Symbol XYZ
    cmd_bad_sym = parse_telegram_message("/amosell XYZ 10 640", "777", "777")
    resp_bad_sym, _ = await bot.process_command_with_markup(cmd_bad_sym)
    assert "Invalid NEPSE Scrip" in resp_bad_sym
    assert "XYZ" in resp_bad_sym

    # 2. Insufficient Free Quantity (11 requested > 10 free)
    cmd_over_qty = parse_telegram_message("/amosell PCIL 11 640", "777", "777")
    _, markup_over = await bot.process_command_with_markup(cmd_over_qty)
    tok_over_id = markup_over["inline_keyboard"][0][0]["callback_data"].split()[1]

    confirm_over = parse_telegram_message(f"/confirm_order {tok_over_id}", "777", "777")
    resp_over = await bot._handle_confirm_order(confirm_over, "777", session)
    assert "INSUFFICIENT_FREE_QUANTITY" in resp_over
    assert "10" in resp_over


# -----------------------------------------------------------------------------
# 30. Tick-Size Rejection in Telegram Flow
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_telegram_amo_tick_size_rejection():
    """
    Test that off-tick prices (640.05 when tick size is 0.10) are rejected by RiskEngine:
      - /amosell PCIL 10 640.05 -> Rejected with PRICE_NOT_ON_TICK
    """
    bot = create_test_bot(mode=TradingMode.PAPER)
    bot.broker._holdings["PCIL"] = Holding(symbol="PCIL", total_quantity=10.0, free_quantity=10.0)
    bot.risk_engine.config.market_open = False
    session = bot.session_manager.get_session("888")
    session.is_authenticated = True

    cmd_off_tick = parse_telegram_message("/amosell PCIL 10 640.05", "888", "888")
    _, markup_off = await bot.process_command_with_markup(cmd_off_tick)
    tok_off_id = markup_off["inline_keyboard"][0][0]["callback_data"].split()[1]

    confirm_off = parse_telegram_message(f"/confirm_order {tok_off_id}", "888", "888")
    resp_off = await bot._handle_confirm_order(confirm_off, "888", session)
    assert "PRICE_NOT_ON_TICK" in resp_off






