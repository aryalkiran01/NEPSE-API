"""
Unit and integration tests for market data benchmark, selection algorithm, and RumessMarketDataProvider normalization.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from nepse_tms.market import (
    PriceCache,
    PriceEvent,
    ReplayMarketDataProvider,
    RumessMarketDataProvider,
)
from nepse_tms.modes import TradingContainer, TradingEnvironmentFactory
from nepse_tms.modes.enums import TradingMode
from tools.benchmark_market_data import (
    CandidateBenchmarkResult,
    select_best_candidate,
)


@pytest.mark.anyio
async def test_rumess_market_data_provider_normalization():
    """Verify RumessMarketDataProvider parses items and emits normalized PriceEvents into PriceCache."""
    provider = RumessMarketDataProvider(poll_interval=0.1)

    mock_items = [
        {
            "symbol": "GCIL",
            "lastTradedPrice": 401.3,
            "totalTradeQuantity": 184579,
            "totalTradeValue": 73358755.8,
            "percentageChange": 7.07,
            "openPrice": 370.1,
            "highPrice": 409.0,
            "lowPrice": 370.0,
            "previousClose": 374.8,
        },
        {
            "symbol": "NABIL",
            "lastTradedPrice": 620.0,
            "totalTradeQuantity": 1000,
            "totalTradeValue": 620000.0,
            "percentageChange": -1.2,
            "openPrice": 625.0,
            "highPrice": 630.0,
            "lowPrice": 615.0,
            "previousClose": 628.0,
        },
    ]

    events_received = []
    provider.add_handler(lambda e: events_received.append(e))

    with patch.object(provider, "fetch_live_items", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = mock_items
        await provider.poll_once()

    assert len(events_received) == 2
    gcil = provider.cache.get("GCIL")
    assert gcil is not None
    assert gcil.price == 401.3
    assert gcil.volume == 184579.0
    assert gcil.turnover == 73358755.8
    assert gcil.pct_change == 7.07
    assert gcil.source == "RUMESS_NEPSE"

    with patch("nepse_tms.market.base.get_nepse_market_status") as mock_status:
        mock_status.return_value = {
            "status": "OPEN",
            "status_formatted": "OPEN 🟢",
            "is_open": True,
            "is_trading_hours": True,
        }
        summary = await provider.get_market_summary()
        assert summary["turnover"] == 73978755.8
        assert summary["volume"] == 185579
        assert summary["advancers"] == 1
        assert summary["decliners"] == 1
        assert summary["is_stale"] is False
        assert summary["market_status"] == "OPEN 🟢"

    await provider.stop()



def test_selection_algorithm_ranks_highest_success_and_speed():
    """Verify deterministic selection algorithm chooses the candidate passing all verification criteria."""
    cand_a = CandidateBenchmarkResult("Candidate A", "nepse_public")
    cand_a.status = "FAILED"
    cand_a.valid_data = False
    cand_a.success_rate = 0.0

    cand_b = CandidateBenchmarkResult("Candidate B", "rumess")
    cand_b.status = "VERIFIED-BUT-MARKET-CLOSED"
    cand_b.valid_data = True
    cand_b.has_ltp = True
    cand_b.success_rate = 100.0
    cand_b.p50_ms = 75.0
    cand_b.symbol_count = 356

    results = [cand_a, cand_b]
    selected, reason = select_best_candidate(results)

    assert selected is not None
    assert selected.candidate_id == "rumess"
    assert "100.0%" in reason


def test_selection_algorithm_fails_safely_when_no_candidate_passes():
    """Verify algorithm returns None if no candidate passes requirements."""
    cand_a = CandidateBenchmarkResult("Candidate A", "nepse_public")
    cand_a.status = "FAILED"
    cand_a.valid_data = False
    cand_a.success_rate = 0.0

    results = [cand_a]
    selected, reason = select_best_candidate(results)

    assert selected is None
    assert "NO VERIFIED PROVIDER SELECTED" in reason


def test_trading_environment_factory_market_data_provider_env(monkeypatch):
    """Verify RumessMarketDataProvider is the default market provider."""
    monkeypatch.delenv("MARKET_DATA_PROVIDER", raising=False)

    container = TradingEnvironmentFactory.create_environment(mode=TradingMode.PAPER)
    assert isinstance(container.market_provider, RumessMarketDataProvider)
