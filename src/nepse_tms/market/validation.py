"""
Market data price validation and placeholder detection.
"""

from __future__ import annotations

from typing import Optional


def is_valid_market_price(
    price: float | None,
    open_price: Optional[float] = None,
    high_price: Optional[float] = None,
    low_price: Optional[float] = None,
    close_price: Optional[float] = None,
    dpr_low: Optional[float] = None,
    dpr_high: Optional[float] = None,
) -> bool:
    """
    Validate that an observed Last Traded Price (LTP) is a genuine trading observation
    and not an exchange/provider placeholder (e.g. 100.0 par value / networthBasePrice when market is closed).

    Rules:
    1. LTP <= 0 -> Invalid.
    2. If day's high & low are provided and valid (low_price > 0 and high_price >= low_price):
       LTP must be within [low_price, high_price].
    3. If DPR (Daily Price Range / Circuit Band) bounds are provided and valid (dpr_low > 0 and dpr_high >= dpr_low):
       LTP must be within [dpr_low, dpr_high].
    4. If previous close (close_price) is provided (> 0):
       - Any placeholder such as 100.0 when previous close is significantly different (e.g. > 150 or < 50) is invalid.
       - A price with > 25% deviation from previous close is outside any permissible NEPSE session circuit band.
    """
    if price is None or price <= 0:
        return False

    # 1. Day Range Validation
    if low_price is not None and high_price is not None and low_price > 0 and high_price >= low_price:
        if price < low_price - 1e-6 or price > high_price + 1e-6:
            return False

    # 2. Daily Price Range (DPR) / Circuit Band Validation
    if dpr_low is not None and dpr_high is not None and dpr_low > 0 and dpr_high >= dpr_low:
        if price < dpr_low - 1e-6 or price > dpr_high + 1e-6:
            return False

    # 3. Previous Close / Circuit Limit Sanity Check
    if close_price is not None and close_price > 0:
        # Check standard 100.0 par placeholder when stock trading range is distinct
        if abs(price - 100.0) < 1e-6 and (close_price > 150.0 or close_price < 50.0):
            return False
        # Permissible NEPSE session circuit limit is +/- 10% (AMO +/- 15%)
        # A deviation > 25% indicates placeholder or invalid data
        if abs(price - close_price) / close_price > 0.25:
            return False

    return True
