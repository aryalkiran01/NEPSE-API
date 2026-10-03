"""
Automated unit and integration tests for the PAPER trading lifecycle:
BUY -> OPEN -> SIMULATED FILL -> FILLED -> POSITION CREATION -> SELL -> SIMULATED FILL -> POSITION CLOSE.

Safety Verifications:
- Simulated fills strictly rejected in LIVE mode.
- Duplicate fills rejected.
- Oversell rejected by RiskEngine.
- Quantity reservation properly released after fill.
- Database consistency for orders, fills, order_events, and positions.
"""

from __future__ import annotations

import pytest

from nepse_tms.broker_paper import PaperBroker
from nepse_tms.db.database import Database
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.ledger.engine import TradeLedger
from nepse_tms.models import Side
from nepse_tms.modes import TradingMode
from nepse_tms.risk.engine import RiskConfig, RiskEngine
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_paper_buy_to_open():
    """Test that placing a paper order creates an OPEN order."""
    broker = PaperBroker()
    res = await broker.place_order(side="BUY", symbol="SYPNL", quantity=10, price=1340.0)
    assert res.submitted is True
    assert res.exchange_order_id.startswith("PAPER-")

    orders = await broker.get_orders()
    assert len(orders) == 1
    assert orders[0].symbol == "SYPNL"
    assert orders[0].status == "OPEN"
    assert orders[0].quantity == 10.0
    assert orders[0].traded_quantity == 0.0


@pytest.mark.anyio
async def test_paper_simulated_fill_buy_creates_position():
    """Test that simulating a fill on a BUY order updates order to FILLED and creates a holding."""
    broker = PaperBroker()
    ledger = TradeLedger()
    risk_engine = RiskEngine(config=RiskConfig())
    strategy_engine = StrategyEngine()
    exec_engine = HotPathExecutionEngine(
        strategy_engine=strategy_engine,
        risk_engine=risk_engine,
        broker=broker,
    )
    bot = TelegramControlBot(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        risk_engine=risk_engine,
        strategy_engine=strategy_engine,
        execution_engine=exec_engine,
        broker=broker,
        trade_ledger=ledger,
        mode=TradingMode.PAPER,
    )

    # 1. Place order
    res = await broker.place_order(side="BUY", symbol="SYPNL", quantity=10, price=1340.0)
    order_id = res.exchange_order_id

    # 2. Simulate Fill via Telegram command
    cmd = parse_telegram_message(f"/fill {order_id}", chat_id="123456789", user_id="user1")
    assert cmd is not None
    resp_text = await bot.process_command(cmd)

    assert "PAPER ORDER FILLED" in resp_text
    assert "FILLED" in resp_text
    assert "SYPNL" in resp_text
    assert "10" in resp_text

    # 3. Verify broker state
    orders = await broker.get_orders()
    assert orders[0].status == "FILLED"
    assert orders[0].traded_quantity == 10.0
    assert orders[0].remaining_quantity == 0.0

    # 4. Verify holdings
    holdings = await broker.get_positions()
    assert len(holdings) == 1
    assert holdings[0].symbol == "SYPNL"
    assert holdings[0].total_quantity == 10.0
    assert holdings[0].free_quantity == 10.0
    assert holdings[0].avg_cost == 1340.0

    # 5. Verify trade ledger
    assert "SYPNL" in ledger.positions
    assert ledger.positions["SYPNL"].quantity == 10.0
    assert ledger.positions["SYPNL"].avg_cost == 1340.0


