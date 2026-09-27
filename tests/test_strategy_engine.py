"""
Unit tests for the Deterministic Strategy Engine.
"""

from __future__ import annotations

import pytest

from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Side
from nepse_tms.strategy import (
    ExecutionIntent,
    InvalidStateTransitionError,
    StrategyConfig,
    StrategyEngine,
    StrategyState,
    StrategyStateMachine,
    TargetType,
    TriggerLeg,
    TriggerType,
    compute_initial_trigger_price,
)


# ------------------------------------------------------------- 1. Target & Stop Calculations


def test_exact_and_percentage_target_calculations():
    # Exact target: ABC SELL 100 target=568
    leg_exact = TriggerLeg(
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.EXACT_PRICE,
        target_value=568.0,
        quantity=100,
    )
    price_exact = compute_initial_trigger_price(526.0, leg_exact)
    assert price_exact == 568.0

    # Percentage target: entry=526, target=+8% -> 526 * 1.08 = 568.08
    leg_pct = TriggerLeg(
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.PERCENTAGE,
        target_value=8.0,
        quantity=100,
    )
    price_pct = compute_initial_trigger_price(526.0, leg_pct)
    assert price_pct == 568.08

    # Fixed stop loss: entry=526, stop=505
    leg_stop_fixed = TriggerLeg(
        trigger_type=TriggerType.STOP_LOSS,
        target_type=TargetType.EXACT_PRICE,
        target_value=505.0,
        quantity=100,
    )
    price_stop_fixed = compute_initial_trigger_price(526.0, leg_stop_fixed)
    assert price_stop_fixed == 505.0

    # Percentage stop loss: entry=526, stop=-4% -> 526 * 0.96 = 504.96
    leg_stop_pct = TriggerLeg(
        trigger_type=TriggerType.STOP_LOSS,
        target_type=TargetType.PERCENTAGE,
        target_value=-4.0,
        quantity=100,
    )
    price_stop_pct = compute_initial_trigger_price(526.0, leg_stop_pct)
    assert price_stop_pct == 504.96


# ------------------------------------------------------------- 2. Trailing Stop Behavior


def test_trailing_stop_moves_only_in_profitable_direction():
    engine = StrategyEngine()
    # Entry = 500, Initial Trailing Stop = 480 (distance = 20)
    leg = TriggerLeg(
        trigger_type=TriggerType.TRAILING_STOP,
        target_type=TargetType.EXACT_PRICE,
        target_value=480.0,
        trailing_distance=20.0,
        quantity=100,
    )
    config = StrategyConfig(symbol="CIT", entry_price=500.0, total_quantity=100, legs=[leg])
    engine.register_strategy(config)

    assert leg.computed_trigger_price == 480.0

    # Price rises to 520 -> Stop should move UP to 500 (520 - 20)
    engine.on_price_event(PriceEvent("CIT", 520.0))
    assert leg.computed_trigger_price == 500.0

    # Price rises to 550 -> Stop should move UP to 530 (550 - 20)
    engine.on_price_event(PriceEvent("CIT", 550.0))
    assert leg.computed_trigger_price == 530.0

    # Price drops to 540 -> Stop MUST REMAIN at 530 (only moves in profitable direction)
    engine.on_price_event(PriceEvent("CIT", 540.0))
    assert leg.computed_trigger_price == 530.0
    assert leg.triggered is False

    # Price drops to 529.0 -> Triggers trailing stop at 530
    intents = engine.on_price_event(PriceEvent("CIT", 529.0))
    assert len(intents) == 1
    assert leg.triggered is True
    assert intents[0].limit_price == 530.0


# ------------------------------------------------------------- 3. Multiple Take Profits


def test_multiple_take_profit_targets():
    engine = StrategyEngine()
    # 100 shares total: 50 @ 560, 30 @ 568, 20 @ 575
    leg1 = TriggerLeg(leg_id="leg1", target_value=560.0, quantity=50)
    leg2 = TriggerLeg(leg_id="leg2", target_value=568.0, quantity=30)
    leg3 = TriggerLeg(leg_id="leg3", target_value=575.0, quantity=20)

    config = StrategyConfig(
        symbol="CIT", entry_price=500.0, total_quantity=100, legs=[leg1, leg2, leg3], oco_enabled=False
    )
    engine.register_strategy(config)

    # Price hits 561.0 -> Leg 1 triggers (50 shares)
    intents1 = engine.on_price_event(PriceEvent("CIT", 561.0))
    assert len(intents1) == 1
    assert intents1[0].quantity == 50
    assert leg1.triggered is True
    assert leg2.triggered is False

    # Price hits 570.0 -> Leg 2 triggers (30 shares)
    intents2 = engine.on_price_event(PriceEvent("CIT", 570.0))
    assert len(intents2) == 1
    assert intents2[0].quantity == 30
    assert leg2.triggered is True
    assert leg3.triggered is False

    # Price hits 576.0 -> Leg 3 triggers (20 shares)
    intents3 = engine.on_price_event(PriceEvent("CIT", 576.0))
    assert len(intents3) == 1
    assert intents3[0].quantity == 20
    assert leg3.triggered is True


