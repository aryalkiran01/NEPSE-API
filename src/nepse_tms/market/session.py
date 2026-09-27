"""
Centralized NEPSE Market Trading Session Status Calculation.
Uses Nepal local time (Asia/Kathmandu, UTC+5:45).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any, Dict, Optional

try:
    from zoneinfo import ZoneInfo
    try:
        NEPAL_TZ = ZoneInfo("Asia/Kathmandu")
    except Exception:
        NEPAL_TZ = timezone(timedelta(hours=5, minutes=45), name="Asia/Kathmandu")
except ImportError:
    NEPAL_TZ = timezone(timedelta(hours=5, minutes=45), name="Asia/Kathmandu")

# NEPSE Trading Days: Sunday (6), Monday (0), Tuesday (1), Wednesday (2), Thursday (3)
# Friday (4) and Saturday (5) are closed.
TRADING_WEEKDAYS = {6, 0, 1, 2, 3}


def get_nepse_market_status(dt: Optional[datetime] = None) -> Dict[str, Any]:
    """
    Calculate centralized NEPSE market trading session status based on Nepal Local Time (Asia/Kathmandu).

    Session windows (Nepal local time):
    - Sunday to Thursday:
      - 10:30 - 10:45: PRE-OPEN
      - 11:00 - 15:00: OPEN
      - 15:00 - 15:15: POST-MARKET
      - All other times: CLOSED
    - Friday and Saturday: CLOSED

    Returns dict:
      - status: "OPEN" | "CLOSED" | "PRE-OPEN" | "POST-MARKET"
      - status_formatted: "OPEN 🟢" | "CLOSED 🔴" | "PRE-OPEN 🟡" | "POST-MARKET 🟡"
      - is_open: bool (True only if status == "OPEN")
      - is_trading_hours: bool (True if status in ("OPEN", "PRE-OPEN", "POST-MARKET"))
    """
    if dt is None:
        local_dt = datetime.now(NEPAL_TZ)
    else:
        if dt.tzinfo is None:
            local_dt = dt.replace(tzinfo=NEPAL_TZ)
        else:
            local_dt = dt.astimezone(NEPAL_TZ)

    weekday = local_dt.weekday()
    t = local_dt.time()

    if weekday not in TRADING_WEEKDAYS:
        status = "CLOSED"
        formatted = "CLOSED 🔴"
    elif time(10, 30) <= t < time(10, 45):
        status = "PRE-OPEN"
        formatted = "PRE-OPEN 🟡"
    elif time(11, 0) <= t < time(15, 0):
        status = "OPEN"
        formatted = "OPEN 🟢"
    elif time(15, 0) <= t < time(15, 15):
        status = "POST-MARKET"
        formatted = "POST-MARKET 🟡"
    else:
        status = "CLOSED"
        formatted = "CLOSED 🔴"

    return {
        "status": status,
        "status_formatted": formatted,
        "is_open": status == "OPEN",
        "is_trading_hours": status in ("OPEN", "PRE-OPEN", "POST-MARKET"),
    }


def is_nepse_open(dt: Optional[datetime] = None) -> bool:
    """Return True if NEPSE is currently in regular OPEN session."""
    return get_nepse_market_status(dt)["is_open"]
