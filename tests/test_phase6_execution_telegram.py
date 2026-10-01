from __future__ import annotations

import pytest
import time
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.errors import UnknownOrderStateError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord, HotPathMetrics
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Side, OrderResult
from nepse_tms.modes import TradingMode
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message

@pytest.mark.anyio
async def test_telegram_buy_sell_through_execution_engine():
    risk = RiskEngine()
    strategy_engine = StrategyEngine()
    broker = PaperBroker()
    exec_engine = HotPathExecutionEngine(strategy_engine, risk, broker)

    bot = TelegramControlBot(
        risk_engine=risk,
        strategy_engine=strategy_engine,
        execution_engine=exec_engine,
        broker=broker,
        mode=TradingMode.PAPER,
    )

    # 1. Manual Telegram BUY via Execution Engine
    record_buy = await exec_engine.execute_manual_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.BUY,
        quantity=100,
        price=300.0,
    )
    assert record_buy.state == ExecutionOrderState.SUBMITTED
    assert record_buy.execution_id.startswith("exec-user_1")
    assert record_buy.metrics is not None
    assert record_buy.metrics.broker_latency_ms >= 0.0

    # 2. Manual Telegram SELL via Execution Engine with free quantity
    record_sell = await exec_engine.execute_manual_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.SELL,
        quantity=50,
        price=300.0,
        free_quantity=100.0,
    )
    assert record_sell.state == ExecutionOrderState.SUBMITTED


from nepse_tms.models import Side, OrderResult, Holding

@pytest.mark.anyio
async def test_automated_strategy_through_execution_engine():
    risk = RiskEngine()
    strategy_engine = StrategyEngine()
    broker = PaperBroker(holdings=[Holding(symbol="NABL", total_quantity=100.0, free_quantity=100.0)])

    exec_engine = HotPathExecutionEngine(strategy_engine, risk, broker)


    # Register a Strategy
    leg = TriggerLeg(
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.EXACT_PRICE,
        side=Side.SELL,
        quantity=100,
        target_value=500.0,
    )
    config = StrategyConfig(symbol="NABL", entry_price=450.0, total_quantity=100, legs=[leg])
    strategy_engine.register_strategy(config)

    # Ingest price event -> triggers strategy -> passes Risk Engine -> executes via Broker
    evt = PriceEvent(symbol="NABL", price=510.0, timestamp_ns=time.perf_counter_ns())
    records = await exec_engine.on_price_event(evt)

    assert len(records) == 1
    rec = records[0]
    assert rec.symbol == "NABL"
    assert rec.state == ExecutionOrderState.SUBMITTED
    assert rec.metrics is not None
    assert rec.metrics.total_hot_path_ms >= 0.0


@pytest.mark.anyio
async def test_unknown_state_on_timeout_and_reconciliation():
    class TimeoutBroker(PaperBroker):
        async def place_order(self, side: str | Side, symbol: str, quantity: int, price: float, order_mode: str = "NORMAL", **kwargs) -> OrderResult:
            raise UnknownOrderStateError("HTTP gateway timeout connecting to TMS")

    risk = RiskEngine()
    strategy_engine = StrategyEngine()
    broker = TimeoutBroker()
    exec_engine = HotPathExecutionEngine(strategy_engine, risk, broker)

    record = await exec_engine.execute_manual_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.BUY,
        quantity=10,
        price=300.0,
    )

    # State must be UNKNOWN and marked for reconciliation (no blind retry)
    assert record.state == ExecutionOrderState.UNKNOWN
    assert record.reconciliation_required is True
    assert "timeout" in record.message.lower()

    # Reconcile UNKNOWN orders against exchange order book
    resolved = await exec_engine.reconcile_unknown_orders()
    assert record.execution_id in resolved
    assert exec_engine.execution_records[record.execution_id].reconciliation_required is False


@pytest.mark.anyio
async def test_risk_rejection_before_execution():
    risk = RiskEngine()
    risk.set_kill_switch(KillSwitchState.DISABLED)
    strategy_engine = StrategyEngine()
    broker = PaperBroker()
    exec_engine = HotPathExecutionEngine(strategy_engine, risk, broker)

    record = await exec_engine.execute_manual_order(
        user_id="user_1",
        symbol="AHPC",
        side=Side.BUY,
        quantity=10,
        price=300.0,
    )
    assert record.state == ExecutionOrderState.REJECTED
    assert "KILL_SWITCH_DISABLED" in record.message


@pytest.mark.anyio
async def test_telegram_confirm_order_via_execution_engine():
    risk = RiskEngine()
    strategy_engine = StrategyEngine()
    broker = PaperBroker()
    exec_engine = HotPathExecutionEngine(strategy_engine, risk, broker)

    bot = TelegramControlBot(
        risk_engine=risk,
        strategy_engine=strategy_engine,
        execution_engine=exec_engine,
        broker=broker,
        mode=TradingMode.PAPER,
    )

    cmd_buy = parse_telegram_message("/buy AHPC 100 300.0", "123", "user_1")
    await bot.process_command(cmd_buy)

    token_id = list(bot.confirmation_manager._tokens.keys())[0]

    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", "123", "user_1")
    resp = await bot.process_command(cmd_confirm)
    assert "PAPER BUY EXECUTED" in resp or "ORDER SUBMITTED" in resp

    # Check execution record exists in exec_engine
    assert len(exec_engine.execution_records) == 1
    record = list(exec_engine.execution_records.values())[0]
    assert record.state == ExecutionOrderState.SUBMITTED
    assert record.symbol == "AHPC"
    assert record.user_id == "user_1"
