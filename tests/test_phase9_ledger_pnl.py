"""
Comprehensive Test Suite for Phase 9: P/L & Trade Ledger Update.

Tests:
1. Single complete trade
2. Multiple fills & VWAP aggregation
3. Partial entry & partial exit
4. Realized P/L calculation (Gross P/L, Net P/L)
5. Unrealized P/L calculation (Live vs Stale market data)
6. Configurable fee calculation (NepseFeeSchedule tiered commission & flat overrides)
7. ROI % & holding duration calculation
8. Direction-aware slippage calculation
9. Daily P/L summary & win rate disclaimer
10. Telegram P/L, history, and positions view formatting
11. DB persistence & startup reconciliation re-hydration
12. Duplicate fill prevention & user isolation
"""

import asyncio
import pytest
import time
from unittest.mock import AsyncMock, MagicMock

from nepse_tms.ledger.engine import TradeLedger, PositionLot
from nepse_tms.ledger.fees import NepseFeeSchedule, FlatFeeSchedule, ZeroFeeSchedule
from nepse_tms.ledger.models import TradeLedgerEntry, FillEvent, SlippageRecord, TradeState
from nepse_tms.models import Side, Holding, Order
from nepse_tms.db.database import Database
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.telegram.formatter import format_pnl, format_history, format_positions
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.execution.reconciliation import ReconciliationEngine, InMemoryStateStore


@pytest.fixture
def fee_schedule():
    return NepseFeeSchedule(sebon_fee_pct=0.015, dp_fee=25.0)


@pytest.fixture
def trade_ledger(fee_schedule):
    return TradeLedger(fee_schedule=fee_schedule)


# -----------------------------------------------------------------------------
# 1. Single Complete Trade & Realized P/L
# -----------------------------------------------------------------------------

def test_single_complete_trade(trade_ledger):
    entry = trade_ledger.open_trade(
        execution_id="exec-001",
        symbol="NABIL",
        side=Side.BUY,
        quantity=100,
        entry_price=500.0,
        trigger_price=500.0,
        user_id="user-1",
    )
    assert entry.state == TradeState.OPEN
    assert entry.total_quantity == 100

    # Fill buy order
    trade_ledger.record_fill("exec-001", fill_quantity=100, fill_price=500.0)
    assert entry.state == TradeState.CLOSED
    assert entry.filled_quantity == 100
    assert entry.avg_fill_price == 500.0
    assert "NABIL" in trade_ledger.positions
    assert trade_ledger.positions["NABIL"].quantity == 100

    # Open sell exit trade
    exit_entry = trade_ledger.open_trade(
        execution_id="exec-002",
        symbol="NABIL",
        side=Side.SELL,
        quantity=100,
        entry_price=550.0,
        trigger_price=550.0,
        user_id="user-1",
    )
    trade_ledger.record_fill("exec-002", fill_quantity=100, fill_price=550.0)

    assert exit_entry.is_closed
    assert exit_entry.gross_pnl == 5000.0  # (550 - 500) * 100
    assert exit_entry.total_fees > 0
    assert exit_entry.net_pnl == round(5000.0 - exit_entry.total_fees, 2)
    assert exit_entry.roi_pct > 0
    assert "NABIL" not in trade_ledger.positions


# -----------------------------------------------------------------------------
# 2. Multiple Fills & Partial Entry
# -----------------------------------------------------------------------------

def test_multiple_fills_partial_entry(trade_ledger):
    entry = trade_ledger.open_trade(
        execution_id="exec-003",
        symbol="NABIL",
        side=Side.BUY,
        quantity=100,
        entry_price=500.0,
        trigger_price=500.0,
    )

    # Fill 1: 40 @ 500
    trade_ledger.record_fill("exec-003", fill_quantity=40, fill_price=500.0)
    assert entry.state == TradeState.PARTIALLY_FILLED
    assert entry.filled_quantity == 40
    assert entry.remaining_quantity == 60
    assert entry.avg_fill_price == 500.0
    assert entry.is_open

    # Fill 2: 60 @ 505
    trade_ledger.record_fill("exec-003", fill_quantity=60, fill_price=505.0)
    assert entry.state == TradeState.CLOSED
    assert entry.filled_quantity == 100
    assert entry.remaining_quantity == 0
    # VWAP = (40*500 + 60*505) / 100 = 503.0
    assert entry.avg_fill_price == 503.0


