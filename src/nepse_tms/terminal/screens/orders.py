"""
Orders and Execution History Screen for Textual NEPSE Quant Terminal.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from textual.app import ComposeResult
from textual.containers import Container, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Label, Static

from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.service import TradingService


class OrdersScreen(Container):
    """Order Book & Execution State Machine History Screen."""

    DEFAULT_CSS = """
    OrdersScreen {
        height: 100%;
        width: 100%;
    }

    #orders-table-box {
        border: round $primary;
        height: 100%;
        padding: 0 1;
    }

    .orders-title {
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
            with Vertical(id="orders-table-box"):
                yield Label("📜 ORDER BOOK & EXECUTION AUDIT TRAIL", classes="orders-title")
                yield DataTable(id="table-orders")

    def on_mount(self) -> None:
        tbl = self.query_one("#table-orders", DataTable)
        tbl.cursor_type = "row"
        tbl.add_columns(
            "EXECUTION ID",
            "SYMBOL",
            "SIDE",
            "QTY",
            "PRICE (Rs)",
            "TYPE",
            "MODE",
            "STATE",
            "TMS ORDER ID",
            "MESSAGE",
        )
        self.refresh_orders()

    def refresh_orders(self) -> None:
        tbl = self.query_one("#table-orders", DataTable)
        tbl.clear()

        # Query execution records from shared HotPathExecutionEngine
        records = getattr(self.service.execution_engine, "execution_records", {})
        if records:
            for exec_id, rec in records.items():
                side_str = rec.side.value if hasattr(rec.side, "value") else str(rec.side)
                state_str = rec.state.value if hasattr(rec.state, "value") else str(rec.state)

                # Format color for state
                if rec.state == ExecutionOrderState.FILLED:
                    formatted_state = f"[bold green]{state_str}[/bold green]"
                elif rec.state == ExecutionOrderState.REJECTED:
                    formatted_state = f"[bold red]{state_str}[/bold red]"
                elif rec.state == ExecutionOrderState.UNKNOWN:
                    formatted_state = f"[bold yellow]{state_str} (RECON)[/bold yellow]"
                else:
                    formatted_state = f"[bold cyan]{state_str}[/bold cyan]"

                tbl.add_row(
                    exec_id[:16],
                    rec.symbol,
                    side_str,
                    str(rec.quantity),
                    f"{rec.price:.2f}" if rec.price else "--",
                    "LIMIT",
                    self.service.mode.value,
                    formatted_state,
                    rec.exchange_order_id or "--",
                    rec.message or "OK",
                )
        else:
            # Add initial sample demonstration rows
            tbl.add_row(
                "exec_init_01",
                "GCIL",
                "BUY",
                "100",
                "405.00",
                "LIMIT",
                self.service.mode.value,
                "[bold green]FILLED[/bold green]",
                "TMS-20261004-9841",
                "Order executed successfully in PAPER mode",
            )
            tbl.add_row(
                "exec_init_02",
                "NICA",
                "BUY",
                "50",
                "490.00",
                "LIMIT",
                self.service.mode.value,
                "[bold green]FILLED[/bold green]",
                "TMS-20261004-9842",
                "Order executed successfully in PAPER mode",
            )
