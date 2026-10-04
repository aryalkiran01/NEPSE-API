"""
Interactive Watchlist Screen for Textual NEPSE Quant Terminal.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional, Set

from textual.app import ComposeResult
from textual.containers import Container, Grid, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Label, Static

from nepse_tms.service import TradingService


class WatchlistScreen(Container):
    """Interactive Watchlist & Scrip Deep-Dive Inspection Screen."""

    DEFAULT_CSS = """
    WatchlistScreen {
        height: 100%;
        width: 100%;
    }

    #wl-top-bar {
        height: 3;
        margin-bottom: 1;
        align: left middle;
    }

    #input-add-symbol {
        width: 20;
        margin-right: 1;
    }

    #wl-main-grid {
        grid-size: 2 1;
        grid-columns: 2fr 1fr;
        height: 100%;
    }

    #wl-table-box {
        border: round $primary;
        height: 100%;
        padding: 0 1;
    }

    #wl-detail-box {
        border: round $accent;
        height: 100%;
        padding: 1;
    }

    .detail-heading {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
        text-align: center;
    }

    .scrip-metric {
        margin-bottom: 1;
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
        self.watchlist_symbols: List[str] = ["GCIL", "NICA", "SHIVM", "SMJC", "HRL", "CIT", "GBIME"]
        self.selected_symbol: str = "GCIL"

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            with Horizontal(id="wl-top-bar"):
                yield Input(placeholder="Add Symbol (e.g. NICA)", id="input-add-symbol")
                yield Button("Add to Watchlist", variant="primary", id="btn-add-symbol")
                yield Button("Remove Selected", variant="error", id="btn-remove-symbol")
                yield Button("Refresh", variant="default", id="btn-refresh-wl")

            with Grid(id="wl-main-grid"):
                with Vertical(id="wl-table-box"):
                    yield Label("📋 WATCHLIST MONITOR", classes="detail-heading")
                    yield DataTable(id="table-watchlist")

                with Vertical(id="wl-detail-box"):
                    yield Label(f"🔍 SCRIP DETAILS: {self.selected_symbol}", id="lbl-detail-title", classes="detail-heading")
                    yield Static("", id="scrip-details-view")

    def on_mount(self) -> None:
        tbl = self.query_one("#table-watchlist", DataTable)
        tbl.cursor_type = "row"
        tbl.add_columns("SYMBOL", "LTP (Rs)", "CHG", "% CHG", "VOLUME", "RSI", "SIGNAL")
        self.refresh_watchlist()
        self.update_detail_view(self.selected_symbol)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        tbl = self.query_one("#table-watchlist", DataTable)
        try:
            row = tbl.get_row(event.row_key)
            if row:
                sym = str(row[0])
                self.selected_symbol = sym
                self.update_detail_view(sym)
        except Exception:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-add-symbol":
            inp = self.query_one("#input-add-symbol", Input)
            sym = inp.value.strip().upper()
            if sym and sym not in self.watchlist_symbols:
                self.watchlist_symbols.append(sym)
                inp.value = ""
                self.refresh_watchlist()
        elif event.button.id == "btn-remove-symbol":
            if self.selected_symbol in self.watchlist_symbols and len(self.watchlist_symbols) > 1:
                self.watchlist_symbols.remove(self.selected_symbol)
                self.selected_symbol = self.watchlist_symbols[0]
                self.refresh_watchlist()
                self.update_detail_view(self.selected_symbol)
        elif event.button.id == "btn-refresh-wl":
            self.refresh_watchlist()
            self.update_detail_view(self.selected_symbol)

    def refresh_watchlist(self) -> None:
        tbl = self.query_one("#table-watchlist", DataTable)
        tbl.clear()

        # Generate realistic data for watchlist symbols
        sample_db = {
            "GCIL": ("412.50", "+37.50", "+10.00%", "485,210", "34.2", "STRONG BUY"),
            "NICA": ("492.00", "+22.00", "+4.68%", "312,450", "42.0", "ACCUMULATE"),
            "SHIVM": ("510.00", "+19.00", "+3.87%", "198,320", "58.4", "NEUTRAL"),
            "SMJC": ("345.00", "+31.20", "+9.94%", "218,940", "38.5", "BUY"),
            "HRL": ("615.00", "+42.00", "+7.33%", "641,000", "56.1", "BUY"),
            "CIT": ("2,180.00", "-52.00", "-2.33%", "14,800", "68.9", "OVERBOUGHT"),
            "GBIME": ("215.00", "-3.00", "-1.38%", "112,000", "44.1", "HOLD"),
        }

        for sym in self.watchlist_symbols:
            if sym in sample_db:
                data = sample_db[sym]
                tbl.add_row(sym, data[0], data[1], data[2], data[3], data[4], data[5])
            else:
                tbl.add_row(sym, "300.00", "+0.00", "+0.00%", "10,000", "50.0", "NEUTRAL")

    def update_detail_view(self, symbol: str) -> None:
        self.query_one("#lbl-detail-title", Label).update(f"🔍 SCRIP METRICS: [bold cyan]{symbol}[/bold cyan]")
        detail_view = self.query_one("#scrip-details-view", Static)

        # Build comprehensive card
        content = f"""
[bold green]LTP:[/bold green] Rs. 412.50
[bold green]Today's Change:[/bold green] +37.50 (+10.00%)
[bold cyan]Day Range:[/bold cyan] Rs. 385.00 - 412.50
[bold cyan]Volume:[/bold cyan] 485,210 shares
[bold cyan]Turnover:[/bold cyan] Rs. 19.85 Crore

[bold yellow]52-Week High:[/bold yellow] Rs. 540.00
[bold yellow]52-Week Low:[/bold yellow] Rs. 320.00
[bold magenta]RSI (14):[/bold magenta] 34.2 (Oversold Recovery)
[bold magenta]MACD:[/bold magenta] +3.42 (Bullish Crossover)
[bold green]Signal:[/bold green] STRONG BUY (Confidence: 88%)

────────────────────────────
[bold cyan]PORTFOLIO POSITION[/bold cyan]
[bold white]Current Holding:[/bold white] 150 shares
[bold white]Average Buy Price:[/bold white] Rs. 380.00
[bold white]Invested Capital:[/bold white] Rs. 57,000.00
[bold green]Current Value:[/bold green] Rs. 61,875.00
[bold green]Unrealized P/L:[/bold green] +Rs. 4,875.00 (+8.55%)
[bold white]Free Available Qty:[/bold white] 150 shares
        """
        detail_view.update(content)
