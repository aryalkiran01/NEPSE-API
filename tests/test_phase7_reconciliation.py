import pytest
import time
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord
from nepse_tms.execution.reconciliation import (
    InMemoryStateStore,
    OrderMatcher,
    ReconciliationEngine,
)
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Holding, Order, Side
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


@pytest.mark.anyio
async def test_startup_reconciliation_flow_and_arming():
    store = InMemoryStateStore()
    holding = Holding(symbol="AHPC", total_quantity=500.0, free_quantity=500.0)
    broker = PaperBroker(holdings=[holding])
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()

    engine = ReconciliationEngine(store, broker, strategy_engine, risk_engine)
    summary = await engine.perform_startup_reconciliation()

    assert summary.risk_checks_passed is True
    assert summary.system_armed is True
    assert summary.holdings_count == 1
    assert "AHPC" in risk_engine.valid_symbols


@pytest.mark.anyio
async def test_unknown_order_resolution_and_partial_fill():
    store = InMemoryStateStore()
    broker = PaperBroker()
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()

    # Create UNKNOWN execution record (local state)
    rec = ExecutionRecord(
        execution_id="exec-123",
        symbol="AHPC",
        side=Side.BUY,
        quantity=100,
        price=300.0,
        state=ExecutionOrderState.UNKNOWN,
        reconciliation_required=True,
        intent=ExecutionIntent("exec-123", "strat-1", "leg-1", "trig-1", "AHPC", Side.BUY, 100, 300.0, 300.0),
    )

    store.save_execution_record(rec)

    # Simulate TMS having accepted and partially filled 40 shares of the order
    tms_order = Order(
        exchange_order_id="TMS-999",
        symbol="AHPC",
        side=Side.BUY,
        quantity=100.0,
        price=300.0,
        traded_quantity=40.0,
        remaining_quantity=60.0,
        status="OPEN",
        id=999,
    )
    broker._orders.append(tms_order)

    engine = ReconciliationEngine(store, broker, strategy_engine, risk_engine)
    summary = await engine.perform_startup_reconciliation()

    reconciled_rec = store.get_execution_records()["exec-123"]
    assert reconciled_rec.state == ExecutionOrderState.PARTIALLY_FILLED
    assert reconciled_rec.filled_quantity == 40
    assert reconciled_rec.reconciliation_required is False
    assert reconciled_rec.exchange_order_id == "TMS-999"


@pytest.mark.anyio
async def test_holdings_reconciliation_discrepancy():
    store = InMemoryStateStore()
    holding = Holding(symbol="AHPC", total_quantity=500.0, free_quantity=500.0)
    broker = PaperBroker(holdings=[holding])
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()

    engine = ReconciliationEngine(store, broker, strategy_engine, risk_engine)

    # Local ledger thinks we have 400 shares, TMS has 500
    local_positions = {"AHPC": 400.0}
    summary = await engine.perform_startup_reconciliation(local_positions=local_positions)

    assert len(summary.discrepancies) > 0
    assert "HOLDING_QUANTITY_MISMATCH" in summary.discrepancies[0]
    assert summary.system_armed is False
    assert risk_engine.config.automation_enabled is False


@pytest.mark.anyio
async def test_crash_recovery_all_scenarios():
    store = InMemoryStateStore()
    broker = PaperBroker()
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()

    # Scenario 1: Crash before submission -> record in SUBMITTING, not on TMS -> reset to REJECTED
    rec1 = ExecutionRecord(
        execution_id="exec-crash-1",
        symbol="AHPC",
        state=ExecutionOrderState.SUBMITTING,
        intent=ExecutionIntent("exec-crash-1", "strat-1", "leg-1", "trig-1", "AHPC", Side.BUY, 100, 300.0, 300.0),
    )
    store.save_execution_record(rec1)

    # Scenario 2: Crash after full fill -> order on TMS is FILLED
    tms_order_filled = Order(
        exchange_order_id="TMS-FILL-1",
        symbol="CIT",
        side=Side.BUY,
        quantity=50.0,
        price=2000.0,
        traded_quantity=50.0,
        remaining_quantity=0.0,
        status="CLOSED",
        id=888,
    )
    broker._orders.append(tms_order_filled)
    rec2 = ExecutionRecord(
        execution_id="exec-crash-2",
        symbol="CIT",
        state=ExecutionOrderState.UNKNOWN,
        exchange_order_id="TMS-FILL-1",
        intent=ExecutionIntent("exec-crash-2", "strat-2", "leg-2", "trig-2", "CIT", Side.BUY, 50, 2000.0, 2000.0),
    )
    store.save_execution_record(rec2)

    engine = ReconciliationEngine(store, broker, strategy_engine, risk_engine)
    summary = await engine.perform_startup_reconciliation()

    records = store.get_execution_records()
    assert records["exec-crash-1"].state == ExecutionOrderState.REJECTED
    assert records["exec-crash-2"].state == ExecutionOrderState.FILLED
    assert records["exec-crash-2"].filled_quantity == 50


@pytest.mark.anyio
async def test_strategy_recovery_without_retriggering():
    store = InMemoryStateStore()
    broker = PaperBroker()
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()

    leg = TriggerLeg(
        leg_id="leg-executed",
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.EXACT_PRICE,
        side=Side.SELL,
        quantity=100,
        target_value=500.0,
        triggered=True,
        execution_id="exec-completed",
        status=StrategyState.FILLED,
    )
    config = StrategyConfig(
        strategy_id="strat-done",
        symbol="NABL",
        entry_price=450.0,
        total_quantity=100,
        legs=[leg],
        status=StrategyState.FILLED,
    )
    store.save_strategy_config(config)

    rec = ExecutionRecord(
        execution_id="exec-completed",
        strategy_id="strat-done",
        leg_id="leg-executed",
        symbol="NABL",
        state=ExecutionOrderState.FILLED,
    )
    store.save_execution_record(rec)

    engine = ReconciliationEngine(store, broker, strategy_engine, risk_engine)
    await engine.perform_startup_reconciliation()

    # Verify strategy recovered cleanly with status FILLED
    recovered_strat = strategy_engine.strategies["strat-done"]
    assert recovered_strat.status == StrategyState.FILLED
    assert recovered_strat.legs[0].triggered is True

    # Price tick higher than 500 should NOT re-trigger the completed leg
    evt = PriceEvent(symbol="NABL", price=520.0, timestamp_ns=time.perf_counter_ns())
    intents = strategy_engine.on_price_event(evt)
    assert len(intents) == 0
