"""
Tests for Trade Ledger: full fill, partial fill, multiple fills,
fee calculation, direction-aware slippage, P&L, trade closure,
and summary statistics.
"""

from __future__ import annotations

import pytest

from nepse_tms.ledger.engine import TradeLedger
from nepse_tms.ledger.fees import (
    FeeBreakdown,
    NepseFeeSchedule,
    ZeroFeeSchedule,
)
from nepse_tms.ledger.models import (
    FillEvent,
    SlippageRecord,
    TradeLedgerEntry,
    TradeState,
)
from nepse_tms.models import Side


# =====================================================================
# Slippage Model Tests
# =====================================================================


class TestSlippage:
    def test_sell_unfavourable_slippage(self):
        """SELL trigger=568, fill=566 → slippage=-2 (worse price)."""
        s = SlippageRecord(trigger_price=568.0, fill_price=566.0, side=Side.SELL)
        assert s.slippage == -2.0
        assert s.slippage_pct == pytest.approx(-0.3521, abs=0.001)

    def test_sell_favourable_slippage(self):
        """SELL trigger=568, fill=570 → slippage=+2 (better price)."""
        s = SlippageRecord(trigger_price=568.0, fill_price=570.0, side=Side.SELL)
        assert s.slippage == 2.0

    def test_sell_zero_slippage(self):
        """SELL trigger=568, fill=568 → slippage=0."""
        s = SlippageRecord(trigger_price=568.0, fill_price=568.0, side=Side.SELL)
        assert s.slippage == 0.0

    def test_buy_unfavourable_slippage(self):
        """BUY trigger=500, fill=502 → slippage=-2 (worse price for buyer)."""
        s = SlippageRecord(trigger_price=500.0, fill_price=502.0, side=Side.BUY)
        assert s.slippage == -2.0

    def test_buy_favourable_slippage(self):
        """BUY trigger=500, fill=498 → slippage=+2 (better price for buyer)."""
        s = SlippageRecord(trigger_price=500.0, fill_price=498.0, side=Side.BUY)
        assert s.slippage == 2.0

    def test_zero_trigger_slippage_pct(self):
        s = SlippageRecord(trigger_price=0.0, fill_price=100.0, side=Side.SELL)
        assert s.slippage_pct == 0.0


# =====================================================================
# Fee Schedule Tests
# =====================================================================


class TestFees:
    def test_zero_fee_schedule(self):
        sched = ZeroFeeSchedule()
        result = sched.compute(quantity=100, price=500.0, turnover=50000.0)
        assert result.total == 0.0
        assert result.broker_commission == 0.0
        assert result.sebon_fee == 0.0
        assert result.dp_charge == 0.0

    def test_nepse_fee_schedule_defaults(self):
        sched = NepseFeeSchedule()
        # turnover = 100 × 500 = 50000
        result = sched.compute(quantity=100, price=500.0, turnover=50000.0)
        # broker: 50000 * 0.36% = 180
        assert result.broker_commission == 180.0
        # sebon: 50000 * 0.015% = 7.5
        assert result.sebon_fee == 7.5
        # dp: 25.0
        assert result.dp_charge == 25.0
        # total: 180 + 7.5 + 25 = 212.5
        assert result.total == 212.5

    def test_nepse_fee_custom_rates(self):
        sched = NepseFeeSchedule(
            broker_commission_pct=0.40,
            sebon_fee_pct=0.02,
            dp_charge=30.0,
        )
        result = sched.compute(quantity=50, price=1000.0, turnover=50000.0)
        # broker: 50000 * 0.4% = 200
        assert result.broker_commission == 200.0
        # sebon: 50000 * 0.02% = 10
        assert result.sebon_fee == 10.0
        assert result.dp_charge == 30.0
        assert result.total == 240.0

    def test_fee_breakdown_as_dict(self):
        result = FeeBreakdown(broker_commission=100.0, sebon_fee=5.0,
                              dp_charge=25.0, total=130.0)
        d = result.as_dict
        assert d["broker_commission"] == 100.0
        assert d["total"] == 130.0


# =====================================================================
# Full Fill Tests
# =====================================================================