@pytest.mark.anyio
async def test_paper_orders_and_positions_formatting():
    """Test that /orders and /positions output clearly show order details and holdings."""
    broker = PaperBroker()
    bot = TelegramControlBot(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        broker=broker,
        mode=TradingMode.PAPER,
    )

    # Place and fill
    res = await broker.place_order(side="BUY", symbol="SYPNL", quantity=10, price=1340.0)
    fill_cmd = parse_telegram_message(f"/fill {res.exchange_order_id}", chat_id="123456789")
    await bot.process_command(fill_cmd)

    # Test /orders
    orders_cmd = parse_telegram_message("/orders", chat_id="123456789")
    orders_resp = await bot.process_command(orders_cmd)
    assert res.exchange_order_id in orders_resp
    assert "SYPNL" in orders_resp
    assert "BUY" in orders_resp
    assert "Filled: 10" in orders_resp
    assert "FILLED" in orders_resp

    # Test /positions
    pos_cmd = parse_telegram_message("/positions", chat_id="123456789")
    pos_resp = await bot.process_command(pos_cmd)
    assert "SYPNL" in pos_resp
    assert "Total=10" in pos_resp
    assert "Free=10" in pos_resp
    assert "1340.0" in pos_resp


@pytest.mark.anyio
async def test_paper_sell_against_position_and_close():
    """Test full cycle: BUY -> FILL -> SELL -> FILL -> POSITION CLOSED."""
    broker = PaperBroker()
    ledger = TradeLedger()
    risk_engine = RiskEngine(config=RiskConfig())
    bot = TelegramControlBot(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        risk_engine=risk_engine,
        broker=broker,
        trade_ledger=ledger,
        mode=TradingMode.PAPER,
    )

    # 1. Buy and Fill
    b_res = await broker.place_order(side="BUY", symbol="SYPNL", quantity=10, price=1340.0)
    await bot.process_command(parse_telegram_message(f"/fill {b_res.exchange_order_id}", chat_id="123456789"))

    # 2. Sell
    s_res = await broker.place_order(side="SELL", symbol="SYPNL", quantity=10, price=1360.0)
    assert s_res.submitted is True
    sell_order_id = s_res.exchange_order_id

    # 3. Fill Sell
    await bot.process_command(parse_telegram_message(f"/fill {sell_order_id}", chat_id="123456789"))

    # 4. Verify broker holding is 0
    holdings = await broker.get_positions(held_only=True)
    assert len(holdings) == 0

    # 5. Verify ledger position is closed and P&L is realized (+200)
    assert "SYPNL" not in ledger.positions
    pnl = ledger.get_trade_summary()
    assert pnl["realized_pnl"] == 200.0


@pytest.mark.anyio
async def test_oversell_rejected():
    """Test that attempting to sell more than held free quantity is rejected."""
    broker = PaperBroker()
    risk_engine = RiskEngine(config=RiskConfig())
    strategy_engine = StrategyEngine()
    exec_engine = HotPathExecutionEngine(
        strategy_engine=strategy_engine,
        risk_engine=risk_engine,
        broker=broker,
    )
    bot = TelegramControlBot(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        risk_engine=risk_engine,
        strategy_engine=strategy_engine,
        execution_engine=exec_engine,
        broker=broker,
        mode=TradingMode.PAPER,
    )

    # Seed 5 shares of SYPNL
    broker.set_position("SYPNL", total_quantity=5.0, free_quantity=5.0, avg_cost=1000.0)

    # Initiate /sell for 10 shares (enters review flow)
    cmd = parse_telegram_message("/sell SYPNL 10 1050", chat_id="123456789", user_id="user1")
    review_resp = await bot.process_command(cmd)
    assert "/confirm_order" in review_resp

    # Extract token
    import re
    m = re.search(r"/confirm_order\s+([A-Za-z0-9\-]+)", review_resp)
    assert m is not None
    token_id = m.group(1)

    # Confirm order -> Risk Engine must reject due to insufficient free quantity
    confirm_cmd = parse_telegram_message(f"/confirm_order {token_id}", chat_id="123456789", user_id="user1")
    confirm_resp = await bot.process_command(confirm_cmd)
    assert "REJECTED" in confirm_resp.upper() or "INSUFFICIENT" in confirm_resp.upper()


