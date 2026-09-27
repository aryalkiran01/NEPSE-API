"""
Tests for NepseMarketDataProvider endpoints, error handling, parsing, and market summary.
"""

from __future__ import annotations

import asyncio
import time
from typing import List

import httpx
import pytest

from nepse_tms.market import NepseMarketDataProvider, PriceCache, PriceEvent


@pytest.mark.anyio
async def test_nepse_provider_successful_json_array():
    """Verify parsing when endpoint returns a direct JSON array of scrip items."""
    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "symbol": "NABIL",
                    "lastTradedPrice": 620.0,
                    "totalTradedQuantity": 1000,
                    "totalTradedValue": 620000.0,
                    "change": 10.0,
                    "percentageChange": 1.64,
                    "openPrice": 610.0,
                    "highPrice": 625.0,
                    "lowPrice": 605.0,
                    "closePrice": 610.0,
                },
                {
                    "symbol": "CIT",
                    "lastTradedPrice": 1700.0,
                    "totalTradedQuantity": 500,
                    "totalTradedValue": 850000.0,
                    "change": -20.0,
                    "percentageChange": -1.16,
                },
            ],
            headers={"content-type": "application/json"},
        )

    transport = httpx.MockTransport(mock_handler)
    provider = NepseMarketDataProvider(transport=transport, poll_interval=0.1)

    received: List[PriceEvent] = []
    provider.add_handler(lambda e: received.append(e))

    await provider.poll_once()

    assert len(received) == 2
    nabil = provider.cache.get("NABIL")
    assert nabil is not None
    assert nabil.price == 620.0
    assert nabil.volume == 1000.0
    assert nabil.turnover == 620000.0
    assert nabil.change == 10.0
    assert nabil.pct_change == 1.64

    cit = provider.cache.get("CIT")
    assert cit is not None
    assert cit.price == 1700.0

    summary = await provider.get_market_summary()
    assert summary["turnover"] == 1470000.0
    assert summary["volume"] == 1500
    assert summary["advancers"] == 1
    assert summary["decliners"] == 1
    assert summary["is_stale"] is False
    assert summary["market_status"] == "OPEN 🟢"

    await provider.stop()


@pytest.mark.anyio
async def test_nepse_provider_paginated_content_dict():
    """Verify parsing when endpoint returns a paginated dict with a 'content' key."""
    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "securityName": "GBIME",
                        "closePrice": 250.0,
                        "volume": 2000,
                        "turnover": 500000.0,
                        "pctChange": 0.0,
                    }
                ],
                "totalElements": 1,
            },
            headers={"content-type": "application/json"},
        )

    transport = httpx.MockTransport(mock_handler)
    provider = NepseMarketDataProvider(transport=transport)

    await provider.poll_once()

    gbime = provider.cache.get("GBIME")
    assert gbime is not None
    assert gbime.price == 250.0
    assert gbime.volume == 2000.0

    summary = await provider.get_market_summary()
    assert summary["unchanged"] == 1
    assert summary["advancers"] == 0
    assert summary["decliners"] == 0

    await provider.stop()


@pytest.mark.anyio
async def test_nepse_provider_http_404_handling():
    """Verify HTTP 404 is handled cleanly without producing fake prices or crashing."""
    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="Not Found")

    transport = httpx.MockTransport(mock_handler)
    provider = NepseMarketDataProvider(transport=transport)

    await provider.poll_once()

    assert provider.consecutive_failures == 1
    assert provider.total_errors == 1
    assert len(provider.cache.all_prices()) == 0

    summary = await provider.get_market_summary()
    assert summary["turnover"] == 0.0
    assert summary["volume"] == 0
    assert summary["advancers"] == 0
    assert summary["decliners"] == 0
    assert summary["is_stale"] is True
    assert summary["market_status"] == "CLOSED"

    await provider.stop()


@pytest.mark.anyio
async def test_nepse_provider_http_401_and_fallback_endpoints():
    """Verify fallback endpoints are attempted when primary endpoint returns 401/404."""
    requested_urls: List[str] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        if "today-price?page=0" in str(request.url):
            return httpx.Response(401, text="UNAUTHORIZED ACCESS")
        elif "today-price" in str(request.url):
            return httpx.Response(
                200,
                json=[{"symbol": "AHPC", "lastTradedPrice": 320.0}],
                headers={"content-type": "application/json"},
            )
        return httpx.Response(404, text="Not Found")

    transport = httpx.MockTransport(mock_handler)
    provider = NepseMarketDataProvider(transport=transport)

    await provider.poll_once()

    assert len(requested_urls) >= 2
    ahpc = provider.cache.get("AHPC")
    assert ahpc is not None
    assert ahpc.price == 320.0
    assert provider.consecutive_failures == 0

    await provider.stop()


@pytest.mark.anyio
async def test_nepse_provider_malformed_response():
    """Verify malformed JSON or HTML body does not crash provider."""
    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>500 Internal Error</html>", headers={"content-type": "text/html"})

    transport = httpx.MockTransport(mock_handler)
    provider = NepseMarketDataProvider(transport=transport)

    await provider.poll_once()

    assert provider.consecutive_failures == 1
    assert len(provider.cache.all_prices()) == 0

    await provider.stop()


@pytest.mark.anyio
async def test_nepse_provider_missing_fields_and_invalid_prices():
    """Verify items with missing symbols or invalid <= 0 prices are ignored."""
    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"symbol": "", "lastTradedPrice": 500.0},
                {"symbol": "INVALID1", "lastTradedPrice": 0.0},
                {"symbol": "INVALID2", "lastTradedPrice": -10.0},
                {"symbol": "VALID", "lastTradedPrice": 150.0},
            ],
            headers={"content-type": "application/json"},
        )

    transport = httpx.MockTransport(mock_handler)
    provider = NepseMarketDataProvider(transport=transport)

    await provider.poll_once()

    assert len(provider.cache.all_prices()) == 1
    assert provider.cache.get("VALID") is not None
    assert provider.cache.get("INVALID1") is None

    await provider.stop()


@pytest.mark.anyio
async def test_nepse_provider_top_turnover_gainers_losers():
    """Verify get_top_turnover, get_top_gainers, get_top_losers from cache."""
    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"symbol": "SCRIP_A", "lastTradedPrice": 100.0, "totalTradedValue": 1000000.0, "percentageChange": 5.0},
                {"symbol": "SCRIP_B", "lastTradedPrice": 200.0, "totalTradedValue": 5000000.0, "percentageChange": -3.0},
                {"symbol": "SCRIP_C", "lastTradedPrice": 300.0, "totalTradedValue": 2000000.0, "percentageChange": 10.0},
            ],
            headers={"content-type": "application/json"},
        )

    transport = httpx.MockTransport(mock_handler)
    provider = NepseMarketDataProvider(transport=transport)

    await provider.poll_once()

    top_to = await provider.get_top_turnover(limit=2)
    assert len(top_to) == 2
    assert top_to[0]["symbol"] == "SCRIP_B"
    assert top_to[1]["symbol"] == "SCRIP_C"

    top_gainers = await provider.get_top_gainers(limit=2)
    assert len(top_gainers) == 2
    assert top_gainers[0]["symbol"] == "SCRIP_C"
    assert top_gainers[1]["symbol"] == "SCRIP_A"

    top_losers = await provider.get_top_losers(limit=1)
    assert len(top_losers) == 1
    assert top_losers[0]["symbol"] == "SCRIP_B"

    await provider.stop()
