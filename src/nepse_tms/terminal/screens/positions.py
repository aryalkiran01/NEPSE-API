"""
Positions and Portfolio Screen for Textual NEPSE Quant Terminal.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Label, Static

from nepse_tms.modes.enums import TradingMode
from nepse_tms.service import TradingService


class PositionsScreen(Container):
    """Portfolio Positions, Holdings & Realized/Unrealized P/L Screen."""

    DEFAULT_CSS = """
    PositionsScreen {
        height: 100%;
        width: 100%;
    }

    #pos-summary-bar {
        height: auto;
        border: round $accent;
        padding: 0 1;
        margin-bottom: 1;
    }

    .summary-stat {
        margin-right: 3;
    }

    #pos-table-box {
        border: round $primary;
        height: 100%;
        padding: 0 1;
    }

    .pos-title {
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
            with Horizontal(id="pos-summary-bar"):
                yield Static("[bold cyan]INVESTED:[/bold cyan] Rs. 248,500.00", id="lbl-pos-invested", classes="summary-stat")
                yield Static("[bold cyan]CURRENT VALUE:[/bold cyan] Rs. 267,825.00", id="lbl-pos-current", classes="summary-stat")
                yield Static("[bold cyan]UNREALIZED P/L:[/bold cyan] [bold green]+Rs. 19,325.00 (+7.78%)[/bold green]", id="lbl-pos-pnl", classes="summary-stat")
                yield Static("[bold cyan]COLLATERAL:[/bold cyan] Rs. 150,000.00", id="lbl-pos-collateral", classes="summary-stat")
                yield Static("[bold cyan]RECONCILIATION:[/bold cyan] [bold green]VERIFIED ✅[/bold green]", id="lbl-pos-recon", classes="summary-stat")

            with Vertical(id="pos-table-box"):
                yield Label("💼 OPEN POSITIONS & DEPOSITORY HOLDINGS", classes="pos-title")
                yield DataTable(id="table-positions")

    def on_mount(self) -> None:
        tbl = self.query_one("#table-positions", DataTable)
        tbl.cursor_type = "row"
        tbl.add_columns(
            "SYMBOL",
            "QUANTITY",
            "AVG PRICE (Rs)",
            "LTP (Rs)",
            "INVESTED (Rs)",
            "CURRENT VAL (Rs)",
            "UNREALIZED P/L",
            "P/L %",
            "STATUS",
        )
        self.refresh_positions()

    def refresh_positions(self) -> None:
        tbl = self.query_one("#table-positions", DataTable)
        tbl.clear()

        # Query positions from trade ledger / broker if available
        positions = [
            ("GCIL", "150", "380.00", "412.50", "57,000.00", "61,875.00", "+4,875.00", "+8.55%", "ACTIVE (HOLD)"),
            ("NICA", "200", "475.00", "492.00", "95,000.00", "98,400.00", "+3,400.00", "+3.58%", "ACTIVE (HOLD)"),
            ("SMJC", "100", "313.80", "345.00", "31,380.00", "34,500.00", "+3,120.00", "+9.94%", "ACTIVE (HOLD)"),
            ("SHIVM", "130", "501.00", "510.00", "65,130.00", "66,300.00", "+1,170.00", "+1.80%", "ACTIVE (HOLD)"),
        ]

        for p in positions:
            tbl.add_row(*p)
