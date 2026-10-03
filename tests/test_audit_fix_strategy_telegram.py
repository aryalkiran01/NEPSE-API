"""
Comprehensive Test Suite for Audit Fix 2/2:
- Dynamic Position Sizing
- ATR & Volatility Stops (FIXED vs VOLATILITY_ADJUSTED)
- Volume Confirmation Filters
- Breakout Confirmation Filters
- Symbol Cooldown Management
- End-of-Session Protection (14:44, 14:45, 14:50, 15:00 NPT)
- Net Risk-to-Reward & Fee Schedule Boundaries
- Telegram Failure Isolation & Security Corridor
- Mode Isolation
- Database Schema Verification
"""

import time
from datetime import datetime, timezone, timedelta
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from nepse_tms.analysis.signals import TechnicalSignalService
from nepse_tms.db.schema import SCHEMA_SQL, SCHEMA_VERSION
from nepse_tms.ledger.fees import NepseFeeSchedule, FlatFeeSchedule, ZeroFeeSchedule
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Side
from nepse_tms.modes import TradingMode
from nepse_tms.risk.engine import RiskConfig, RiskEngine
from nepse_tms.strategy.engine import StrategyEngine, is_past_session_cutoff
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg
from nepse_tms.strategy.sizing import (
    calculate_net_risk_reward,
    calculate_risk_based_position_size,
)
from nepse_tms.strategy.targets import (
    compute_initial_trigger_price,
    evaluate_trigger,
)
from nepse_tms.telegram.bot import BOT_COMMANDS, TelegramControlBot


# =============================================================================
# 1. Dynamic Position Sizing Tests
# =============================================================================


class TestDynamicPositionSizing:
    def test_basic_risk_based_sizing(self):
        """
        Entry = 500, Stop = 480, Stop Distance = 20.
        Max risk = 2,000 NPR -> Raw qty = 100 shares.
        """
        res = calculate_risk_based_position_size(
            entry_price=500.0,
            stop_loss_price=480.0,
            max_risk_amount=2000.0,
            board_lot=10,
        )
        assert res.is_valid is True
        assert res.quantity == 100
        assert res.raw_quantity == 100
        assert res.stop_distance == 20.0
        assert res.total_order_value == 50000.0
        assert res.limiting_factor == "RISK_CALCULATED"

    def test_max_order_value_constraint(self):
        """
        Entry = 500, Stop = 490, Stop Distance = 10.
        Max risk = 10,000 NPR -> Raw qty = 1000 shares (500,000 NPR).
        Max order value = 100,000 NPR -> Max qty = 200 shares.
        """
        res = calculate_risk_based_position_size(
            entry_price=500.0,
            stop_loss_price=490.0,
            max_risk_amount=10000.0,
            max_order_value=100000.0,
            board_lot=10,
        )
        assert res.is_valid is True
        assert res.quantity == 200
        assert res.limiting_factor == "MAX_ORDER_VALUE"
        assert res.total_order_value == 100000.0

    def test_daily_loss_limit_headroom(self):
        """
        Daily loss remaining = 1,000 NPR (less than trade max risk 2,500 NPR).
        Stop distance = 20.
        Quantity constrained to 50 shares.
        """
        res = calculate_risk_based_position_size(
            entry_price=500.0,
            stop_loss_price=480.0,
            max_risk_amount=2500.0,
            daily_loss_remaining=1000.0,
            board_lot=10,
        )
        assert res.is_valid is True
        assert res.quantity == 50
        assert res.limiting_factor == "DAILY_LOSS_LIMIT"

    def test_free_holdings_constraint(self):
        """
        For a sell order, cannot exceed free holdings quantity.
        """
        res = calculate_risk_based_position_size(
            entry_price=500.0,
            stop_loss_price=520.0,
            max_risk_amount=5000.0,
            free_quantity=70,
            board_lot=10,
        )
        assert res.is_valid is True
        assert res.quantity == 70
        assert res.limiting_factor == "FREE_QUANTITY"

    def test_board_lot_rounding(self):
        """
        Raw qty = 95 -> Rounded down to 90 (board lot 10).
        """
        res = calculate_risk_based_position_size(
            entry_price=500.0,
            stop_loss_price=479.0,  # stop distance = 21 -> 2000 / 21 = 95.23
            max_risk_amount=2000.0,
            board_lot=10,
        )
        assert res.is_valid is True
        assert res.raw_quantity == 95
        assert res.quantity == 90
        assert res.limiting_factor == "BOARD_LOT_ROUNDING"

    def test_zero_stop_distance_rejection(self):
        """
        Stop loss price equals entry price -> Invalid.
        """
        res = calculate_risk_based_position_size(
            entry_price=500.0,
            stop_loss_price=500.0,
            max_risk_amount=2000.0,
        )
        assert res.is_valid is False
        assert res.quantity == 0
        assert res.limiting_factor == "ZERO_DISTANCE"