@pytest.mark.anyio
async def test_duplicate_fill_rejected():
    """Test that calling /fill on an already FILLED order is rejected."""
    broker = PaperBroker()
    bot = TelegramControlBot(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        broker=broker,
        mode=TradingMode.PAPER,
    )

    res = await broker.place_order(side="BUY", symbol="SYPNL", quantity=10, price=1340.0)
    order_id = res.exchange_order_id

    # First fill succeeds
    resp1 = await bot.process_command(parse_telegram_message(f"/fill {order_id}", chat_id="123456789"))
    assert "PAPER ORDER FILLED" in resp1

    # Second fill is rejected
    resp2 = await bot.process_command(parse_telegram_message(f"/fill {order_id}", chat_id="123456789"))
    assert "Cannot fill" in resp2 or "already" in resp2.lower()


@pytest.mark.anyio
async def test_partial_fill():
    """Test partial fill handling."""
    broker = PaperBroker()
    bot = TelegramControlBot(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        broker=broker,
        mode=TradingMode.PAPER,
    )

    res = await broker.place_order(side="BUY", symbol="SYPNL", quantity=10, price=1340.0)
    order_id = res.exchange_order_id

    # Fill 4 out of 10
    resp = await bot.process_command(parse_telegram_message(f"/fill {order_id} 1340 4", chat_id="123456789"))
    assert "Traded Qty:</b> 4 / 10" in resp
    assert "PARTIALLY_FILLED" in resp

    orders = await broker.get_orders()
    assert orders[0].status == "PARTIALLY_FILLED"
    assert orders[0].traded_quantity == 4.0
    assert orders[0].remaining_quantity == 6.0

    # Fill remaining 6
    resp2 = await bot.process_command(parse_telegram_message(f"/fill {order_id} 1340 6", chat_id="123456789"))
    assert "Traded Qty:</b> 10 / 10" in resp2
    assert "FILLED" in resp2


@pytest.mark.anyio
async def test_live_mode_refuses_simulated_fill():
    """Test that LIVE mode strictly refuses to execute simulated fills."""
    broker = PaperBroker()
    bot = TelegramControlBot(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        broker=broker,
        mode=TradingMode.LIVE,
    )

    cmd = parse_telegram_message("/fill PAPER-1001", chat_id="123456789")
    resp = await bot.process_command(cmd)

    assert "SIMULATED FILLS DISABLED" in resp
    assert "LIVE mode" in resp


@pytest.mark.anyio
async def test_database_records_consistency():
    """Test that fills, orders, and order_events are saved to database correctly."""
    db = Database(":memory:")
    await db.initialize()
    writer = AsyncDatabaseWriter(db)

    broker = PaperBroker()
    bot = TelegramControlBot(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        chat_id="123456789",
        broker=broker,
        db_writer=writer,
        mode=TradingMode.PAPER,
    )

    res = await broker.place_order(side="BUY", symbol="SYPNL", quantity=10, price=1340.0)
    order_id = res.exchange_order_id

    # Fill order
    await bot.process_command(parse_telegram_message(f"/fill {order_id}", chat_id="123456789", user_id="user1"))

    # Verify orders table
    order_row = await db.fetch_one("SELECT * FROM orders WHERE execution_id = ?", (order_id,))
    assert order_row is not None
    assert order_row["symbol"] == "SYPNL"
    assert order_row["state"] == "FILLED"
    assert order_row["filled_quantity"] == 10

    # Verify fills table
    fill_row = await db.fetch_one("SELECT * FROM fills WHERE execution_id = ?", (order_id,))
    assert fill_row is not None
    assert fill_row["symbol"] == "SYPNL"
    assert fill_row["fill_quantity"] == 10
    assert fill_row["fill_price"] == 1340.0

    # Verify order_events table
    event_rows = await db.fetch_all("SELECT * FROM order_events WHERE execution_id = ?", (order_id,))
    assert len(event_rows) >= 1
    assert any(e["to_state"] == "FILLED" for e in event_rows)

    await db.close()
