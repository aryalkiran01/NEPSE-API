"""
Unit Tests for Telegram Control Plane.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from nepse_tms.broker_paper import PaperBroker
from nepse_tms.db.database import Database
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.ledger.engine import TradeLedger
from nepse_tms.models import Holding, Order, Side
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState, TriggerType
from nepse_tms.telegram.alerts import AlertNotifier
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_add_strategy_command, parse_telegram_message


# ---------------------------------------------------------------------
# Command Parsing Tests
# ---------------------------------------------------------------------

def test_parse_telegram_message() -> None:
    cmd = parse_telegram_message("/status", chat_id="12345", user_id="999")
    assert cmd is not None
    assert cmd.command == "/status"
    assert cmd.args == []
    assert cmd.chat_id == "12345"

    cmd2 = parse_telegram_message("/add@MyBot ABC SELL 100 target=568 sl=505", chat_id="12345")
    assert cmd2 is not None
    assert cmd2.command == "/add"
    assert cmd2.args == ["ABC", "SELL", "100", "target=568", "sl=505"]


def test_parse_add_strategy_exact_target_and_sl() -> None:
    cfg = parse_add_strategy_command("ABC SELL 100 target=568 sl=505")
    assert cfg.symbol == "ABC"
    assert cfg.total_quantity == 100
    assert cfg.strategy_id.startswith("STR-")
    assert len(cfg.legs) == 2

    tp_leg = next(l for l in cfg.legs if l.trigger_type == TriggerType.TAKE_PROFIT)
    assert tp_leg.target_value == 568.0
    assert tp_leg.computed_trigger_price == 568.0
    assert tp_leg.side == Side.SELL

    sl_leg = next(l for l in cfg.legs if l.trigger_type == TriggerType.STOP_LOSS)
    assert sl_leg.target_value == 505.0
    assert sl_leg.computed_trigger_price == 505.0


def test_parse_add_strategy_pct_and_trailing() -> None:
    cfg = parse_add_strategy_command("NDL BUY 50 entry=526 target=8% sl=-4% trailing=2%")
    assert cfg.symbol == "NDL"
    assert cfg.entry_price == 526.0

    sl_leg = next(l for l in cfg.legs if l.trigger_type == TriggerType.TRAILING_STOP)
    assert sl_leg.trailing_distance == 2.0
    assert sl_leg.is_trailing_pct is True


def test_parse_add_strategy_validation() -> None:
    with pytest.raises(ValueError, match="Usage"):
        parse_add_strategy_command("")

    with pytest.raises(ValueError, match="Invalid side"):
        parse_add_strategy_command("ABC HOLD 100 target=568")

    with pytest.raises(ValueError, match="at least one target"):
        parse_add_strategy_command("ABC SELL 100")


# ---------------------------------------------------------------------
# Telegram Control Bot Unit Tests
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_bot_start_and_status() -> None:
    risk_engine = RiskEngine()
    strategy_engine = StrategyEngine()
    broker = PaperBroker()

    bot = TelegramControlBot(
        risk_engine=risk_engine,
        strategy_engine=strategy_engine,
        broker=broker,
        require_confirmation=True,
    )

    cmd_start = parse_telegram_message("/start", chat_id="100")
    resp_start = await bot.process_command(cmd_start)
    assert "NEPSE Fast Trader Control Hub" in resp_start

    cmd_status = parse_telegram_message("/status", chat_id="100")
    resp_status = await bot.process_command(cmd_status)
    assert "NEPSE FAST TRADER STATUS" in resp_status
    assert "System:" in resp_status
    assert "Armed Strategies:</b> 0" in resp_status


@pytest.mark.anyio
async def test_bot_kill_resume_arm_disarm() -> None:
    risk_engine = RiskEngine()
    bot = TelegramControlBot(risk_engine=risk_engine)

    # Test /kill
    cmd_kill = parse_telegram_message("/kill", chat_id="100")
    resp_kill = await bot.process_command(cmd_kill)
    assert "GLOBAL KILL SWITCH ACTIVATED" in resp_kill
    assert risk_engine.kill_switch_state == KillSwitchState.DISABLED

    # Test /resume
    cmd_resume = parse_telegram_message("/resume", chat_id="100")
    resp_resume = await bot.process_command(cmd_resume)
    assert "GLOBAL KILL SWITCH RESUMED" in resp_resume
    assert risk_engine.kill_switch_state == KillSwitchState.ENABLED

    # Test /disarm
    cmd_disarm = parse_telegram_message("/disarm", chat_id="100")
    resp_disarm = await bot.process_command(cmd_disarm)
    assert "DISARMED" in resp_disarm
    assert risk_engine.config.automation_enabled is False

    # Test /arm
    cmd_arm = parse_telegram_message("/arm", chat_id="100")
    resp_arm = await bot.process_command(cmd_arm)
    assert "ARMED" in resp_arm
    assert risk_engine.config.automation_enabled is True


@pytest.mark.anyio
async def test_bot_add_and_confirm_workflow() -> None:
    strategy_engine = StrategyEngine()
    bot = TelegramControlBot(strategy_engine=strategy_engine, require_confirmation=True)

    # Add strategy requiring confirmation
    cmd_add = parse_telegram_message("/add ABC SELL 100 target=568 sl=505", chat_id="100")
    resp_add = await bot.process_command(cmd_add)
    assert "CREATED for <b>ABC</b>" in resp_add
    assert "Confirmation required" in resp_add

    # Extract generated strategy ID
    strat_id = list(bot.pending_confirmations.keys())[0]

    # Confirm strategy
    cmd_confirm = parse_telegram_message(f"/confirm {strat_id}", chat_id="100")
    resp_confirm = await bot.process_command(cmd_confirm)
    assert "CONFIRMED & ARMED" in resp_confirm
    assert strat_id not in bot.pending_confirmations
    assert strat_id in strategy_engine.strategies
    assert strategy_engine.strategies[strat_id].status in (StrategyState.ARMED, StrategyState.WATCHING)


@pytest.mark.anyio
async def test_bot_positions_orders_pnl() -> None:
    broker = PaperBroker()
    ledger = TradeLedger()
    bot = TelegramControlBot(broker=broker, trade_ledger=ledger)

    broker._holdings["NTC"] = Holding(symbol="NTC", total_quantity=100.0, free_quantity=100.0)
    broker._orders.append(
        Order(exchange_order_id="ORD-1", symbol="NTC", side=Side.SELL, quantity=100, price=900.0, traded_quantity=100, remaining_quantity=0, status="FILLED")
    )

    cmd_pos = parse_telegram_message("/positions", chat_id="100")
    resp_pos = await bot.process_command(cmd_pos)
    assert "NTC" in resp_pos
    assert "Total=100.0" in resp_pos

    cmd_ord = parse_telegram_message("/orders", chat_id="100")
    resp_ord = await bot.process_command(cmd_ord)
    assert "ORD-1" in resp_ord
    assert "FILLED" in resp_ord

    cmd_pnl = parse_telegram_message("/pnl", chat_id="100")
    resp_pnl = await bot.process_command(cmd_pnl)
    assert "P/L" in resp_pnl


# ---------------------------------------------------------------------
# Alert Notifier Non-Blocking Safety Tests
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_alert_notifier_offline_does_not_block() -> None:
    # Create httpx client with mock transport that raises a connection error
    def handle_request(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Telegram network offline")

    transport = httpx.MockTransport(handle_request)
    mock_client = httpx.AsyncClient(transport=transport)

    notifier = AlertNotifier(bot_token="FAKE_TOKEN", chat_id="12345", client=mock_client)

    # Call alert methods - none should raise an exception!
    res1 = await notifier.send_alert_async("STRATEGY_ARMED", "Test armed")
    assert res1 is False

    res2 = await notifier.on_trigger("STR-1", "ABC", 568.0)
    assert res2 is False

    res3 = await notifier.on_circuit_breaker(5, 60.0)
    assert res3 is False

    await notifier.close()


@pytest.mark.anyio
async def test_bot_command_logged_to_database(tmp_path) -> None:
    db_path = str(tmp_path / "test_tg.db")
    db = Database(db_path)
    await db.connect()
    writer = AsyncDatabaseWriter(db)

    bot = TelegramControlBot(db_writer=writer)
    cmd = parse_telegram_message("/start", chat_id="999", user_id="user_1")

    await bot.process_command(cmd)

    rows = await db.fetch_all("SELECT * FROM telegram_commands")
    assert len(rows) == 1
    assert rows[0]["command"] == "/start"
    assert rows[0]["chat_id"] == "999"
    assert rows[0]["success"] == 1

    await db.close()