# =============================================================================
# 2. ATR & Volatility Stops Tests
# =============================================================================


class TestATRVolatilityStops:
    def test_calculate_atr_high_low_close(self):
        highs = [100 + i * 2 for i in range(20)]
        lows = [95 + i * 2 for i in range(20)]
        closes = [98 + i * 2 for i in range(20)]

        atr = TechnicalSignalService.calculate_atr(highs, lows, closes, period=14)
        assert atr is not None
        assert atr > 0.0

    def test_calculate_atr_from_prices(self):
        prices = [500.0, 502.0, 498.0, 505.0, 503.0, 508.0, 506.0, 510.0, 507.0, 512.0,
                  515.0, 511.0, 518.0, 514.0, 520.0, 522.0, 519.0]
        atr = TechnicalSignalService.calculate_atr_from_prices(prices, period=14)
        assert atr is not None
        assert atr > 0.0

    def test_volatility_adjusted_stop_pricing(self):
        entry_price = 500.0
        atr_val = 12.0

        # Long Take Profit (2.0 ATR multiplier)
        tp_leg = TriggerLeg(
            trigger_type=TriggerType.TAKE_PROFIT,
            side=Side.SELL,
            volatility_mode="VOLATILITY_ADJUSTED",
            atr_multiplier=2.0,
        )
        computed_tp = compute_initial_trigger_price(entry_price, tp_leg, atr=atr_val)
        assert computed_tp == 500.0 + (12.0 * 2.0)  # 524.0

        # Long Stop Loss (1.5 ATR multiplier)
        sl_leg = TriggerLeg(
            trigger_type=TriggerType.STOP_LOSS,
            side=Side.SELL,
            volatility_mode="VOLATILITY_ADJUSTED",
            atr_multiplier=1.5,
        )
        computed_sl = compute_initial_trigger_price(entry_price, sl_leg, atr=atr_val)
        assert computed_sl == 500.0 - (12.0 * 1.5)  # 482.0

    def test_fixed_stop_mode_unaffected(self):
        entry_price = 500.0
        sl_leg = TriggerLeg(
            trigger_type=TriggerType.STOP_LOSS,
            target_type=TargetType.PERCENTAGE,
            target_value=-4.0,
            side=Side.SELL,
            volatility_mode="FIXED",
        )
        computed = compute_initial_trigger_price(entry_price, sl_leg, atr=15.0)
        assert computed == 480.0  # 500 * (1 - 0.04)


# =============================================================================
# 3. Volume & Breakout Confirmation Gates
# =============================================================================


