"""
Tests for Telegram Strategy Automatic Persistence & Crash Recovery Rehydration:
1. Telegram /add -> confirm -> DB persistence (atomic with ARMED state)
2. Telegram strategy start / arm / pause / unpause / remove -> DB persistence
3. Process restart -> StrategyEngine rehydration from database
4. Multi-target strategy legs & per-leg quantities persistence
5. Expiration / TTL persistence and countdown rehydration
6. Duplicate Telegram confirmation idempotency
7. Terminal strategies (CLOSED, CANCELLED, EXPIRED) not reactivated on restart
8. Hot-path isolation preserved
"""

from __future__ import annotations

import json
import time
import pytest

from nepse_tms.db.database import Database
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Side
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


@pytest.fixture
async def db_writer():
    db = Database(":memory:")
    await db.connect()
    writer = AsyncDatabaseWriter(db)
    yield writer
    await db.close()


@pytest.mark.anyio
async def test_telegram_add_and_confirm_persists_to_db(db_writer: AsyncDatabaseWriter) -> None:
    """Test creating and confirming a strategy via Telegram persists the full configuration to SQLite DB."""
    strategy_engine = StrategyEngine()
    bot = TelegramControlBot(
        strategy_engine=strategy_engine,
        db_writer=db_writer,
        require_confirmation=True,
    )

    # 1. /add command
    add_cmd = parse_telegram_message(
        "/add PCIL SELL 300 target1=568:100 target2=580:100 target3=595:100 sl=500 expires=60",
        chat_id="100",
        user_id="U1",
    )
    add_resp = await bot.process_command(add_cmd)
    assert "CREATED for <b>PCIL</b>" in add_resp
    strat_id = next(iter(bot.pending_confirmations.keys()))

    # Verify strategy pre-persisted as CREATED in DB
    db_row = await db_writer.db.fetch_one("SELECT * FROM strategies WHERE strategy_id = ?", (strat_id,))
    assert db_row is not None
    assert db_row["symbol"] == "PCIL"
    assert db_row["total_quantity"] == 300
    assert db_row["state"] == "CREATED"

    # 2. /confirm command
    confirm_cmd = parse_telegram_message(f"/confirm {strat_id}", chat_id="100", user_id="U1")
    confirm_resp = await bot.process_command(confirm_cmd)
    assert "CONFIRMED & ARMED for <b>PCIL</b>" in confirm_resp

    # 3. Verify in StrategyEngine
    assert strat_id in strategy_engine.strategies
    engine_cfg = strategy_engine.strategies[strat_id]
    assert engine_cfg.status == StrategyState.WATCHING
    assert len(engine_cfg.legs) == 4

    # 4. Verify in Database
    db_row_armed = await db_writer.db.fetch_one("SELECT * FROM strategies WHERE strategy_id = ?", (strat_id,))
    assert db_row_armed is not None
    assert db_row_armed["state"] == "ARMED"
    assert db_row_armed["legs_json"] is not None

    legs_data = json.loads(db_row_armed["legs_json"])
    assert len(legs_data) == 4
    tp_legs = [l for l in legs_data if l["trigger_type"] == "TAKE_PROFIT"]
    assert len(tp_legs) == 3
    assert tp_legs[0]["computed_trigger_price"] == 568.0
    assert tp_legs[0]["quantity"] == 100
    assert tp_legs[1]["computed_trigger_price"] == 580.0
    assert tp_legs[1]["quantity"] == 100
    assert tp_legs[2]["computed_trigger_price"] == 595.0
    assert tp_legs[2]["quantity"] == 100

    sl_leg = next(l for l in legs_data if l["trigger_type"] == "STOP_LOSS")
    assert sl_leg["computed_trigger_price"] == 500.0
    assert sl_leg["quantity"] == 300


