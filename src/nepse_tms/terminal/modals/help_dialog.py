"""
Help & Keyboard Shortcuts Modal Dialog for Textual TUI.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Static


class HelpModalScreen(ModalScreen[None]):
    """Modal showing all keyboard shortcuts and terminal features."""

    DEFAULT_CSS = """
    HelpModalScreen {
        align: center middle;
    }

    #help-dialog {
        width: 72;
        height: auto;
        border: thick $accent;
        background: $surface;
        padding: 1 2;
    }

    #help-title {
        text-align: center;
        text-style: bold;
        color: $accent;
        padding-bottom: 1;
        width: 100%;
    }

    #help-content {
        height: auto;
        margin-bottom: 1;
    }

    #help-btn-box {
        align: center middle;
        height: 3;
    }
    """

    BINDINGS = [
        Binding("escape", "dismiss_modal", "Close"),
        Binding("q", "dismiss_modal", "Close"),
        Binding("enter", "dismiss_modal", "Close"),
    ]

    def compose(self) -> ComposeResult:
        help_text = """
[bold yellow]NAVIGATION / TABS[/bold yellow]
  [bold cyan]1[/bold cyan] : Market Dashboard (Index, Gainers, Losers, Turnover)
  [bold cyan]2[/bold cyan] : Watchlist (Interactive Scrip Metrics & Monitor)
  [bold cyan]3[/bold cyan] : Technical Signals (Scanner & Strategy Opportunities)
  [bold cyan]4[/bold cyan] : Positions & Portfolio (Holdings, P/L, Reconciled State)
  [bold cyan]5[/bold cyan] : Order Book (Execution History & TMS Status)
  [bold cyan]6[/bold cyan] : Strategy Monitor (Automated Strategy Triggers & Legs)
  [bold cyan]7[/bold cyan] : Risk Dashboard (Circuit Breaker, Kill Switch, Daily Limits)
  [bold cyan]8[/bold cyan] : AI Terminal Assistant (Advisory Analysis & Insights)
  [bold cyan]9[/bold cyan] : Structured Audit Logs (source=terminal, Redacted Secrets)

[bold yellow]TRADING COMMANDS[/bold yellow]
  [bold green]B[/bold green] : Open BUY Order Dialog
  [bold red]S[/bold red] : Open SELL Order Dialog
  [bold cyan]R[/bold cyan] : Force Immediate Refresh of Market & Portfolio
  [bold cyan]W[/bold cyan] : Focus / Switch to Watchlist
  [bold cyan]P[/bold cyan] : Focus / Switch to Positions
  [bold cyan]H[/bold cyan] / [bold cyan]?[/bold cyan] : Toggle this Help Screen
  [bold cyan]Q[/bold cyan] : Quit Terminal

[bold yellow]SAFETY GUARANTEES[/bold yellow]
  • Terminal orders dispatch exclusively through shared [bold]HotPathExecutionEngine[/bold].
  • [bold]RiskEngine[/bold] and idempotency locks apply uniformly across Telegram and Terminal.
  • LIVE trades require single-use token confirmation and fresh TMS holdings verification.
        """
        with Vertical(id="help-dialog"):
            yield Label("📖 NEPSE QUANT TERMINAL — SHORTCUTS & USER GUIDE", id="help-title")
            yield Static(help_text, id="help-content")
            with Vertical(id="help-btn-box"):
                yield Button("Close (Esc)", variant="primary", id="btn-close-help")

    def action_dismiss_modal(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-close-help":
            self.dismiss(None)
