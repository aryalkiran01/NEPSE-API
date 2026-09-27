"""
Unit tests for Hot-Path Execution Engine Integration using PaperBroker.
"""

from __future__ import annotations

import httpx
import pytest

from nepse_tms.broker_paper import PaperBroker
from nepse_tms.errors import UnknownOrderStateError
from nepse_tms.execution import (
    ExecutionOrderState,
    HotPathExecutionEngine,
)
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Holding, Side
from nepse_tms.risk import RiskEngine
from nepse_tms.strategy import (
    StrategyConfig,
    StrategyEngine,
    TriggerLeg,
    TriggerType,
)


@pytest.fixture
def paper_broker() -> PaperBroker:
    holding = Holding(symbol="CIT", total_quantity=100.0, free_quantity=100.0)
    return PaperBroker(holdings=[holding])


@pytest.fixture
def engines(paper_broker: PaperBroker):
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()
    risk_engine.valid_symbols.add("CIT")
    exec_engine = HotPathExecutionEngine(strategy_engine, risk_engine, paper_broker)
    return strategy_engine, risk_engine, exec_engine, paper_broker


@pytest.mark.anyio
async def test_complete_hot_path_pipeline(engines):
    strategy_engine, risk_engine, exec_engine, broker = engines

    # Set up strategy: BUY target at 500
    leg = TriggerLeg(trigger_type=TriggerType.TAKE_PROFIT, side=Side.BUY, target_value=500.0, quantity=10)
    config = StrategyConfig(symbol="CIT", entry_price=550.0, total_quantity=10, legs=[leg])
    strategy_engine.register_strategy(config)

    # Price drops to 495.0 -> Triggers strategy, passes risk, submits to PaperBroker
    event = PriceEvent(symbol="CIT", price=495.0)
    records = await exec_engine.on_price_event(event)

    assert len(records) == 1
    record = records[0]
    assert record.state == ExecutionOrderState.SUBMITTED
    assert record.exchange_order_id.startswith("PAPER-")
    assert record.metrics is not None
    assert record.metrics.total_hot_path_ms >= 0.0
    assert record.state != ExecutionOrderState.FILLED  # SUBMITTED != FILLED guarantee


@pytest.mark.anyio
async def test_execution_rejected_by_risk(engines):
    strategy_engine, risk_engine, exec_engine, broker = engines

    # Set up strategy with quantity exceeding free holding
    leg = TriggerLeg(trigger_type=TriggerType.STOP_LOSS, side=Side.SELL, target_value=500.0, quantity=200)
    config = StrategyConfig(symbol="CIT", entry_price=550.0, total_quantity=200, legs=[leg])
    strategy_engine.register_strategy(config)

    event = PriceEvent(symbol="CIT", price=495.0)
    records = await exec_engine.on_price_event(event)

    assert len(records) == 1
    record = records[0]
    assert record.state == ExecutionOrderState.REJECTED
    assert "INSUFFICIENT_FREE_QUANTITY" in record.message


class TimeoutBroker(PaperBroker):
    async def place_order(self, *args, **kwargs):
        raise UnknownOrderStateError(
            "Paper timeout simulated",
            symbol="CIT",
            quantity=10,
            price=500.0,
            original_error=httpx.TimeoutException("timeout"),
        )


@pytest.mark.anyio
async def test_unknown_order_state_and_reconciliation():
    broker = TimeoutBroker(holdings=[Holding(symbol="CIT", total_quantity=100.0, free_quantity=100.0)])
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()
    risk_engine.valid_symbols.add("CIT")
    exec_engine = HotPathExecutionEngine(strategy_engine, risk_engine, broker)

    leg = TriggerLeg(trigger_type=TriggerType.TAKE_PROFIT, side=Side.BUY, target_value=500.0, quantity=10)
    config = StrategyConfig(symbol="CIT", entry_price=550.0, total_quantity=10, legs=[leg])
    strategy_engine.register_strategy(config)

    event = PriceEvent(symbol="CIT", price=495.0)
    records = await exec_engine.on_price_event(event)

    assert len(records) == 1
    record = records[0]
    assert record.state == ExecutionOrderState.UNKNOWN
    assert record.reconciliation_required is True

    # Reconcile unknown orders
    resolved = await exec_engine.reconcile_unknown_orders()
    assert record.execution_id in resolved
    assert record.reconciliation_required is False
