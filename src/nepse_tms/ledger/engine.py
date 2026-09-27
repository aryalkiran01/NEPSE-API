"""
Trade Ledger Engine.

Manages trade lifecycle from open → partial fills → closure with full
financial accounting. Integrates with configurable fee schedules and
direction-aware slippage tracking.

CRITICAL PATH NON-BLOCKING RULE:
- The ledger is updated AFTER the hot path completes.
- P&L calculations are pure arithmetic on in-memory data.
- DB persistence is delegated to AsyncDatabaseWriter (fire-and-forget).
"""

from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional

from nepse_tms.ledger.fees import FeeBreakdown, FeeSchedule, ZeroFeeSchedule
from nepse_tms.ledger.models import (
    FillEvent,
    SlippageRecord,
    TradeLedgerEntry,
    TradeState,
)
from nepse_tms.models import Side

logger = logging.getLogger("nepse_tms.ledger.engine")


class TradeLedger:
    """
    In-memory trade ledger engine with full P&L accounting.

    Trade lifecycle:
    1. open_trade() — creates a new entry when a strategy triggers.
    2. record_fill() — accumulates fills (partial or full), computes
       VWAP fill price, fees, slippage, and P&L.
    3. close_trade() — finalises the entry when fully filled or
       explicitly closed.

    P&L calculation (long-position close / SELL):
        gross_pnl = (exit_price - entry_price) × quantity
        net_pnl   = gross_pnl - total_fees

    P&L calculation (short-position close / BUY):
        gross_pnl = (entry_price - exit_price) × quantity
        net_pnl   = gross_pnl - total_fees
    """

    def __init__(self, fee_schedule: FeeSchedule | None = None) -> None:
        self.fee_schedule = fee_schedule or ZeroFeeSchedule()
        self.trades: Dict[str, TradeLedgerEntry] = {}
        self.closed_trades: List[TradeLedgerEntry] = []

    def open_trade(
        self,
        execution_id: str,
        symbol: str,
        side: Side,
        quantity: int,
        entry_price: float,
        trigger_price: float = 0.0,
        strategy_id: str = "",
    ) -> TradeLedgerEntry:
        """
        Open a new trade in the ledger.

        The entry_price is the reference price from the strategy (e.g. the
        limit price submitted). The avg_fill_price will diverge as actual
        fills arrive.
        """
        entry = TradeLedgerEntry(
            execution_id=execution_id,
            strategy_id=strategy_id,
            symbol=symbol.upper(),
            side=side,
            total_quantity=quantity,
            filled_quantity=0,
            remaining_quantity=quantity,
            entry_price=entry_price,
            trigger_price=trigger_price,
            state=TradeState.OPEN,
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
    ) -> TradeLedgerEntry | None:
        """
        Record a fill against an open trade.

        Handles:
        - Partial fills (accumulates toward total_quantity).
        - VWAP avg_fill_price across multiple fills.
        - Per-fill fee computation via the configured FeeSchedule.
        - Direction-aware slippage for each fill.
        - Auto-closure when filled_quantity == total_quantity.

        Returns the updated TradeLedgerEntry, or None if trade not found.
        """
        entry = self.trades.get(execution_id)
        if entry is None:
            logger.warning("record_fill: trade %s not found in ledger", execution_id)
            return None

        if entry.is_closed:
            logger.warning("record_fill: trade %s already closed", execution_id)
            return entry

        # Compute fees for this fill
        turnover = fill_quantity * fill_price
        fee_result: FeeBreakdown = self.fee_schedule.compute(
            fill_quantity, fill_price, turnover,
        )

        # Slippage calculation
        effective_trigger = trigger_price if trigger_price is not None else entry.trigger_price
        slip = SlippageRecord(
            trigger_price=effective_trigger,
            fill_price=fill_price,
            side=entry.side,
        )

        # Create fill event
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

        # Accumulate fees
        entry.total_fees = round(entry.total_fees + fee_result.total, 2)

        # Accumulate weighted slippage
        # Track as cumulative value-weighted slippage per unit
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

        # Update state
        if entry.filled_quantity >= entry.total_quantity:
            entry.state = TradeState.PARTIALLY_FILLED  # Temporarily, will be closed
        else:
            entry.state = TradeState.PARTIALLY_FILLED

        # Compute P&L (uses avg_fill_price as exit for sell, or entry for buy)
        self._compute_pnl(entry)

        # Auto-close if fully filled
        if entry.filled_quantity >= entry.total_quantity:
            self._close_entry(entry)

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
        """
        Explicitly close a trade.

        If exit_price is provided, it overrides avg_fill_price for P&L.
        Use for manual closures or when the fill price differs from
        the last recorded fill.
        """
        entry = self.trades.get(execution_id)
        if entry is None:
            logger.warning("close_trade: trade %s not found", execution_id)
            return None

        if entry.is_closed:
            return entry

        if exit_price is not None:
            entry.exit_price = exit_price
        elif entry.avg_fill_price > 0:
            entry.exit_price = entry.avg_fill_price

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
        return round(sum(t.net_pnl for t in self.closed_trades), 2)

    def get_total_fees(self) -> float:
        return round(sum(t.total_fees for t in self.closed_trades), 2)

    def get_trade_summary(self) -> dict:
        """Aggregate statistics across all closed trades."""
        closed = self.closed_trades
        if not closed:
            return {
                "total_trades": 0,
                "wins": 0,
                "losses": 0,
                "win_rate_pct": 0.0,
                "total_gross_pnl": 0.0,
                "total_fees": 0.0,
                "total_net_pnl": 0.0,
                "avg_roi_pct": 0.0,
                "avg_slippage": 0.0,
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
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": round(len(wins) / len(closed) * 100.0, 2),
            "total_gross_pnl": round(total_gross, 2),
            "total_fees": round(total_fees, 2),
            "total_net_pnl": round(total_net, 2),
            "avg_roi_pct": round(avg_roi, 4),
            "avg_slippage": round(avg_slip, 4),
        }

    # ─── Private helpers ──────────────────────────────────────────────

    def _compute_pnl(self, entry: TradeLedgerEntry) -> None:
        """
        Compute gross P&L, net P&L, and ROI for a trade.

        Long-position close (SELL exit):
            gross = (avg_fill_price - entry_price) × filled_quantity

        Short-position close (BUY exit):
            gross = (entry_price - avg_fill_price) × filled_quantity
        """
        if entry.filled_quantity == 0:
            return

        exit_price = entry.exit_price or entry.avg_fill_price

        if entry.side == Side.SELL:
            # Selling a long position: profit when fill > entry
            entry.gross_pnl = round(
                (exit_price - entry.entry_price) * entry.filled_quantity, 2
            )
        else:
            # Buying to close a short: profit when entry > fill
            entry.gross_pnl = round(
                (entry.entry_price - exit_price) * entry.filled_quantity, 2
            )

        entry.net_pnl = round(entry.gross_pnl - entry.total_fees, 2)

        # ROI based on cost basis
        cost_basis = entry.entry_price * entry.total_quantity
        if cost_basis > 0:
            entry.roi_pct = round((entry.net_pnl / cost_basis) * 100.0, 4)

    def _close_entry(self, entry: TradeLedgerEntry) -> None:
        """Finalize a trade entry as CLOSED."""
        entry.state = TradeState.CLOSED
        entry.closed_at_ns = time.perf_counter_ns()
        if entry.exit_price is None and entry.avg_fill_price > 0:
            entry.exit_price = entry.avg_fill_price

        # Final P&L computation
        self._compute_pnl(entry)

        # Move to closed list
        if entry not in self.closed_trades:
            self.closed_trades.append(entry)

        logger.info(
            "Trade closed: %s %s %d×%.2f→%.2f gross=%.2f fees=%.2f net=%.2f roi=%.4f%% slip=%.4f",
            entry.trade_id, entry.symbol, entry.filled_quantity,
            entry.entry_price, entry.exit_price or 0.0,
            entry.gross_pnl, entry.total_fees, entry.net_pnl,
            entry.roi_pct, entry.slippage,
        )
