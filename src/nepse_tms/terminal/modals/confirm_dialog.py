"""
Single-Use Token Confirmation Dialog for LIVE Terminal Trading.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Optional

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static

from nepse_tms.models import OrderMode, Side
from nepse_tms.telegram.security import ConfirmationToken
from nepse_tms.terminal.gateway import TerminalExecutionGateway


class LiveConfirmModalScreen(ModalScreen[bool]):
    """
    Mandatory safety confirmation screen for LIVE orders.
    Requires explicit confirmation before sending to HotPathExecutionEngine.
    """

    DEFAULT_CSS = """
    LiveConfirmModalScreen {
        align: center middle;
    }

    #confirm-dialog {
        width: 70;
        height: auto;
        border: thick $error;
        background: $surface;
        padding: 1 2;
    }

    #confirm-title {
        text-align: center;
        text-style: bold;
        color: $error;
        padding-bottom: 1;
        width: 100%;
    }

    #order-details-box {
        border: round $warning;
        padding: 1;
        margin-bottom: 1;
    }

    .detail-line {
        color: $text;
    }

    #timer-label {
        text-align: center;
        color: $warning;
        text-style: italic;
        margin-bottom: 1;
    }

    #confirm-input-row {
        height: 3;
        margin-bottom: 1;
    }

    #confirm-input-label {
        width: 24;
        padding-top: 1;
        text-style: bold;
    }

    #confirm-input {
        width: 40;
    }

    #confirm-status-label {
        width: 100%;
        text-align: center;
        color: $error;
        height: 2;
    }

    #confirm-button-bar {
        align: center middle;
        margin-top: 1;
        height: 3;
    }

    #confirm-button-bar Button {
        margin: 0 1;
    }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
    ]

    def __init__(
        self,
        gateway: TerminalExecutionGateway,
        token: ConfirmationToken,
        symbol: str,
        side: Side,
        quantity: int,
        price: float,
        order_mode: OrderMode = OrderMode.NORMAL,
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes)
        self.gateway = gateway
        self.token = token
        self.symbol = symbol
        self.side = side
        self.quantity = quantity
        self.price = price
        self.order_mode = order_mode
        self._timer_active = True

    def compose(self) -> ComposeResult:
        total_value = self.quantity * self.price
        side_badge = "🔴 SELL" if self.side == Side.SELL else "🟢 BUY"

        with Vertical(id="confirm-dialog"):
            yield Label("⚠️ WARNING: LIVE ORDER EXECUTION CONFIRMATION ⚠️", id="confirm-title")

            with Vertical(id="order-details-box"):
                yield Static(f"Action:       {side_badge} {self.symbol}", classes="detail-line")
                yield Static(f"Quantity:     {self.quantity} shares", classes="detail-line")
                yield Static(f"Limit Price:  Rs. {self.price:,.2f}", classes="detail-line")
                yield Static(f"Total Value:  Rs. {total_value:,.2f}", classes="detail-line")
                yield Static(f"Order Type:   {self.order_mode.value}", classes="detail-line")
                yield Static(f"Token ID:     {self.token.token_id[:12]}...", classes="detail-line")
                yield Static(f"Risk Check:   PASSED ✅", classes="detail-line")

            yield Label("Expires in 60 seconds", id="timer-label")

            with Horizontal(id="confirm-input-row"):
                yield Label("Type CONFIRM to execute:", id="confirm-input-label")
                yield Input(
                    placeholder="Type CONFIRM",
                    id="confirm-input",
                )

            yield Label("", id="confirm-status-label")

            with Horizontal(id="confirm-button-bar"):
                yield Button("Execute LIVE Order", variant="error", id="btn-execute-live")
                yield Button("Abort", variant="default", id="btn-abort-live")

    def on_mount(self) -> None:
        self.query_one("#confirm-input", Input).focus()
        self.set_interval(1.0, self._update_countdown)

    def _update_countdown(self) -> None:
        if not self._timer_active:
            return
        remaining = int((self.token.created_at_sec + self.token.ttl_sec) - time.time())
        timer_lbl = self.query_one("#timer-label", Label)
        if remaining <= 0:
            self._timer_active = False
            timer_lbl.update("[red]Token EXPIRED. Order aborted.[/red]")
            self.query_one("#btn-execute-live", Button).disabled = True
            self.dismiss(False)
        else:
            timer_lbl.update(f"Token expires in [bold yellow]{remaining}[/bold yellow] seconds")

    def action_cancel(self) -> None:
        self._timer_active = False
        self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-abort-live":
            self.action_cancel()
        elif event.button.id == "btn-execute-live":
            self._process_confirm()

    def _process_confirm(self) -> None:
        inp = self.query_one("#confirm-input", Input).value.strip()
        status_lbl = self.query_one("#confirm-status-label", Label)
        if inp != "CONFIRM":
            status_lbl.update("[red]Please type exactly 'CONFIRM' to execute[/red]")
            return
        self._timer_active = False
        self.dismiss(True)
