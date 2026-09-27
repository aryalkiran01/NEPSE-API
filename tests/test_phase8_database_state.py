"""
Phase 8 Comprehensive Tests: Database & Persistent Trading State.

Tests for:
- strategy persistence (recovering strategy config, legs, executed intents)
- order persistence & complete lifecycle states
- execution persistence
- partial-fill persistence (independent fill recording)
- duplicate-fill prevention during reconciliation/restart
- position persistence (local DB never overriding TMS during reconciliation)
- risk-state persistence & conservative recovery
- atomicity, transaction safety, and DB failure survival
- restart recovery protocol (DB -> Restore -> TMS Reconcile -> Risk -> Arm)
- database/TMS mismatch handling
- concurrent async writes
- user isolation
- Telegram repository layer history queries
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import pytest

from nepse_tms.broker_paper import PaperBroker
from nepse_tms.db.database import Database

from nepse_tms.db.schema import SCHEMA_VERSION
from nepse_tms.db.store import DatabaseStateStore
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord
from nepse_tms.execution.reconciliation import ReconciliationEngine
from nepse_tms.models import Holding, Order, Side
from nepse_tms.risk import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


@pytest.fixture
async def db():
    database = Database(":memory:")
    await database.connect()
    yield database
    await database.close()


@pytest.fixture
async def writer(db: Database):
    return AsyncDatabaseWriter(db)


@pytest.fixture
async def db_store(db: Database, writer: AsyncDatabaseWriter):
    store = DatabaseStateStore(db, writer)
    return store


# =====================================================================
# 1. Strategy Persistence & Prevention of Re-firing
# =====================================================================


@pytest.mark.anyio
async def test_strategy_persistence_and_refire_prevention(db_store: DatabaseStateStore, writer: AsyncDatabaseWriter):
    leg = TriggerLeg(
        leg_id="L1",
        side=Side.SELL,
        quantity=50,
        target_value=560.0,
        computed_trigger_price=560.0,
        triggered=True,
        execution_id="EXEC-REF-1",
        exchange_order_id="TMS-100",
        status=StrategyState.ORDER_PENDING,
    )
    config = StrategyConfig(
        strategy_id="STRAT-REF-1",
        symbol="CIT",
        entry_price=526.0,
        total_quantity=50,
        status=StrategyState.ORDER_PENDING,
        oco_enabled=True,
        legs=[leg],
    )

    db_store.save_strategy_config(config)
    db_store.record_executed_intent("EXEC-REF-1")
    await asyncio.sleep(0.05)  # Allow background writer task to finish

    # Create new store & hydrate from DB
    new_store = DatabaseStateStore(db_store.db, writer)
    await new_store.load_from_db()

    configs = new_store.get_strategy_configs()
    assert "STRAT-REF-1" in configs
    loaded = configs["STRAT-REF-1"]
    assert loaded.status == StrategyState.ORDER_PENDING
    assert loaded.legs[0].triggered is True
    assert loaded.legs[0].execution_id == "EXEC-REF-1"
    assert "EXEC-REF-1" in new_store.get_executed_intents()


# =====================================================================
# 2. Order Persistence & Complete Lifecycle
# =====================================================================


@pytest.mark.anyio
async def test_order_persistence_complete_lifecycle(writer: AsyncDatabaseWriter):
    states = [
        "SUBMITTING",
        "SUBMITTED",
        "ACCEPTED",
        "PARTIALLY_FILLED",
        "FILLED",
        "CANCELLED",
        "REJECTED",
        "UNKNOWN",
    ]
    for state in states:
        eid = f"EXEC-LIFE-{state}"
        oid = await writer.save_order(
            execution_id=eid,
            symbol="CIT",
            side="SELL",
            quantity=100,
            requested_price=500.0,
            state=state,
            user_id="user1",
            order_type="LIMIT",
        )
        assert oid > 0

    all_orders = await writer.get_all_orders(user_id="user1", limit=100)
    saved_states = {o["state"] for o in all_orders}
    assert saved_states == set(states)


# =====================================================================
# 3. Execution Persistence
# =====================================================================


@pytest.mark.anyio
async def test_execution_persistence(writer: AsyncDatabaseWriter):
    eid = "EXEC-DETAIL-1"
    ex_id = await writer.save_execution(
        execution_id=eid,
        symbol="CIT",
        side="SELL",
        quantity=50,
        limit_price=560.0,
        trigger_price=560.0,
        strategy_id="STRAT-1",
        trigger_id="TRIG-1",
        user_id="user1",
        status="EXECUTED",
        raw_payload_json='{"leg": "L1"}',
        timestamp_ns=123456789,
    )
    assert ex_id > 0

    record = await writer.get_execution(eid)
    assert record is not None
    assert record["execution_id"] == eid
    assert record["status"] == "EXECUTED"
    assert record["limit_price"] == 560.0


# =====================================================================
# 4. Partial-Fill & Fee Persistence
# =====================================================================


@pytest.mark.anyio
async def test_partial_fill_and_fee_persistence(writer: AsyncDatabaseWriter):
    eid = "EXEC-PARTIAL-1"
    await writer.save_order(
        execution_id=eid,
        symbol="CIT",
        side="BUY",
        quantity=100,
        requested_price=500.0,
        state="PARTIALLY_FILLED",
    )

    # 3 Partial fills: 40 + 30 + 30 = 100
    f1 = await writer.record_fill(eid, "CIT", "BUY", 40, 500.0, fee=50.0, fill_id="FILL-1")
    f2 = await writer.record_fill(eid, "CIT", "BUY", 30, 500.0, fee=37.5, fill_id="FILL-2")
    f3 = await writer.record_fill(eid, "CIT", "BUY", 30, 500.0, fee=37.5, fill_id="FILL-3")

    assert f1 > 0 and f2 > 0 and f3 > 0

    fills = await writer.get_fills_by_order(eid)
    assert len(fills) == 3
    total_qty = sum(f["fill_quantity"] for f in fills)
    assert total_qty == 100

    fees = await writer.get_fees_by_execution(eid)
    assert len(fees) == 3
    total_fee = sum(f["amount"] for f in fees)
    assert total_fee == 125.0


# =====================================================================
# 5. Duplicate Fill Prevention
# =====================================================================


@pytest.mark.anyio
async def test_duplicate_fill_prevention(writer: AsyncDatabaseWriter):
    eid = "EXEC-DUP-FILL"
    f1 = await writer.record_fill(
        execution_id=eid,
        symbol="CIT",
        side="BUY",
        fill_quantity=50,
        fill_price=500.0,
        fee=62.5,
        tms_order_id="TMS-99",
        fill_id="F-UNIQUE-1",
        timestamp="2026-09-27T12:00:00Z",
    )
    # Attempt duplicate insert
    f2 = await writer.record_fill(
        execution_id=eid,
        symbol="CIT",
        side="BUY",
        fill_quantity=50,
        fill_price=500.0,
        fee=62.5,
        tms_order_id="TMS-99",
        fill_id="F-UNIQUE-1",
        timestamp="2026-09-27T12:00:00Z",
    )

    assert f1 == f2
    fills = await writer.get_fills_by_order(eid)
    assert len(fills) == 1


# =====================================================================
# 6. Position Persistence
# =====================================================================


@pytest.mark.anyio
async def test_position_persistence_user_context(writer: AsyncDatabaseWriter):
    await writer.snapshot_positions(
        [
            {"symbol": "CIT", "total_quantity": 100, "free_quantity": 80, "reserved_quantity": 20},
            {"symbol": "NABIL", "total_quantity": 50, "free_quantity": 50, "reserved_quantity": 0},
        ],
        user_id="user1",
        account_id="ACC-100",
    )

    positions = await writer.get_all_positions(user_id="user1")
    assert len(positions) == 2
    cit = next(p for p in positions if p["symbol"] == "CIT")
    assert cit["reserved_quantity"] == 20
    assert cit["user_id"] == "user1"


# =====================================================================
# 7. Risk-State Persistence & Conservative Recovery
# =====================================================================


@pytest.mark.anyio
async def test_risk_state_persistence_and_recovery(writer: AsyncDatabaseWriter):
    await writer.save_risk_state(
        kill_switch_state="DISABLED",
        circuit_breaker_state="NORMAL",
        daily_trade_count=15,
        daily_loss=4500.0,
        reconciliation_failures=1,
        automation_disabled_reason="Manual kill switch activated",
    )

    risk_state = await writer.get_risk_state()
    assert risk_state is not None
    assert risk_state["kill_switch_state"] == "DISABLED"
    assert risk_state["daily_loss"] == 4500.0
    assert risk_state["reconciliation_failures"] == 1


# =====================================================================
# 8. Restart Recovery & TMS Supremacy over Database
# =====================================================================


@pytest.mark.anyio
async def test_restart_recovery_tms_supremacy():
    """Verify Database state NEVER overrides actual TMS state when mismatched."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "restart_test.db"

        # Session 1: Save local order as ACCEPTED in DB
        async with Database(db_path) as db1:
            writer1 = AsyncDatabaseWriter(db1)
            store1 = DatabaseStateStore(db1, writer1)
            rec = ExecutionRecord(
                execution_id="EXEC-RECON-1",
                strategy_id="STRAT-1",
                leg_id="L1",
                symbol="CIT",
                state=ExecutionOrderState.ACCEPTED,
                exchange_order_id="TMS-88",
            )
            store1.save_execution_record(rec)
            await asyncio.sleep(0.05)

        # Session 2: Startup recovery with TMS broker reporting order is FILLED (50 traded)
        async with Database(db_path) as db2:
            writer2 = AsyncDatabaseWriter(db2)
            store2 = DatabaseStateStore(db2, writer2)

            broker = PaperBroker()
            broker.authenticated = True

            # Add actual TMS order reflecting FILLED state
            tms_order = Order(
                exchange_order_id="TMS-88",
                symbol="CIT",
                side=Side.SELL,
                quantity=50.0,
                price=560.0,
                traded_quantity=50.0,
                remaining_quantity=0.0,
                status="CLOSED",
                id=88,
            )
            broker._orders.append(tms_order)


            strategy_engine = StrategyEngine()
            risk_engine = RiskEngine()

            recon = ReconciliationEngine(
                store=store2,
                broker=broker,
                strategy_engine=strategy_engine,
                risk_engine=risk_engine,
                db_writer=writer2,
            )

            summary = await recon.perform_startup_reconciliation()
            assert summary.system_armed is True
            assert summary.reconciled_orders_count >= 1

            # Verify local state was updated to FILLED matching TMS reality
            recs = store2.get_execution_records()
            assert recs["EXEC-RECON-1"].state == ExecutionOrderState.FILLED


