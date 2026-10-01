"""
Regression tests for NEPSE Market Data Placeholder Price Normalization & Protection.
Ensures that provider placeholder prices (e.g. 100.0 par value returned when market is closed)
never reach the RiskEngine as live prices, and that the system safely falls back to valid cached
or previous-session prices with appropriate stale/data_quality flags.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from nepse_tms.errors import StalePrice
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.rumess_provider import RumessMarketDataProvider
from nepse_tms.market.validation import is_valid_market_price
from nepse_tms.models import Order, Side
from nepse_tms.modes import TradingMode
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


# -----------------------------------------------------------------------------
# A. PCIL LTP=100 with day range 530.14-717.25 -> Reject 100 -> Use Valid Cache
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_pcil_placeholder_100_rejected_and_uses_cached_price():
    """
    When Rumess returns LTP 100.0 for PCIL (whose valid day/DPR range is 530.14-717.25 and prev close is 623.70),
    the provider must reject 100.0 and fall back to the last valid cached price (e.g. 620.60) marked as stale.
    """
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    # 1. Establish initial valid cached price from previous session / trade
    valid_initial = PriceEvent(
        symbol="PCIL",
        price=620.60,
        timestamp_ns=time.perf_counter_ns() - 100_000_000,
        observation_timestamp="2026-09-29T14:59:00",
        source="RUMESS_NEPSE",
        close_price=623.70,
        open_price=623.00,
        high_price=625.00,
        low_price=612.30,
        dpr_low=530.14,
        dpr_high=717.25,
    )
    cache.update(valid_initial)

    # 2. Provider polls closed-market payload with LTP=100.0 placeholder
    mock_payload = [
        {
            "symbol": "PCIL",
            "lastTradedPrice": 100.0,
            "openPrice": 623.00,
            "highPrice": 625.00,
            "lowPrice": 612.30,
            "previousClose": 623.70,
            "dpr_low": 530.14,
            "dpr_high": 717.25,
            "totalTradeQuantity": 26692,
            "totalTradeValue": 16481547.70,
            "lastUpdatedDateTime": "2026-09-29T15:20:00",
        }
    ]

    with patch.object(provider, "fetch_live_items", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = mock_payload
        await provider.poll_once()

    cached_pcil = cache.get("PCIL")
    assert cached_pcil is not None
    # Must NOT be the placeholder 100.0
    assert cached_pcil.price == 620.60
    assert cached_pcil.price != 100.0
    # Must be marked as stale / cached fallback
    assert cached_pcil.is_stale() is True
    assert cached_pcil.data_quality in ("PREVIOUS_SESSION", "CACHED_FALLBACK")
    assert cached_pcil.price_source == "cache"


# -----------------------------------------------------------------------------
# B. PCIL LTP=600 with range 530.14-717.25 -> Accept as Valid
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_pcil_valid_price_600_accepted():
    """
    When Rumess returns a valid trading price (e.g. 600.00 inside range 530.14-717.25),
    it is accepted as a live valid PriceEvent.
    """
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    mock_payload = [
        {
            "symbol": "PCIL",
            "lastTradedPrice": 600.00,
            "openPrice": 595.00,
            "highPrice": 610.00,
            "lowPrice": 590.00,
            "previousClose": 595.00,
            "dpr_low": 530.14,
            "dpr_high": 717.25,
            "totalTradeQuantity": 15000,
            "totalTradeValue": 9000000.0,
            "lastUpdatedDateTime": "2026-09-29T11:30:00",
        }
    ]

    with patch.object(provider, "fetch_live_items", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = mock_payload
        await provider.poll_once()

    pcil = cache.get("PCIL")
    assert pcil is not None
    assert pcil.price == 600.00
    assert pcil.data_quality == "LIVE"
    assert pcil.price_source == "rumess"
    assert is_valid_market_price(pcil.price, dpr_low=530.14, dpr_high=717.25) is True


# -----------------------------------------------------------------------------
# C. No Cache + Invalid Provider Price -> NO_USABLE_PRICE (no fabricated price)
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_no_cache_and_invalid_provider_price_returns_no_usable_price():
    """
    When cache is completely empty and provider returns an invalid placeholder (100.0 outside range),
    the system must not fabricate a price. get_valid() must return None.
    """
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    mock_payload = [
        {
            "symbol": "PCIL",
            "lastTradedPrice": 100.0,
            "openPrice": 623.00,
            "highPrice": 625.00,
            "lowPrice": 612.30,
            "previousClose": 0.0,  # No previous close either
            "dpr_low": 530.14,
            "dpr_high": 717.25,
        }
    ]

    with patch.object(provider, "fetch_live_items", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = mock_payload
        await provider.poll_once()

    # get_valid must return None (safe fail-closed, no fabricated price)
    valid_evt = cache.get_valid("PCIL")
    assert valid_evt is None

    latest_evt = await provider.latest_price("PCIL")
    assert latest_evt is None


# -----------------------------------------------------------------------------
# D. Market Closed + Provider Returns 100 -> Does NOT trigger automated orders
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_market_closed_placeholder_does_not_trigger_automated_orders():
    """
    When market is closed and provider returns 100.0, the fallback price is marked stale
    and latest_price() returns None so RiskEngine prevents automated order execution.
    """
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    # Establish previous close = 623.70
    cache.update(
        PriceEvent(
            symbol="PCIL",
            price=623.70,
            source="NEPSE_HISTORICAL",
            close_price=623.70,
            data_quality="PREVIOUS_SESSION",
            is_stale_flag=True,
        )
    )

    # Provider poll returns 100.0
    mock_payload = [
        {
            "symbol": "PCIL",
            "lastTradedPrice": 100.0,
            "openPrice": 623.00,
            "highPrice": 625.00,
            "lowPrice": 612.30,
            "previousClose": 623.70,
            "dpr_low": 530.14,
            "dpr_high": 717.25,
        }
    ]
    with patch.object(provider, "fetch_live_items", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = mock_payload
        await provider.poll_once()

    # latest_price() must return None because data is stale/cached
    fresh_price = await provider.latest_price("PCIL", max_age_ms=5000.0)
    assert fresh_price is None

    # RiskEngine validation on stale price event in NORMAL mode fails
    risk = RiskEngine()
    risk.config.market_open = True  # Even if market_open flag was misconfigured
    stale_evt = cache.get("PCIL")
    assert stale_evt is not None
    assert stale_evt.is_stale() is True

    res = risk.validate_order(
        user_id="user-1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=620.0,
        price_event=stale_evt,
        order_mode="NORMAL",
    )
    assert not res.passed
    assert "MARKET_DATA_STALE" in res.reason


# -----------------------------------------------------------------------------
# E. Market Open + Valid Rumess LTP -> Fresh price reaches RiskEngine
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_market_open_valid_price_passes_risk_engine():
    """
    When market is open and Rumess returns valid LTP = 620.0,
    RiskEngine validates the order successfully.
    """
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    mock_payload = [
        {
            "symbol": "PCIL",
            "lastTradedPrice": 620.0,
            "openPrice": 615.0,
            "highPrice": 625.0,
            "lowPrice": 610.0,
            "previousClose": 615.0,
            "dpr_low": 530.14,
            "dpr_high": 717.25,
            "totalTradeQuantity": 5000,
            "totalTradeValue": 3100000.0,
        }
    ]
    with patch.object(provider, "fetch_live_items", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = mock_payload
        await provider.poll_once()

    fresh_evt = await provider.latest_price("PCIL", max_age_ms=5000.0)
    assert fresh_evt is not None
    assert fresh_evt.price == 620.0
    assert fresh_evt.data_quality == "LIVE"

    risk = RiskEngine()
    risk.config.market_open = True

    res = risk.validate_order(
        user_id="user-1",
        symbol="PCIL",
        side=Side.BUY,
        quantity=10,
        price=620.0,
        price_event=fresh_evt,
        order_mode="NORMAL",
        available_collateral=100000.0,
    )
    assert res.passed


# -----------------------------------------------------------------------------
# F. End-to-End Multi-Symbol PAPER Execution (PCIL, NABIL, GCIL)
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_end_to_end_paper_execution_multi_symbols():
    """
    End-to-end test verifying PAPER trading works for PCIL, NABIL, and GCIL:
    1. Rumess provides live prices for PCIL (620.0), NABIL (566.0), GCIL (400.0).
    2. Place orders via TelegramControlBot.
    3. Verify risk validation passes and PAPER execution completes with generated order IDs.
    """
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    mock_live_feed = [
        {
            "symbol": "PCIL",
            "lastTradedPrice": 620.0,
            "openPrice": 623.0,
            "highPrice": 625.0,
            "lowPrice": 612.3,
            "previousClose": 623.7,
            "dpr_low": 530.14,
            "dpr_high": 717.25,
            "totalTradeQuantity": 26692,
            "totalTradeValue": 16481547.7,
            "lastUpdatedDateTime": "2026-09-30T11:30:00",
        },
        {
            "symbol": "NABIL",
            "lastTradedPrice": 566.0,
            "openPrice": 568.0,
            "highPrice": 570.0,
            "lowPrice": 565.0,
            "previousClose": 567.0,
            "dpr_low": 510.0,
            "dpr_high": 624.0,
            "totalTradeQuantity": 124425,
            "totalTradeValue": 70424550.0,
            "lastUpdatedDateTime": "2026-09-30T11:30:00",
        },
        {
            "symbol": "GCIL",
            "lastTradedPrice": 400.0,
            "openPrice": 398.0,
            "highPrice": 402.0,
            "lowPrice": 395.0,
            "previousClose": 400.0,
            "dpr_low": 360.0,
            "dpr_high": 440.0,
            "totalTradeQuantity": 31960,
            "totalTradeValue": 12784000.0,
            "lastUpdatedDateTime": "2026-09-30T11:30:00",
        },
    ]

    with patch.object(provider, "fetch_live_items", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = mock_live_feed
        await provider.poll_once()

    bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
    session = bot.session_manager.get_session("chat-test", "chat-test")

    with patch("nepse_tms.telegram.bot.is_nepse_open", return_value=True):
        # 1. PCIL BUY
        cmd_pcil = parse_telegram_message("/buy PCIL 10 620.0", "chat-test", "chat-test")
        resp_pcil, markup_pcil = await bot.process_command_with_markup(cmd_pcil)
        assert markup_pcil is not None
        token_pcil = markup_pcil["inline_keyboard"][0][0]["callback_data"].split()[1]
        confirm_cmd_pcil = parse_telegram_message(f"/confirm_order {token_pcil}", "chat-test", "chat-test")
        exec_pcil = await bot._handle_confirm_order(confirm_cmd_pcil, "chat-test", session)
        assert "PAPER BUY EXECUTED" in exec_pcil
        assert "PCIL" in exec_pcil
        assert "620.00" in exec_pcil

        # 2. NABIL BUY
        session.reset_order_flow()
        cmd_nabil = parse_telegram_message("/buy NABIL 20 566.0", "chat-test", "chat-test")
        resp_nabil, markup_nabil = await bot.process_command_with_markup(cmd_nabil)
        assert markup_nabil is not None
        token_nabil = markup_nabil["inline_keyboard"][0][0]["callback_data"].split()[1]
        confirm_cmd_nabil = parse_telegram_message(f"/confirm_order {token_nabil}", "chat-test", "chat-test")
        exec_nabil = await bot._handle_confirm_order(confirm_cmd_nabil, "chat-test", session)
        assert "PAPER BUY EXECUTED" in exec_nabil
        assert "NABIL" in exec_nabil
        assert "566.00" in exec_nabil

        # 3. GCIL BUY
        session.reset_order_flow()
        cmd_gcil = parse_telegram_message("/buy GCIL 10 400.0", "chat-test", "chat-test")
        resp_gcil, markup_gcil = await bot.process_command_with_markup(cmd_gcil)
        assert markup_gcil is not None
        token_gcil = markup_gcil["inline_keyboard"][0][0]["callback_data"].split()[1]
        confirm_cmd_gcil = parse_telegram_message(f"/confirm_order {token_gcil}", "chat-test", "chat-test")
        exec_gcil = await bot._handle_confirm_order(confirm_cmd_gcil, "chat-test", session)
        assert "PAPER BUY EXECUTED" in exec_gcil
        assert "GCIL" in exec_gcil
        assert "400.00" in exec_gcil

