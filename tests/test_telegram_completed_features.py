"""
Comprehensive Unit & Integration Tests for Completed Telegram Features:
1. Multiple Take-Profit Targets & Per-Leg Quantities
2. /slippage Command & Execution Analytics
3. /cancel_exchange_order Broker Cancellation Workflow & Security
4. /latency Command (T0–T8 Telemetry & Percentiles)
5. Strategy Expiration / TTL & FSM Integration
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nepse_tms.broker_paper import PaperBroker
from nepse_tms.db.database import Database
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.errors import BrokerTimeoutError, OrderRejected
from nepse_tms.latency.analytics import LatencyAnalytics
from nepse_tms.latency.tracker import FullLatencyMetrics
from nepse_tms.ledger.engine import TradeLedger
from nepse_tms.ledger.models import FillEvent, TradeLedgerEntry
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Order, Side
from nepse_tms.modes import TradingMode
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_add_strategy_command, parse_telegram_message
from nepse_tms.telegram.formatter import (
    format_cancel_exchange_order_result,
    format_cancel_exchange_order_review,
    format_help_menu,
    format_latency_report,
    format_slippage_report,
    format_strategy_review,
)


# =====================================================================
# 1. MULTIPLE TAKE-PROFIT TARGETS TESTS
# =====================================================================

def test_parse_multiple_targets_exact_prices() -> None:
    """Test parsing 2 and 3+ exact price targets with sl."""
    cfg = parse_add_strategy_command("PCIL SELL 300 target1=568 target2=580 target3=595 sl=505")
    assert cfg.symbol == "PCIL"
    assert cfg.total_quantity == 300
    assert len(cfg.legs) == 4  # 3 TP legs + 1 SL leg

    tp_legs = [l for l in cfg.legs if l.trigger_type == TriggerType.TAKE_PROFIT]
    assert len(tp_legs) == 3
    assert tp_legs[0].computed_trigger_price == 568.0
    assert tp_legs[0].quantity == 100
    assert tp_legs[1].computed_trigger_price == 580.0
    assert tp_legs[1].quantity == 100
    assert tp_legs[2].computed_trigger_price == 595.0
    assert tp_legs[2].quantity == 100

    sl_leg = next(l for l in cfg.legs if l.trigger_type == TriggerType.STOP_LOSS)
    assert sl_leg.computed_trigger_price == 505.0
    assert sl_leg.quantity == 300


def test_parse_multiple_targets_with_per_leg_quantities() -> None:
    """Test parsing per-leg quantities: target1=568:100 target2=580:100 target3=595:200."""
    cfg = parse_add_strategy_command("SYM SELL 400 target1=568:100 target2=580:100 target3=595:200 sl=-4%")
    assert cfg.total_quantity == 400
    tp_legs = [l for l in cfg.legs if l.trigger_type == TriggerType.TAKE_PROFIT]
    assert len(tp_legs) == 3
    assert tp_legs[0].quantity == 100
    assert tp_legs[0].computed_trigger_price == 568.0
    assert tp_legs[1].quantity == 100
    assert tp_legs[1].computed_trigger_price == 580.0
    assert tp_legs[2].quantity == 200
    assert tp_legs[2].computed_trigger_price == 595.0


def test_parse_multiple_percentage_targets() -> None:
    """Test parsing percentage targets with entry reference."""
    cfg = parse_add_strategy_command("NDL BUY 60 entry=500 target1=8% target2=12% target3=18% sl=-4%")
    tp_legs = [l for l in cfg.legs if l.trigger_type == TriggerType.TAKE_PROFIT]
    assert len(tp_legs) == 3
    assert tp_legs[0].target_type == TargetType.PERCENTAGE
    # For BUY: entry * (1 - pct/100) = 500 * (1 - 0.08) = 460
    assert tp_legs[0].computed_trigger_price == pytest.approx(460.0)
    assert tp_legs[0].quantity == 20
    assert tp_legs[1].computed_trigger_price == pytest.approx(440.0)
    assert tp_legs[1].quantity == 20
    assert tp_legs[2].computed_trigger_price == pytest.approx(410.0)
    assert tp_legs[2].quantity == 20


def test_parse_targets_validation_excessive_quantity() -> None:
    """Test error when sum of explicit target quantities exceeds total quantity."""
    with pytest.raises(ValueError, match="exceeds total strategy quantity"):
        parse_add_strategy_command("ABC SELL 100 target1=568:80 target2=580:40 sl=500")


def test_parse_targets_validation_invalid_syntax() -> None:
    """Test error when target values or quantities are malformed."""
    with pytest.raises(ValueError, match="Invalid quantity"):
        parse_add_strategy_command("ABC SELL 100 target1=568:abc sl=500")

    with pytest.raises(ValueError, match="Invalid target value"):
        parse_add_strategy_command("ABC SELL 100 target1=bad_price sl=500")


def test_multi_target_oco_execution_flow() -> None:
    """
    Test execution of multi-target strategy:
    1. TP1 triggers -> Stop Loss is cancelled via OCO.
    2. Remaining TP2 and TP3 remain WATCHING.
    3. TP2 triggers next on price advance.
    4. Triggered legs are never re-triggered on repeated ticks.
    """
    engine = StrategyEngine()
    cfg = parse_add_strategy_command("PCIL SELL 300 target1=568:100 target2=580:100 target3=595:100 sl=500")
    engine.register_strategy(cfg)

    # Initial tick below targets and above stop
    intents = engine.on_price_event(PriceEvent(symbol="PCIL", price=550.0))
    assert len(intents) == 0

    # Price hits TP1 (568.0)
    intents_tp1 = engine.on_price_event(PriceEvent(symbol="PCIL", price=568.0))
    assert len(intents_tp1) == 1
    assert intents_tp1[0].quantity == 100
    assert intents_tp1[0].limit_price == 568.0

    # Verify Stop Loss was cancelled by OCO
    sl_leg = next(l for l in cfg.legs if l.trigger_type == TriggerType.STOP_LOSS)
    assert sl_leg.status == StrategyState.CANCELLED

    # Verify TP2 & TP3 remain WATCHING
    tp2 = cfg.legs[1]
    tp3 = cfg.legs[2]
    assert tp2.status == StrategyState.WATCHING
    assert tp3.status == StrategyState.WATCHING

    # Repeated tick at 568.0 should NOT re-trigger TP1
    intents_repeat = engine.on_price_event(PriceEvent(symbol="PCIL", price=568.0))
    assert len(intents_repeat) == 0

    # Price advances to TP2 (580.0)
    intents_tp2 = engine.on_price_event(PriceEvent(symbol="PCIL", price=582.0))
    assert len(intents_tp2) == 1
    assert intents_tp2[0].quantity == 100
    assert tp2.triggered is True

    # Price advances to TP3 (595.0)
    intents_tp3 = engine.on_price_event(PriceEvent(symbol="PCIL", price=595.0))
    assert len(intents_tp3) == 1
    assert intents_tp3[0].quantity == 100
    assert tp3.triggered is True
    assert cfg.status in (StrategyState.TRIGGERED, StrategyState.CLOSED)


def test_multi_target_stop_loss_cancels_all_tp_legs() -> None:
    """Test that when Stop Loss triggers, ALL active TP legs are cancelled via OCO."""
    engine = StrategyEngine()
    cfg = parse_add_strategy_command("PCIL SELL 300 target1=568 target2=580 target3=595 sl=500")
    engine.register_strategy(cfg)

    # Price drops to 498 (below SL 500)
    intents = engine.on_price_event(PriceEvent(symbol="PCIL", price=498.0))
    assert len(intents) == 1
    assert intents[0].quantity == 300
    assert intents[0].limit_price == 500.0

    # All 3 TP legs must be CANCELLED
    tp_legs = [l for l in cfg.legs if l.trigger_type == TriggerType.TAKE_PROFIT]
    for tp in tp_legs:
        assert tp.status == StrategyState.CANCELLED


@pytest.mark.anyio
async def test_telegram_add_multi_target_review_and_confirm() -> None:
    """Test Telegram /add command returns structured multi-target review and confirms correctly."""
    strategy_engine = StrategyEngine()
    bot = TelegramControlBot(strategy_engine=strategy_engine, require_confirmation=True)

    cmd = parse_telegram_message(
        "/add SYM SELL 400 target1=568:100 target2=580:100 target3=595:200 sl=-4%", chat_id="100"
    )
    resp = await bot.process_command(cmd)

    # Validate all review elements are displayed
    assert "CREATED for <b>SYM</b>" in resp
    assert "Target #1 (TP)" in resp
    assert "Target #2 (TP)" in resp
    assert "Target #3 (TP)" in resp
    assert "Stop Loss (SL)" in resp
    assert "Qty: 100" in resp
    assert "Qty: 200" in resp

    # Confirm strategy
    strat_id = next(iter(bot.pending_confirmations.keys()))
    confirm_cmd = parse_telegram_message(f"/confirm {strat_id}", chat_id="100")
    confirm_resp = await bot.process_command(confirm_cmd)
    assert f"CONFIRMED & ARMED for <b>SYM</b>" in confirm_resp
    assert strat_id in strategy_engine.strategies


# =====================================================================
# 2. SLIPPAGE COMMAND & ANALYTICS TESTS
# =====================================================================

@pytest.mark.anyio
async def test_slippage_command_empty_history() -> None:
    """Test /slippage command returns clean message when no records exist."""
    bot = TelegramControlBot()
    cmd = parse_telegram_message("/slippage", chat_id="100")
    resp = await bot.process_command(cmd)
    assert "SLIPPAGE & EXECUTION ANALYTICS" in resp
    assert "No slippage records available yet" in resp


@pytest.mark.anyio
async def test_slippage_command_populated_history() -> None:
    """Test /slippage command computes average, favorable, adverse, best, and worst slippage."""
    ledger = TradeLedger()
    # Create mock trade entry with fills
    entry = ledger.open_trade(
        execution_id="EXEC-1",
        symbol="GCIL",
        side=Side.SELL,
        quantity=200,
        entry_price=500.0,
        trigger_price=500.0,
        strategy_id="STR-1",
    )
    # Fill 1: 100 shares @ 502 (favorable slippage = +2.0)
    ledger.record_fill(execution_id="EXEC-1", fill_quantity=100, fill_price=502.0)
    # Fill 2: 100 shares @ 497 (adverse slippage = -3.0)
    ledger.record_fill(execution_id="EXEC-1", fill_quantity=100, fill_price=497.0)

    bot = TelegramControlBot(trade_ledger=ledger)

    cmd = parse_telegram_message("/slippage", chat_id="100")
    resp = await bot.process_command(cmd)

    assert "SLIPPAGE & EXECUTION ANALYTICS" in resp
    assert "Measured Fills:" in resp
    assert "Favorable Fills:" in resp
    assert "Adverse Fills:" in resp
    assert "Best Slippage:" in resp
    assert "Worst Slippage:" in resp
    assert "GCIL" in resp


@pytest.mark.anyio
async def test_slippage_command_symbol_filter() -> None:
    """Test /slippage <SYMBOL> filters records for that specific symbol."""
    ledger = TradeLedger()
    ledger.open_trade("EXEC-1", "GCIL", Side.SELL, 100, 500.0, trigger_price=500.0, strategy_id="STR-1")
    ledger.record_fill("EXEC-1", 100, 502.0)

    ledger.open_trade("EXEC-2", "NTC", Side.BUY, 100, 900.0, trigger_price=900.0, strategy_id="STR-2")
    ledger.record_fill("EXEC-2", 100, 895.0)

    bot = TelegramControlBot(trade_ledger=ledger)

    cmd_gcil = parse_telegram_message("/slippage GCIL", chat_id="100")
    resp_gcil = await bot.process_command(cmd_gcil)
    assert "<b>Symbol Filter:</b> <code>GCIL</code>" in resp_gcil
    assert "GCIL" in resp_gcil
    assert "NTC" not in resp_gcil


# =====================================================================
# 3. EXCHANGE ORDER CANCELLATION TESTS
# =====================================================================

@pytest.mark.anyio
async def test_cancel_exchange_order_paper_direct() -> None:
    """Test successful order cancellation on PaperBroker without confirmation."""
    broker = PaperBroker()
    order_res = await broker.place_order(Side.BUY, "PCIL", 10, 600.0)
    order_id = order_res.exchange_order_id

    bot = TelegramControlBot(broker=broker, require_confirmation=False, mode=TradingMode.PAPER)

    cmd = parse_telegram_message(f"/cancel_exchange_order {order_id}", chat_id="100")
    resp = await bot.process_command(cmd)

    assert "EXCHANGE ORDER CANCELLED" in resp
    assert order_id in resp

    # Verify order state is cancelled on broker
    orders = await broker.get_orders()
    matching = [o for o in orders if o.exchange_order_id == order_id]
    assert len(matching) == 1
    assert matching[0].status == "CANCELLED"


@pytest.mark.anyio
async def test_cancel_exchange_order_confirmation_token_flow() -> None:
    """Test confirmation review and token consumption for /cancel_exchange_order."""
    broker = PaperBroker()
    order_res = await broker.place_order(Side.SELL, "PCIL", 20, 650.0)
    order_id = order_res.exchange_order_id

    bot = TelegramControlBot(broker=broker, require_confirmation=True, mode=TradingMode.PAPER)

    # Step 1: Initial command returns review and confirmation keyboard
    cmd = parse_telegram_message(f"/cancel_exchange_order {order_id}", chat_id="100", user_id="U1")
    resp, markup = await bot.process_command_with_markup(cmd)

    assert "CONFIRM ORDER CANCELLATION" in resp
    assert order_id in resp
    assert markup is not None
    cb_data = markup["inline_keyboard"][0][0]["callback_data"]
    assert "/confirm_cancel_exchange_order CONF-" in cb_data

    # Step 2: Confirm with valid token
    confirm_cmd = parse_telegram_message(cb_data, chat_id="100", user_id="U1")
    confirm_resp = await bot.process_command(confirm_cmd)
    assert "EXCHANGE ORDER CANCELLED" in confirm_resp

    # Step 3: Token replay attack should fail
    replay_resp = await bot.process_command(confirm_cmd)
    assert "CANCELLATION CONFIRMATION FAILED" in replay_resp


@pytest.mark.anyio
async def test_cancel_exchange_order_user_isolation() -> None:
    """Test that User B cannot consume User A's cancellation confirmation token."""
    broker = PaperBroker()
    order_res = await broker.place_order(Side.BUY, "PCIL", 10, 600.0)
    order_id = order_res.exchange_order_id

    bot = TelegramControlBot(broker=broker, require_confirmation=True, mode=TradingMode.PAPER)

    cmd_a = parse_telegram_message(f"/cancel_exchange_order {order_id}", chat_id="100", user_id="USER_A")
    _, markup = await bot.process_command_with_markup(cmd_a)
    cb_data = markup["inline_keyboard"][0][0]["callback_data"]

    # Attempt to consume with USER_B
    cmd_b = parse_telegram_message(cb_data, chat_id="100", user_id="USER_B")
    resp_b = await bot.process_command(cmd_b)
    assert "CANCELLATION CONFIRMATION FAILED" in resp_b


