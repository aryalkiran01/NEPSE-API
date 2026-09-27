"""
Target and Stop Loss Calculation & Evaluation Helpers.
"""

from __future__ import annotations

from nepse_tms.models import Side
from nepse_tms.strategy.enums import TargetType, TriggerType
from nepse_tms.strategy.models import TriggerLeg


def compute_initial_trigger_price(entry_price: float, leg: TriggerLeg) -> float:
    """
    Compute initial trigger price based on target type (exact or percentage).
    """
    if leg.target_type == TargetType.EXACT_PRICE:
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
    leg: TriggerLeg, current_price: float, technical_signal: Optional[str] = None
) -> bool:
    """
    Evaluate deterministically whether a leg's trigger condition is satisfied.
    If leg.requires_technical_signal is set, it must match technical_signal.
    """
    if leg.triggered:
        return False

    if leg.requires_technical_signal:
        if not technical_signal or technical_signal.strip().upper() != leg.requires_technical_signal.strip().upper():
            return False

    if leg.trigger_type == TriggerType.TRAILING_STOP:
        update_trailing_stop(leg, current_price)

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