class TestFullFill:
    def test_sell_full_fill_pnl(self):
        """
        SELL 100 shares: entry=526, trigger=568, fill=566
        gross P/L = (566 - 526) × 100 = 4000
        net P/L = 4000 - 0 = 4000  (zero fee schedule)
        slippage = -2
        """
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade(
            execution_id="EXEC-1", symbol="CIT", side=Side.SELL,
            quantity=100, entry_price=526.0, trigger_price=568.0,
            strategy_id="STRAT-1",
        )

        result = ledger.record_fill("EXEC-1", fill_quantity=100, fill_price=566.0)
        assert result is not None
        assert result.state == TradeState.CLOSED
        assert result.filled_quantity == 100
        assert result.remaining_quantity == 0
        assert result.avg_fill_price == 566.0
        assert result.exit_price == 566.0

        # P&L
        assert result.gross_pnl == 4000.0  # (566-526)*100
        assert result.net_pnl == 4000.0
        assert result.total_fees == 0.0

        # ROI: 4000 / (526*100) * 100 = 7.6046%
        assert result.roi_pct == pytest.approx(7.6046, abs=0.01)

        # Slippage: trigger=568, fill=566, SELL → -2
        assert result.slippage == -2.0

    def test_buy_full_fill_pnl(self):
        """
        BUY 50 shares: entry=1000, trigger=950, fill=952
        gross P/L = (1000 - 952) × 50 = 2400  (buying cheaper is profit)
        """
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade(
            execution_id="EXEC-B1", symbol="NABIL", side=Side.BUY,
            quantity=50, entry_price=1000.0, trigger_price=950.0,
        )

        result = ledger.record_fill("EXEC-B1", fill_quantity=50, fill_price=952.0)
        assert result is not None
        assert result.state == TradeState.CLOSED
        assert result.gross_pnl == 2400.0  # (1000-952)*50
        # BUY slippage: trigger=950, fill=952 → -2 (paid more)
        assert result.slippage == -2.0

    def test_sell_at_loss(self):
        """
        SELL 100 shares: entry=526, fill=510
        gross P/L = (510 - 526) × 100 = -1600
        """
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade(
            execution_id="EXEC-LOSS", symbol="CIT", side=Side.SELL,
            quantity=100, entry_price=526.0, trigger_price=510.0,
        )
        result = ledger.record_fill("EXEC-LOSS", fill_quantity=100, fill_price=510.0)
        assert result.gross_pnl == -1600.0
        assert result.net_pnl == -1600.0
        assert result.roi_pct < 0


# =====================================================================
# Full Fill with NEPSE Fees
# =====================================================================


class TestFullFillWithFees:
    def test_sell_full_fill_with_nepse_fees(self):
        """
        SELL 100 × 566 = turnover 56,600 (50k-500k tier rate = 0.37%)
        broker_commission: 56600 * 0.37% = 209.42
        sebon_fee: 56600 * 0.015% = 8.49
        dp_charge: 25.0
        total_fees: 242.91

        gross_pnl: (566-526)*100 = 4000
        net_pnl: 4000 - 242.91 = 3757.09
        """
        sched = NepseFeeSchedule()
        ledger = TradeLedger(fee_schedule=sched)
        ledger.open_trade(
            execution_id="EXEC-FEE-1", symbol="CIT", side=Side.SELL,
            quantity=100, entry_price=526.0, trigger_price=568.0,
        )

        result = ledger.record_fill("EXEC-FEE-1", fill_quantity=100, fill_price=566.0)

        assert result.total_fees == 242.91
        assert result.gross_pnl == 4000.0
        assert result.net_pnl == 3757.09


# =====================================================================
# Partial Fill Tests
# =====================================================================


