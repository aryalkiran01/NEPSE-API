"""
Unit tests for the independent market data subsystem.
"""

from __future__ import annotations

import asyncio
import time
from typing import List

import httpx
import pytest

from nepse_tms import TmsAsyncBroker
from nepse_tms.market import (
    MarketDataProvider,
    PriceCache,
    PriceEvent,
    ReplayMarketDataProvider,
    RumessMarketDataProvider,
    TmsMarketDataProvider,
)

BASE = "https://tms35.nepsetms.com.np"


# ------------------------------------------------------------- 1. PriceEvent Tests


def test_price_event_creation_and_age():
    now_ns = time.perf_counter_ns()
    event = PriceEvent(
        symbol="CIT",
        price=1700.0,
        timestamp_ns=now_ns,
        source="TEST",
        sequence=1,
    )

    assert event.symbol == "CIT"
    assert event.price == 1700.0
    assert event.source == "TEST"
    assert event.sequence == 1
    assert event.age_ns >= 0
    assert event.age_ms >= 0.0
    assert event.is_stale(max_age_ms=5000.0) is False


def test_price_event_stale_detection():
    old_ns = time.perf_counter_ns() - int(10 * 1e9)  # 10 seconds ago
    old_event = PriceEvent(
        symbol="CIT",
        price=1700.0,
        timestamp_ns=old_ns,
        source="TEST",
    )

    assert old_event.is_stale(max_age_ms=5000.0) is True


# ------------------------------------------------------------- 2. PriceCache Tests


def test_price_cache_update_and_get():
    cache = PriceCache(default_max_age_ms=5000.0)
    event1 = PriceEvent(symbol="CIT", price=1700.0, sequence=1)
    cache.update(event1)

    cached = cache.get("CIT")
    assert cached is not None
    assert cached.price == 1700.0

    valid = cache.get_valid("CIT")
    assert valid is not None
    assert valid.price == 1700.0


def test_price_cache_out_of_order_dropping():
    cache = PriceCache()
    event_seq2 = PriceEvent(symbol="CIT", price=1700.0, sequence=2)
    event_seq1 = PriceEvent(symbol="CIT", price=1650.0, sequence=1)

    cache.update(event_seq2)
    cache.update(event_seq1)  # Older sequence should be dropped

    assert cache.get("CIT").price == 1700.0


def test_price_cache_stale_data_rejection():
    cache = PriceCache(default_max_age_ms=100.0)
    old_ns = time.perf_counter_ns() - int(500 * 1e6)  # 500 ms ago
    stale_event = PriceEvent(symbol="CIT", price=1700.0, timestamp_ns=old_ns)

    cache.update(stale_event)

    assert cache.get("CIT") is not None
    # get_valid must return None because price is > 100ms old
    assert cache.get_valid("CIT", max_age_ms=100.0) is None
    assert cache.is_stale("CIT", max_age_ms=100.0) is True


# ------------------------------------------------------------- 3. ReplayMarketDataProvider Tests


@pytest.mark.anyio
async def test_replay_provider_stepping_and_subscriptions():
    provider = ReplayMarketDataProvider()
    received_events: List[PriceEvent] = []

    def handler(evt: PriceEvent):
        received_events.append(evt)

    provider.add_handler(handler)
    await provider.subscribe(["CIT", "NABIL"])

    provider.add_event("CIT", 1700.0)
    provider.add_event("NABIL", 500.0)
    provider.add_event("UNSUBSCRIBED_SCRIP", 100.0)

    evt1 = await provider.step()
    evt2 = await provider.step()
    evt3 = await provider.step()

    assert evt1 is not None and evt1.symbol == "CIT"
    assert evt2 is not None and evt2.symbol == "NABIL"
    # UNSUBSCRIBED_SCRIP should be filtered out by step()
    assert evt3 is None

    assert len(received_events) == 2
    assert received_events[0].symbol == "CIT"
    assert received_events[1].symbol == "NABIL"

    latest_cit = await provider.latest_price("CIT")
    assert latest_cit is not None
    assert latest_cit.price == 1700.0


@pytest.mark.anyio
async def test_replay_provider_looping():
    provider = ReplayMarketDataProvider(loop=True)
    provider.add_event("CIT", 1700.0)

    evt1 = await provider.step()
    evt2 = await provider.step()

    assert evt1 is not None and evt1.price == 1700.0
    assert evt2 is not None and evt2.price == 1700.0


# ------------------------------------------------------------- 4. TmsMarketDataProvider Tests


class MockBrokerForMarketData:
    def __init__(self, ltp_val: float = 1750.0):
        self.ltp_val = ltp_val
    async def get_ltp(self, symbol: str) -> float:
        return self.ltp_val


@pytest.mark.anyio
async def test_tms_market_data_provider():
    broker = MockBrokerForMarketData(1750.0)
    provider = TmsMarketDataProvider(broker=broker, poll_interval=0.1)

    received: List[PriceEvent] = []
    provider.add_handler(lambda e: received.append(e))

    await provider.subscribe("CIT")
    await provider.poll_once()

    assert len(received) == 1
    assert received[0].symbol == "CIT"
    assert received[0].price == 1750.0
    assert received[0].source == "TMS"

    health = await provider.health()
    assert health["provider"] == "TmsMarketDataProvider"
    assert health["subscribed_symbols_count"] == 1


# ------------------------------------------------------------- 5. RumessMarketDataProvider Tests


@pytest.mark.anyio
async def test_rumess_market_data_provider_basic():
    provider = RumessMarketDataProvider(poll_interval=0.1)

    mock_items = [
        {"symbol": "CIT", "lastTradedPrice": 1710.0},
        {"symbol": "NABIL", "lastTradedPrice": 510.0},
    ]

    received: List[PriceEvent] = []
    provider.add_handler(lambda e: received.append(e))

    await provider.subscribe(["CIT", "NABIL"])

    from unittest.mock import AsyncMock, patch
    with patch.object(provider, "fetch_live_items", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = mock_items
        await provider.poll_once()

    assert len(received) == 2
    symbols = {e.symbol: e.price for e in received}
    assert symbols["CIT"] == 1710.0
    assert symbols["NABIL"] == 510.0

    await provider.stop()


def test_rumess_provider_init_without_current_event_loop():
    old_policy = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    try:
        asyncio.set_event_loop(None)
        provider = RumessMarketDataProvider()
        assert provider._daemon_lock is None
    finally:
        asyncio.set_event_loop_policy(old_policy)