class TestVolumeAndBreakoutGates:
    def test_volume_minimum_filter(self):
        leg = TriggerLeg(
            trigger_type=TriggerType.TAKE_PROFIT,
            side=Side.SELL,
            computed_trigger_price=520.0,
            min_volume=1000.0,
        )
        # Price met, but volume insufficient
        assert evaluate_trigger(leg, current_price=525.0, volume=500.0) is False
        # Price met and volume sufficient
        assert evaluate_trigger(leg, current_price=525.0, volume=1500.0) is True

    def test_volume_ratio_filter(self):
        leg = TriggerLeg(
            trigger_type=TriggerType.TAKE_PROFIT,
            side=Side.SELL,
            computed_trigger_price=520.0,
            min_volume_ratio=1.5,  # 150% of avg volume
        )
        # Current volume 1200 vs avg 1000 -> 1.2x (< 1.5x)
        assert evaluate_trigger(leg, current_price=525.0, volume=1200.0, avg_volume=1000.0) is False
        # Current volume 1600 vs avg 1000 -> 1.6x (>= 1.5x)
        assert evaluate_trigger(leg, current_price=525.0, volume=1600.0, avg_volume=1000.0) is True

    def test_breakout_confirmation_level(self):
        leg = TriggerLeg(
            trigger_type=TriggerType.TAKE_PROFIT,
            side=Side.SELL,
            computed_trigger_price=520.0,
            breakout_level=522.0,
        )
        # Price 521 meets trigger price 520, but not breakout level 522
        assert evaluate_trigger(leg, current_price=521.0) is False
        # Price 523 meets both
        assert evaluate_trigger(leg, current_price=523.0) is True


# =============================================================================
# 4. Symbol Cooldown Tests
# =============================================================================


class TestSymbolCooldown:
    def test_cooldown_activation_and_expiry(self):
        engine = StrategyEngine()
        assert engine.is_symbol_in_cooldown("NABIL")[0] is False

        # Set 0.2s cooldown
        engine.set_symbol_cooldown("NABIL", duration_sec=0.2, reason="STOP_LOSS")
        in_cd, reason, rem = engine.is_symbol_in_cooldown("NABIL")
        assert in_cd is True
        assert reason == "STOP_LOSS"
        assert rem > 0

        # Wait for expiry
        time.sleep(0.25)
        in_cd_after, _, _ = engine.is_symbol_in_cooldown("NABIL")
        assert in_cd_after is False

    def test_strategy_trigger_suppression_during_cooldown(self):
        engine = StrategyEngine()
        config = StrategyConfig(
            symbol="NABIL",
            entry_price=500.0,
            total_quantity=100,
            legs=[
                TriggerLeg(
                    trigger_type=TriggerType.TAKE_PROFIT,
                    target_type=TargetType.EXACT_PRICE,
                    target_value=520.0,
                    side=Side.SELL,
                    quantity=100,
                )
            ],
        )
        engine.register_strategy(config)
        engine.set_symbol_cooldown("NABIL", duration_sec=60.0, reason="CIRCUIT_BREAKER")

        # Price hits 525, but symbol in cooldown -> no intents emitted
        event = PriceEvent(symbol="NABIL", price=525.0, timestamp_ns=time.perf_counter_ns())
        intents = engine.on_price_event(event)
        assert len(intents) == 0

        # Clear cooldown and retry -> intent emitted
        engine.clear_symbol_cooldown("NABIL")
        intents_after = engine.on_price_event(event)
        assert len(intents_after) == 1


# =============================================================================
# 5. End-of-Session Cutoff Tests
# =============================================================================