class TestPartialFills:
    def test_partial_fill_state_tracking(self):
        """Two partial fills totalling the full quantity should close the trade."""
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade(
            execution_id="EXEC-PF1", symbol="CIT", side=Side.SELL,
            quantity=100, entry_price=526.0, trigger_price=568.0,
        )

        # First fill: 60 @ 566
        r1 = ledger.record_fill("EXEC-PF1", fill_quantity=60, fill_price=566.0)
        assert r1.state == TradeState.PARTIALLY_FILLED
        assert r1.filled_quantity == 60
        assert r1.remaining_quantity == 40
        assert r1.fill_count == 1

        # Second fill: 40 @ 568
        r2 = ledger.record_fill("EXEC-PF1", fill_quantity=40, fill_price=568.0)
        assert r2.state == TradeState.CLOSED
        assert r2.filled_quantity == 100
        assert r2.remaining_quantity == 0
        assert r2.fill_count == 2

        # VWAP: (60*566 + 40*568) / 100 = (33960 + 22720) / 100 = 566.8
        assert r2.avg_fill_price == pytest.approx(566.8, abs=0.01)
        assert r2.exit_price == pytest.approx(566.8, abs=0.01)

        # P&L: (566.8 - 526) * 100 = 4080
        assert r2.gross_pnl == pytest.approx(4080.0, abs=1.0)

    def test_three_partial_fills_with_fees(self):
        """Three partials with NEPSE fees accumulating correctly."""
        sched = NepseFeeSchedule()
        ledger = TradeLedger(fee_schedule=sched)
        ledger.open_trade(
            execution_id="EXEC-PF3", symbol="CIT", side=Side.SELL,
            quantity=100, entry_price=526.0, trigger_price=560.0,
        )

        # Fill 1: 50 @ 560
        r1 = ledger.record_fill("EXEC-PF3", fill_quantity=50, fill_price=560.0)
        fee1 = sched.compute(50, 560.0, 50 * 560.0).total
        assert r1.total_fees == pytest.approx(fee1, abs=0.01)

        # Fill 2: 30 @ 568
        r2 = ledger.record_fill("EXEC-PF3", fill_quantity=30, fill_price=568.0)
        fee2 = sched.compute(30, 568.0, 30 * 568.0).total
        assert r2.total_fees == pytest.approx(fee1 + fee2, abs=0.01)

        # Fill 3: 20 @ 575
        r3 = ledger.record_fill("EXEC-PF3", fill_quantity=20, fill_price=575.0)
        fee3 = sched.compute(20, 575.0, 20 * 575.0).total
        assert r3.total_fees == pytest.approx(fee1 + fee2 + fee3, abs=0.01)
        assert r3.state == TradeState.CLOSED
        assert r3.fill_count == 3

        # VWAP: (50*560 + 30*568 + 20*575) / 100 = (28000+17040+11500)/100 = 565.4
        assert r3.avg_fill_price == pytest.approx(565.4, abs=0.01)


# =====================================================================
# Multiple Fills Slippage Averaging
# =====================================================================


class TestSlippageAveraging:
    def test_weighted_slippage_across_fills(self):
        """Slippage should be value-weighted across partial fills."""
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade(
            execution_id="EXEC-SA", symbol="CIT", side=Side.SELL,
            quantity=100, entry_price=526.0, trigger_price=568.0,
        )

        # Fill 1: 60 @ 566 → slippage = -2 per unit
        ledger.record_fill("EXEC-SA", fill_quantity=60, fill_price=566.0)
        # Fill 2: 40 @ 570 → slippage = +2 per unit
        r = ledger.record_fill("EXEC-SA", fill_quantity=40, fill_price=570.0)

        # Weighted slippage: (60*(-2) + 40*(+2)) / 100 = (-120+80)/100 = -0.4
        assert r.slippage == pytest.approx(-0.4, abs=0.01)


# =====================================================================
# Trade Closure & Summary
# =====================================================================


class TestTradeLifecycle:
    def test_explicit_close_with_exit_price(self):
        """Explicit close_trade overrides avg_fill_price."""
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade(
            execution_id="EXEC-EC", symbol="CIT", side=Side.SELL,
            quantity=50, entry_price=526.0, trigger_price=560.0,
        )
        ledger.record_fill("EXEC-EC", fill_quantity=30, fill_price=558.0)

        r = ledger.close_trade("EXEC-EC", exit_price=562.0)
        assert r is not None
        assert r.state == TradeState.CLOSED
        assert r.exit_price == 562.0
        # gross: (562-526)*30 = 1080
        assert r.gross_pnl == pytest.approx(1080.0, abs=0.1)

    def test_close_nonexistent_trade(self):
        ledger = TradeLedger()
        assert ledger.close_trade("NOPE") is None

    def test_fill_nonexistent_trade(self):
        ledger = TradeLedger()
        assert ledger.record_fill("NOPE", 10, 100.0) is None

    def test_fill_closed_trade(self):
        """Filling a closed trade returns the entry without modification."""
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade(
            execution_id="EXEC-FC", symbol="CIT", side=Side.SELL,
            quantity=10, entry_price=526.0,
        )
        ledger.record_fill("EXEC-FC", fill_quantity=10, fill_price=530.0)
        entry = ledger.get_trade("EXEC-FC")
        assert entry.is_closed

        # Attempt fill after closure
        r = ledger.record_fill("EXEC-FC", fill_quantity=5, fill_price=535.0)
        assert r.filled_quantity == 10  # unchanged
        assert r.fill_count == 1

    def test_holding_duration(self):
        """Closed trades should have a positive holding duration."""
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade(
            execution_id="EXEC-HD", symbol="CIT", side=Side.SELL,
            quantity=10, entry_price=526.0,
        )
        ledger.record_fill("EXEC-HD", fill_quantity=10, fill_price=530.0)
        entry = ledger.get_trade("EXEC-HD")
        assert entry.is_closed
        assert entry.holding_duration_ns > 0
        assert entry.holding_duration_ms > 0
        assert entry.holding_duration_s >= 0

    def test_open_and_closed_trade_lists(self):
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade("E1", "CIT", Side.SELL, 10, 500.0)
        ledger.open_trade("E2", "CIT", Side.SELL, 10, 500.0)

        assert len(ledger.get_open_trades()) == 2
        assert len(ledger.get_closed_trades()) == 0

        ledger.record_fill("E1", 10, 510.0)
        assert len(ledger.get_open_trades()) == 1
        assert len(ledger.get_closed_trades()) == 1


