"""
Trade Ledger Engine with Advanced P&L Accounting.

Manages trade lifecycle, position cost-basis tracking, partial fill aggregation,
multi-entry/multi-exit P&L calculations, configurable fee schedules, direction-aware
slippage, and startup reconciliation.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from nepse_tms.ledger.fees import FeeBreakdown, FeeSchedule, ZeroFeeSchedule
from nepse_tms.ledger.models import (
    FillEvent,
    SlippageRecord,
    TradeLedgerEntry,
    TradeState,
)
from nepse_tms.models import Side

logger = logging.getLogger("nepse_tms.ledger.engine")


class PositionLot:
    """Represents an open position lot for cost-basis P&L tracking."""

    def __init__(self, symbol: str, user_id: str = "") -> None:
        self.symbol = symbol.upper()
        self.user_id = user_id
        self.quantity: float = 0.0
        self.total_cost: float = 0.0
        self.opened_at_ns: int = time.perf_counter_ns()

    @property
    def avg_cost(self) -> float:
        return round(self.total_cost / self.quantity, 4) if self.quantity > 0 else 0.0

    def add_entry(self, qty: float, price: float) -> None:
        self.quantity += qty
        self.total_cost += qty * price

    def close_quantity(self, qty: float) -> tuple[float, float]:
        """
        Close a portion of the open position.
        Returns (closed_qty, entry_avg_cost_for_closed_portion).
        """
        if self.quantity <= 0:
            return (0.0, 0.0)
        closed_qty = min(qty, self.quantity)
        cost_per_unit = self.avg_cost
        self.quantity -= closed_qty
        self.total_cost = self.quantity * cost_per_unit
        return (closed_qty, cost_per_unit)


class TradeLedger:
    """
    Advanced Trade Ledger and P&L Engine.

    P&L Formulas:
    - Gross P/L (Long / SELL exit):  (exit_avg_price - entry_avg_price) × quantity
    - Gross P/L (Short / BUY exit): (entry_avg_price - exit_avg_price) × quantity
    - Net P/L:                     Gross P/L - Total Fees
    - ROI %:                       (Net P/L / Entry Cost Basis) × 100
    - Holding Duration:            Exit Timestamp - Entry Timestamp (seconds / ms)
    - Slippage (SELL):             fill_price - trigger_price
    - Slippage (BUY):              trigger_price - fill_price
    - Unrealized P/L:              (current_price - avg_cost) × open_quantity
    """

    def __init__(self, fee_schedule: FeeSchedule | None = None) -> None:
        self.fee_schedule = fee_schedule or ZeroFeeSchedule()
        self.trades: Dict[str, TradeLedgerEntry] = {}
        self.closed_trades: List[TradeLedgerEntry] = []
        self.positions: Dict[str, PositionLot] = {}  # symbol -> PositionLot

    def open_trade(
        self,
        execution_id: str,
        symbol: str,
        side: Side,
        quantity: int,
        entry_price: float,
        trigger_price: float = 0.0,
        strategy_id: str = "",
        user_id: str = "",
        account_id: str = "",
        trigger_id: str = "",
    ) -> TradeLedgerEntry:
        """Open a new trade entry in the ledger."""
        entry = TradeLedgerEntry(
            execution_id=execution_id,
            strategy_id=strategy_id,
            user_id=user_id,
            account_id=account_id,
            trigger_id=trigger_id,
            symbol=symbol.upper(),
            side=side,
            total_quantity=quantity,
            filled_quantity=0,
            remaining_quantity=quantity,
            entry_price=entry_price,
            entry_avg_price=entry_price,
            trigger_price=trigger_price,
            state=TradeState.OPEN,
            execution_ids=[execution_id] if execution_id else [],
        )
        self.trades[execution_id] = entry
        logger.info(
            "Trade opened: %s %s %d×%.2f %s (trigger=%.2f)",
            entry.trade_id, symbol, quantity, entry_price, side.name, trigger_price,
        )
        return entry

    def record_fill(
        self,
        execution_id: str,
        fill_quantity: int,
        fill_price: float,
        trigger_price: float | None = None,
        user_id: str = "",
    ) -> TradeLedgerEntry | None:
        """
        Record a fill against an open trade.
        Handles VWAP, fees, direction-aware slippage, and auto-closure.
        """
        entry = self.trades.get(execution_id)
        if entry is None:
            logger.warning("record_fill: trade %s not found in ledger", execution_id)
            return None

        if entry.is_closed:
            logger.warning("record_fill: trade %s already closed", execution_id)
            return entry

        turnover = fill_quantity * fill_price
        fee_result: FeeBreakdown = self.fee_schedule.compute(
            fill_quantity, fill_price, turnover
        )

        effective_trigger = trigger_price if trigger_price is not None else entry.trigger_price
        slip = SlippageRecord(
            trigger_price=effective_trigger,
            fill_price=fill_price,
            side=entry.side,
        )

        fill_event = FillEvent(
            execution_id=execution_id,
            symbol=entry.symbol,
            side=entry.side,
            fill_quantity=fill_quantity,
            fill_price=fill_price,
            trigger_price=effective_trigger,
            fee_total=fee_result.total,
            fee_breakdown=fee_result.as_dict,
        )
        entry.fills.append(fill_event)

        # Update VWAP avg_fill_price
        prev_value = entry.avg_fill_price * entry.filled_quantity
        entry.filled_quantity += fill_quantity
        entry.remaining_quantity = entry.total_quantity - entry.filled_quantity
        if entry.filled_quantity > 0:
            entry.avg_fill_price = round(
                (prev_value + fill_price * fill_quantity) / entry.filled_quantity, 4
            )

        entry.total_fees = round(entry.total_fees + fee_result.total, 2)

        # Slippage averaging
        total_slip_value = 0.0
        for f in entry.fills:
            fs = SlippageRecord(
                trigger_price=f.trigger_price,
                fill_price=f.fill_price,
                side=entry.side,
            )
            total_slip_value += fs.slippage * f.fill_quantity
        if entry.filled_quantity > 0:
            entry.slippage = round(total_slip_value / entry.filled_quantity, 4)
            if entry.trigger_price != 0:
                entry.slippage_pct = round(
                    (entry.slippage / entry.trigger_price) * 100.0, 4
                )

        entry.state = TradeState.PARTIALLY_FILLED
        self._compute_pnl(entry)

        # Auto-close if fully filled
        if entry.filled_quantity >= entry.total_quantity:
            self._close_entry(entry)

        # Update position lots
        sym = entry.symbol.upper()
        if entry.side == Side.BUY:
            pos = self.positions.setdefault(sym, PositionLot(sym, user_id=user_id or entry.user_id))
            pos.add_entry(fill_quantity, fill_price)
        elif entry.side == Side.SELL and sym in self.positions:
            pos = self.positions[sym]
            closed_qty, entry_cost = pos.close_quantity(fill_quantity)
            if entry_cost > 0:
                entry.entry_price = entry_cost
                entry.entry_avg_price = entry_cost
                entry.entry_quantity = fill_quantity
                entry.exit_quantity = fill_quantity
                entry.exit_price = entry.avg_fill_price
                entry.exit_avg_price = entry.avg_fill_price
            if pos.quantity <= 0:
                del self.positions[sym]

        self._compute_pnl(entry)

        logger.info(
            "Fill recorded: %s %d×%.2f (fee=%.2f, slip=%.4f, filled=%d/%d)",
            execution_id, fill_quantity, fill_price, fee_result.total,
            slip.slippage, entry.filled_quantity, entry.total_quantity,
        )
        return entry

    def close_trade(
        self,
        execution_id: str,
        exit_price: float | None = None,
    ) -> TradeLedgerEntry | None:
        """Explicitly close a trade entry."""
        entry = self.trades.get(execution_id)
        if entry is None:
            logger.warning("close_trade: trade %s not found", execution_id)
            return None

        if entry.is_closed:
            return entry

        if exit_price is not None:
            entry.exit_price = exit_price
            entry.exit_avg_price = exit_price
        elif entry.avg_fill_price > 0:
            entry.exit_price = entry.avg_fill_price
            entry.exit_avg_price = entry.avg_fill_price

        self._compute_pnl(entry)
        self._close_entry(entry)
        return entry

    def get_trade(self, execution_id: str) -> TradeLedgerEntry | None:
        return self.trades.get(execution_id)

    def get_open_trades(self) -> List[TradeLedgerEntry]:
        return [t for t in self.trades.values() if t.is_open]

    def get_closed_trades(self) -> List[TradeLedgerEntry]:
        return list(self.closed_trades)

    def get_total_realized_pnl(self) -> float:
        return round(sum(t.net_pnl for t in self.closed_trades if t.side == Side.SELL or t.exit_price is not None), 2)

    def get_total_fees(self) -> float:
        return round(sum(t.total_fees for t in self.closed_trades), 2)

    def calculate_unrealized_pnl(
        self, market_prices: dict[str, float], is_stale: bool = False
    ) -> dict[str, Any]:
        """
        Calculate unrealized P/L for open positions using live market data.

        Unrealized P/L = (Current Price - Average Cost) × Open Quantity
        If market data is stale, marks P/L as stale/unavailable.
        """
        if is_stale:
            return {
                "unrealized_pnl": 0.0,
                "is_stale": True,
                "warning": "MARKET_DATA_STALE: Market prices are outdated.",
                "positions_detail": [],
            }

        total_unrealized = 0.0
        details = []
        for sym, pos in self.positions.items():
            if pos.quantity <= 0:
                continue
            curr_price = market_prices.get(sym.upper())
            if curr_price is not None and curr_price > 0:
                pos_unrealized = round((curr_price - pos.avg_cost) * pos.quantity, 2)
                total_unrealized += pos_unrealized
                details.append({
                    "symbol": sym,
                    "quantity": pos.quantity,
                    "avg_cost": pos.avg_cost,
                    "current_price": curr_price,
                    "unrealized_pnl": pos_unrealized,
                })

        return {
            "unrealized_pnl": round(total_unrealized, 2),
            "is_stale": False,
            "positions_detail": details,
        }

    def get_history(self, user_id: str | None = None) -> List[dict[str, Any]]:
        """Return history of all closed and open trade ledger entries."""
        trades_list = self.closed_trades + [t for t in self.trades.values() if t.is_open]
        if user_id:
            trades_list = [t for t in trades_list if t.user_id == user_id]
        return [t.to_dict() for t in trades_list]

    def get_trade_summary(
        self,
        market_prices: dict[str, float] | None = None,
        is_market_stale: bool = False,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Aggregate comprehensive trade statistics across closed trades & open positions.
        """
        closed = [
            t for t in self.closed_trades
            if (user_id is None or t.user_id == user_id) and (t.side == Side.SELL or t.exit_price is not None)
        ]
        unrealized = self.calculate_unrealized_pnl(market_prices or {}, is_stale=is_market_stale)
        unrealized_val = unrealized["unrealized_pnl"]

        if not closed:
            return {
                "total_trades": 0,
                "trade_count": 0,
                "wins": 0,
                "win_count": 0,
                "losses": 0,
                "loss_count": 0,
                "win_rate_pct": 0.0,
                "total_gross_pnl": 0.0,
                "total_fees": 0.0,
                "total_net_pnl": 0.0,
                "realized_pnl": 0.0,
                "unrealized_pnl": unrealized_val,
                "is_unrealized_stale": unrealized.get("is_stale", False),
                "net_pnl": unrealized_val,
                "net_pnl_with_unrealized": unrealized_val,
                "avg_roi_pct": 0.0,
                "roi_pct": 0.0,
                "avg_slippage": 0.0,
                "disclaimer": "Win rate is a historical performance summary, not a prediction or guarantee.",
            }

        wins = [t for t in closed if t.net_pnl > 0]
        losses = [t for t in closed if t.net_pnl <= 0]
        total_gross = sum(t.gross_pnl for t in closed)
        total_fees = sum(t.total_fees for t in closed)
        total_net = sum(t.net_pnl for t in closed)
        avg_roi = sum(t.roi_pct for t in closed) / len(closed)
        avg_slip = sum(t.slippage for t in closed) / len(closed)

        return {
            "total_trades": len(closed),
            "trade_count": len(closed),
            "wins": len(wins),
            "win_count": len(wins),
            "losses": len(losses),
            "loss_count": len(losses),
            "win_rate_pct": round(len(wins) / len(closed) * 100.0, 2),
            "total_gross_pnl": round(total_gross, 2),
            "total_fees": round(total_fees, 2),
            "total_net_pnl": round(total_net, 2),
            "realized_pnl": round(total_net, 2),
            "unrealized_pnl": unrealized_val,
            "is_unrealized_stale": unrealized.get("is_stale", False),
            "net_pnl": round(total_net + unrealized_val, 2),
            "net_pnl_with_unrealized": round(total_net + unrealized_val, 2),
            "avg_roi_pct": round(avg_roi, 4),
            "roi_pct": round(avg_roi, 4),
            "avg_slippage": round(avg_slip, 4),
            "disclaimer": "Win rate is a historical performance summary, not a prediction or guarantee.",
        }

    # ─── Private helpers ──────────────────────────────────────────────

    def _compute_pnl(self, entry: TradeLedgerEntry) -> None:
        """
        Compute gross P&L, net P&L, and ROI for a trade entry.
        """
        if entry.filled_quantity == 0:
            return

        exit_price = entry.exit_price or entry.avg_fill_price
        entry_cost = entry.entry_avg_price if entry.entry_avg_price > 0 else entry.entry_price

        if entry.side == Side.SELL:
            # Selling a long position: profit when exit > entry_cost
            entry.gross_pnl = round(
                (exit_price - entry_cost) * entry.filled_quantity, 2
            )
        else:
            # BUY side
            if entry.exit_price is not None:
                entry.gross_pnl = round(
                    (entry_cost - entry.exit_price) * entry.filled_quantity, 2
                )
            else:
                entry.gross_pnl = round(
                    (entry.entry_price - entry.avg_fill_price) * entry.filled_quantity, 2
                )

        entry.net_pnl = round(entry.gross_pnl - entry.total_fees, 2)

        # ROI based on entry cost basis
        cost_basis = entry_cost * entry.filled_quantity
        if cost_basis > 0:
            entry.roi_pct = round((entry.net_pnl / cost_basis) * 100.0, 4)

    def _close_entry(self, entry: TradeLedgerEntry) -> None:
        """Finalise a trade entry as CLOSED."""
        entry.state = TradeState.CLOSED
        entry.closed_at_ns = time.perf_counter_ns()
        if entry.side == Side.SELL and entry.exit_price is None and entry.avg_fill_price > 0:
            entry.exit_price = entry.avg_fill_price
            entry.exit_avg_price = entry.avg_fill_price

        self._compute_pnl(entry)

        if entry not in self.closed_trades:
            self.closed_trades.append(entry)

        logger.info(
            "Trade closed: %s %s %d×%.2f→%.2f gross=%.2f fees=%.2f net=%.2f roi=%.4f%% slip=%.4f",
            entry.trade_id, entry.symbol, entry.filled_quantity,
            entry.entry_price, entry.exit_price or 0.0,
            entry.gross_pnl, entry.total_fees, entry.net_pnl,
            entry.roi_pct, entry.slippage,
        )