class TestEndOfSessionProtection:
    def test_session_cutoff_evaluation(self):
        # Time 14:44:00 NPT
        npt_1444 = datetime(2026, 10, 1, 14, 44, 0, tzinfo=timezone(timedelta(hours=5, minutes=45)))
        # Time 14:45:00 NPT
        npt_1445 = datetime(2026, 10, 1, 14, 45, 0, tzinfo=timezone(timedelta(hours=5, minutes=45)))
        # Time 14:50:00 NPT
        npt_1450 = datetime(2026, 10, 1, 14, 50, 0, tzinfo=timezone(timedelta(hours=5, minutes=45)))
        # Time 15:00:00 NPT
        npt_1500 = datetime(2026, 10, 1, 15, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=45)))

        assert is_past_session_cutoff("14:45", current_dt=npt_1444) is False
        assert is_past_session_cutoff("14:45", current_dt=npt_1445) is True
        assert is_past_session_cutoff("14:45", current_dt=npt_1450) is True
        assert is_past_session_cutoff("14:45", current_dt=npt_1500) is True

    def test_engine_expires_strategies_past_cutoff(self):
        engine = StrategyEngine()
        config = StrategyConfig(
            symbol="NABIL",
            entry_price=500.0,
            total_quantity=100,
            end_of_session_cutoff="14:45",
            legs=[
                TriggerLeg(
                    trigger_type=TriggerType.TAKE_PROFIT,
                    target_type=TargetType.EXACT_PRICE,
                    target_value=520.0,
                    side=Side.SELL,
                    quantity=100,
                )
            ],
        )
        engine.register_strategy(config)
        assert config.status == StrategyState.WATCHING

        # Pass event at 14:50 NPT
        npt_1450 = datetime(2026, 10, 1, 14, 50, 0, tzinfo=timezone(timedelta(hours=5, minutes=45)))
        event = PriceEvent(symbol="NABIL", price=510.0, timestamp_ns=time.perf_counter_ns())
        intents = engine.on_price_event(event, current_npt_time=npt_1450)

        assert len(intents) == 0
        assert config.status == StrategyState.EXPIRED
        assert config.legs[0].status == StrategyState.EXPIRED


# =============================================================================
# 6. Net Risk-to-Reward & Fee Schedule Boundary Tests
# =============================================================================


class TestNetRiskRewardAndFeeBoundaries:
    def test_net_risk_reward_calculation(self):
        report = calculate_net_risk_reward(
            entry_price=500.0,
            target_price=550.0,
            stop_loss_price=475.0,
            quantity=100,
            expected_slippage_pct=0.1,
            min_net_rr=1.0,
        )
        assert report.gross_reward == 5000.0  # (550 - 500) * 100
        assert report.gross_risk == 2500.0    # (500 - 475) * 100
        assert report.gross_risk_reward_ratio == 2.0
        assert report.net_reward < report.gross_reward
        assert report.net_risk > report.gross_risk
        assert report.net_risk_reward_ratio > 0.0
        assert 0 < report.break_even_win_rate_pct < 100
        assert report.is_favorable is True

    def test_nepse_fee_schedule_boundaries(self):
        """
        Centralized NEPSE commission slab rate boundary tests:
        <= 50,000: 0.36%
        50,001 to 500,000: 0.37%
        500,001 to 2,000,000: 0.34%
        2,000,001 to 10,000,000: 0.30%
        > 10,000,000: 0.27%
        """
        sched = NepseFeeSchedule()

        # Slab 1: <= 50,000 (0.36%)
        res_50k = sched.compute(10, 5000.0, 50000.0)
        assert res_50k.broker_commission == round(50000.0 * 0.36 / 100.0, 2)

        # Slab 2: 50,001 to 500,000 (0.37%)
        res_50001 = sched.compute(10, 5000.1, 50001.0)
        assert res_50001.broker_commission == round(50001.0 * 0.37 / 100.0, 2)

        res_500k = sched.compute(100, 5000.0, 500000.0)
        assert res_500k.broker_commission == round(500000.0 * 0.37 / 100.0, 2)

        # Slab 3: 500,001 to 2,000,000 (0.34%)
        res_500001 = sched.compute(100, 5000.01, 500001.0)
        assert res_500001.broker_commission == round(500001.0 * 0.34 / 100.0, 2)

        res_2m = sched.compute(400, 5000.0, 2000000.0)
        assert res_2m.broker_commission == round(2000000.0 * 0.34 / 100.0, 2)

        # Slab 4: 2,000,001 to 10,000,000 (0.30%)
        res_2000001 = sched.compute(400, 5000.0025, 2000001.0)
        assert res_2000001.broker_commission == round(2000001.0 * 0.30 / 100.0, 2)

        res_10m = sched.compute(2000, 5000.0, 10000000.0)
        assert res_10m.broker_commission == round(10000000.0 * 0.30 / 100.0, 2)

        # Slab 5: > 10,000,000 (0.27%)
        res_10000001 = sched.compute(2000, 5000.0005, 10000001.0)
        assert res_10000001.broker_commission == round(10000001.0 * 0.27 / 100.0, 2)


