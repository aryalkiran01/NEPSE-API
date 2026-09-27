"""
Tests covering NEPSE market trading session status calculation, indicator data-quality thresholds,
snapshot deduplication, and paper trading execution safety.
"""

from __future__ import annotations

from datetime import datetime
import pytest

from nepse_tms.analysis.signals import TechnicalSignalReport, TechnicalSignalService
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.session import NEPAL_TZ, get_nepse_market_status, is_nepse_open
from nepse_tms.modes import TradingEnvironmentFactory
from nepse_tms.modes.enums import TradingMode
from nepse_tms.risk.engine import RiskConfig, RiskEngine


def test_1_outside_trading_hours_closed():
    """Verify Sunday outside trading hours (or Friday/Saturday) return CLOSED."""
    # Friday 12:00 PM Nepal time
    fri_dt = datetime(2026, 9, 25, 12, 0, 0, tzinfo=NEPAL_TZ)
    status_fri = get_nepse_market_status(fri_dt)
    assert status_fri["status"] == "CLOSED"
    assert status_fri["status_formatted"] == "CLOSED 🔴"
    assert status_fri["is_open"] is False

    # Saturday 12:00 PM Nepal time
    sat_dt = datetime(2026, 9, 26, 12, 0, 0, tzinfo=NEPAL_TZ)
    status_sat = get_nepse_market_status(sat_dt)
    assert status_sat["status"] == "CLOSED"
    assert status_sat["status_formatted"] == "CLOSED 🔴"

    # Sunday 9:00 AM Nepal time (before pre-open)
    sun_early = datetime(2026, 9, 27, 9, 0, 0, tzinfo=NEPAL_TZ)
    status_early = get_nepse_market_status(sun_early)
    assert status_early["status"] == "CLOSED"
    assert status_early["status_formatted"] == "CLOSED 🔴"

    # Sunday 3:30 PM Nepal time (after post-market)
    sun_late = datetime(2026, 9, 27, 15, 30, 0, tzinfo=NEPAL_TZ)
    status_late = get_nepse_market_status(sun_late)
    assert status_late["status"] == "CLOSED"
    assert status_late["status_formatted"] == "CLOSED 🔴"


def test_2_trading_hours_open():
    """Verify trading hours return OPEN, PRE-OPEN, or POST-MARKET correctly."""
    # Sunday 10:35 AM (Pre-Open)
    pre_open_dt = datetime(2026, 9, 27, 10, 35, 0, tzinfo=NEPAL_TZ)
    status_pre = get_nepse_market_status(pre_open_dt)
    assert status_pre["status"] == "PRE-OPEN"
    assert status_pre["status_formatted"] == "PRE-OPEN 🟡"

    # Sunday 11:30 AM (Continuous OPEN)
    open_dt = datetime(2026, 9, 27, 11, 30, 0, tzinfo=NEPAL_TZ)
    status_open = get_nepse_market_status(open_dt)
    assert status_open["status"] == "OPEN"
    assert status_open["status_formatted"] == "OPEN 🟢"
    assert status_open["is_open"] is True

    # Sunday 3:05 PM (Post-Market)
    post_dt = datetime(2026, 9, 27, 15, 5, 0, tzinfo=NEPAL_TZ)
    status_post = get_nepse_market_status(post_dt)
    assert status_post["status"] == "POST-MARKET"
    assert status_post["status_formatted"] == "POST-MARKET 🟡"


def test_3_insufficient_rsi_data():
    """RSI(14) must return None / Insufficient Data if fewer than 15 price observations exist."""
    prices = [100.0] * 10
    rsi = TechnicalSignalService.calculate_rsi(prices, period=14)
    assert rsi is None

    report = TechnicalSignalService.evaluate("GCIL", 400.0, price_history=prices)
    assert report.rsi is None
    formatted = report.to_formatted_str()
    assert "• RSI (14): Insufficient Data" in formatted


def test_4_insufficient_ma20_data():
    """20 MA must return None / Insufficient Data if fewer than 20 observations exist."""
    prices = [100.0] * 15
    ma20 = TechnicalSignalService.calculate_ma(prices, period=20)
    assert ma20 is None

    report = TechnicalSignalService.evaluate("GCIL", 400.0, price_history=prices)
    assert report.ma20 is None
    formatted = report.to_formatted_str()
    assert "• 20 MA: Insufficient Data" in formatted


def test_5_insufficient_ma50_data():
    """50 MA must return None / Insufficient Data if fewer than 50 observations exist."""
    prices = [100.0] * 40
    ma50 = TechnicalSignalService.calculate_ma(prices, period=50)
    assert ma50 is None

    report = TechnicalSignalService.evaluate("GCIL", 400.0, price_history=prices)
    assert report.ma50 is None
    formatted = report.to_formatted_str()
    assert "• 50 MA: Insufficient Data" in formatted


def test_6_insufficient_macd_data():
    """MACD must return Insufficient Data if fewer than 26 price observations exist."""
    prices = [100.0] * 20
    _, _, _, status = TechnicalSignalService.calculate_macd_full(prices)
    assert status == "Insufficient Data"

    report = TechnicalSignalService.evaluate("GCIL", 400.0, price_history=prices)
    assert report.macd_status == "Insufficient Data"
    formatted = report.to_formatted_str()
    assert "• MACD: Insufficient Data" in formatted


def test_7_insufficient_volume_history():
    """Volume vs Avg must return Insufficient Data if fewer than 20 volume observations exist."""
    volumes = [1000.0] * 5
    report = TechnicalSignalService.evaluate("GCIL", 400.0, price_history=[400.0] * 5, volume_history=volumes, volume=1000.0)
    assert report.volume_vs_avg_pct is None
    formatted = report.to_formatted_str()
    assert "• Volume vs Avg: Insufficient Data" in formatted


def test_8_9_10_deduplication_and_chronological_observations():
    """
    Verify repeated identical snapshots do not bloat PriceCache history,
    and chronological sequential observations produce correct indicator values.
    """
    cache = PriceCache()

    # Repeated identical snapshots
    event1 = PriceEvent("GCIL", price=400.0, volume=1000, turnover=400000.0)
    for _ in range(50):
        cache.update(event1)

    # History should contain only 1 observation, not 50!
    history = cache.get_history("GCIL")
    assert len(history) == 1

    # Now feed genuine chronological price changes
    base_price = 400.0
    for i in range(1, 60):
        price = base_price + (i * 0.5)
        volume = 1000 + i * 10
        turnover = price * volume
        cache.update(PriceEvent("GCIL", price=price, volume=volume, turnover=turnover))

    history60 = cache.get_history("GCIL", count=100)
    assert len(history60) == 60

    # With 60 distinct chronological observations, indicators should calculate valid numbers!
    report = TechnicalSignalService.evaluate_from_cache("GCIL", cache)
    assert report.rsi is not None
    assert report.ma20 is not None
    assert report.ma50 is not None
    assert report.macd_status in ("Bullish", "Bearish", "Neutral")
    assert report.volume_vs_avg_pct is not None


@pytest.mark.anyio
async def test_11_paper_execution_unaffected():
    """Verify paper trading execution container remains fully functional."""
    container = TradingEnvironmentFactory.create_environment(mode=TradingMode.PAPER)
    assert container.mode == TradingMode.PAPER

    # Authenticate broker
    account = await container.broker.authenticate("PAPER123", "paperpass")
    assert account is not None
    assert account.user_id is not None


    # Place paper order
    res = await container.broker.place_order("BUY", "GCIL", 10, 400.0)
    assert res.submitted is True
    assert res.exchange_order_id is not None