# ------------------------------------------------------------- 4. OCO Logic


def test_oco_target_triggers_cancels_stop():
    engine = StrategyEngine()
    tp_leg = TriggerLeg(leg_id="tp", trigger_type=TriggerType.TAKE_PROFIT, target_value=568.0, quantity=100)
    sl_leg = TriggerLeg(leg_id="sl", trigger_type=TriggerType.STOP_LOSS, target_value=500.0, quantity=100)

    config = StrategyConfig(symbol="CIT", entry_price=526.0, total_quantity=100, legs=[tp_leg, sl_leg], oco_enabled=True)
    engine.register_strategy(config)

    # Price hits 568.50 -> TP triggers, SL leg should be CANCELLED via OCO
    intents = engine.on_price_event(PriceEvent("CIT", 568.50))
    assert len(intents) == 1
    assert tp_leg.triggered is True
    assert sl_leg.status == StrategyState.CANCELLED

    # Subsequent price drop to 490 must NOT trigger SL because it was cancelled
    intents_after = engine.on_price_event(PriceEvent("CIT", 490.0))
    assert len(intents_after) == 0


def test_oco_stop_triggers_cancels_target():
    engine = StrategyEngine()
    tp_leg = TriggerLeg(leg_id="tp", trigger_type=TriggerType.TAKE_PROFIT, target_value=568.0, quantity=100)
    sl_leg = TriggerLeg(leg_id="sl", trigger_type=TriggerType.STOP_LOSS, target_value=500.0, quantity=100)

    config = StrategyConfig(symbol="CIT", entry_price=526.0, total_quantity=100, legs=[tp_leg, sl_leg], oco_enabled=True)
    engine.register_strategy(config)

    # Price drops to 495.0 -> SL triggers, TP leg should be CANCELLED via OCO
    intents = engine.on_price_event(PriceEvent("CIT", 495.0))
    assert len(intents) == 1
    assert sl_leg.triggered is True
    assert tp_leg.status == StrategyState.CANCELLED


# ------------------------------------------------------------- 5. Duplicate Trigger Prevention


def test_duplicate_trigger_prevention_on_repeated_prices():
    engine = StrategyEngine()
    tp_leg = TriggerLeg(target_value=568.0, quantity=100)
    config = StrategyConfig(symbol="CIT", entry_price=526.0, total_quantity=100, legs=[tp_leg])
    engine.register_strategy(config)

    # Repeated price events above target: 568.10, 568.20, 568.30, 569.00
    prices = [568.10, 568.20, 568.30, 569.00]
    total_intents: List[ExecutionIntent] = []

    for p in prices:
        intents = engine.on_price_event(PriceEvent("CIT", p))
        total_intents.extend(intents)

    # MUST emit EXACTLY ONE execution intent despite 4 price ticks above target
    assert len(total_intents) == 1
    assert tp_leg.triggered is True
    assert total_intents[0].execution_id is not None
    assert total_intents[0].trigger_id is not None


# ------------------------------------------------------------- 6. State Machine Transitions


def test_state_machine_explicit_transitions():
    assert StrategyStateMachine.can_transition(StrategyState.CREATED, StrategyState.ARMED) is True
    assert StrategyStateMachine.can_transition(StrategyState.ARMED, StrategyState.WATCHING) is True
    assert StrategyStateMachine.can_transition(StrategyState.WATCHING, StrategyState.TRIGGERED) is True

    # Invalid state transitions must raise InvalidStateTransitionError
    with pytest.raises(InvalidStateTransitionError):
        StrategyStateMachine.transition(StrategyState.CREATED, StrategyState.FILLED)

    with pytest.raises(InvalidStateTransitionError):
        StrategyStateMachine.transition(StrategyState.CLOSED, StrategyState.WATCHING)
