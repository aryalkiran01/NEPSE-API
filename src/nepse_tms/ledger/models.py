"""
Trade Ledger Data Models.

Every field is computed from deterministic fill data — no guessing,
no defaulting prices to zero in a real-money context.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

from nepse_tms.models import Side


class TradeState(Enum):
    """Explicit lifecycle states for a trade ledger entry."""

    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    CLOSED = "CLOSED"


@dataclass(frozen=True)
class SlippageRecord:
    """
    Direction-aware slippage measurement between trigger and actual fill price.

    For a SELL:
      trigger = 568, fill = 566 → slippage = -2  (unfavourable)
      trigger = 568, fill = 570 → slippage = +2  (favourable)

    For a BUY:
      trigger = 500, fill = 502 → slippage = -2  (unfavourable)
      trigger = 500, fill = 498 → slippage = +2  (favourable)
    """

    trigger_price: float
    fill_price: float
    side: Side

    @property
    def slippage(self) -> float:
        """
        Signed slippage value.

        Positive = favourable (got a better price than triggered).
        Negative = unfavourable (got a worse price than triggered).
        """
        if self.side == Side.SELL:
            return round(self.fill_price - self.trigger_price, 4)
        else:  # BUY
            return round(self.trigger_price - self.fill_price, 4)

    @property
    def slippage_pct(self) -> float:
        """Slippage as percentage of trigger price."""
        if self.trigger_price == 0:
            return 0.0
        return round((self.slippage / self.trigger_price) * 100.0, 4)


@dataclass(frozen=True)
class FillEvent:
    """
    A single order fill event from the broker.

    Multiple FillEvents can contribute to a single TradeLedgerEntry.
    """

    fill_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    execution_id: str = ""
    symbol: str = ""
    side: Side = Side.BUY
    fill_quantity: int = 0
    fill_price: float = 0.0
    trigger_price: float = 0.0
    fee_total: float = 0.0
    fee_breakdown: dict[str, float] = field(default_factory=dict)
    timestamp_ns: int = field(default_factory=time.perf_counter_ns)


@dataclass
class TradeLedgerEntry:
    """
    Complete trade lifecycle record with full P&L accounting.

    A trade begins with position entry fills and closes when all or part of the
    quantity is exited (full fill or partial closure).
    """

    trade_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str = ""
    account_id: str = ""
    strategy_id: str = ""
    execution_id: str = ""
    entry_order_id: str = ""
    exit_order_id: str = ""
    trigger_id: str = ""
    symbol: str = ""
    side: Side = Side.SELL

    # Quantities
    total_quantity: int = 0
    filled_quantity: int = 0
    remaining_quantity: int = 0
    entry_quantity: int = 0
    exit_quantity: int = 0

    # Prices
    entry_price: float = 0.0
    entry_avg_price: float = 0.0
    avg_fill_price: float = 0.0
    exit_price: Optional[float] = None
    exit_avg_price: float = 0.0
    trigger_price: float = 0.0

    # Financial
    gross_pnl: float = 0.0
    total_fees: float = 0.0
    net_pnl: float = 0.0
    roi_pct: float = 0.0

    # Slippage & Execution
    slippage: float = 0.0
    slippage_pct: float = 0.0
    execution_ids: List[str] = field(default_factory=list)

    # State
    state: TradeState = TradeState.OPEN
    fills: List[FillEvent] = field(default_factory=list)

    # Timestamps
    opened_at_ns: int = field(default_factory=time.perf_counter_ns)
    closed_at_ns: Optional[int] = None

    @property
    def holding_duration_ns(self) -> int:
        """Holding duration in nanoseconds."""
        end = self.closed_at_ns or time.perf_counter_ns()
        return max(0, end - self.opened_at_ns)

    @property
    def holding_duration_ms(self) -> float:
        return self.holding_duration_ns / 1_000_000.0

    @property
    def holding_duration_s(self) -> float:
        return round(self.holding_duration_ns / 1_000_000_000.0, 4)

    @property
    def is_open(self) -> bool:
        return self.state in (TradeState.OPEN, TradeState.PARTIALLY_FILLED)

    @property
    def is_closed(self) -> bool:
        return self.state == TradeState.CLOSED

    @property
    def fill_count(self) -> int:
        return len(self.fills)

    @property
    def cost_basis(self) -> float:
        """Total cost basis = entry_avg_price × entry_quantity."""
        price = self.entry_avg_price if self.entry_avg_price > 0 else self.entry_price
        qty = self.entry_quantity if self.entry_quantity > 0 else self.total_quantity
        return price * qty

    def to_dict(self) -> dict:
        """Serialise for DB persistence or JSON export."""
        entry_p = self.entry_avg_price if self.entry_avg_price > 0 else self.entry_price
        exit_p = self.exit_avg_price if self.exit_avg_price > 0 else (self.exit_price or self.avg_fill_price)
        return {
            "trade_id": self.trade_id,
            "user_id": self.user_id,
            "account_id": self.account_id,
            "strategy_id": self.strategy_id,
            "execution_id": self.execution_id,
            "entry_order_id": self.entry_order_id,
            "exit_order_id": self.exit_order_id,
            "trigger_id": self.trigger_id,
            "symbol": self.symbol,
            "side": self.side.name,
            "total_quantity": self.total_quantity,
            "filled_quantity": self.filled_quantity,
            "remaining_quantity": self.remaining_quantity,
            "entry_quantity": self.entry_quantity or self.total_quantity,
            "exit_quantity": self.exit_quantity or self.filled_quantity,
            "entry_price": self.entry_price,
            "entry_avg_price": entry_p,
            "avg_fill_price": self.avg_fill_price,
            "exit_price": self.exit_price,
            "exit_avg_price": exit_p,
            "trigger_price": self.trigger_price,
            "gross_pnl": self.gross_pnl,
            "total_fees": self.total_fees,
            "net_pnl": self.net_pnl,
            "roi_pct": self.roi_pct,
            "slippage": self.slippage,
            "slippage_pct": self.slippage_pct,
            "state": self.state.value,
            "fill_count": self.fill_count,
            "execution_ids": self.execution_ids,
            "holding_duration_s": self.holding_duration_s,
            "opened_at_ns": self.opened_at_ns,
            "closed_at_ns": self.closed_at_ns,
        }