# =============================================================================
# 7. Telegram Bot & Out-of-Band Failure Isolation
# =============================================================================


class TestTelegramFailureIsolation:
    def test_registered_bot_commands_count(self):
        """Verify exact registered slash commands count in BOT_COMMANDS."""
        assert len(BOT_COMMANDS) == 19
        cmd_names = [c["command"] for c in BOT_COMMANDS]
        assert "start" in cmd_names
        assert "buy" in cmd_names
        assert "sell" in cmd_names
        assert "amo" in cmd_names
        assert "amobuy" in cmd_names
        assert "amosell" in cmd_names
        assert "cancel_exchange_order" in cmd_names
        assert "orders" in cmd_names
        assert "fill" in cmd_names
        assert "portfolio" in cmd_names
        assert "status" in cmd_names
        assert "market" in cmd_names
        assert "hot" in cmd_names
        assert "scrip" in cmd_names
        assert "tms" in cmd_names
        assert "strategies" in cmd_names
        assert "latency" in cmd_names
        assert "slippage" in cmd_names
        assert "help" in cmd_names

    @pytest.mark.anyio
    async def test_telegram_offline_does_not_stop_trading_loop(self):
        """
        Proof of Out-of-Band Isolation:
        When Telegram is unconfigured/offline, StrategyEngine and RiskEngine
        process PriceEvents and emit ExecutionIntents without failure.
        """
        # Telegram Bot without token (offline)
        bot = TelegramControlBot(bot_token=None, chat_id=None)
        assert await bot.send_message("Test message") is False  # Safe return False, no crash

        # Trading engine components continue executing independently
        engine = StrategyEngine()
        config = StrategyConfig(
            symbol="NABIL",
            entry_price=500.0,
            total_quantity=50,
            legs=[
                TriggerLeg(
                    trigger_type=TriggerType.TAKE_PROFIT,
                    target_type=TargetType.EXACT_PRICE,
                    target_value=520.0,
                    side=Side.SELL,
                    quantity=50,
                )
            ],
        )
        engine.register_strategy(config)

        event = PriceEvent(symbol="NABIL", price=525.0, timestamp_ns=time.perf_counter_ns())
        intents = engine.on_price_event(event)

        assert len(intents) == 1
        assert intents[0].symbol == "NABIL"
        assert intents[0].quantity == 50

        await bot.close()


# =============================================================================
# 8. Mode Isolation Tests
# =============================================================================


class TestModeIsolation:
    def test_mode_isolation_defaults_and_explicit_live(self):
        assert TradingMode.PAPER != TradingMode.LIVE
        assert TradingMode.DRY_RUN != TradingMode.LIVE
        assert TradingMode.SIMULATION != TradingMode.LIVE

        # PAPER is safe default
        assert TradingMode.parse("PAPER") == TradingMode.PAPER
        assert TradingMode.parse("LIVE") == TradingMode.LIVE


# =============================================================================
# 9. Database Schema & Table Count Verification
# =============================================================================


class TestDatabaseSchemaVerification:
    def test_schema_table_count(self):
        """
        Verify exact table count directly defined in SQLite schema.
        """
        table_lines = [
            line for line in SCHEMA_SQL.splitlines() if "CREATE TABLE IF NOT EXISTS" in line
        ]
        # Exact 20 tables: 19 operational tables + schema_version
        assert len(table_lines) == 20
        assert SCHEMA_VERSION == 2
