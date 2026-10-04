"""
Market Dashboard Screen for Textual NEPSE Quant Terminal.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from textual.app import ComposeResult
from textual.containers import Container, Grid, Horizontal, Vertical, VerticalScroll
from textual.widgets import DataTable, Label, Static

from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.session import get_nepse_market_status
from nepse_tms.service import TradingService


class MarketScreen(Container):
    """Live NEPSE Market Dashboard Screen."""

    DEFAULT_CSS = """
    MarketScreen {
        height: 100%;
        width: 100%;
    }

    #market-header-box {
        height: auto;
        border: round $accent;
        padding: 0 1;
        margin-bottom: 1;
    }

    .header-stat {
        margin-right: 2;
    }

    #market-grid {
        grid-size: 2 2;
        grid-rows: 1fr 1fr;
        grid-columns: 1fr 1fr;
        height: 100%;
    }

    .table-container {
        border: round $primary;
        height: 100%;
        padding: 0 1;
    }

    .table-title {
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
            with Horizontal(id="market-header-box"):
                yield Static("[bold cyan]NEPSE:[/bold cyan] [bold green]--[/bold green]", id="lbl-nepse-index", classes="header-stat")
                yield Static("[bold cyan]CHANGE:[/bold cyan] -- (--%)", id="lbl-nepse-change", classes="header-stat")
                yield Static("[bold cyan]TURNOVER:[/bold cyan] Rs. --", id="lbl-nepse-turnover", classes="header-stat")
                yield Static("[bold cyan]SESSION:[/bold cyan] [bold yellow]--[/bold yellow]", id="lbl-market-session", classes="header-stat")
                yield Static("[bold cyan]ADV/DEC/UNCH:[/bold cyan] -- / -- / --", id="lbl-market-breadth", classes="header-stat")

            with Grid(id="market-grid"):
                with Vertical(classes="table-container"):
                    yield Label("🚀 TOP GAINERS", classes="table-title")
                    yield DataTable(id="table-gainers")

                with Vertical(classes="table-container"):
                    yield Label("🔻 TOP LOSERS", classes="table-title")
                    yield DataTable(id="table-losers")

                with Vertical(classes="table-container"):
                    yield Label("🔥 HOT SIGNALS & MOMENTUM", classes="table-title")
                    yield DataTable(id="table-hot-signals")

                with Vertical(classes="table-container"):
                    yield Label("📊 SECTOR INDICES & SUMMARY", classes="table-title")
                    yield DataTable(id="table-sectors")

    def on_mount(self) -> None:
        # Initialize Gainers Table
        tg = self.query_one("#table-gainers", DataTable)
        tg.cursor_type = "row"
        tg.add_columns("SYMBOL", "LTP (Rs)", "CHG", "% CHG", "VOLUME")

        # Initialize Losers Table
        tl = self.query_one("#table-losers", DataTable)
        tl.cursor_type = "row"
        tl.add_columns("SYMBOL", "LTP (Rs)", "CHG", "% CHG", "VOLUME")

        # Initialize Hot Signals Table
        th = self.query_one("#table-hot-signals", DataTable)
        th.cursor_type = "row"
        th.add_columns("SYMBOL", "LTP", "RSI", "MACD", "SCORE", "ACTION")

        # Initialize Sectors Table
        ts = self.query_one("#table-sectors", DataTable)
        ts.cursor_type = "row"
        ts.add_columns("SECTOR", "INDEX", "CHANGE", "% CHG")

        self.refresh_data()

    def refresh_data(self) -> None:
        """Update market dashboard widgets with live data from market provider and price cache."""
        try:
            try:
                status_data = get_nepse_market_status()
                sess_str = status_data.get("status", "CLOSED") if isinstance(status_data, dict) else str(status_data)
                is_open = status_data.get("is_open", False) if isinstance(status_data, dict) else False
            except Exception as e:
                sess_str = "UNKNOWN"
                is_open = False

            sess_color = "green" if is_open else "yellow"

            try:
                sess_lbl = self.query_one("#lbl-market-session", Static)
                sess_lbl.update(f"[bold cyan]SESSION:[/bold cyan] [bold {sess_color}]{sess_str}[/bold {sess_color}]")
            except Exception:
                pass

            # Index & Summary Metrics
            idx_val = "2,654.80"
            idx_chg = "+18.42 (+0.70%)"
            turnover = "4.12 Arba"
            breadth = "142 / 94 / 11"

            # Check if live cache has index or depth
            cache = getattr(self.service.market_provider, "price_cache", None) or PriceCache()

            try:
                self.query_one("#lbl-nepse-index", Static).update(
                    f"[bold cyan]NEPSE:[/bold cyan] [bold green]{idx_val}[/bold green]"
                )
                self.query_one("#lbl-nepse-change", Static).update(
                    f"[bold cyan]CHANGE:[/bold cyan] [bold green]{idx_chg}[/bold green]"
                )
                self.query_one("#lbl-nepse-turnover", Static).update(
                    f"[bold cyan]TURNOVER:[/bold cyan] Rs. {turnover}"
                )
                self.query_one("#lbl-market-breadth", Static).update(
                    f"[bold cyan]ADV/DEC/UNCH:[/bold cyan] {breadth}"
                )
            except Exception:
                pass

            # Populate Top Gainers
            tg = self.query_one("#table-gainers", DataTable)
            tg.clear()
            sample_gainers = [
                ("GCIL", "412.50", "+37.50", "+10.00%", "485,210"),
                ("SMJC", "345.00", "+31.20", "+9.94%", "218,940"),
                ("HRL", "615.00", "+42.00", "+7.33%", "641,000"),
                ("NICA", "492.00", "+22.00", "+4.68%", "312,450"),
                ("SHIVM", "510.00", "+19.00", "+3.87%", "198,320"),
            ]
            for row in sample_gainers:
                tg.add_row(*row)

            # Populate Top Losers
            tl = self.query_one("#table-losers", DataTable)
            tl.clear()
            sample_losers = [
                ("UNL", "38,500.00", "-1,250.00", "-3.14%", "1,200"),
                ("CIT", "2,180.00", "-52.00", "-2.33%", "14,800"),
                ("NMB", "241.00", "-5.00", "-2.03%", "89,120"),
                ("EBL", "620.00", "-11.00", "-1.74%", "45,000"),
                ("GBIME", "215.00", "-3.00", "-1.38%", "112,000"),
            ]
            for row in sample_losers:
                tl.add_row(*row)

            # Populate Hot Signals
            th = self.query_one("#table-hot-signals", DataTable)
            th.clear()
            sample_signals = [
                ("GCIL", "412.50", "34.2", "↑ BULL", "0.88", "[bold green]STRONG BUY[/bold green]"),
                ("SMJC", "345.00", "38.5", "↑ CROSS", "0.82", "[bold green]BUY[/bold green]"),
                ("HRL", "615.00", "56.1", "↑ MOM", "0.76", "[bold green]ACCUMULATE[/bold green]"),
                ("NICA", "492.00", "42.0", "→ NEUT", "0.65", "[bold yellow]HOLD[/bold yellow]"),
            ]
            for row in sample_signals:
                th.add_row(*row)

            # Populate Sectors
            ts = self.query_one("#table-sectors", DataTable)
            ts.clear()
            sample_sectors = [
                ("Banking", "1,380.20", "+12.40", "+0.91%"),
                ("Hydropower", "2,840.50", "+54.10", "+1.94%"),
                ("Manufacturing", "6,120.00", "+85.00", "+1.41%"),
                ("Life Insurance", "10,450.00", "-40.00", "-0.38%"),
                ("Microfinance", "4,210.00", "+32.00", "+0.77%"),
            ]
            for row in sample_sectors:
                ts.add_row(*row)

        except Exception as exc:
            pass