# =====================================================================
# Trade Summary Statistics
# =====================================================================


class TestTradeSummary:
    def test_summary_with_wins_and_losses(self):
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())

        # Winning trade: entry=500, sell=550 → gross=5000
        ledger.open_trade("W1", "CIT", Side.SELL, 100, 500.0)
        ledger.record_fill("W1", 100, 550.0)

        # Losing trade: entry=500, sell=480 → gross=-2000
        ledger.open_trade("L1", "CIT", Side.SELL, 100, 500.0)
        ledger.record_fill("L1", 100, 480.0)

        summary = ledger.get_trade_summary()
        assert summary["total_trades"] == 2
        assert summary["wins"] == 1
        assert summary["losses"] == 1
        assert summary["win_rate_pct"] == 50.0
        assert summary["total_gross_pnl"] == 3000.0  # 5000-2000
        assert summary["total_net_pnl"] == 3000.0

    def test_empty_summary(self):
        ledger = TradeLedger()
        summary = ledger.get_trade_summary()
        assert summary["total_trades"] == 0
        assert summary["win_rate_pct"] == 0.0

    def test_total_realized_pnl(self):
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade("T1", "CIT", Side.SELL, 50, 500.0)
        ledger.record_fill("T1", 50, 520.0)
        ledger.open_trade("T2", "CIT", Side.SELL, 50, 500.0)
        ledger.record_fill("T2", 50, 530.0)

        assert ledger.get_total_realized_pnl() == 2500.0  # 1000+1500
        assert ledger.get_total_fees() == 0.0


# =====================================================================
# Serialization
# =====================================================================


class TestSerialization:
    def test_trade_to_dict(self):
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade(
            execution_id="EXEC-S", symbol="CIT", side=Side.SELL,
            quantity=100, entry_price=526.0, trigger_price=568.0,
            strategy_id="STRAT-X",
        )
        ledger.record_fill("EXEC-S", 100, 566.0)

        entry = ledger.get_trade("EXEC-S")
        d = entry.to_dict()

        assert d["symbol"] == "CIT"
        assert d["side"] == "SELL"
        assert d["total_quantity"] == 100
        assert d["entry_price"] == 526.0
        assert d["avg_fill_price"] == 566.0
        assert d["gross_pnl"] == 4000.0
        assert d["state"] == "CLOSED"
        assert d["fill_count"] == 1
        assert d["strategy_id"] == "STRAT-X"
        assert d["slippage"] == -2.0


# =====================================================================
# Cost Basis & ROI
# =====================================================================


class TestCostBasisAndROI:
    def test_cost_basis(self):
        ledger = TradeLedger(fee_schedule=ZeroFeeSchedule())
        ledger.open_trade("E-CB", "CIT", Side.SELL, 100, 526.0)
        entry = ledger.get_trade("E-CB")
        assert entry.cost_basis == 52600.0

    def test_roi_with_fees(self):
        """ROI should account for fees in the net P&L."""
        sched = NepseFeeSchedule()
        ledger = TradeLedger(fee_schedule=sched)
        ledger.open_trade("E-ROI", "CIT", Side.SELL, 100, 526.0)
        r = ledger.record_fill("E-ROI", 100, 566.0)

        # net_pnl = 4000 - fees
        # roi = net_pnl / (526*100) * 100
        assert r.roi_pct < 7.6046  # Lower than zero-fee case
        assert r.roi_pct > 0