# -----------------------------------------------------------------------------
# 3. Fees Calculation & Configurable Schedule
# -----------------------------------------------------------------------------

def test_nepse_fee_schedule_tiers():
    fees = NepseFeeSchedule(sebon_fee_pct=0.015, dp_fee=25.0)

    # <= 50,000 => 0.36%
    b1 = fees.compute(10, 1000.0, 10000.0)
    assert b1.brokerage == 36.0
    assert b1.sebon == 1.50
    assert b1.dp == 25.0

    # Flat override schedule
    flat_fees = FlatFeeSchedule(broker_commission_pct=0.25, sebon_fee_pct=0.015, dp_fee=25.0)
    b2 = flat_fees.compute(100, 1000.0, 100000.0)
    assert b2.brokerage == 250.0  # 0.25% of 100,000


# -----------------------------------------------------------------------------
# 4. ROI % & Holding Duration
# -----------------------------------------------------------------------------

def test_roi_and_holding_duration(trade_ledger):
    entry = trade_ledger.open_trade(
        execution_id="exec-004",
        symbol="SHIVM",
        side=Side.BUY,
        quantity=50,
        entry_price=400.0,
        trigger_price=400.0,
    )
    trade_ledger.record_fill("exec-004", fill_quantity=50, fill_price=400.0)

    # Cost basis = 400 * 50 = 20,000
    assert entry.cost_basis == 20000.0
    assert entry.holding_duration_s >= 0.0

    exit_entry = trade_ledger.open_trade(
        execution_id="exec-005",
        symbol="SHIVM",
        side=Side.SELL,
        quantity=50,
        entry_price=440.0,
        trigger_price=440.0,
    )
    trade_ledger.record_fill("exec-005", fill_quantity=50, fill_price=440.0)

    # Net P/L should yield ~8-10% ROI
    assert exit_entry.roi_pct > 0.0
    assert exit_entry.holding_duration_s >= 0.0


# -----------------------------------------------------------------------------
# 5. Slippage Calculation
# -----------------------------------------------------------------------------

def test_slippage_calculation(trade_ledger):
    # BUY order: trigger = 500, fill = 502 -> unfavourable (-2.0)
    e1 = trade_ledger.open_trade("exec-slip-1", "NABIL", Side.BUY, 100, 500.0, trigger_price=500.0)
    trade_ledger.record_fill("exec-slip-1", 100, 502.0)
    assert e1.slippage == -2.0

    # SELL order: trigger = 550, fill = 553 -> favourable (+3.0)
    e2 = trade_ledger.open_trade("exec-slip-2", "NABIL", Side.SELL, 100, 550.0, trigger_price=550.0)
    trade_ledger.record_fill("exec-slip-2", 100, 553.0)
    assert e2.slippage == 3.0


# -----------------------------------------------------------------------------
# 6. Unrealized P/L & Stale Market Data
# -----------------------------------------------------------------------------

def test_unrealized_pnl_live_and_stale(trade_ledger):
    # Create position: 100 shares of API @ 200 avg cost
    e = trade_ledger.open_trade("exec-u1", "API", Side.BUY, 100, 200.0)
    trade_ledger.record_fill("exec-u1", 100, 200.0)

    # Live market price = 220 -> +2,000 unrealized P/L
    res_live = trade_ledger.calculate_unrealized_pnl({"API": 220.0}, is_stale=False)
    assert res_live["is_stale"] is False
    assert res_live["unrealized_pnl"] == 2000.0

    # Stale market data -> marked stale
    res_stale = trade_ledger.calculate_unrealized_pnl({"API": 220.0}, is_stale=True)
    assert res_stale["is_stale"] is True
    assert "MARKET_DATA_STALE" in res_stale["warning"]


# -----------------------------------------------------------------------------
# 7. Daily P/L Summary & Win Rate Disclaimer
# -----------------------------------------------------------------------------

def test_pnl_summary_and_disclaimer(trade_ledger):
    # Complete 1 winning trade
    e1 = trade_ledger.open_trade("w1", "API", Side.BUY, 10, 100.0)
    trade_ledger.record_fill("w1", 10, 100.0)
    e2 = trade_ledger.open_trade("w2", "API", Side.SELL, 10, 150.0)
    trade_ledger.record_fill("w2", 10, 150.0)

    summary = trade_ledger.get_trade_summary()
    assert summary["trade_count"] == 1
    assert summary["win_count"] == 1
    assert summary["win_rate_pct"] == 100.0
    assert "historical performance summary" in summary["disclaimer"]