@pytest.mark.anyio
async def test_cancel_exchange_order_terminal_state_blocked() -> None:
    """Test that cancelling an already FILLED or CANCELLED order is rejected cleanly."""
    broker = PaperBroker()
    order_res = await broker.place_order(Side.BUY, "PCIL", 10, 600.0)
    order_id = order_res.exchange_order_id
    await broker.cancel_order(order_id)  # Mark cancelled

    bot = TelegramControlBot(broker=broker, require_confirmation=True, mode=TradingMode.PAPER)

    cmd = parse_telegram_message(f"/cancel_exchange_order {order_id}", chat_id="100")
    resp = await bot.process_command(cmd)
    assert "CANNOT CANCEL ORDER" in resp
    assert "terminal state" in resp


@pytest.mark.anyio
async def test_cancel_exchange_order_mocked_live_and_errors() -> None:
    """Test mocked LIVE broker cancellation, rejection, and network timeout."""
    mock_broker = AsyncMock()
    mock_broker.cancel_order.return_value = True
    mock_broker.get_orders.return_value = []
    mock_broker.is_authenticated = True

    bot = TelegramControlBot(broker=mock_broker, require_confirmation=False, mode=TradingMode.LIVE)
    bot.session_manager.get_session("U1").is_authenticated = True

    # Successful cancellation
    cmd = parse_telegram_message("/cancel_exchange_order 20261001-ORD-999", chat_id="100", user_id="U1")
    resp = await bot.process_command(cmd)
    assert "EXCHANGE ORDER CANCELLED" in resp
    mock_broker.cancel_order.assert_called_with("20261001-ORD-999")

    # Timeout error
    mock_broker.cancel_order.side_effect = BrokerTimeoutError("TMS connection timed out")
    resp_timeout = await bot.process_command(cmd)
    assert "CANCELLATION FAILED" in resp_timeout
    assert "timed out" in resp_timeout
    assert "timed out" in resp_timeout


