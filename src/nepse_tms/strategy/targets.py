"""
Target and Stop Loss Calculation & Evaluation Helpers.

Deterministic calculation of Take Profit, Stop Loss, Trailing Stops,
Volatility-Adjusted (ATR) stops, Volume Filters, and Breakout Confirmation Gates.
"""

from __future__ import annotations

from typing import Optional

from nepse_tms.models import Side
from nepse_tms.strategy.enums import TargetType, TriggerType
from nepse_tms.strategy.models import TriggerLeg


def compute_initial_trigger_price(
    entry_price: float, leg: TriggerLeg, atr: Optional[float] = None
) -> float:
    """
    Compute initial trigger price based on target type (exact, percentage, or volatility-adjusted).
    """
    # Volatility-Adjusted (ATR) stop/target calculation
    if leg.volatility_mode == "VOLATILITY_ADJUSTED" and atr is not None and atr > 0:
        multiplier = leg.atr_multiplier if leg.atr_multiplier is not None else 1.5
        distance = round(atr * multiplier, 4)

        if leg.side == Side.SELL:  # Long position protection
            if leg.trigger_type == TriggerType.TAKE_PROFIT:
                price = entry_price + distance
            elif leg.trigger_type == TriggerType.STOP_LOSS:
                price = entry_price - distance
            elif leg.trigger_type == TriggerType.TRAILING_STOP:
                leg.trailing_distance = distance
                leg.is_trailing_pct = False
                price = entry_price - distance
            else:
                price = entry_price - distance
        else:  # Short position protection
            if leg.trigger_type == TriggerType.TAKE_PROFIT:
                price = entry_price - distance
            elif leg.trigger_type == TriggerType.STOP_LOSS:
                price = entry_price + distance
            elif leg.trigger_type == TriggerType.TRAILING_STOP:
                leg.trailing_distance = distance
                leg.is_trailing_pct = False
                price = entry_price + distance
            else:
                price = entry_price + distance

    elif leg.target_type == TargetType.EXACT_PRICE:
        price = leg.target_value
    elif leg.target_type == TargetType.PERCENTAGE:
        price = entry_price * (1.0 + leg.target_value / 100.0)
    else:
        price = leg.target_value

    leg.computed_trigger_price = round(price, 4)
    return leg.computed_trigger_price


def update_trailing_stop(leg: TriggerLeg, current_price: float) -> float:
    """
    Update a trailing stop price level.

    GUARANTEE: The stop price ONLY moves in the profitable direction:
    - Higher for SELL stops (protecting long positions as price rises).
    - Lower for BUY stops (protecting short positions as price falls).
    """
    if leg.trigger_type != TriggerType.TRAILING_STOP or leg.trailing_distance is None:
        return leg.computed_trigger_price

    if leg.side == Side.SELL:
        # Long position: track highest price seen
        if leg.highest_price_seen is None or current_price > leg.highest_price_seen:
            leg.highest_price_seen = current_price

        if leg.is_trailing_pct:
            floor = leg.highest_price_seen * (1.0 - leg.trailing_distance / 100.0)
        else:
            floor = leg.highest_price_seen - leg.trailing_distance

        # Stop level only ratchets UP, never down
        leg.computed_trigger_price = round(max(leg.computed_trigger_price, floor), 4)

    elif leg.side == Side.BUY:
        # Short position: track lowest price seen
        if leg.lowest_price_seen is None or current_price < leg.lowest_price_seen:
            leg.lowest_price_seen = current_price

        if leg.is_trailing_pct:
            ceiling = leg.lowest_price_seen * (1.0 + leg.trailing_distance / 100.0)
        else:
            ceiling = leg.lowest_price_seen + leg.trailing_distance

        # Stop level only ratchets DOWN, never up
        leg.computed_trigger_price = round(min(leg.computed_trigger_price, ceiling), 4)

    return leg.computed_trigger_price


def evaluate_trigger(
    leg: TriggerLeg,
    current_price: float,
    technical_signal: Optional[str] = None,
    volume: Optional[float] = None,
    avg_volume: Optional[float] = None,
) -> bool:
    """
    Evaluate deterministically whether a leg's trigger condition is satisfied.

    Safety Gates:
    1. Technical Signal Filter (if configured)
    2. Minimum Absolute Volume Filter Gate (if configured)
    3. Minimum Volume Ratio vs Avg Volume Filter Gate (if configured)
    4. Breakout Confirmation Level Gate (if configured)
    5. Core Trigger Evaluation (TP / SL / Trailing Stop)
    """
    if leg.triggered:
        return False

    # 1. Technical signal filter check
    if leg.requires_technical_signal:
        if not technical_signal or technical_signal.strip().upper() != leg.requires_technical_signal.strip().upper():
            return False

    # 2. Volume filter gates
    if leg.min_volume is not None:
        if volume is None or volume < leg.min_volume:
            return False

    if leg.min_volume_ratio is not None and avg_volume is not None and avg_volume > 0:
        if volume is None or volume < (avg_volume * leg.min_volume_ratio):
            return False

    # 3. Breakout confirmation gate
    if leg.breakout_level is not None:
        if leg.side == Side.SELL:  # Long breakout target confirmation
            if current_price < leg.breakout_level:
                return False
        elif leg.side == Side.BUY:  # Short breakout target confirmation
            if current_price > leg.breakout_level:
                return False

    # 4. Trailing stop ratchet update
    if leg.trigger_type == TriggerType.TRAILING_STOP:
        update_trailing_stop(leg, current_price)

    # 5. Core price trigger evaluation
    if leg.side == Side.SELL:
        if leg.trigger_type == TriggerType.TAKE_PROFIT:
            return current_price >= leg.computed_trigger_price
        if leg.trigger_type in (TriggerType.STOP_LOSS, TriggerType.TRAILING_STOP):
            return current_price <= leg.computed_trigger_price

    elif leg.side == Side.BUY:
        if leg.trigger_type == TriggerType.TAKE_PROFIT:
            return current_price <= leg.computed_trigger_price
        if leg.trigger_type in (TriggerType.STOP_LOSS, TriggerType.TRAILING_STOP):
            return current_price >= leg.computed_trigger_price

    return False
