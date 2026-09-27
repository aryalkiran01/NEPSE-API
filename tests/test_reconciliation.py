"""
Unit and Integration Tests for Startup Reconciliation & Crash Recovery Engine.

Verifies:
- All 5 crash recovery scenarios.
- Order matching precision (ID and exact tuple).
- UNKNOWN order state resolution.
- Risk check enforcement before arming system.
- Persistent state serialization via FileStateStore.
- Zero duplicate order submissions.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
import pytest

from nepse_tms.broker_paper import PaperBroker
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord
from nepse_tms.execution.reconciliation import (
    FileStateStore,
    InMemoryStateStore,
    OrderMatcher,
    ReconciliationEngine,
    StartupReconciliationSummary,
)
from nepse_tms.models import Holding, Order, Side
from nepse_tms.risk import RiskEngine, RiskConfig
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy import (
    StrategyConfig,
    StrategyEngine,
    TriggerLeg,
    TriggerType,
)
from nepse_tms.strategy.enums import StrategyState
from nepse_tms.strategy.models import ExecutionIntent


@pytest.fixture
def store() -> InMemoryStateStore:
    return InMemoryStateStore()


@pytest.fixture
def paper_broker() -> PaperBroker:
    holding = Holding(symbol="CIT", total_quantity=100.0, free_quantity=100.0)
    return PaperBroker(holdings=[holding])


@pytest.fixture
def env(store: InMemoryStateStore, paper_broker: PaperBroker):
    strategy_engine = StrategyEngine()
    risk_engine = RiskEngine()
    risk_engine.valid_symbols.add("CIT")
    reconciliation_engine = ReconciliationEngine(
        store=store,
        broker=paper_broker,
        strategy_engine=strategy_engine,
        risk_engine=risk_engine,
    )
    return store, paper_broker, strategy_engine, risk_engine, reconciliation_engine


@pytest.mark.anyio
async def test_startup_reconciliation_clean_flow(env):
    store, broker, strategy_engine, risk_engine, recon_engine = env

    leg = TriggerLeg(trigger_type=TriggerType.TAKE_PROFIT, side=Side.BUY, target_value=500.0, quantity=10)
    config = StrategyConfig(symbol="CIT", entry_price=550.0, total_quantity=10, legs=[leg])
    strategy_engine.register_strategy(config)
    store.save_strategy_config(config)

    summary = await recon_engine.perform_startup_reconciliation()

    assert summary.risk_checks_passed is True
    assert summary.system_armed is True
    assert summary.recovered_strategies_count == 1
    assert recon_engine.system_armed is True


@pytest.mark.anyio
async def test_crash_scenario_1_before_order_submission(env):
    """
    Scenario 1: Crash before order submission.
    Strategy triggered or initialized, but no order reach TMS.
    On restart: strategy state recovered to WATCHING/ARMED, no duplicate order.
    """
    store, broker, strategy_engine, risk_engine, recon_engine = env

    leg = TriggerLeg(trigger_type=TriggerType.TAKE_PROFIT, side=Side.BUY, target_value=500.0, quantity=10)
    config = StrategyConfig(symbol="CIT", entry_price=550.0, total_quantity=10, legs=[leg])
    strategy_engine.register_strategy(config)

    # Simulate crash right after intent creation before submission
    intent = ExecutionIntent(
        execution_id="EXEC-CRASH-1",
        strategy_id=config.strategy_id,
        leg_id=leg.leg_id,
        trigger_id="TRIG-1",
        symbol="CIT",
        side=Side.BUY,
        quantity=10,
        limit_price=500.0,
        trigger_price=500.0,
    )
    record = ExecutionRecord(
        execution_id="EXEC-CRASH-1",
        strategy_id=config.strategy_id,
        leg_id=leg.leg_id,
        symbol="CIT",
        state=ExecutionOrderState.SUBMITTING,
        intent=intent,
    )
    store.save_execution_record(record)
    store.save_strategy_config(config)

    # Perform startup reconciliation
    summary = await recon_engine.perform_startup_reconciliation()

    assert summary.system_armed is True
    # Local record updated to REJECTED (never reached exchange)
    rec = store.get_execution_records()["EXEC-CRASH-1"]
    assert rec.state == ExecutionOrderState.REJECTED

    # Strategy reset to WATCHING without duplicate submission
    recovered_strat = strategy_engine.strategies[config.strategy_id]
    assert recovered_strat.status == StrategyState.WATCHING
    assert "EXEC-CRASH-1" not in risk_engine.executed_intents


@pytest.mark.anyio
async def test_crash_scenario_2_during_submission_order_on_tms(env):
    """
    Scenario 2A: Crash during submission, but HTTP POST reached TMS.
    On restart: Order matched on TMS, state updated to ACCEPTED, strategy ORDER_PENDING.
    """
    store, broker, strategy_engine, risk_engine, recon_engine = env

    # Submit an order directly to PaperBroker to simulate TMS having received it
    res = await broker.place_order(side=Side.BUY, symbol="CIT", quantity=10, price=500.0)
    assert res.submitted is True
    exchange_id = res.exchange_order_id

    # Create strategy & local record with UNKNOWN state
    leg = TriggerLeg(trigger_type=TriggerType.TAKE_PROFIT, side=Side.BUY, target_value=500.0, quantity=10)
    config = StrategyConfig(symbol="CIT", entry_price=550.0, total_quantity=10, legs=[leg])
    strategy_engine.register_strategy(config)

    intent = ExecutionIntent(
        execution_id="EXEC-CRASH-2A",
        strategy_id=config.strategy_id,
        leg_id=leg.leg_id,
        trigger_id="TRIG-2A",
        symbol="CIT",
        side=Side.BUY,
        quantity=10,
        limit_price=500.0,
        trigger_price=500.0,
    )
    record = ExecutionRecord(
        execution_id="EXEC-CRASH-2A",
        strategy_id=config.strategy_id,
        leg_id=leg.leg_id,
        symbol="CIT",
        state=ExecutionOrderState.UNKNOWN,
        reconciliation_required=True,
        intent=intent,
    )
    store.save_execution_record(record)
    store.save_strategy_config(config)

    summary = await recon_engine.perform_startup_reconciliation()

    assert summary.system_armed is True
    rec = store.get_execution_records()["EXEC-CRASH-2A"]
    assert rec.state == ExecutionOrderState.ACCEPTED
    assert rec.exchange_order_id == exchange_id
    assert rec.reconciliation_required is False
    assert "EXEC-CRASH-2A" in risk_engine.executed_intents


@pytest.mark.anyio
async def test_crash_scenario_2_during_submission_order_not_on_tms(env):
    """
    Scenario 2B: Crash during submission, HTTP POST never reached TMS.
    On restart: Order marked REJECTED, strategy reset to WATCHING.
    """
    store, broker, strategy_engine, risk_engine, recon_engine = env

    leg = TriggerLeg(trigger_type=TriggerType.TAKE_PROFIT, side=Side.BUY, target_value=500.0, quantity=10)
    config = StrategyConfig(symbol="CIT", entry_price=550.0, total_quantity=10, legs=[leg])
    strategy_engine.register_strategy(config)

    intent = ExecutionIntent(
        execution_id="EXEC-CRASH-2B",
        strategy_id=config.strategy_id,
        leg_id=leg.leg_id,
        trigger_id="TRIG-2B",
        symbol="CIT",
        side=Side.BUY,
        quantity=10,
        limit_price=500.0,
        trigger_price=500.0,
    )
    record = ExecutionRecord(
        execution_id="EXEC-CRASH-2B",
        strategy_id=config.strategy_id,
        leg_id=leg.leg_id,
        symbol="CIT",
        state=ExecutionOrderState.UNKNOWN,
        reconciliation_required=True,
        intent=intent,
    )
    store.save_execution_record(record)
    store.save_strategy_config(config)

    summary = await recon_engine.perform_startup_reconciliation()

    assert summary.system_armed is True
    rec = store.get_execution_records()["EXEC-CRASH-2B"]
    assert rec.state == ExecutionOrderState.REJECTED
    assert rec.reconciliation_required is False
    assert "EXEC-CRASH-2B" not in risk_engine.executed_intents


@pytest.mark.anyio
async def test_crash_scenario_3_after_acceptance(env):
    """
    Scenario 3: Crash after order acceptance.
    On restart: Match exchange order ID, state set to ACCEPTED, strategy ORDER_PENDING.
    """
    store, broker, strategy_engine, risk_engine, recon_engine = env

    res = await broker.place_order(side=Side.BUY, symbol="CIT", quantity=10, price=500.0)
    exchange_id = res.exchange_order_id

    leg = TriggerLeg(trigger_type=TriggerType.TAKE_PROFIT, side=Side.BUY, target_value=500.0, quantity=10, execution_id="EXEC-3")
    config = StrategyConfig(symbol="CIT", entry_price=550.0, total_quantity=10, legs=[leg])
    strategy_engine.register_strategy(config)

    record = ExecutionRecord(
        execution_id="EXEC-3",
        strategy_id=config.strategy_id,
        leg_id=leg.leg_id,
        symbol="CIT",
        state=ExecutionOrderState.SUBMITTED,
        exchange_order_id=exchange_id,
    )
    store.save_execution_record(record)
    store.save_strategy_config(config)

    summary = await recon_engine.perform_startup_reconciliation()

    assert summary.system_armed is True
    rec = store.get_execution_records()["EXEC-3"]
    assert rec.state == ExecutionOrderState.ACCEPTED


@pytest.mark.anyio
async def test_crash_scenario_4_and_5_fill_recovery(env):
    """
    Scenario 4 & 5: Crash during partial fill or complete fill.
    On restart: Match TMS order traded quantity and recover state to FILLED/PARTIALLY_FILLED.
    """
    store, broker, strategy_engine, risk_engine, recon_engine = env

    # Place order on broker and fill it
    res = await broker.place_order(side=Side.BUY, symbol="CIT", quantity=10, price=500.0)
    exchange_id = res.exchange_order_id
    order_in_book = next(o for o in broker._orders if o.exchange_order_id == exchange_id)
    # Simulate order being filled on TMS
    filled_order = Order(
        exchange_order_id=exchange_id,
        symbol="CIT",
        side=Side.BUY,
        quantity=10.0,
        price=500.0,
        traded_quantity=10.0,
        remaining_quantity=0.0,
        status="FILLED",
        id=order_in_book.id,
    )
    broker._orders = [filled_order]

    leg = TriggerLeg(trigger_type=TriggerType.TAKE_PROFIT, side=Side.BUY, target_value=500.0, quantity=10, execution_id="EXEC-5")
    config = StrategyConfig(symbol="CIT", entry_price=550.0, total_quantity=10, legs=[leg])
    strategy_engine.register_strategy(config)

    record = ExecutionRecord(
        execution_id="EXEC-5",
        strategy_id=config.strategy_id,
        leg_id=leg.leg_id,
        symbol="CIT",
        state=ExecutionOrderState.ACCEPTED,
        exchange_order_id=exchange_id,
    )
    store.save_execution_record(record)
    store.save_strategy_config(config)

    summary = await recon_engine.perform_startup_reconciliation()

    assert summary.system_armed is True
    rec = store.get_execution_records()["EXEC-5"]
    assert rec.state == ExecutionOrderState.FILLED

    strat = strategy_engine.strategies[config.strategy_id]
    assert strat.status == StrategyState.FILLED


@pytest.mark.anyio
async def test_order_matcher_deterministic_behavior():
    tms_orders = [
        Order(
            exchange_order_id="EX-100",
            symbol="CIT",
            side=Side.BUY,
            quantity=10.0,
            price=500.0,
            traded_quantity=0.0,
            remaining_quantity=10.0,
            status="OPEN",
            id=100,
        ),
        Order(
            exchange_order_id="EX-101",
            symbol="NABIL",
            side=Side.SELL,
            quantity=50.0,
            price=600.0,
            traded_quantity=0.0,
            remaining_quantity=50.0,
            status="OPEN",
            id=101,
        ),
    ]

    # 1. Match by exchange_order_id
    rec1 = ExecutionRecord(
        execution_id="E-1",
        strategy_id="S-1",
        leg_id="L-1",
        symbol="CIT",
        state=ExecutionOrderState.UNKNOWN,
        exchange_order_id="EX-100",
    )
    matched1 = OrderMatcher.match_order(rec1, tms_orders)
    assert matched1 is not None
    assert matched1.exchange_order_id == "EX-100"

    # 2. Match by exact tuple (symbol, side, quantity, price)
    intent = ExecutionIntent(
        execution_id="E-2",
        strategy_id="S-2",
        leg_id="L-2",
        trigger_id="T-2",
        symbol="NABIL",
        side=Side.SELL,
        quantity=50,
        limit_price=600.0,
        trigger_price=600.0,
    )
    rec2 = ExecutionRecord(
        execution_id="E-2",
        strategy_id="S-2",
        leg_id="L-2",
        symbol="NABIL",
        state=ExecutionOrderState.UNKNOWN,
        intent=intent,
    )
    matched2 = OrderMatcher.match_order(rec2, tms_orders)
    assert matched2 is not None
    assert matched2.exchange_order_id == "EX-101"

    # 3. Mismatched tuple
    intent_mismatch = ExecutionIntent(
        execution_id="E-3",
        strategy_id="S-3",
        leg_id="L-3",
        trigger_id="T-3",
        symbol="NABIL",
        side=Side.SELL,
        quantity=100,  # Wrong quantity
        limit_price=600.0,
        trigger_price=600.0,
    )
    rec3 = ExecutionRecord(
        execution_id="E-3",
        strategy_id="S-3",
        leg_id="L-3",
        symbol="NABIL",
        state=ExecutionOrderState.UNKNOWN,
        intent=intent_mismatch,
    )
    matched3 = OrderMatcher.match_order(rec3, tms_orders)
    assert matched3 is None


@pytest.mark.anyio
async def test_risk_check_prevents_system_arming(env):
    store, broker, strategy_engine, risk_engine, recon_engine = env

    # Disable kill switch
    risk_engine.set_kill_switch(KillSwitchState.DISABLED)

    summary = await recon_engine.perform_startup_reconciliation()

    assert summary.risk_checks_passed is False
    assert summary.system_armed is False
    assert recon_engine.system_armed is False
    assert "Kill Switch is DISABLED" in summary.discrepancies[0]


def test_file_state_store_persistence():
    with tempfile.TemporaryDirectory() as tmpdir:
        filepath = Path(tmpdir) / "state.json"
        store1 = FileStateStore(filepath)

        intent = ExecutionIntent(
            execution_id="EXEC-FILE-1",
            strategy_id="STRAT-1",
            leg_id="LEG-1",
            trigger_id="TRIG-1",
            symbol="CIT",
            side=Side.BUY,
            quantity=25,
            limit_price=520.0,
            trigger_price=520.0,
        )
        record = ExecutionRecord(
            execution_id="EXEC-FILE-1",
            strategy_id="STRAT-1",
            leg_id="LEG-1",
            symbol="CIT",
            state=ExecutionOrderState.ACCEPTED,
            exchange_order_id="PAPER-99",
            intent=intent,
        )
        store1.save_execution_record(record)
        store1.record_executed_intent("EXEC-FILE-1")

        # Reload store from same file
        store2 = FileStateStore(filepath)
        records2 = store2.get_execution_records()

        assert "EXEC-FILE-1" in records2
        rec2 = records2["EXEC-FILE-1"]
        assert rec2.state == ExecutionOrderState.ACCEPTED
        assert rec2.exchange_order_id == "PAPER-99"
        assert rec2.intent is not None
        assert rec2.intent.quantity == 25
        assert "EXEC-FILE-1" in store2.get_executed_intents()
