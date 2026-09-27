"""
Tests for RumessHistoricalMarketDataProvider, historical series merging into PriceCache,
and historical indicator evaluation in HotStockScanner and Telegram commands.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
import pytest

from nepse_tms.analysis.scanner import HotStockScanner
from nepse_tms.analysis.signals import TechnicalSignalService
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.historical_provider import RumessHistoricalMarketDataProvider
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.rumess_provider import RumessMarketDataProvider
from nepse_tms.modes.enums import TradingMode
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


@pytest.fixture
def mock_raw_history():
    """Generate 50 genuine chronological historical daily records."""
    records = []
    base_price = 300.0
    for i in range(1, 51):
        day_str = f"2026-08-{i:02d}" if i <= 31 else f"2026-09-{(i-31):02d}"
        price = base_price + (i * 0.8)
        records.append({
            "businessDate": day_str,
            "openPrice": price - 1.0,
            "highPrice": price + 2.0,
            "lowPrice": price - 2.0,
            "closePrice": price,
            "lastTradedPrice": price,
            "totalTradedQuantity": 10000 + i * 500,
            "totalTradedValue": price * (10000 + i * 500),
            "previousDayClosePrice": price - 0.8,
            "lastUpdatedTime": f"{day_str} 14:59:59.000000000",
        })
    return records


@pytest.mark.anyio
async def test_historical_provider_loads_and_converts_events(mock_raw_history):
    provider = RumessHistoricalMarketDataProvider()
    events = provider.convert_raw_to_events("GCIL", mock_raw_history)

    assert len(events) == 50
    assert events[0].observation_timestamp == "2026-08-01"
    assert events[-1].observation_timestamp == "2026-09-19"
    # Ensure chronological order (oldest to newest)
    assert events[0].price < events[-1].price


@pytest.mark.anyio
async def test_merge_historical_events_preserves_chronological_order(mock_raw_history):
    """
    If a live observation already exists when historical data loads,
    merging MUST place historical records first in strict chronological order.
    """
    cache = PriceCache()
    provider = RumessHistoricalMarketDataProvider()

    # 1. Simulate live poll event arriving first (from the latest session 2026-09-19)
    live_evt = PriceEvent(
        "GCIL",
        price=340.0,
        volume=35000,
        turnover=11900000.0,
        observation_timestamp="2026-09-19",
        timestamp_ns=20000000,
    )
    cache.update(live_evt)
    assert len(cache.get_history("GCIL")) == 1

    # 2. Merge 50 historical records (2026-08-01 to 2026-09-19)
    events = provider.convert_raw_to_events("GCIL", mock_raw_history)
    cache.merge_historical_events("GCIL", events)

    # 3. Verify history is strictly chronological: index 0 is oldest date, index -1 is newest
    history = cache.get_history("GCIL", count=100)
    assert len(history) == 50
    assert history[0].observation_timestamp == "2026-08-01"
    assert history[-1].observation_timestamp == "2026-09-19"
    assert history[0].price < history[-1].price


@pytest.mark.anyio
async def test_merge_preserves_genuinely_newer_live_observation(mock_raw_history):
    """
    If a live observation has a genuinely newer session date (e.g. 2026-09-20),
    it must be preserved as the newest observation after historical data loads.
    """
    cache = PriceCache()
    provider = RumessHistoricalMarketDataProvider()

    # Merge 50 historical records (up to 2026-09-19)
    events = provider.convert_raw_to_events("GCIL", mock_raw_history)
    cache.merge_historical_events("GCIL", events)

    # New live trade from new session
    new_live = PriceEvent(
        "GCIL",
        price=345.0,
        volume=50000,
        turnover=17250000.0,
        observation_timestamp="2026-09-20",
        timestamp_ns=30000000,
    )
    cache.update(new_live)

    history = cache.get_history("GCIL", count=100)
    assert len(history) == 51
    assert history[-1].observation_timestamp == "2026-09-20"
    assert history[-1].price == 345.0


@pytest.mark.anyio
async def test_scrip_command_calculates_indicators_from_historical_data(mock_raw_history):
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)
    provider.historical_provider.fetch_symbol_raw_history = AsyncMock(return_value=mock_raw_history)

    bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
    cmd = parse_telegram_message("/scrip GCIL", "123", "456")
    res = await bot.process_command(cmd)

    assert "SCRIP OVERVIEW: GCIL" in res
    assert "RSI (14):" in res
    assert "20 MA:" in res
    assert "50 MA:" in res
    assert "Insufficient Historical Data" not in res


@pytest.mark.anyio
async def test_scrip_command_supports_any_universe_symbol(mock_raw_history):
    """Verify /scrip works for any symbol in universe (NABIL, HDL, NTC, CIT)."""
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)
    provider.historical_provider.fetch_symbol_raw_history = AsyncMock(return_value=mock_raw_history)

    bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)

    for sym in ["NABIL", "HDL", "NTC", "CIT"]:
        cmd = parse_telegram_message(f"/scrip {sym}", "123", "456")
        res = await bot.process_command(cmd)
        assert f"SCRIP OVERVIEW: {sym}" in res
        assert "RSI (14):" in res
        assert "20 MA:" in res


@pytest.mark.anyio
async def test_scrip_command_insufficient_history_returns_clear_message():
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)
    provider.historical_provider.fetch_symbol_raw_history = AsyncMock(return_value=[])

    bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
    cmd = parse_telegram_message("/scrip UNKNOWN", "123", "456")
    res = await bot.process_command(cmd)

    assert "SCRIP OVERVIEW: UNKNOWN" in res
    assert "RSI (14): Insufficient Data" in res


@pytest.mark.anyio
async def test_closed_market_hot_command_uses_historical_data(mock_raw_history):
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)
    provider.historical_provider.fetch_multi_symbols_raw_history = AsyncMock(
        return_value={"GCIL": mock_raw_history}
    )

    # Put GCIL in cache
    cache.update(PriceEvent("GCIL", price=339.2, volume=34500, turnover=11702400.0))

    bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
    cmd = parse_telegram_message("/hot", "123", "456")
    res = await bot.process_command(cmd)

    assert "TOP 10 HOT BUY STOCKS" in res
    assert "GCIL" in res


@pytest.mark.anyio
async def test_hot_scanner_never_invokes_order_execution():
    cache = PriceCache()
    mock_broker = AsyncMock()
    mock_execution = AsyncMock()
    mock_provider = MagicMock()
    mock_provider.cache = cache
    mock_provider.ensure_history_loaded = AsyncMock()

    bot = TelegramControlBot(
        mode=TradingMode.PAPER,
        market_provider=mock_provider,
        broker=mock_broker,
        execution_engine=mock_execution,
    )

    cmd_hot = parse_telegram_message("/hot", "123", "456")
    await bot.process_command(cmd_hot)

    mock_broker.place_order.assert_not_called()
    mock_execution.execute_manual_order.assert_not_called()