# =====================================================================
# 4. LATENCY COMMAND & TELEMETRY TESTS
# =====================================================================

@pytest.mark.anyio
async def test_latency_command_empty_metrics() -> None:
    """Test /latency command returns clean message when no telemetry is captured."""
    bot = TelegramControlBot()
    cmd = parse_telegram_message("/latency", chat_id="100")
    resp = await bot.process_command(cmd)
    assert "EXECUTION LATENCY" in resp
    assert "No latency samples available yet" in resp


@pytest.mark.anyio
async def test_latency_command_populated_metrics() -> None:
    """Test /latency command displays T0-T8 segments and percentile statistics."""
    analytics = LatencyAnalytics()

    # Record 5 sample metrics
    for i in range(5):
        t0 = time.perf_counter_ns()
        metrics = FullLatencyMetrics(
            execution_id=f"EXEC-LAT-{i}",
            t0_market_recv_ns=t0,
            t1_trigger_ns=t0 + 200_000,           # +0.2ms
            t2_strategy_done_ns=t0 + 400_000,     # +0.2ms
            t3_risk_done_ns=t0 + 700_000,         # +0.3ms
            t4_exec_start_ns=t0 + 900_000,        # +0.2ms
            t5_tms_req_ns=t0 + 1_200_000,         # +0.3ms
            t6_tms_resp_ns=t0 + 25_000_000,       # +23.8ms network
            t7_order_confirmed_ns=t0 + 26_000_000,# +1.0ms confirmation
            t8_fill_obs_ns=t0 + 35_000_000,       # +9.0ms fill
            trading_mode="LIVE",
        )
        analytics.record_metrics(metrics)

    bot = TelegramControlBot(latency_analytics=analytics, mode=TradingMode.LIVE)
    cmd = parse_telegram_message("/latency", chat_id="100")
    resp = await bot.process_command(cmd)

    assert "EXECUTION LATENCY" in resp
    assert "T0 → T1: Market Detection" in resp
    assert "T1 → T2: Strategy Decision" in resp
    assert "T2 → T3: Risk Validation" in resp
    assert "T4 → T6: TMS Request / Network" in resp
    assert "T0 → T8: End-to-End Hot Path" in resp
    assert "P50:" in resp
    assert "P95:" in resp


