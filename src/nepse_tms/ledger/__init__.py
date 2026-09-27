"""
Trade Ledger and P&L Engine.

Tracks trade lifecycle from fill to closure with full financial accounting:
- Entry/exit prices, quantity, gross/net P&L, ROI
- Configurable NEPSE fee schedule
- Direction-aware slippage (trigger vs actual fill)
- Partial fill accumulation
- Holding duration
"""

from nepse_tms.ledger.fees import FeeSchedule, NepseFeeSchedule
from nepse_tms.ledger.models import (
    FillEvent,
    SlippageRecord,
    TradeLedgerEntry,
    TradeState,
)
from nepse_tms.ledger.engine import TradeLedger

__all__ = [
    "FeeSchedule",
    "FillEvent",
    "NepseFeeSchedule",
    "SlippageRecord",
    "TradeLedger",
    "TradeLedgerEntry",
    "TradeState",
]
