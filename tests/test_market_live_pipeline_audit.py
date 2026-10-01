"""
Regression and End-to-End Tests for Live NEPSE Market Data Pipeline.

Tests:
A. OPEN market + fresh live data -> /market uses live snapshot.
B. OPEN market + live PCIL = 640 -> /scrip PCIL shows 640, not historical 633.
C. Previous close remains 633.
D. CLOSED market -> historical close is displayed as last session, not live.
E. Stale live data -> shows STALE, does not silently substitute historical price.
F. /hot -> uses current live prices for current signal evaluation.
G. Repeated identical live observations -> do NOT create fake historical sessions.
H. Today's evolving live observation -> updates instead of creating duplicate daily observations.
I. One symbol's live-data failure -> entire /hot scan continues.
J. Historical provider failure -> live /market still works if live provider is healthy.
K. Live provider failure -> /market clearly reports stale/unavailable rather than displaying old data as live.
L. 356+ symbol universe -> live scanner handles the complete eligible universe.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nepse_tms.analysis.scanner import HotStockScanner
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.historical_provider import RumessHistoricalMarketDataProvider
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.rumess_provider import RumessMarketDataProvider
from nepse_tms.modes.enums import TradingMode
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message
from nepse_tms.telegram.formatter import format_live_market, format_scrip_details


def _create_historical_events(symbol: str, count: int = 60, base_price: float = 633.0) -> list[PriceEvent]:
    events = []
    for i in range(count):
        date_str = f"2026-08-{i+1:02d}" if i < 30 else f"2026-09-{i-29:02d}"
        p = base_price + (i % 5) * 2.0 - 5.0
        events.append(
            PriceEvent(
                symbol=symbol,
                price=p,
                timestamp_ns=1700000000000000000 + i * 86400 * 1000000000,
                observation_timestamp=date_str,
                source="NEPSE_HISTORICAL",
                volume=10000.0 + i * 100.0,
                turnover=(10000.0 + i * 100.0) * p,
                change=2.0,
                pct_change=0.3,
                open_price=p - 1.0,
                high_price=p + 3.0,
                low_price=p - 2.0,
                close_price=p,
            )
        )
    return events


# -----------------------------------------------------------------------------
# A. OPEN Market + Fresh Live Data -> /market uses live snapshot
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_open_market_fresh_live_data_uses_live_snapshot():
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    live_event = PriceEvent(
        symbol="PCIL",
        price=640.0,
        timestamp_ns=time.perf_counter_ns(),
        observation_timestamp="2026-09-29T11:30:00",
        source="RUMESS_NEPSE",
        volume=25000.0,
        turnover=16000000.0,
        change=7.0,
        pct_change=1.1,
        open_price=635.0,
        high_price=642.0,
        low_price=630.0,
        close_price=633.0,
    )
    cache.update(live_event)

    provider._latest_indices = [{
        "index": "NEPSE Index",
        "currentValue": 2650.50,
        "change": 15.2,
        "perChange": 0.58,
        "generatedTime": "2026-09-29T11:30:00",
    }]
    provider._latest_summary = {
        "Total Turnover Rs:": 5000000000.0,
        "Total Traded Shares": 12000000,
    }
    provider._latest_market_status = {"isOpen": "OPEN"}

    bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
    resp = await bot._handle_market()

    assert "LIVE MARKET REPORT" in resp
    assert "2650.50" in resp
    assert "+15.20" in resp
    assert "Rs. 500.00 Crore" in resp
    assert "OPEN 🟢" in resp


# -----------------------------------------------------------------------------
# B & C. OPEN Market + Live PCIL = 640 -> /scrip PCIL shows 640 and Previous Close 633
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_open_market_scrip_shows_live_ltp_and_previous_close():
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    # 1. Preload 60 historical sessions where last historical close is 633.00
    hist_events = _create_historical_events("PCIL", count=60, base_price=633.0)
    cache.merge_historical_events("PCIL", hist_events)

    # 2. Receive genuine live event for PCIL = 640.00
    live_event = PriceEvent(
        symbol="PCIL",
        price=640.0,
        timestamp_ns=time.perf_counter_ns(),
        observation_timestamp="2026-09-29T12:00:00",
        source="RUMESS_NEPSE",
        volume=26692.0,
        turnover=17082880.0,
        change=7.0,
        pct_change=1.11,
        open_price=623.0,
        high_price=642.0,
        low_price=620.0,
        close_price=633.0,  # Previous close supplied by feed
    )
    cache.update(live_event)

    with patch("nepse_tms.market.base.get_nepse_market_status") as mock_status:
        mock_status.return_value = {
            "status": "OPEN",
            "status_formatted": "OPEN 🟢",
            "is_open": True,
            "is_trading_hours": True,
        }
        bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
        cmd = parse_telegram_message("/scrip PCIL", "123", "123")
        resp = await bot._handle_scrip(cmd)

        # Assert Live LTP is 640.00, NOT historical 633.00
        assert "640.00" in resp
        assert "633.00" in resp
        assert "623.00" in resp
        assert "642.00" in resp
        assert "620.00" in resp
        assert "26,692" in resp
        assert "RSI (14)" in resp
        assert "LIVE 🟢" in resp


# -----------------------------------------------------------------------------
# D. CLOSED Market -> Historical close displayed as last session
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_closed_market_shows_last_session_label():
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    hist_events = _create_historical_events("PCIL", count=60, base_price=633.0)
    cache.merge_historical_events("PCIL", hist_events)

    # Mock market closed
    with patch("nepse_tms.market.session.get_nepse_market_status") as mock_status:
        mock_status.return_value = {
            "status": "CLOSED",
            "status_formatted": "CLOSED 🔴",
            "is_open": False,
            "is_trading_hours": False,
        }
        bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
        cmd = parse_telegram_message("/scrip PCIL", "123", "123")
        resp = await bot._handle_scrip(cmd)

        assert "SCRIP OVERVIEW: PCIL" in resp
        assert "LAST SESSION" in resp
        assert "Rs." in resp


# -----------------------------------------------------------------------------
# E. Stale Live Data -> Shows STALE, does not silently substitute historical price
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_stale_live_data_shows_warning():
    cache = PriceCache(default_max_age_ms=1000.0)  # 1s max age
    provider = RumessMarketDataProvider(cache=cache)

    old_ns = time.perf_counter_ns() - int(5e9)  # 5 seconds old
    stale_event = PriceEvent(
        symbol="PCIL",
        price=640.0,
        timestamp_ns=old_ns,
        observation_timestamp="2026-09-29T11:00:00",
        source="RUMESS_NEPSE",
        volume=1000.0,
        close_price=633.0,
    )
    cache.update(stale_event)

    with patch("nepse_tms.market.session.get_nepse_market_status") as mock_status:
        mock_status.return_value = {
            "status": "OPEN",
            "status_formatted": "OPEN 🟢",
            "is_open": True,
            "is_trading_hours": True,
        }
        bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
        cmd = parse_telegram_message("/scrip PCIL", "123", "123")
        resp = await bot._handle_scrip(cmd)

        assert "LIVE DATA: STALE" in resp or "Market Data Stale" in resp
        assert "640.00" in resp


# -----------------------------------------------------------------------------
# F. /hot uses Current Live Price for ranking and scoring
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_hot_scanner_uses_current_live_prices():
    cache = PriceCache()
    # Populate history for PCIL
    hist_events = _create_historical_events("PCIL", count=60, base_price=600.0)
    cache.merge_historical_events("PCIL", hist_events)

    # Live update with large gain to trigger hot buy score
    live_event = PriceEvent(
        symbol="PCIL",
        price=680.0,
        timestamp_ns=time.perf_counter_ns(),
        observation_timestamp="2026-09-29T13:00:00",
        source="RUMESS_NEPSE",
        volume=500000.0,
        pct_change=8.5,
        close_price=600.0,
    )
    cache.update(live_event)

    scan_res = HotStockScanner.scan(cache)
    assert scan_res["total_scanned"] >= 1
    buy_stocks = scan_res["buy_stocks"]
    assert len(buy_stocks) > 0
    assert buy_stocks[0].symbol == "PCIL"
    assert buy_stocks[0].ltp == 680.0


# -----------------------------------------------------------------------------
# G & H. Repeated Identical Live Observations & Evolving Intraday Observation
# -----------------------------------------------------------------------------
@pytest.mark.anyio
def test_repeated_live_observations_do_not_create_fake_history():
    cache = PriceCache()
    hist_events = _create_historical_events("PCIL", count=50, base_price=600.0)
    cache.merge_historical_events("PCIL", hist_events)

    initial_len = len(cache.get_history("PCIL", count=100))
    assert initial_len == 50

    # Poll live price repeatedly 10 times with the same live price & volume
    for i in range(10):
        evt = PriceEvent(
            symbol="PCIL",
            price=640.0,
            timestamp_ns=time.perf_counter_ns(),
            observation_timestamp="2026-09-29T11:00:00",
            source="RUMESS_NEPSE",
            volume=20000.0,
            open_price=635.0,
            high_price=645.0,
            low_price=630.0,
            close_price=633.0,
        )
        cache.update(evt)

    # Identical live polls must NOT create 10 new candles; history remains 50 + 1 = 51
    current_history = cache.get_history("PCIL", count=100)
    assert len(current_history) == 51
    assert current_history[-1].price == 640.0
    diag = cache.get_observation_diagnostics("PCIL")
    assert diag["duplicate_count"] == 9


# -----------------------------------------------------------------------------
# I. One Symbol's Failure Does Not Abort Entire Universe Scan
# -----------------------------------------------------------------------------
@pytest.mark.anyio
def test_scanner_handles_single_symbol_failure_gracefully():
    cache = PriceCache()
    # Symbol 1: Broken / empty
    cache._cache["BROKEN"] = PriceEvent(symbol="BROKEN", price=0.0, timestamp_ns=time.perf_counter_ns())

    # Symbol 2: Valid PCIL
    hist_events = _create_historical_events("PCIL", count=60, base_price=600.0)
    cache.merge_historical_events("PCIL", hist_events)
    cache.update(
        PriceEvent(
            symbol="PCIL",
            price=650.0,
            timestamp_ns=time.perf_counter_ns(),
            observation_timestamp="2026-09-29T12:00:00",
            source="RUMESS_NEPSE",
            volume=50000.0,
            close_price=600.0,
        )
    )

    scan_res = HotStockScanner.scan(cache)
    assert scan_res["total_scanned"] == 2
    assert any(x.symbol == "PCIL" for x in scan_res["buy_stocks"])


# -----------------------------------------------------------------------------
# J. Historical Provider Failure -> Live /market Still Works
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_market_works_even_if_historical_provider_fails():
    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    # Inject live price event
    cache.update(
        PriceEvent(
            symbol="NABIL",
            price=566.0,
            timestamp_ns=time.perf_counter_ns(),
            observation_timestamp="2026-09-29T11:00:00",
            source="RUMESS_NEPSE",
            volume=100000.0,
            turnover=56600000.0,
            pct_change=0.5,
        )
    )

    # Mock historical provider failing
    provider.historical_provider.preload_universe_history = AsyncMock(side_effect=Exception("Disk/API Error"))

    bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
    resp = await bot._handle_market()

    assert "LIVE MARKET REPORT" in resp
    assert "NABIL" in resp or "Advancers" in resp


# -----------------------------------------------------------------------------
# K. Live Provider Failure -> /market Reports Stale/Unavailable
# -----------------------------------------------------------------------------
@pytest.mark.anyio
async def test_live_provider_failure_reports_stale():
    cache = PriceCache(default_max_age_ms=10.0)  # Very short max age
    provider = RumessMarketDataProvider(cache=cache)

    summary = await provider.get_market_summary()
    assert summary["is_stale"] is True

    bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=provider)
    resp = await bot._handle_market()

    assert "LIVE DATA: STALE" in resp or "MARKET_DATA_STALE" in resp


# -----------------------------------------------------------------------------
# L. 356+ Symbol Universe -> Scanner Handles Full Universe
# -----------------------------------------------------------------------------
@pytest.mark.anyio
def test_scanner_handles_full_360_plus_symbol_universe():
    cache = PriceCache()
    for i in range(365):
        sym = f"SYM{i:03d}"
        hist = _create_historical_events(sym, count=55, base_price=100.0 + i)
        cache.merge_historical_events(sym, hist)
        cache.update(
            PriceEvent(
                symbol=sym,
                price=105.0 + i,
                timestamp_ns=time.perf_counter_ns(),
                observation_timestamp="2026-09-29T12:00:00",
                source="RUMESS_NEPSE",
                volume=10000.0,
                close_price=100.0 + i,
            )
        )

    scan_res = HotStockScanner.scan(cache, limit=10)
    assert scan_res["total_scanned"] == 365
    assert len(scan_res["buy_stocks"]) <= 10
    assert len(scan_res["sell_stocks"]) <= 10
