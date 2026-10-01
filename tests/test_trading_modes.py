"""
Unit Tests for Trading Modes (SIMULATION, PAPER, DRY_RUN, LIVE).
"""

from __future__ import annotations

import pytest

from nepse_tms.broker_paper import PaperBroker
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.replay_provider import ReplayMarketDataProvider
from nepse_tms.market.rumess_provider import RumessMarketDataProvider
from nepse_tms.models import Holding, Side
from nepse_tms.modes import DryRunBrokerWrapper, TradingContainer, TradingEnvironmentFactory, TradingMode
from nepse_tms.risk import RiskEngine
from nepse_tms.strategy import StrategyEngine, StrategyState, TargetType, TriggerLeg, TriggerType
from nepse_tms.strategy.models import StrategyConfig


# ---------------------------------------------------------------------
# Mode Instantiation & Architecture Invariant Tests
# ---------------------------------------------------------------------

def test_same_strategy_and_risk_engine_across_all_modes() -> None:
    shared_strategy_engine = StrategyEngine()
    shared_risk_engine = RiskEngine()

    sim_env = TradingEnvironmentFactory.create_environment(
        mode=TradingMode.SIMULATION,
        strategy_engine=shared_strategy_engine,
        risk_engine=shared_risk_engine,
    )
    assert sim_env.strategy_engine is shared_strategy_engine
    assert sim_env.risk_engine is shared_risk_engine
    assert isinstance(sim_env.market_provider, ReplayMarketDataProvider)
    assert isinstance(sim_env.broker, PaperBroker)

    paper_env = TradingEnvironmentFactory.create_environment(
        mode=TradingMode.PAPER,
        strategy_engine=shared_strategy_engine,
        risk_engine=shared_risk_engine,
    )
    assert paper_env.strategy_engine is shared_strategy_engine
    assert paper_env.risk_engine is shared_risk_engine
    assert isinstance(paper_env.market_provider, RumessMarketDataProvider)
    assert isinstance(paper_env.broker, PaperBroker)

    dry_env = TradingEnvironmentFactory.create_environment(
        mode=TradingMode.DRY_RUN,
        tms_broker_id=58,
        strategy_engine=shared_strategy_engine,
        risk_engine=shared_risk_engine,
    )
    assert dry_env.strategy_engine is shared_strategy_engine
    assert dry_env.risk_engine is shared_risk_engine
    assert isinstance(dry_env.broker, DryRunBrokerWrapper)

    live_env = TradingEnvironmentFactory.create_environment(
        mode=TradingMode.LIVE,
        tms_broker_id=58,
        strategy_engine=shared_strategy_engine,
        risk_engine=shared_risk_engine,
    )
    assert live_env.strategy_engine is shared_strategy_engine
    assert live_env.risk_engine is shared_risk_engine
    assert live_env.is_live() is True


# ---------------------------------------------------------------------
# Simulation Mode Execution Test
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_simulation_mode_end_to_end() -> None:
    replay_provider = ReplayMarketDataProvider()
    paper_broker = PaperBroker()

    # Pre-fund paper broker with 100 shares of ABC
    paper_broker._holdings["ABC"] = Holding(symbol="ABC", total_quantity=100.0, free_quantity=100.0)

    strat_engine = StrategyEngine()
    risk_engine = RiskEngine()

    # Register strategy: SELL 100 ABC when price >= 500
    strat_cfg = StrategyConfig(
        strategy_id="STR-SIM",
        symbol="ABC",
        entry_price=450.0,
        total_quantity=100,
        status=StrategyState.ARMED,
        legs=[
            TriggerLeg(
                trigger_type=TriggerType.TAKE_PROFIT,
                target_type=TargetType.EXACT_PRICE,
                side=Side.SELL,
                quantity=100,
                target_value=500.0,
                computed_trigger_price=500.0,
            )
        ],
    )
    strat_engine.register_strategy(strat_cfg)

    env = TradingEnvironmentFactory.create_environment(
        mode=TradingMode.SIMULATION,
        market_provider=replay_provider,
        broker=paper_broker,
        strategy_engine=strat_engine,
        risk_engine=risk_engine,
    )

    # Replay price event meeting target
    event = PriceEvent(symbol="ABC", price=505.0)
    records = await env.execution_engine.on_price_event(event)

    assert len(records) == 1
    assert records[0].state.value == "SUBMITTED"
    assert len(paper_broker._orders) == 1
    assert paper_broker._orders[0].symbol == "ABC"


# ---------------------------------------------------------------------
# Dry Run Mode Safety Test
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_dry_run_mode_validation_without_submission() -> None:
    paper_broker = PaperBroker()
    paper_broker._holdings["NTC"] = Holding(symbol="NTC", total_quantity=200.0, free_quantity=200.0)

    dry_broker = DryRunBrokerWrapper(paper_broker)

    res = await dry_broker.place_order(
        side=Side.SELL,
        symbol="NTC",
        quantity=100,
        price=900.0,
        dry_run=False,  # Wrapper forces dry_run=True regardless
    )

    assert res.submitted is False
    assert res.dry_run is True
    assert "dry-run mode" in res.message or "OK" in res.message
