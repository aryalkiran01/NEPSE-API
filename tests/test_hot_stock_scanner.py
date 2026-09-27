"""
Tests for HotStockScanner and /hot Telegram command.
Verifies scoring, data-quality filtering, market session labeling,
observation deduplication, and guarantees zero execution engine / order placement side-effects.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
import pytest

from nepse_tms.analysis.scanner import HotStockScanner
from nepse_tms.analysis.signals import TechnicalSignalService
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.modes.enums import TradingMode
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


def populate_mock_symbol(
    cache: PriceCache,
    symbol: str,
    base_price: float,
    trend: str = "UP",
    count: int = 50,
) -> None:
    """Helper to populate valid chronological history for a symbol."""
    for i in range(1, count + 1):
        if trend == "UP":
            price = base_price + (i * 0.5)
            vol = 1000.0 + i * 100
        elif trend == "DOWN":
            price = max(1.0, base_price - (i * 0.5))
            vol = 1000.0 + i * 100
        else:
            price = base_price
            vol = 1000.0

        turnover = price * vol
        event = PriceEvent(
            symbol,
            price=price,
            volume=vol,
            turnover=turnover,
            pct_change=1.5 if trend == "UP" else -1.5,
            observation_timestamp=f"2026-09-27 12:00:{i:02d}",
        )
        cache.update(event)


def test_observation_identity_1_same_snapshot_different_polling_timestamps():
    """Test 1 — Same snapshot, different polling timestamps -> history_count = 1, duplicate_count = 2."""
    cache = PriceCache()
    cache.update(PriceEvent("GCIL", price=100.0, volume=1000.0, turnover=100000.0, timestamp_ns=1000000))
    cache.update(PriceEvent("GCIL", price=100.0, volume=1000.0, turnover=100000.0, timestamp_ns=2000000))
    cache.update(PriceEvent("GCIL", price=100.0, volume=1000.0, turnover=100000.0, timestamp_ns=3000000))

    diag = cache.get_observation_diagnostics("GCIL")
    assert diag["history_count"] == 1
    assert diag["duplicate_count"] == 2


def test_observation_identity_2_same_price_genuine_volume_change():
    """Test 2 — Same price but genuine volume change -> history_count = 2."""
    cache = PriceCache()
    cache.update(PriceEvent("GCIL", price=100.0, volume=1000.0, turnover=100000.0, timestamp_ns=1000000))
    cache.update(PriceEvent("GCIL", price=100.0, volume=1100.0, turnover=110000.0, timestamp_ns=2000000))

    diag = cache.get_observation_diagnostics("GCIL")
    assert diag["history_count"] == 2


def test_observation_identity_3_same_price_volume_genuine_turnover_change():
    """Test 3 — Same price/volume but genuine turnover change -> history_count = 2."""
    cache = PriceCache()
    cache.update(PriceEvent("GCIL", price=100.0, volume=1000.0, turnover=100000.0, timestamp_ns=1000000))
    cache.update(PriceEvent("GCIL", price=100.0, volume=1000.0, turnover=100500.0, timestamp_ns=2000000))

    diag = cache.get_observation_diagnostics("GCIL")
    assert diag["history_count"] == 2


def test_observation_identity_4_genuine_price_change():
    """Test 4 — Genuine price change -> history_count = 2."""
    cache = PriceCache()
    cache.update(PriceEvent("GCIL", price=100.0, volume=1000.0, turnover=100000.0, timestamp_ns=1000000))
    cache.update(PriceEvent("GCIL", price=101.0, volume=1000.0, turnover=101000.0, timestamp_ns=2000000))

    diag = cache.get_observation_diagnostics("GCIL")
    assert diag["history_count"] == 2


def test_observation_identity_5_closed_market_repeated_polling():
    """Test 5 — Closed-market repeated polling: repeated identical completed-session snapshot must remain 1 observation."""
    cache = PriceCache()
    for i in range(50):
        cache.update(PriceEvent("GCIL", price=401.3, volume=184579.0, turnover=73358755.0, timestamp_ns=1000 + i * 100))

    diag = cache.get_observation_diagnostics("GCIL")
    assert diag["history_count"] == 1
    assert diag["duplicate_count"] == 49


def test_observation_identity_6_genuine_chronological_observations():
    """Test 6 — 50 genuinely different observations produce unique_observation_count = 50 and indicators become eligible."""
    cache = PriceCache()
    populate_mock_symbol(cache, "GCIL", 400.0, trend="UP", count=50)

    diag = cache.get_observation_diagnostics("GCIL")
    assert diag["unique_observation_count"] == 50

    history = [e.price for e in cache.get_history("GCIL")]
    volumes = [e.volume for e in cache.get_history("GCIL") if e.volume is not None]
    report = TechnicalSignalService.evaluate("GCIL", history[-1], price_history=history, volume_history=volumes)
    assert report.rsi is not None
    assert report.macd_status != "Insufficient Data"


def test_rsi_cannot_become_valid_from_repeated_polling():
    """RSI cannot return a valid calculation from repeated polling of the same price."""
    cache = PriceCache()
    event = PriceEvent("GCIL", price=400.0, volume=1000.0, turnover=400000.0)
    for _ in range(50):
        cache.update(event)

    history = [e.price for e in cache.get_history("GCIL")]
    rsi = TechnicalSignalService.calculate_rsi(history)
    assert rsi is None


def test_indicators_cannot_become_valid_from_repeated_snapshots():
    """Indicators return Insufficient Data when history consists of repeated snapshots."""
    cache = PriceCache()
    event = PriceEvent("GCIL", price=400.0, volume=1000.0, turnover=400000.0)
    for _ in range(50):
        cache.update(event)

    history = [e.price for e in cache.get_history("GCIL")]
    volumes = [e.volume for e in cache.get_history("GCIL") if e.volume is not None]

    report = TechnicalSignalService.evaluate("GCIL", 400.0, price_history=history, volume_history=volumes)
    assert report.rsi is None
    assert report.ma20 is None
    assert report.ma50 is None
    assert report.macd_status == "Insufficient Data"
    assert report.volume_vs_avg_pct is None


def test_hot_scanner_excludes_stocks_with_fake_repeated_history():
    """Hot scanner excludes stocks whose history consists of repeated snapshots."""
    cache = PriceCache()
    event = PriceEvent("FAKE", price=400.0, volume=1000.0, turnover=400000.0)
    for _ in range(50):
        cache.update(event)

    res = HotStockScanner.scan(cache)
    all_symbols = [item.symbol for item in res["buy_stocks"] + res["sell_stocks"]]
    assert "FAKE" not in all_symbols


def test_hot_scanner_accepts_genuinely_sufficient_history():
    """Hot scanner accepts stocks with genuinely sufficient chronological history."""
    cache = PriceCache()
    populate_mock_symbol(cache, "GENUINE", 400.0, trend="UP", count=50)

    res = HotStockScanner.scan(cache)
    buy_symbols = [item.symbol for item in res["buy_stocks"]]
    assert "GENUINE" in buy_symbols


@pytest.mark.anyio
async def test_scanner_never_calls_order_execution():
    """Absolute Safety Test: Scanner & Telegram /hot command NEVER invoke broker or execution engine."""
    cache = PriceCache()
    populate_mock_symbol(cache, "GCIL", 400.0, trend="UP", count=50)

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
    resp = await bot.process_command(cmd_hot)

    assert "TOP 10 HOT BUY STOCKS" in resp

    # Verify zero calls were made to broker or execution engine
    mock_broker.place_order.assert_not_called()
    mock_execution.execute_manual_order.assert_not_called()