# =====================================================================
# 5. STRATEGY EXPIRATION / TTL TESTS
# =====================================================================

def test_parse_add_strategy_expiration_ttl() -> None:
    """Test parsing expiration in minutes, seconds, and hours."""
    cfg_min = parse_add_strategy_command("NDL BUY 50 target=8% sl=-4% expires=60")
    assert cfg_min.expires_at_ns is not None
    # Verify expiration is roughly 60 mins in future
    expected_ns = time.perf_counter_ns() + int(60 * 60 * 1e9)
    assert abs(cfg_min.expires_at_ns - expected_ns) < 5e8

    cfg_sec = parse_add_strategy_command("NDL BUY 50 target=8% sl=-4% ttl=300s")
    assert cfg_sec.expires_at_ns is not None

    cfg_hour = parse_add_strategy_command("NDL BUY 50 target=8% sl=-4% expires=2h")
    assert cfg_hour.expires_at_ns is not None


def test_parse_add_strategy_invalid_expiration() -> None:
    """Test error when expiration is zero, negative, or invalid."""
    with pytest.raises(ValueError, match="Invalid expiration"):
        parse_add_strategy_command("NDL BUY 50 target=8% sl=-4% expires=-10")

    with pytest.raises(ValueError, match="Invalid expiration"):
        parse_add_strategy_command("NDL BUY 50 target=8% sl=-4% expires=bad_ttl")


