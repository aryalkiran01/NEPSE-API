"""
Unit tests for the Risk Engine.
"""

from __future__ import annotations

import time

from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Side
from nepse_tms.risk import (
    CircuitBreaker,
    KillSwitchState,
    QuantityReservationManager,
    RiskConfig,
    RiskEngine,
)
from nepse_tms.strategy.enums import StrategyState
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg


def make_test_intent(symbol="CIT", quantity=10, price=1700.0, side=Side.SELL):
    return ExecutionIntent(
        execution_id="exec-123",
        strategy_id="strat-123",
        leg_id="leg-123",
        trigger_id="trig-123",
        symbol=symbol,
        side=side,
        quantity=quantity,
        limit_price=price,
        trigger_price=price,
    )


def make_test_strategy(symbol="CIT", entry=1700.0, qty=10):
    leg = TriggerLeg(leg_id="leg-123", target_value=1700.0, quantity=qty)
    config = StrategyConfig(strategy_id="strat-123", symbol=symbol, entry_price=entry, total_quantity=qty, legs=[leg])
    config.status = StrategyState.WATCHING
    return config


# ------------------------------------------------------------- Risk Tests


def test_risk_all_checks_pass():
    risk = RiskEngine()
    risk.valid_symbols.add("CIT")

    intent = make_test_intent()
    strategy = make_test_strategy()
    price_evt = PriceEvent("CIT", 1700.0)

    res = risk.validate_intent(intent, strategy, price_evt, free_quantity=100)
    assert res.passed is True
    assert res.reason == "OK"


def test_risk_stale_price():
    risk = RiskEngine()
    intent = make_test_intent()
    strategy = make_test_strategy()

    old_ns = time.perf_counter_ns() - int(10 * 1e9)  # 10s old
    stale_evt = PriceEvent("CIT", 1700.0, timestamp_ns=old_ns)

    res = risk.validate_intent(intent, strategy, stale_evt, free_quantity=100)
    assert res.passed is False
    assert any("STALE_MARKET_DATA" in f for f in res.failed_checks)


def test_risk_kill_switch():
    risk = RiskEngine()
    risk.set_kill_switch(KillSwitchState.DISABLED)

    intent = make_test_intent()
    strategy = make_test_strategy()
    price_evt = PriceEvent("CIT", 1700.0)

    res = risk.validate_intent(intent, strategy, price_evt, free_quantity=100)
    assert res.passed is False
    assert "KILL_SWITCH_DISABLED" in res.failed_checks


def test_risk_circuit_breaker_tripped():
    risk = RiskEngine(RiskConfig(circuit_breaker_failures=3, circuit_breaker_window_sec=60))

    # Record 3 failures
    risk.circuit_breaker.record_failure()
    risk.circuit_breaker.record_failure()
    risk.circuit_breaker.record_failure()

    intent = make_test_intent()
    strategy = make_test_strategy()
    price_evt = PriceEvent("CIT", 1700.0)

    res = risk.validate_intent(intent, strategy, price_evt, free_quantity=100)
    assert res.passed is False
    assert "CIRCUIT_BREAKER_TRIPPED" in res.failed_checks


def test_risk_insufficient_free_quantity_and_reservation():
    risk = RiskEngine()
    intent = make_test_intent(quantity=50)
    strategy = make_test_strategy(qty=50)
    price_evt = PriceEvent("CIT", 1700.0)

    # Total free quantity = 40, but intent needs 50
    res = risk.validate_intent(intent, strategy, price_evt, free_quantity=40)
    assert res.passed is False
    assert any("INSUFFICIENT_FREE_QUANTITY" in f for f in res.failed_checks)


def test_quantity_reservation_race_condition():
    manager = QuantityReservationManager()
    total_free = 100

    # Strategy A reserves 70 -> OK
    ok_a = manager.reserve("CIT", "strat-A", 70, total_free)
    assert ok_a is True
    assert manager.get_available_free("CIT", total_free) == 30

    # Strategy B attempts to reserve 50 -> Fails because only 30 available
    ok_b = manager.reserve("CIT", "strat-B", 50, total_free)
    assert ok_b is False

    # Release Strategy A
    manager.release("CIT", "strat-A")
    assert manager.get_available_free("CIT", total_free) == 100

    # Strategy B attempts to reserve 50 again -> OK
    ok_b2 = manager.reserve("CIT", "strat-B", 50, total_free)
    assert ok_b2 is True


def test_risk_max_order_value_and_daily_loss():
    config = RiskConfig(max_order_value=1000.0, max_daily_loss=500.0)
    risk = RiskEngine(config)

    # Order value = 10 * 1700 = 17,000 > max 1000
    intent = make_test_intent(quantity=10, price=1700.0)
    strategy = make_test_strategy()
    price_evt = PriceEvent("CIT", 1700.0)

    res = risk.validate_intent(intent, strategy, price_evt, free_quantity=100)
    assert res.passed is False
    assert any("MAX_ORDER_VALUE_EXCEEDED" in f for f in res.failed_checks)

    # Exceed daily loss limit
    risk.current_daily_loss = 600.0
    intent_small = make_test_intent(quantity=1, price=100.0)  # value = 100 < 1000
    res_loss = risk.validate_intent(intent_small, strategy, price_evt, free_quantity=100)
    assert res_loss.passed is False
    assert any("DAILY_LOSS_LIMIT_EXCEEDED" in f for f in res_loss.failed_checks)


def test_risk_duplicate_execution_prevention():
    risk = RiskEngine()
    intent = make_test_intent()
    strategy = make_test_strategy()
    price_evt = PriceEvent("CIT", 1700.0)

    # Record intent execution
    risk.record_trade_execution(intent.execution_id)

    res = risk.validate_intent(intent, strategy, price_evt, free_quantity=100)
    assert res.passed is False
    assert "STRATEGY_ALREADY_EXECUTED" in res.failed_checks