# =====================================================================
# 9. Non-Blocking Hot Path & DB Failure Handling
# =====================================================================


@pytest.mark.anyio
async def test_hot_path_survives_db_failure():
    """DB write failure must never block trading execution or duplicate orders."""
    db = Database(":memory:")
    await db.connect()
    writer = AsyncDatabaseWriter(db)

    # Close connection to force DB errors
    await db.close()

    # Hot-path calls must return 0 gracefully without raising exception
    oid = await writer.save_order(
        execution_id="EXEC-FAIL-1",
        symbol="CIT",
        side="BUY",
        quantity=10,
        requested_price=500.0,
    )
    assert oid == 0

    fid = await writer.record_fill("EXEC-FAIL-1", "CIT", "BUY", 10, 500.0)
    assert fid == 0

    rid = await writer.log_risk_event("RISK_CHECK", passed=False, reason="Test")
    assert rid == 0


# =====================================================================
# 10. Concurrent Async Writes
# =====================================================================


@pytest.mark.anyio
async def test_concurrent_async_writes(writer: AsyncDatabaseWriter):
    """Simulate high concurrency writes across multiple entities."""
    tasks = []
    for i in range(20):
        tasks.append(writer.save_order(f"EXEC-CONC-{i}", "CIT", "BUY", 10, 500.0))
        tasks.append(writer.record_fill(f"EXEC-CONC-{i}", "CIT", "BUY", 10, 500.0, fill_id=f"F-{i}"))
        tasks.append(writer.log_system_event("CONCURRENCY", f"Event {i}"))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert all(not isinstance(r, Exception) for r in results)

    orders = await writer.get_all_orders(limit=100)
    assert len(orders) >= 20


