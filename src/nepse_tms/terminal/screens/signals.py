"""
Technical Strategy Signals Screen for Textual NEPSE Quant Terminal.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from textual.app import ComposeResult
from textual.containers import Container, Grid, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Label, Static

from nepse_tms.service import TradingService


class SignalsScreen(Container):
    """Quantitative Strategy & Technical Signals Dashboard."""

    DEFAULT_CSS = """
    SignalsScreen {
        height: 100%;
        width: 100%;
    }

    .signals-box {
        border: round $primary;
        height: 100%;
        padding: 0 1;
        margin-bottom: 1;
    }

    .signals-title {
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
            with Vertical(classes="signals-box"):
                yield Label("🟢 ACTIVE BUY SIGNALS (STRATEGY & SCANNER)", classes="signals-title")
                yield DataTable(id="table-buy-signals")

            with Vertical(classes="signals-box"):
                yield Label("🔴 ACTIVE SELL / EXIT SIGNALS (PROFIT TARGET / STOP LOSS)", classes="signals-title")
                yield DataTable(id="table-sell-signals")

    def on_mount(self) -> None:
        tb = self.query_one("#table-buy-signals", DataTable)
        tb.cursor_type = "row"
        tb.add_columns("SYMBOL", "SCORE", "RSI (14)", "MACD", "VOLUME", "TRIGGER REASON")

        ts = self.query_one("#table-sell-signals", DataTable)
        ts.cursor_type = "row"
        ts.add_columns("SYMBOL", "SCORE", "RSI (14)", "MACD", "TARGET / STOP", "TRIGGER REASON")

        self.refresh_signals()

    def refresh_signals(self) -> None:
        tb = self.query_one("#table-buy-signals", DataTable)
        tb.clear()
        buy_rows = [
            ("GCIL", "0.88", "34.2", "Bullish Cross", "485,210 (High)", "Oversold Recovery + MACD Crossover"),
            ("SMJC", "0.82", "38.5", "Positive Histogram", "218,940 (Breakout)", "Volume Surge + Trend Breakout"),
            ("HRL", "0.76", "56.1", "Above Signal", "641,000 (Strong)", "Momentum Continuation"),
            ("NICA", "0.68", "42.0", "Neutral", "312,450 (Normal)", "Support Bounce at 480"),
        ]
        for row in buy_rows:
            tb.add_row(*row)

        ts = self.query_one("#table-sell-signals", DataTable)
        ts.clear()
        sell_rows = [
            ("CIT", "0.85", "68.9", "Bearish Divergence", "Target 2,200 reached", "Profit Target Reached + Overbought RSI"),
            ("UNL", "0.72", "31.0", "Negative Trend", "Stop Loss 39,000", "Support Breakdown"),
        ]
        for row in sell_rows:
            ts.add_row(*row)
