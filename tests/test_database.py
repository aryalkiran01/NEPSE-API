"""
Tests for Database Subsystem: schema init, persistence, writer methods,
non-blocking safety, and restart recovery.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from nepse_tms.db.database import Database
from nepse_tms.db.schema import SCHEMA_VERSION
from nepse_tms.db.writer import AsyncDatabaseWriter


@pytest.fixture
async def db():
    """Provide an in-memory async database for each test."""
    database = Database(":memory:")
    await database.connect()
    yield database
    await database.close()


@pytest.fixture
async def writer(db: Database):
    return AsyncDatabaseWriter(db)


# =====================================================================
# Schema & Connection
# =====================================================================


@pytest.mark.anyio
async def test_schema_initialization(db: Database):
    """Schema version should be set after connect."""
    version = await db.get_schema_version()
    assert version == SCHEMA_VERSION


@pytest.mark.anyio
async def test_all_tables_created(db: Database):
    """All 14 tables + schema_version table should exist."""
    rows = await db.fetch_all(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    )
    tables = {row["name"] for row in rows}
    expected = {
        "users", "accounts", "securities",
        "strategies", "strategy_events",
        "orders", "order_events",
        "fills", "positions", "trades",
        "pnl_snapshots", "latency_events",
        "system_events", "telegram_commands",
        "schema_version",
    }
    assert expected.issubset(tables), f"Missing tables: {expected - tables}"


# =====================================================================
# Users & Accounts
# =====================================================================


@pytest.mark.anyio
async def test_user_upsert(writer: AsyncDatabaseWriter):
    uid1 = await writer.upsert_user("trader1", "Kiran", "35")
    assert uid1 > 0

    # Upsert same user updates without duplicating
    uid2 = await writer.upsert_user("trader1", "Kiran A.", "35")
    assert uid2 == uid1

    row = await writer.db.fetch_one("SELECT * FROM users WHERE id = ?", (uid1,))
    assert row["display_name"] == "Kiran A."


@pytest.mark.anyio
async def test_account_upsert(writer: AsyncDatabaseWriter):
    uid = await writer.upsert_user("trader1")
    aid1 = await writer.upsert_account(
        user_id=uid, client_id=1001, broker_user_id=2001,
        member_code="35", display_name="Test", collateral=500000.0,
    )
    assert aid1 > 0

    # Upsert same account updates collateral
    aid2 = await writer.upsert_account(
        user_id=uid, client_id=1001, broker_user_id=2001,
        member_code="35", collateral=600000.0,
    )
    assert aid2 == aid1

    row = await writer.db.fetch_one("SELECT * FROM accounts WHERE id = ?", (aid1,))
    assert row["collateral"] == 600000.0


# =====================================================================
# Securities
# =====================================================================


@pytest.mark.anyio
async def test_security_upsert(writer: AsyncDatabaseWriter):
    sid1 = await writer.upsert_security(
        symbol="CIT", security_id=100, exchange_security_id=100,
        tick_size=0.1, board_lot=10, max_quantity=50000,
    )
    assert sid1 > 0

    # Upsert same symbol updates fields
    sid2 = await writer.upsert_security(
        symbol="CIT", security_id=100, exchange_security_id=100,
        tick_size=0.1, board_lot=10, max_quantity=100000,
    )
    assert sid2 == sid1

    row = await writer.db.fetch_one("SELECT * FROM securities WHERE id = ?", (sid1,))
    assert row["max_quantity"] == 100000


# =====================================================================
# Strategies & Strategy Events
# =====================================================================


@pytest.mark.anyio
async def test_strategy_lifecycle(writer: AsyncDatabaseWriter):
    strat_id = "STRAT-001"
    legs = json.dumps([{"leg_id": "L1", "side": "SELL", "quantity": 50, "target": 560}])

    sid = await writer.save_strategy(
        strategy_id=strat_id, symbol="CIT", side="SELL",
        total_quantity=50, entry_price=526.0, state="CREATED",
        legs_json=legs,
    )
    assert sid > 0

    # Transition state
    await writer.update_strategy_state(strat_id, "ARMED")
    await writer.log_strategy_event(strat_id, "CREATED", "ARMED", "User armed strategy")

    # Verify state
    row = await writer.db.fetch_one(
        "SELECT * FROM strategies WHERE strategy_id = ?", (strat_id,)
    )
    assert row["state"] == "ARMED"
    assert row["closed_at"] is None

    # Close strategy
    await writer.update_strategy_state(strat_id, "FILLED")
    row = await writer.db.fetch_one(
        "SELECT * FROM strategies WHERE strategy_id = ?", (strat_id,)
    )
    assert row["state"] == "FILLED"
    assert row["closed_at"] is not None

    # Strategy events audit trail
    events = await writer.db.fetch_all(
        "SELECT * FROM strategy_events WHERE strategy_id = ?", (strat_id,)
    )
    assert len(events) == 1
    assert events[0]["from_state"] == "CREATED"
    assert events[0]["to_state"] == "ARMED"


# =====================================================================
# Orders & Order Events
# =====================================================================


@pytest.mark.anyio
async def test_order_lifecycle(writer: AsyncDatabaseWriter):
    oid = await writer.save_order(
        execution_id="EXEC-001", symbol="CIT", side="SELL",
        quantity=50, requested_price=560.0, state="SUBMITTING",
        strategy_id="STRAT-001",
    )
    assert oid > 0

    # Update to SUBMITTED
    await writer.update_order_state(
        "EXEC-001", "SUBMITTED", tms_order_id="PAPER-1001",
    )
    await writer.log_order_event("EXEC-001", "SUBMITTING", "SUBMITTED")

    row = await writer.db.fetch_one(
        "SELECT * FROM orders WHERE execution_id = ?", ("EXEC-001",)
    )
    assert row["state"] == "SUBMITTED"
    assert row["tms_order_id"] == "PAPER-1001"

    # Test UNKNOWN state with reconciliation
    await writer.update_order_state(
        "EXEC-001", "UNKNOWN", reconciliation_req=True,
        error_message="Timeout during submission",
    )
    row = await writer.db.fetch_one(
        "SELECT * FROM orders WHERE execution_id = ?", ("EXEC-001",)
    )
    assert row["state"] == "UNKNOWN"
    assert row["reconciliation_req"] == 1
    assert row["error_message"] == "Timeout during submission"


@pytest.mark.anyio
async def test_order_upsert_no_duplicate(writer: AsyncDatabaseWriter):
    """Saving an order with the same execution_id updates instead of duplicating."""
    await writer.save_order(
        execution_id="EXEC-DUP", symbol="CIT", side="BUY",
        quantity=10, requested_price=500.0, state="SUBMITTING",
    )
    await writer.save_order(
        execution_id="EXEC-DUP", symbol="CIT", side="BUY",
        quantity=10, requested_price=500.0, state="ACCEPTED",
        tms_order_id="TMS-99",
    )

    rows = await writer.db.fetch_all(
        "SELECT * FROM orders WHERE execution_id = ?", ("EXEC-DUP",)
    )
    assert len(rows) == 1
    assert rows[0]["state"] == "ACCEPTED"
    assert rows[0]["tms_order_id"] == "TMS-99"


# =====================================================================
# Fills
# =====================================================================


@pytest.mark.anyio
async def test_fill_recording(writer: AsyncDatabaseWriter):
    fid = await writer.record_fill(
        execution_id="EXEC-001", symbol="CIT", side="BUY",
        fill_quantity=10, fill_price=500.0, fee=125.0,
        tms_order_id="TMS-100",
    )
    assert fid > 0

    fills = await writer.get_fills_by_order("EXEC-001")
    assert len(fills) == 1
    assert fills[0]["fill_quantity"] == 10
    assert fills[0]["fill_price"] == 500.0
    assert fills[0]["fee"] == 125.0


# =====================================================================
# Positions
# =====================================================================


@pytest.mark.anyio
async def test_position_snapshot(writer: AsyncDatabaseWriter):
    await writer.snapshot_positions([
        {"symbol": "CIT", "total_quantity": 100, "free_quantity": 80},
        {"symbol": "NABIL", "total_quantity": 50, "free_quantity": 50},
    ])

    rows = await writer.db.fetch_all("SELECT * FROM positions ORDER BY symbol")
    assert len(rows) == 2
    assert rows[0]["symbol"] == "CIT"
    assert rows[1]["symbol"] == "NABIL"


# =====================================================================
# Trades & P&L
# =====================================================================


@pytest.mark.anyio
async def test_trade_lifecycle(writer: AsyncDatabaseWriter):
    tid = await writer.record_trade(
        symbol="CIT", side="BUY", quantity=10, entry_price=500.0,
        strategy_id="STRAT-001",
    )
    assert tid > 0

    await writer.close_trade(tid, exit_price=560.0, realized_pnl=600.0)

    row = await writer.db.fetch_one("SELECT * FROM trades WHERE id = ?", (tid,))
    assert row["exit_price"] == 560.0
    assert row["realized_pnl"] == 600.0
    assert row["closed_at"] is not None


@pytest.mark.anyio
async def test_pnl_snapshot(writer: AsyncDatabaseWriter):
    pid = await writer.save_pnl_snapshot(
        snapshot_date="2026-09-27",
        realized_pnl=5000.0,
        unrealized_pnl=1200.0,
        trade_count=5,
        win_count=3,
        loss_count=2,
    )
    assert pid > 0

    row = await writer.db.fetch_one("SELECT * FROM pnl_snapshots WHERE id = ?", (pid,))
    assert row["realized_pnl"] == 5000.0
    assert row["win_count"] == 3


# =====================================================================
# Latency Events
# =====================================================================


@pytest.mark.anyio
async def test_latency_event_recording(writer: AsyncDatabaseWriter):
    lid = await writer.record_latency_event(
        execution_id="EXEC-LAT-1",
        trigger_timestamp_ns=1000000,
        risk_completion_ns=1100000,
        request_timestamp_ns=1200000,
        response_timestamp_ns=1500000,
        total_hot_path_ns=500000,
        total_hot_path_ms=0.5,
    )
    assert lid > 0

    events = await writer.get_recent_latency_events(limit=10)
    assert len(events) == 1
    assert events[0]["total_hot_path_ms"] == 0.5


# =====================================================================
# System Events
# =====================================================================


@pytest.mark.anyio
async def test_system_event_logging(writer: AsyncDatabaseWriter):
    sid = await writer.log_system_event(
        event_type="KILL_SWITCH",
        message="Kill switch activated by user",
        severity="CRITICAL",
        details_json=json.dumps({"reason": "manual"}),
    )
    assert sid > 0

    events = await writer.get_recent_system_events(severity="CRITICAL")
    assert len(events) == 1
    assert events[0]["event_type"] == "KILL_SWITCH"


# =====================================================================
# Telegram Commands
# =====================================================================


@pytest.mark.anyio
async def test_telegram_command_logging(writer: AsyncDatabaseWriter):
    tid = await writer.log_telegram_command(
        chat_id="12345", command="/status",
        user_id="user1", arguments=None,
        response="System is ARMED", success=True,
    )
    assert tid > 0

    rows = await writer.db.fetch_all("SELECT * FROM telegram_commands")
    assert len(rows) == 1
    assert rows[0]["command"] == "/status"
    assert rows[0]["success"] == 1


# =====================================================================
# Non-Blocking Safety: DB failure doesn't crash hot path
# =====================================================================


@pytest.mark.anyio
async def test_writer_survives_closed_db():
    """Writer methods must not throw even if the database is closed/broken."""
    db = Database(":memory:")
    await db.connect()
    writer = AsyncDatabaseWriter(db)
    await db.close()

    # All these should return 0 or None, not raise
    result = await writer.upsert_user("test")
    assert result == 0

    result = await writer.save_order(
        execution_id="X", symbol="X", side="BUY",
        quantity=1, requested_price=1.0,
    )
    assert result == 0

    await writer.log_system_event("TEST", "test")


# =====================================================================
# File-backed DB Persistence & Restart Recovery
# =====================================================================


@pytest.mark.anyio
async def test_file_db_persistence_across_restart():
    """Data persists across Database close/reopen (simulated restart)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test_persist.db"

        # Session 1: Write data
        async with Database(db_path) as db1:
            writer1 = AsyncDatabaseWriter(db1)
            await writer1.save_strategy(
                strategy_id="PERSIST-1", symbol="CIT", side="SELL",
                total_quantity=50, entry_price=526.0, state="WATCHING",
            )
            await writer1.save_order(
                execution_id="EXEC-PERSIST-1", symbol="CIT", side="SELL",
                quantity=50, requested_price=560.0, state="SUBMITTED",
                strategy_id="PERSIST-1", tms_order_id="TMS-500",
            )
            await writer1.record_fill(
                execution_id="EXEC-PERSIST-1", symbol="CIT", side="SELL",
                fill_quantity=50, fill_price=560.0, fee=140.0,
            )

        # Session 2: Read back after restart
        async with Database(db_path) as db2:
            writer2 = AsyncDatabaseWriter(db2)

            strategies = await writer2.get_active_strategies()
            assert len(strategies) == 1
            assert strategies[0]["strategy_id"] == "PERSIST-1"
            assert strategies[0]["state"] == "WATCHING"

            orders = await writer2.get_orders_by_strategy("PERSIST-1")
            assert len(orders) == 1
            assert orders[0]["tms_order_id"] == "TMS-500"

            fills = await writer2.get_fills_by_order("EXEC-PERSIST-1")
            assert len(fills) == 1
            assert fills[0]["fill_price"] == 560.0


# =====================================================================
# Query Helpers
# =====================================================================


@pytest.mark.anyio
async def test_get_active_strategies(writer: AsyncDatabaseWriter):
    await writer.save_strategy(
        strategy_id="S-ACTIVE", symbol="CIT", side="BUY",
        total_quantity=10, entry_price=500.0, state="WATCHING",
    )
    await writer.save_strategy(
        strategy_id="S-CLOSED", symbol="CIT", side="BUY",
        total_quantity=10, entry_price=500.0, state="FILLED",
    )

    active = await writer.get_active_strategies()
    assert len(active) == 1
    assert active[0]["strategy_id"] == "S-ACTIVE"


@pytest.mark.anyio
async def test_get_pending_orders(writer: AsyncDatabaseWriter):
    await writer.save_order(
        execution_id="E-PENDING", symbol="CIT", side="BUY",
        quantity=10, requested_price=500.0, state="SUBMITTED",
    )
    await writer.save_order(
        execution_id="E-DONE", symbol="CIT", side="BUY",
        quantity=10, requested_price=500.0, state="FILLED",
    )

    pending = await writer.get_pending_orders()
    assert len(pending) == 1
    assert pending[0]["execution_id"] == "E-PENDING"