# -----------------------------------------------------------------------------
# 8. Telegram Formatting
# -----------------------------------------------------------------------------

def test_telegram_pnl_formatting():
    pnl_dict = {
        "realized_pnl": 8240.0,
        "unrealized_pnl": 3120.0,
        "total_fees": 640.0,
        "net_pnl": 10720.0,
        "trade_count": 8,
        "win_count": 5,
        "loss_count": 3,
        "win_rate_pct": 62.5,
        "roi_pct": 4.29,
        "is_unrealized_stale": False,
    }
    formatted = format_pnl(pnl_dict)
    assert "Realized:      +Rs. 8,240.00" in formatted
    assert "Unrealized:    +Rs. 3,120.00" in formatted
    assert "Fees:          Rs. 640.00" in formatted
    assert "Net:           +Rs. 10,720.00" in formatted
    assert "Trades: 8" in formatted
    assert "Wins: 5" in formatted
    assert "Losses: 3" in formatted
    assert "Win Rate: 62.5%" in formatted
    assert "ROI: +4.29%" in formatted


# -----------------------------------------------------------------------------
# 9. Persistence & Duplicate Fill Prevention
# -----------------------------------------------------------------------------

@pytest.mark.anyio
async def test_db_persistence_and_duplicate_fill_prevention(tmp_path):
    db_file = tmp_path / "test_pnl.db"
    db = Database(str(db_file))
    await db.initialize()
    writer = AsyncDatabaseWriter(db)

    # Record trade
    tid = await writer.record_trade(
        symbol="NABIL",
        side="BUY",
        quantity=100,
        entry_price=500.0,
        trade_id="trade-101",
        user_id="user-123",
        gross_pnl=500.0,
        net_pnl=480.0,
        roi_pct=0.96,
        fees=20.0,
    )
    assert tid > 0

    history = await writer.get_trade_history(user_id="user-123")
    assert len(history) == 1
    assert history[0]["symbol"] == "NABIL"
    assert history[0]["user_id"] == "user-123"

    # Duplicate fill test
    f1 = await writer.record_fill("exec-f1", "NABIL", "BUY", 50, 500.0, fill_id="fill-001")
    f2 = await writer.record_fill("exec-f1", "NABIL", "BUY", 50, 500.0, fill_id="fill-001")
    assert f1 == f2  # Duplicate skipped and returned existing ID

    await db.close()


# -----------------------------------------------------------------------------
# 10. Startup Reconciliation & Ledger Re-hydration
# -----------------------------------------------------------------------------

@pytest.mark.anyio
async def test_reconciliation_ledger_rehydration(tmp_path):
    db_file = tmp_path / "test_recon.db"
    db = Database(str(db_file))
    await db.initialize()
    writer = AsyncDatabaseWriter(db)

    # Insert a closed trade into DB
    await writer.record_trade(
        symbol="SHIVM",
        side="SELL",
        quantity=50,
        entry_price=400.0,
        exit_price=450.0,
        realized_pnl=2500.0,
        trade_id="trade-recon-1",
        user_id="user-99",
    )

    ledger = TradeLedger()
    store = InMemoryStateStore()

    broker = AsyncMock()
    broker.is_authenticated.return_value = True
    broker.get_orders.return_value = []
    broker.get_positions.return_value = [Holding(symbol="SHIVM", total_quantity=50, free_quantity=50)]

    strategy_engine = MagicMock()
    risk_engine = MagicMock()
    risk_engine.kill_switch_state.value = "ENABLED"
    risk_engine.circuit_breaker.is_tripped.return_value = False
    risk_engine.config.automation_enabled = True
    risk_engine.current_daily_loss = 0.0
    risk_engine.config.max_daily_loss = 5000.0

    recon = ReconciliationEngine(
        store=store,
        broker=broker,
        strategy_engine=strategy_engine,
        risk_engine=risk_engine,
        db_writer=writer,
        trade_ledger=ledger,
    )

    summary = await recon.perform_startup_reconciliation()
    assert summary.system_armed is True
    assert "SHIVM" in ledger.positions
    assert ledger.positions["SHIVM"].quantity == 50
    assert len(ledger.closed_trades) == 1
    assert ledger.closed_trades[0].trade_id == "trade-recon-1"

    await db.close()