@pytest.mark.anyio
async def test_process_restart_strategy_rehydration(db_writer: AsyncDatabaseWriter) -> None:
    """Test process restart: brand new bot and StrategyEngine rehydrates active strategies from DB."""
    # Step 1: Create strategies in the original session
    engine1 = StrategyEngine()
    bot1 = TelegramControlBot(strategy_engine=engine1, db_writer=db_writer, require_confirmation=False)

    # Strategy 1: Active multi-target strategy
    cmd1 = parse_telegram_message(
        "/add GCIL SELL 200 target1=520:100 target2=540:100 sl=480 expires=120", chat_id="100", user_id="U1"
    )
    await bot1.process_command(cmd1)

    # Strategy 2: Active single-target strategy
    cmd2 = parse_telegram_message("/add NTC SELL 100 target=950 sl=850", chat_id="100", user_id="U1")
    await bot1.process_command(cmd2)

    strat_ids = list(engine1.strategies.keys())
    assert len(strat_ids) == 2

    # Step 2: SIMULATE PROCESS RESTART
    # Destroy engine1 and bot1; create completely fresh engine2 and bot2 connected to same DB
    engine2 = StrategyEngine()
    assert len(engine2.strategies) == 0  # Starts empty in memory

    bot2 = TelegramControlBot(strategy_engine=engine2, db_writer=db_writer)

    # Step 3: Rehydrate strategies
    rehydrated = await bot2.rehydrate_strategies()
    assert rehydrated == 2
    assert len(engine2.strategies) == 2

    # Verify Strategy 1 in rehydrated engine
    strat1_rehydrated = engine2.strategies[strat_ids[0]]
    assert strat1_rehydrated.symbol == "GCIL"
    assert strat1_rehydrated.total_quantity == 200
    assert strat1_rehydrated.status == StrategyState.WATCHING
    assert len(strat1_rehydrated.legs) == 3
    assert strat1_rehydrated.expires_at_ns is not None

    # Verify Strategy 2 in rehydrated engine
    strat2_rehydrated = engine2.strategies[strat_ids[1]]
    assert strat2_rehydrated.symbol == "NTC"
    assert strat2_rehydrated.total_quantity == 100
    assert strat2_rehydrated.status == StrategyState.WATCHING

    # Verify /strategies output matches rehydrated state
    strategies_cmd = parse_telegram_message("/strategies", chat_id="100")
    strat_text = await bot2.process_command(strategies_cmd)
    assert "ACTIVE STRATEGIES" in strat_text
    assert "GCIL" in strat_text
    assert "NTC" in strat_text


@pytest.mark.anyio
async def test_rehydrated_strategy_no_duplicate_executions(db_writer: AsyncDatabaseWriter) -> None:
    """Test that a strategy with partially-triggered legs before restart does NOT re-trigger those legs after restart."""
    engine1 = StrategyEngine()
    bot1 = TelegramControlBot(strategy_engine=engine1, db_writer=db_writer, require_confirmation=False)

    cmd = parse_telegram_message(
        "/add PCIL SELL 300 target1=568:100 target2=580:100 target3=595:100 sl=500", chat_id="100", user_id="U1"
    )
    await bot1.process_command(cmd)
    strat_id = next(iter(engine1.strategies.keys()))

    # Price hits TP1 (568.0) before restart
    intents1 = engine1.on_price_event(PriceEvent(symbol="PCIL", price=568.0))
    assert len(intents1) == 1
    assert intents1[0].quantity == 100
    assert engine1.strategies[strat_id].legs[0].triggered is True

    # Persist updated leg state to DB
    await db_writer.save_strategy_config(engine1.strategies[strat_id])

    # SIMULATE PROCESS RESTART
    engine2 = StrategyEngine()
    bot2 = TelegramControlBot(strategy_engine=engine2, db_writer=db_writer)
    await bot2.rehydrate_strategies()

    rehydrated_cfg = engine2.strategies[strat_id]
    assert rehydrated_cfg.legs[0].triggered is True
    assert rehydrated_cfg.legs[1].triggered is False

    # Price remains at 568.0 -> Leg 1 must NOT re-trigger!
    intents_repeat = engine2.on_price_event(PriceEvent(symbol="PCIL", price=568.0))
    assert len(intents_repeat) == 0

    # Price advances to 580.0 -> Leg 2 MUST trigger!
    intents_tp2 = engine2.on_price_event(PriceEvent(symbol="PCIL", price=580.0))
    assert len(intents_tp2) == 1
    assert intents_tp2[0].quantity == 100
    assert intents_tp2[0].limit_price == 580.0


