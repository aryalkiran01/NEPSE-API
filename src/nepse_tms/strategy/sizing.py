"""
Dynamic Position Sizing & Net Risk-Reward Analytics for NEPSE Trading.

DETERMINISTIC SIZING GUARANTEE:
Calculates position sizing purely from explicit monetary risk, stop distance,
and institutional risk constraints. No heuristic guesses or unverified sizing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from nepse_tms.ledger.fees import FeeBreakdown, FeeSchedule, NepseFeeSchedule


@dataclass(frozen=True)
class PositionSizeResult:
    """Calculated position sizing output with full constraint attribution."""

    quantity: int
    raw_quantity: int
    max_risk_amount: float
    stop_distance: float
    entry_price: float
    stop_loss_price: float
    total_order_value: float
    limiting_factor: str  # "RISK_CALCULATED", "MAX_ORDER_VALUE", "MAX_QUANTITY", "FREE_QUANTITY", "DAILY_LOSS_LIMIT", "BOARD_LOT_ROUNDING", "ZERO_DISTANCE"
    board_lot: int
    is_valid: bool
    rejection_reason: Optional[str] = None


@dataclass(frozen=True)
class NetRiskRewardReport:
    """Detailed Net Risk-to-Reward and Break-even Win Rate analytics factoring all NEPSE fees and slippage."""

    entry_price: float
    target_price: float
    stop_loss_price: float
    quantity: int
    gross_reward: float
    gross_risk: float
    entry_fees: float
    exit_target_fees: float
    exit_stop_fees: float
    total_target_fees: float
    total_stop_fees: float
    entry_slippage: float
    exit_slippage: float
    total_slippage: float
    net_reward: float
    net_risk: float
    gross_risk_reward_ratio: float
    net_risk_reward_ratio: float
    break_even_win_rate_pct: float
    is_favorable: bool
    rejection_reason: Optional[str] = None


def calculate_risk_based_position_size(
    entry_price: float,
    stop_loss_price: float,
    max_risk_amount: float,
    max_order_value: Optional[float] = None,
    max_allowed_quantity: Optional[int] = None,
    free_quantity: Optional[int] = None,
    daily_loss_remaining: Optional[float] = None,
    board_lot: int = 10,
    min_quantity: int = 10,
) -> PositionSizeResult:
    """
    Calculate deterministic position size based on maximum monetary risk.

    Formula:
        stop_distance = abs(entry_price - stop_loss_price)
        raw_quantity = floor(max_risk_amount / stop_distance)

    Constrained by:
    1. Maximum Order Value (max_order_value / entry_price)
    2. Daily Loss Remaining Headroom
    3. Maximum Allowed Quantity
    4. Free Holdings Quantity (for SELL / reducing orders)
    5. Board Lot rounding (multiples of board_lot, default 10)
    """
    if entry_price <= 0:
        return PositionSizeResult(
            quantity=0,
            raw_quantity=0,
            max_risk_amount=max_risk_amount,
            stop_distance=0.0,
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            total_order_value=0.0,
            limiting_factor="INVALID_ENTRY_PRICE",
            board_lot=board_lot,
            is_valid=False,
            rejection_reason="Entry price must be strictly positive",
        )

    stop_distance = abs(entry_price - stop_loss_price)
    if stop_distance <= 0:
        return PositionSizeResult(
            quantity=0,
            raw_quantity=0,
            max_risk_amount=max_risk_amount,
            stop_distance=0.0,
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            total_order_value=0.0,
            limiting_factor="ZERO_DISTANCE",
            board_lot=board_lot,
            is_valid=False,
            rejection_reason="Stop loss distance is zero; cannot compute risk-based position size",
        )

    # Base risk calculation
    effective_risk = max_risk_amount
    limiting_factor = "RISK_CALCULATED"

    if daily_loss_remaining is not None and daily_loss_remaining < effective_risk:
        if daily_loss_remaining <= 0:
            return PositionSizeResult(
                quantity=0,
                raw_quantity=0,
                max_risk_amount=max_risk_amount,
                stop_distance=stop_distance,
                entry_price=entry_price,
                stop_loss_price=stop_loss_price,
                total_order_value=0.0,
                limiting_factor="DAILY_LOSS_LIMIT",
                board_lot=board_lot,
                is_valid=False,
                rejection_reason="Daily loss limit already exhausted; no risk capacity remaining",
            )
        effective_risk = daily_loss_remaining
        limiting_factor = "DAILY_LOSS_LIMIT"

    raw_qty = int(math.floor(effective_risk / stop_distance))
    qty = raw_qty

    # Check Max Order Value constraint
    if max_order_value is not None and max_order_value > 0:
        max_val_qty = int(math.floor(max_order_value / entry_price))
        if max_val_qty < qty:
            qty = max_val_qty
            limiting_factor = "MAX_ORDER_VALUE"

    # Check Max Allowed Quantity constraint
    if max_allowed_quantity is not None and max_allowed_quantity > 0:
        if max_allowed_quantity < qty:
            qty = max_allowed_quantity
            limiting_factor = "MAX_QUANTITY"

    # Check Free Holdings Quantity constraint
    if free_quantity is not None:
        if free_quantity < qty:
            qty = free_quantity
            limiting_factor = "FREE_QUANTITY"

    # Apply Board Lot constraint (round down to multiple of board_lot)
    lot = max(1, board_lot)
    lot_adjusted_qty = (qty // lot) * lot

    if lot_adjusted_qty < qty and lot_adjusted_qty > 0:
        limiting_factor = "BOARD_LOT_ROUNDING"

    final_qty = max(0, lot_adjusted_qty)

    if final_qty < min_quantity:
        return PositionSizeResult(
            quantity=0,
            raw_quantity=raw_qty,
            max_risk_amount=max_risk_amount,
            stop_distance=stop_distance,
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            total_order_value=0.0,
            limiting_factor="BELOW_MIN_QUANTITY",
            board_lot=board_lot,
            is_valid=False,
            rejection_reason=f"Calculated quantity ({final_qty}) is below minimum allowable quantity ({min_quantity})",
        )

    order_val = round(final_qty * entry_price, 2)
    return PositionSizeResult(
        quantity=final_qty,
        raw_quantity=raw_qty,
        max_risk_amount=max_risk_amount,
        stop_distance=stop_distance,
        entry_price=entry_price,
        stop_loss_price=stop_loss_price,
        total_order_value=order_val,
        limiting_factor=limiting_factor,
        board_lot=board_lot,
        is_valid=True,
    )


def calculate_net_risk_reward(
    entry_price: float,
    target_price: float,
    stop_loss_price: float,
    quantity: int,
    fee_schedule: Optional[FeeSchedule] = None,
    expected_slippage_pct: float = 0.1,  # 0.1% expected slippage per leg
    min_net_rr: float = 1.0,
) -> NetRiskRewardReport:
    """
    Compute full Net Risk-Reward ratio factoring:
    - Broker Commission (standard NEPSE tiered slabs)
    - SEBON Regulatory Fee (0.015%)
    - DP Charge (Rs 25 per transaction)
    - Expected Slippage on entry and exit
    - Break-even win rate calculation

    DETERMINISTIC FINANCIAL GUARANTEE:
    This function computes exact net payoffs. It makes NO claim of guaranteed trading profit.
    """
    schedule = fee_schedule or NepseFeeSchedule()

    entry_turnover = round(quantity * entry_price, 2)
    target_turnover = round(quantity * target_price, 2)
    stop_turnover = round(quantity * stop_loss_price, 2)

    entry_fees_breakdown = schedule.compute(quantity, entry_price, entry_turnover)
    exit_target_fees_breakdown = schedule.compute(quantity, target_price, target_turnover)
    exit_stop_fees_breakdown = schedule.compute(quantity, stop_loss_price, stop_turnover)

    entry_fee = entry_fees_breakdown.total
    exit_target_fee = exit_target_fees_breakdown.total
    exit_stop_fee = exit_stop_fees_breakdown.total

    # Slippage costs
    entry_slippage = round(entry_turnover * (expected_slippage_pct / 100.0), 2)
    exit_target_slippage = round(target_turnover * (expected_slippage_pct / 100.0), 2)
    exit_stop_slippage = round(stop_turnover * (expected_slippage_pct / 100.0), 2)

    total_target_friction = entry_fee + exit_target_fee + entry_slippage + exit_target_slippage
    total_stop_friction = entry_fee + exit_stop_fee + entry_slippage + exit_stop_slippage

    # Gross calculations
    gross_reward = round(abs(target_price - entry_price) * quantity, 2)
    gross_risk = round(abs(entry_price - stop_loss_price) * quantity, 2)

    # Net calculations
    net_reward = round(gross_reward - total_target_friction, 2)
    net_risk = round(gross_risk + total_stop_friction, 2)

    gross_rr = round(gross_reward / gross_risk, 2) if gross_risk > 0 else 0.0
    net_rr = round(net_reward / net_risk, 2) if net_risk > 0 else 0.0

    # Break-even win rate = net_risk / (net_reward + net_risk)
    if (net_reward + net_risk) > 0 and net_reward > 0:
        be_win_rate = round((net_risk / (net_reward + net_risk)) * 100.0, 2)
    else:
        be_win_rate = 100.0

    is_favorable = net_rr >= min_net_rr and net_reward > 0
    rejection_reason = None
    if not is_favorable:
        if net_reward <= 0:
            rejection_reason = (
                f"Net reward ({net_reward:.2f} NPR) is non-positive after friction and fees ({total_target_friction:.2f} NPR)"
            )
        else:
            rejection_reason = (
                f"Net R:R ({net_rr:.2f}:1) is below configured minimum requirement ({min_net_rr:.2f}:1)"
            )

    return NetRiskRewardReport(
        entry_price=entry_price,
        target_price=target_price,
        stop_loss_price=stop_loss_price,
        quantity=quantity,
        gross_reward=gross_reward,
        gross_risk=gross_risk,
        entry_fees=entry_fee,
        exit_target_fees=exit_target_fee,
        exit_stop_fees=exit_stop_fee,
        total_target_fees=round(entry_fee + exit_target_fee, 2),
        total_stop_fees=round(entry_fee + exit_stop_fee, 2),
        entry_slippage=entry_slippage,
        exit_slippage=exit_target_slippage,
        total_slippage=round(entry_slippage + exit_target_slippage, 2),
        net_reward=net_reward,
        net_risk=net_risk,
        gross_risk_reward_ratio=gross_rr,
        net_risk_reward_ratio=net_rr,
        break_even_win_rate_pct=be_win_rate,
        is_favorable=is_favorable,
        rejection_reason=rejection_reason,
    )
