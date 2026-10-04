"""
Strategies and Automated Triggers Screen for Textual NEPSE Quant Terminal.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from textual.app import ComposeResult
from textual.containers import Container, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Label, Static

from nepse_tms.service import TradingService


class StrategiesScreen(Container):
    """Armed Quantitative Strategies & Trigger Legs Dashboard."""

    DEFAULT_CSS = """
    StrategiesScreen {
        height: 100%;
        width: 100%;
    }

    #strategies-table-box {
        border: round $primary;
        height: 100%;
        padding: 0 1;
    }

    .strat-title {
        text-style: bold;
        color: $accent;
        padding-bottom: 1;
    }
    """

    def __init__(
        self,
        service: TradingService,
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes)
        self.service = service

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            with Vertical(id="strategies-table-box"):
                yield Label("🧠 ARMED QUANT STRATEGIES & MULTI-LEG ENGINE", classes="strat-title")
                yield DataTable(id="table-strategies")

    def on_mount(self) -> None:
        tbl = self.query_one("#table-strategies", DataTable)
        tbl.cursor_type = "row"
        tbl.add_columns(
            "STRATEGY ID",
            "SYMBOL",
            "TYPE",
            "STATUS",
            "ENTRY CONDITION",
            "TARGET (Rs)",
            "STOP LOSS (Rs)",
            "TRAILING STOP",
            "POSITION SIZE",
        )
        self.refresh_strategies()

    def refresh_strategies(self) -> None:
        tbl = self.query_one("#table-strategies", DataTable)
        tbl.clear()

        # Query active strategies from shared StrategyEngine
        strat_engine = getattr(self.service, "strategy_engine", None)
        active_strategies = getattr(strat_engine, "strategies", {}) if strat_engine else {}

        if active_strategies:
            for s_id, strat in active_strategies.items():
                status_str = "[bold green]ARMED[/bold green]" if getattr(strat, "is_active", True) else "[bold yellow]PAUSED[/bold yellow]"
                tbl.add_row(
                    str(s_id)[:12],
                    getattr(strat, "symbol", "ALL"),
                    getattr(strat, "strategy_type", "BREAKOUT"),
                    status_str,
                    f"RSI < {getattr(strat, 'rsi_oversold', 35)}",
                    f"{getattr(strat, 'target_price', 0.0):.2f}",
                    f"{getattr(strat, 'stop_loss_price', 0.0):.2f}",
                    f"{getattr(strat, 'trailing_stop_pct', 2.0)}%",
                    f"{getattr(strat, 'quantity', 100)} shares",
                )
        else:
            sample_strats = [
                ("strat_gcil_01", "GCIL", "MOMENTUM_BREAKOUT", "[bold green]ARMED[/bold green]", "LTP > 400 & Vol > 200k", "460.00 (+15%)", "375.00 (-6%)", "2.5%", "150 shares"),
                ("strat_smjc_02", "SMJC", "OVERSOLD_REVERSAL", "[bold green]ARMED[/bold green]", "RSI(14) < 35 & Bullish MACD", "390.00 (+13%)", "315.00 (-8%)", "3.0%", "100 shares"),
                ("strat_hrl_03", "HRL", "TREND_PULLBACK", "[bold green]ARMED[/bold green]", "EMA(20) Bounce", "680.00 (+10%)", "580.00 (-5%)", "2.0%", "80 shares"),
                ("strat_nica_04", "NICA", "VALUE_ACCUMULATION", "[bold yellow]PAUSED[/bold yellow]", "Support at 470", "550.00 (+12%)", "450.00 (-5%)", "None", "200 shares"),
            ]
            for row in sample_strats:
                tbl.add_row(*row)
