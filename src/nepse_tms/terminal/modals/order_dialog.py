"""
Interactive Buy / Sell Order Modal Dialog for Textual TUI.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, Optional

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, RadioButton, RadioSet, Static

from nepse_tms.models import OrderMode, Side
from nepse_tms.modes.enums import TradingMode
from nepse_tms.terminal.gateway import TerminalExecutionGateway


class OrderModalScreen(ModalScreen[Optional[Dict[str, Any]]]):
    """Modal dialog for creating and validating BUY / SELL orders."""

    DEFAULT_CSS = """
    OrderModalScreen {
        align: center middle;
    }

    #order-dialog {
        width: 64;
        height: auto;
        border: thick $accent;
        background: $surface;
        padding: 1 2;
    }

    #order-title {
        text-align: center;
        text-style: bold;
        padding-bottom: 1;
        width: 100%;
    }

    .buy-title {
        color: $success;
    }

    .sell-title {
        color: $error;
    }

    .form-row {
        height: 3;
        margin-bottom: 1;
    }

    .form-label {
        width: 16;
        padding-top: 1;
        text-style: bold;
    }

    .form-input {
        width: 40;
    }

    #status-label {
        width: 100%;
        text-align: center;
        color: $warning;
        margin-top: 1;
        height: 2;
    }

    #button-bar {
        align: center middle;
        margin-top: 1;
        height: 3;
    }

    #button-bar Button {
        margin: 0 1;
    }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("enter", "submit", "Submit"),
    ]

    def __init__(
        self,
        gateway: TerminalExecutionGateway,
        side: Side = Side.BUY,
        initial_symbol: str = "",
        initial_price: Optional[float] = None,
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes)
        self.gateway = gateway
        self.side = side
        self.initial_symbol = initial_symbol
        self.initial_price = initial_price

    def compose(self) -> ComposeResult:
        title_cls = "buy-title" if self.side == Side.BUY else "sell-title"
        title_text = f"⚡ SUBMIT {self.side.value} ORDER ({self.gateway.mode.value} MODE)"

        with Vertical(id="order-dialog"):
            yield Label(title_text, id="order-title", classes=title_cls)

            with Horizontal(classes="form-row"):
                yield Label("Symbol:", classes="form-label")
                yield Input(
                    value=self.initial_symbol,
                    placeholder="e.g. GCIL, NICA, SHIVM",
                    id="input-symbol",
                    classes="form-input",
                )

            with Horizontal(classes="form-row"):
                yield Label("Quantity:", classes="form-label")
                yield Input(
                    value="10",
                    placeholder="Shares (min 10)",
                    id="input-quantity",
                    classes="form-input",
                )

            with Horizontal(classes="form-row"):
                yield Label("Limit Price (Rs):", classes="form-label")
                yield Input(
                    value=f"{self.initial_price:.1f}" if self.initial_price else "",
                    placeholder="Limit Price",
                    id="input-price",
                    classes="form-input",
                )

            with Horizontal(classes="form-row"):
                yield Label("Session / Type:", classes="form-label")
                with RadioSet(id="order-mode-radios"):
                    yield RadioButton("NORMAL (Continuous)", value=True, id="mode-normal")
                    yield RadioButton("AMO (After Market)", value=False, id="mode-amo")

            yield Label("", id="status-label")

            with Horizontal(id="button-bar"):
                yield Button("Proceed", variant="primary", id="btn-submit")
                yield Button("Cancel", variant="default", id="btn-cancel")

    def on_mount(self) -> None:
        self.query_one("#input-symbol", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-cancel":
            self.dismiss(None)
        elif event.button.id == "btn-submit":
            self.action_submit()

    def action_submit(self) -> None:
        sym = self.query_one("#input-symbol", Input).value.strip().upper()
        qty_str = self.query_one("#input-quantity", Input).value.strip()
        price_str = self.query_one("#input-price", Input).value.strip()
        is_normal = self.query_one("#mode-normal", RadioButton).value

        status_lbl = self.query_one("#status-label", Label)

        if not sym:
            status_lbl.update("[red]Error: Symbol is required[/red]")
            return

        try:
            qty = int(qty_str)
            if qty <= 0:
                raise ValueError()
        except ValueError:
            status_lbl.update("[red]Error: Quantity must be a positive integer[/red]")
            return

        try:
            price = float(price_str)
            if price <= 0:
                raise ValueError()
        except ValueError:
            status_lbl.update("[red]Error: Price must be a positive number[/red]")
            return

        order_mode = OrderMode.NORMAL if is_normal else OrderMode.AMO

        # Run preflight risk check async
        asyncio.create_task(self._validate_and_proceed(sym, qty, price, order_mode))

    async def _validate_and_proceed(self, sym: str, qty: int, price: float, order_mode: OrderMode) -> None:
        status_lbl = self.query_one("#status-label", Label)
        status_lbl.update("[yellow]Running RiskEngine pre-flight check...[/yellow]")

        passed, msg, details = await self.gateway.validate_preflight(
            symbol=sym, side=self.side, quantity=qty, price=price, order_mode=order_mode
        )

        if not passed:
            status_lbl.update(f"[red]{msg}[/red]")
            return

        self.dismiss(
            {
                "symbol": sym,
                "side": self.side,
                "quantity": qty,
                "price": price,
                "order_mode": order_mode,
                "preflight_details": details,
            }
        )
