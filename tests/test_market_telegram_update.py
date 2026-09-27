import pytest
import time
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.rumess_provider import RumessMarketDataProvider
from nepse_tms.market.tms_provider import TmsMarketDataProvider
from nepse_tms.market.replay_provider import ReplayMarketDataProvider

def test_top_turnover_gainers_losers():
    cache = PriceCache(default_max_age_ms=10000.0)

    # Insert events for NABL, CIT, NIFRA, STC
    t0 = time.time_ns()
    cache.update(PriceEvent(
        symbol="NABL", price=500.0, open_price=480.0, high_price=510.0, low_price=475.0, close_price=480.0,
        volume=1000, turnover=500000.0, change=20.0, pct_change=4.17, timestamp_ns=t0
    ))
    cache.update(PriceEvent(
        symbol="CIT", price=2000.0, open_price=1900.0, high_price=2050.0, low_price=1890.0, close_price=1900.0,
        volume=2000, turnover=4000000.0, change=100.0, pct_change=5.26, timestamp_ns=t0
    ))
    cache.update(PriceEvent(
        symbol="NIFRA", price=200.0, open_price=210.0, high_price=215.0, low_price=195.0, close_price=210.0,
        volume=5000, turnover=1000000.0, change=-10.0, pct_change=-4.76, timestamp_ns=t0
    ))
    cache.update(PriceEvent(
        symbol="STC", price=4000.0, open_price=4200.0, high_price=4200.0, low_price=3900.0, close_price=4200.0,
        volume=500, turnover=2000000.0, change=-200.0, pct_change=-4.76, timestamp_ns=t0
    ))

    # Top turnover
    top_turnover = cache.get_top_turnover(limit=2)
    assert len(top_turnover) == 2
    assert top_turnover[0]["symbol"] == "CIT"
    assert top_turnover[0]["turnover"] == 4000000.0
    assert top_turnover[1]["symbol"] == "STC"

    # Top gainers
    top_gainers = cache.get_top_gainers(limit=2)
    assert len(top_gainers) == 2
    assert top_gainers[0]["symbol"] == "CIT"
    assert top_gainers[0]["pct_change"] == 5.26
    assert top_gainers[1]["symbol"] == "NABL"

    # Top losers
    top_losers = cache.get_top_losers(limit=2)
    assert len(top_losers) == 2
    assert top_losers[0]["pct_change"] <= top_losers[1]["pct_change"]
    assert top_losers[0]["symbol"] in ["NIFRA", "STC"]


def test_scrip_details_and_history():
    cache = PriceCache(history_len=10)
    t0 = time.time_ns()

    # Update 3 ticks for NABL
    for i in range(3):
        cache.update(PriceEvent(
            symbol="NABL", price=500.0 + i * 5, open_price=500.0, high_price=520.0, low_price=495.0, close_price=490.0,
            volume=100 * (i + 1), turnover=50000.0 * (i + 1), change=i * 5, pct_change=i * 1.0, timestamp_ns=t0 + i * 1_000_000
        ))

    details = cache.get_scrip_details("NABL")
    assert details is not None
    assert details["symbol"] == "NABL"
    assert details["ltp"] == 510.0
    assert details["volume"] == 300
    assert details["turnover"] == 150000.0
    assert details["open_price"] == 500.0
    assert details["high_price"] == 520.0
    assert details["low_price"] == 495.0
    assert details["close_price"] == 490.0

    history = cache.get_history("NABL", count=5)
    assert len(history) == 3
    assert history[-1].price == 510.0
    assert history[0].price == 500.0


def test_stale_data_detection():
    cache = PriceCache(default_max_age_ms=100.0)  # 100ms threshold
    t_past = time.perf_counter_ns() - 1_000_000_000  # 1 sec ago

    cache.update(PriceEvent(symbol="NABL", price=500.0, timestamp_ns=t_past))
    
    # Should be stale
    details = cache.get_scrip_details("NABL")
    assert details["is_stale"] is True
    assert details["status"] == "STALE"

    assert cache.is_stale("NABL") is True


@pytest.mark.anyio
async def test_provider_health_recovery():
    provider = RumessMarketDataProvider(poll_interval=1.0)
    
    # Initial state
    health = await provider.health()
    assert health["healthy"] is True
    assert health["consecutive_failures"] == 0

    # Simulate failures
    provider.record_failure()
    provider.record_failure()
    provider.record_failure()
    health_degraded = await provider.health()
    assert health_degraded["healthy"] is False
    assert health_degraded["consecutive_failures"] == 3

    # Recovery
    provider.record_success()
    health_recovered = await provider.health()
    assert health_recovered["healthy"] is True
    assert health_recovered["consecutive_failures"] == 0


@pytest.mark.anyio
async def test_replay_provider_extended():
    provider = ReplayMarketDataProvider(events=[])
    provider.add_event(symbol="AHPC", price=300.0, open_price=290.0, high_price=305.0, low_price=285.0, close_price=290.0, volume=1500, turnover=450000.0)
    
    await provider.step()
    details = await provider.get_scrip_details("AHPC")
    assert details is not None
    assert details["symbol"] == "AHPC"
    assert details["ltp"] == 300.0
    assert details["turnover"] == 450000.0