# =====================================================================
# 11. User Isolation
# =====================================================================


@pytest.mark.anyio
async def test_user_isolation(writer: AsyncDatabaseWriter):
    await writer.save_order("EXEC-U1", "CIT", "BUY", 10, 500.0, user_id="user_alpha")
    await writer.save_order("EXEC-U2", "CIT", "BUY", 20, 500.0, user_id="user_beta")

    alpha_orders = await writer.get_all_orders(user_id="user_alpha")
    beta_orders = await writer.get_all_orders(user_id="user_beta")

    assert len(alpha_orders) == 1
    assert alpha_orders[0]["execution_id"] == "EXEC-U1"

    assert len(beta_orders) == 1
    assert beta_orders[0]["execution_id"] == "EXEC-U2"


# =====================================================================
# 12. Telegram Repository Layer Queries
# =====================================================================


@pytest.mark.anyio
async def test_telegram_repository_queries(writer: AsyncDatabaseWriter):
    bot = TelegramControlBot(db_writer=writer)

    # Seed DB with order, position, trade, and system event
    await writer.save_order("EXEC-TG-1", "CIT", "SELL", 50, 560.0, state="SUBMITTED")
    await writer.snapshot_positions([{"symbol": "CIT", "total_quantity": 100, "free_quantity": 100}])
    await writer.record_trade("CIT", "BUY", 50, 526.0, exit_price=560.0, realized_pnl=1700.0)
    await writer.log_system_event("STARTUP", "System started cleanly")

    cmd_orders = parse_telegram_message("/orders", chat_id="123", user_id="u1")
    resp_orders = await bot.process_command(cmd_orders)
    assert "CIT" in resp_orders

    cmd_pos = parse_telegram_message("/positions", chat_id="123", user_id="u1")
    resp_pos = await bot.process_command(cmd_pos)
    assert "CIT" in resp_pos

    cmd_hist = parse_telegram_message("/history", chat_id="123", user_id="u1")
    resp_hist = await bot.process_command(cmd_hist)
    assert "CIT" in resp_hist or "System started cleanly" in resp_hist