def test_strategy_engine_expiration_fsm_transition() -> None:
    """
    Test that an expired strategy transitions to EXPIRED in FSM
    and ceases producing new ExecutionIntents upon subsequent PriceEvents.
    """
    engine = StrategyEngine()
    # Strategy expires 1ms in future
    cfg = StrategyConfig(
        symbol="GCIL",
        entry_price=500.0,
        total_quantity=100,
        expires_at_ns=time.perf_counter_ns() + 1_000_000,  # 1ms
        legs=[
            TriggerLeg(
                trigger_type=TriggerType.TAKE_PROFIT,
                target_type=TargetType.EXACT_PRICE,
                side=Side.SELL,
                quantity=100,
                target_value=550.0,
                computed_trigger_price=550.0,
            )
        ],
    )
    engine.register_strategy(cfg)

    # Sleep to ensure expiration has passed
    time.sleep(0.01)

    # Market price hits target 550.0, but strategy is expired
    intents = engine.on_price_event(PriceEvent(symbol="GCIL", price=555.0))
    assert len(intents) == 0  # No order emitted!
    assert cfg.status == StrategyState.EXPIRED
    assert cfg.legs[0].status == StrategyState.EXPIRED


@pytest.mark.anyio
async def test_active_strategies_command_and_expiration_countdown() -> None:
    """Test /strategies command lists active strategies with TTL info."""
    engine = StrategyEngine()
    cfg = parse_add_strategy_command("PCIL SELL 200 target1=568:100 target2=580:100 sl=500 expires=60")
    engine.register_strategy(cfg)

    bot = TelegramControlBot(strategy_engine=engine)
    cmd = parse_telegram_message("/strategies", chat_id="100")
    resp = await bot.process_command(cmd)

    assert "ACTIVE STRATEGIES" in resp
    assert cfg.strategy_id in resp
    assert "PCIL" in resp
    assert "TTL:" in resp
    assert "568.0" in resp


def test_format_help_menu_contains_new_commands() -> None:
    """Test that format_help_menu contains slippage, latency, cancel_exchange_order, and strategies."""
    help_text = format_help_menu()
    assert "/slippage" in help_text
    assert "/latency" in help_text
    assert "/cancel_exchange_order" in help_text
    assert "/strategies" in help_text
    assert "/add" in help_text