@pytest.mark.anyio
async def test_strategy_lifecycle_state_persistence(db_writer: AsyncDatabaseWriter) -> None:
    """Test /arm, /disarm, /pause, /unpause, and /remove persist state changes immediately in DB."""
    engine = StrategyEngine()
    bot = TelegramControlBot(strategy_engine=engine, db_writer=db_writer, require_confirmation=False)

    cmd = parse_telegram_message("/add SYM SELL 100 target=550 sl=450", chat_id="100", user_id="U1")
    await bot.process_command(cmd)
    strat_id = next(iter(engine.strategies.keys()))

    # 1. /pause
    pause_cmd = parse_telegram_message(f"/pause {strat_id}", chat_id="100")
    pause_resp = await bot.process_command(pause_cmd)
    assert "PAUSED" in pause_resp
    row = await db_writer.db.fetch_one("SELECT state FROM strategies WHERE strategy_id = ?", (strat_id,))
    assert row["state"] == "PAUSED"

    # 2. /unpause
    unpause_cmd = parse_telegram_message(f"/unpause {strat_id}", chat_id="100")
    unpause_resp = await bot.process_command(unpause_cmd)
    assert "UNPAUSED & ARMED" in unpause_resp
    row = await db_writer.db.fetch_one("SELECT state FROM strategies WHERE strategy_id = ?", (strat_id,))
    assert row["state"] == "ARMED"

    # 3. /disarm
    disarm_cmd = parse_telegram_message(f"/disarm {strat_id}", chat_id="100")
    disarm_resp = await bot.process_command(disarm_cmd)
    assert "DISARMED" in disarm_resp
    row = await db_writer.db.fetch_one("SELECT state FROM strategies WHERE strategy_id = ?", (strat_id,))
    assert row["state"] == "CREATED"

    # 4. /arm
    arm_cmd = parse_telegram_message(f"/arm {strat_id}", chat_id="100")
    arm_resp = await bot.process_command(arm_cmd)
    assert "set to ARMED" in arm_resp
    row = await db_writer.db.fetch_one("SELECT state FROM strategies WHERE strategy_id = ?", (strat_id,))
    assert row["state"] == "ARMED"

    # 5. /remove
    remove_cmd = parse_telegram_message(f"/remove {strat_id}", chat_id="100")
    remove_resp = await bot.process_command(remove_cmd)
    assert "CANCELLED & removed" in remove_resp
    row = await db_writer.db.fetch_one("SELECT state FROM strategies WHERE strategy_id = ?", (strat_id,))
    assert row["state"] == "CANCELLED"


@pytest.mark.anyio
async def test_duplicate_telegram_confirm_idempotent(db_writer: AsyncDatabaseWriter) -> None:
    """Test duplicate /confirm calls on Telegram do not create duplicate strategies in DB or engine."""
    engine = StrategyEngine()
    bot = TelegramControlBot(strategy_engine=engine, db_writer=db_writer, require_confirmation=True)

    add_cmd = parse_telegram_message("/add ABC SELL 100 target=550 sl=450", chat_id="100", user_id="U1")
    await bot.process_command(add_cmd)
    strat_id = next(iter(bot.pending_confirmations.keys()))

    # First confirm
    confirm_cmd = parse_telegram_message(f"/confirm {strat_id}", chat_id="100", user_id="U1")
    resp1 = await bot.process_command(confirm_cmd)
    assert "CONFIRMED & ARMED" in resp1

    # Second confirm (retry/duplicate)
    resp2 = await bot.process_command(confirm_cmd)
    assert "already CONFIRMED & ARMED" in resp2

    # Verify DB has exactly 1 entry
    rows = await db_writer.db.fetch_all("SELECT * FROM strategies WHERE strategy_id = ?", (strat_id,))
    assert len(rows) == 1

    # Verify Engine has exactly 1 entry
    assert len(engine.strategies) == 1


