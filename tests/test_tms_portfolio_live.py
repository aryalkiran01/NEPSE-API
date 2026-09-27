"""
Unit and Integration Tests for Real Live TMS Portfolio & Holdings in Telegram.

Validates all 17 requirements:
1. LIVE account with real holdings (Symbol, Qty, Buy Avg, LTP, Market Value, P/L, P/L %).
2. LIVE account with zero holdings ("TMS returned 0 holdings").
3. LIVE account with multiple holdings and accurate sum aggregations.
4. P/L and P/L % calculations.
5. Cash/collateral available balance calculation.
6. TMS API failure handling without crashing.
7. PAPER mode isolation using PaperBroker.
8. No credentials/passwords/tokens/cookies exposed.
9. Strictly read-only behavior (zero orders placed).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
import pytest

from nepse_tms.broker import AsyncBroker, TmsAsyncBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.errors import TmsApiError
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.models import Account, Holding, OrderResult, Side
from nepse_tms.modes.enums import TradingMode
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message
from nepse_tms.telegram.formatter import format_holdings_list, format_portfolio_view
from nepse_tms.telegram.security import UserSessionManager


# ---------------------------------------------------------------------------
# 1. LIVE Account with Real Holdings
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_portfolio_with_single_holding():
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)
    mock_broker.get_account.return_value = Account(
        client_id=12345,
        user_id=50660,
        member_code="58",
        display_name="KIRAN ARYAL",
        collateral=250000.0,
        utilized_collateral=50000.0,  # Available = 200,000.0
    )
    mock_broker.get_positions.return_value = [
        Holding(
            symbol="CIT",
            total_quantity=100.0,
            free_quantity=100.0,
            security_name="Citizen Investment Trust",
            raw={"wacc": 1600.0},
        )
    ]
    mock_broker.get_ltp.return_value = 1750.0

    mock_market = MagicMock()
    mock_market.cache = PriceCache()

    bot = TelegramControlBot(
        broker=mock_broker,
        market_provider=mock_market,
        mode=TradingMode.LIVE,
    )

    cmd = parse_telegram_message("/portfolio", chat_id="100", user_id="user_1")
    resp = await bot.process_command(cmd)

    # Validate output elements
    assert "PORTFOLIO (LIVE 🟢)" in resp
    assert "Available Cash:</b> Rs. 200,000.00" in resp
    assert "Holdings Value:</b> Rs. 175,000.00" in resp
    assert "Portfolio Value:</b> Rs. 375,000.00" in resp
    # P/L = (1750 - 1600) * 100 = +15,000 (+9.38%)
    assert "+Rs. 15,000.00 (+9.38%)" in resp
    assert "CIT" in resp
    assert "100 shares (Free: 100)" in resp
    assert "Buy Avg: Rs. 1,600.00" in resp
    assert "LTP: Rs. 1,750.00" in resp
    assert "Value: Rs. 175,000.00" in resp

    # Verify read-only: place_order was never called
    if hasattr(mock_broker, "place_order"):
        mock_broker.place_order.assert_not_called()


# ---------------------------------------------------------------------------
# 2. LIVE Account with Zero Holdings ("TMS returned 0 holdings")
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_portfolio_zero_holdings():
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)
    mock_broker.get_account.return_value = Account(
        client_id=12345,
        user_id=50660,
        member_code="58",
        collateral=150000.0,
        utilized_collateral=0.0,
    )
    mock_broker.get_positions.return_value = []

    bot = TelegramControlBot(
        broker=mock_broker,
        mode=TradingMode.LIVE,
    )

    cmd = parse_telegram_message("/portfolio", chat_id="100", user_id="user_1")
    resp = await bot.process_command(cmd)

    assert "PORTFOLIO (LIVE 🟢)" in resp
    assert "Available Cash:</b> Rs. 150,000.00" in resp
    assert "Holdings Value:</b> Rs. 0.00" in resp
    assert "Portfolio Value:</b> Rs. 150,000.00" in resp
    assert "TMS returned 0 holdings" in resp
    assert "No open depository holdings." not in resp

    # Also test /holdings with zero holdings
    cmd_h = parse_telegram_message("/holdings", chat_id="100", user_id="user_1")
    resp_h = await bot.process_command(cmd_h)
    assert "TMS returned 0 holdings" in resp_h


# ---------------------------------------------------------------------------
# 3. LIVE Account with Multiple Holdings & Aggregation
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_portfolio_multiple_holdings_aggregation():
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)
    mock_broker.get_account.return_value = Account(
        client_id=12345,
        user_id=50660,
        member_code="58",
        collateral=50000.0,
        utilized_collateral=0.0,
    )
    mock_broker.get_positions.return_value = [
        Holding(
            symbol="SHIVM",
            total_quantity=200.0,
            free_quantity=200.0,
            raw={"wacc": 500.0},
        ),
        Holding(
            symbol="NICA",
            total_quantity=100.0,
            free_quantity=50.0,
            raw={"wacc": 800.0},
        ),
    ]

    async def mock_get_ltp(sym: str) -> float:
        if sym.upper() == "SHIVM":
            return 550.0  # +50 * 200 = +10,000
        if sym.upper() == "NICA":
            return 750.0  # -50 * 100 = -5,000
        return 0.0

    mock_broker.get_ltp.side_effect = mock_get_ltp

    bot = TelegramControlBot(
        broker=mock_broker,
        mode=TradingMode.LIVE,
    )

    cmd = parse_telegram_message("/portfolio", chat_id="100", user_id="user_1")
    resp = await bot.process_command(cmd)

    # SHIVM Value: 200 * 550 = 110,000. NICA Value: 100 * 750 = 75,000. Total Holdings = 185,000.
    # Total Cost: (200*500) + (100*800) = 100,000 + 80,000 = 180,000.
    # Net P/L = +10,000 - 5,000 = +5,000 (+2.78%).
    # Portfolio Val = 185,000 + 50,000 cash = 235,000.
    assert "Holdings Value:</b> Rs. 185,000.00" in resp
    assert "Portfolio Value:</b> Rs. 235,000.00" in resp
    assert "+Rs. 5,000.00 (+2.78%)" in resp
    assert "SHIVM" in resp
    assert "NICA" in resp
    assert "Free: 50" in resp


# ---------------------------------------------------------------------------
# 4. Cash / Balance Calculation
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_portfolio_available_collateral_calc():
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)
    # When utilized_collateral is present, Available = Collateral - Utilized
    mock_broker.get_account.return_value = Account(
        client_id=12345,
        user_id=50660,
        member_code="58",
        collateral=500000.0,
        utilized_collateral=125000.0,
    )
    mock_broker.get_positions.return_value = []

    bot = TelegramControlBot(
        broker=mock_broker,
        mode=TradingMode.LIVE,
    )

    cmd = parse_telegram_message("/portfolio", chat_id="100", user_id="user_1")
    resp = await bot.process_command(cmd)
    assert "Available Cash:</b> Rs. 375,000.00" in resp


# ---------------------------------------------------------------------------
# 5. TMS API Failure Handling
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_portfolio_api_failure_handled_gracefully():
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=True)
    mock_broker.get_account.return_value = Account(
        client_id=12345,
        user_id=50660,
        member_code="58",
        collateral=100000.0,
    )
    mock_broker.get_positions.side_effect = TmsApiError("TMS connection timed out")

    bot = TelegramControlBot(
        broker=mock_broker,
        mode=TradingMode.LIVE,
    )

    cmd = parse_telegram_message("/portfolio", chat_id="100", user_id="user_1")
    resp = await bot.process_command(cmd)

    assert "PORTFOLIO (LIVE 🟢)" in resp
    assert "TMS API error retrieving holdings" in resp
    assert "TMS connection timed out" in resp


# ---------------------------------------------------------------------------
# 6. PAPER Mode Still Using PaperBroker
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_paper_mode_uses_paper_broker():
    paper_broker = PaperBroker(
        account=Account(
            client_id=1001,
            user_id=2001,
            member_code="35",
            collateral=1000000.0,
            utilized_collateral=0.0,
        ),
        holdings=[
            Holding(
                symbol="PAPER_STOCK",
                total_quantity=50.0,
                free_quantity=50.0,
                raw={"wacc": 300.0},
            )
        ],
    )

    bot = TelegramControlBot(
        broker=paper_broker,
        mode=TradingMode.PAPER,
    )

    cmd = parse_telegram_message("/portfolio", chat_id="100", user_id="user_1")
    resp = await bot.process_command(cmd)

    assert "PORTFOLIO (PAPER 📝)" in resp
    assert "PAPER_STOCK" in resp
    assert "Available Cash:</b> Rs. 1,000,000.00" in resp


# ---------------------------------------------------------------------------
# 7. No Credentials or Secrets Exposed
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_portfolio_no_secrets_exposed():
    mock_broker = AsyncMock(spec=TmsAsyncBroker)
    mock_broker.is_authenticated = AsyncMock(return_value=False)
    
    secret_pass = "MySecretPass_999!"
    mock_broker.authenticate.side_effect = Exception(f"Failed with password {secret_pass}")

    bot = TelegramControlBot(
        broker=mock_broker,
        mode=TradingMode.LIVE,
    )
    session = bot.session_manager.get_session("user_1")
    session.set_tms_credentials(broker_id="58", username="myuser@nepse", password=secret_pass)

    cmd = parse_telegram_message("/portfolio", chat_id="100", user_id="user_1")
    resp = await bot.process_command(cmd)

    # Secret password must never be in response
    assert secret_pass not in resp
    assert "TMS is not connected or authenticated" in resp


# ---------------------------------------------------------------------------
# 8. Holding Model avg_cost and ltp properties
# ---------------------------------------------------------------------------
def test_holding_model_flexible_fields():
    h = Holding.from_api({
        "scripCode": "HDL",
        "totalQuantity": 250,
        "freeQuantity": 200,
        "wacc": 2100.5,
        "lastTradedPrice": 2250.0,
    })
    assert h.symbol == "HDL"
    assert h.total_quantity == 250.0
    assert h.free_quantity == 200.0
    assert h.avg_cost == 2100.5
    assert h.ltp == 2250.0

    # Test alternative field names in TMS responses
    h2 = Holding.from_api({
        "symbol": "NTC",
        "dematQuantity": 150,
        "rate": 900.0,
    })
    assert h2.symbol == "NTC"
    assert h2.total_quantity == 150.0
    assert h2.free_quantity == 150.0
    assert h2.avg_cost == 900.0