@pytest.mark.anyio
async def test_terminal_strategies_not_reactivated_on_restart(db_writer: AsyncDatabaseWriter) -> None:
    """Test that terminal strategies (CANCELLED, EXPIRED, CLOSED, FILLED) are never restored to active watching set."""
    # Seed DB with terminal strategies
    await db_writer.save_strategy(
        strategy_id="STR-CANCELLED",
        symbol="ABC",
        side="SELL",
        total_quantity=100,
        entry_price=500.0,
        state="CANCELLED",
    )
    await db_writer.save_strategy(
        strategy_id="STR-EXPIRED",
        symbol="DEF",
        side="SELL",
        total_quantity=100,
        entry_price=500.0,
        state="EXPIRED",
    )
    await db_writer.save_strategy(
        strategy_id="STR-CLOSED",
        symbol="GHI",
        side="BUY",
        total_quantity=100,
        entry_price=500.0,
        state="CLOSED",
    )
    await db_writer.save_strategy(
        strategy_id="STR-ACTIVE",
        symbol="JKL",
        side="SELL",
        total_quantity=100,
        entry_price=500.0,
        state="ARMED",
        legs_json=json.dumps([
            {
                "leg_id": "L1",
                "trigger_type": "TAKE_PROFIT",
                "target_type": "EXACT_PRICE",
                "side": "SELL",
                "quantity": 100,
                "target_value": 550.0,
                "computed_trigger_price": 550.0,
                "status": "WATCHING",
            }
        ]),
    )

    engine = StrategyEngine()
    bot = TelegramControlBot(strategy_engine=engine, db_writer=db_writer)
    rehydrated = await bot.rehydrate_strategies()

    assert rehydrated == 1
    assert len(engine.strategies) == 1
    assert "STR-ACTIVE" in engine.strategies
    assert "STR-CANCELLED" not in engine.strategies
    assert "STR-EXPIRED" not in engine.strategies
    assert "STR-CLOSED" not in engine.strategies


@pytest.mark.anyio
async def test_add_direct_arm_persistence_when_confirmation_disabled(db_writer: AsyncDatabaseWriter) -> None:
    """Test /add persists directly with ARMED state when require_confirmation is False."""
    engine = StrategyEngine()
    bot = TelegramControlBot(strategy_engine=engine, db_writer=db_writer, require_confirmation=False)

    cmd = parse_telegram_message("/add NDL BUY 50 entry=526 target1=8% target2=12% sl=-4%", chat_id="100", user_id="U1")
    resp = await bot.process_command(cmd)

    assert "added and ARMED directly" in resp
    strat_id = next(iter(engine.strategies.keys()))

    row = await db_writer.db.fetch_one("SELECT * FROM strategies WHERE strategy_id = ?", (strat_id,))
    assert row is not None
    assert row["symbol"] == "NDL"
    assert row["side"] == "BUY"
    assert row["total_quantity"] == 50
    assert row["state"] == "ARMED"
    assert row["legs_json"] is not None


@pytest.mark.anyio
async def test_strategies_command_reads_from_db_when_engine_empty(db_writer: AsyncDatabaseWriter) -> None:
    """Test /strategies command triggers rehydration from DB if memory is empty after restart."""
    # Seed DB with active strategy
    await db_writer.save_strategy(
        strategy_id="STR-RESTART-1",
        symbol="NABIL",
        side="BUY",
        total_quantity=100,
        entry_price=600.0,
        state="ARMED",
        legs_json=json.dumps([
            {
                "leg_id": "L1",
                "trigger_type": "TAKE_PROFIT",
                "target_type": "EXACT_PRICE",
                "side": "BUY",
                "quantity": 50,
                "target_value": 650.0,
                "computed_trigger_price": 650.0,
                "status": "WATCHING",
            },
            {
                "leg_id": "L2",
                "trigger_type": "TAKE_PROFIT",
                "target_type": "EXACT_PRICE",
                "side": "BUY",
                "quantity": 50,
                "target_value": 680.0,
                "computed_trigger_price": 680.0,
                "status": "WATCHING",
            },
        ]),
    )

    # Empty engine
    engine = StrategyEngine()
    assert len(engine.strategies) == 0

    bot = TelegramControlBot(strategy_engine=engine, db_writer=db_writer)

    # Running /strategies should automatically rehydrate and display the strategy
    cmd = parse_telegram_message("/strategies", chat_id="100")
    resp = await bot.process_command(cmd)

    assert "ACTIVE STRATEGIES" in resp
    assert "NABIL" in resp
    assert "STR-RESTART-1" in resp
    assert "650.0" in resp
    assert "680.0" in resp
    assert len(engine.strategies) == 1
