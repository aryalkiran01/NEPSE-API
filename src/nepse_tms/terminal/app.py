"""
NEPSE Quant Terminal — Main Textual Application.

A full-featured terminal trading workstation and quant dashboard for NEPSE.

ARCHITECTURAL PRINCIPLE:
"ONE TRADING BRAIN. ONE RISK GATE. ONE EXECUTION PATH. MANY INTERFACES."
The Textual TUI connects exclusively through TerminalExecutionGateway -> HotPathExecutionEngine -> RiskEngine.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical
from textual.widgets import Footer, Header, Static, TabbedContent, TabPane

from nepse_tms.models import OrderMode, Side
from nepse_tms.modes.enums import TradingMode
from nepse_tms.service import TradingService
from nepse_tms.terminal.gateway import TerminalExecutionGateway
from nepse_tms.terminal.modals.confirm_dialog import LiveConfirmModalScreen
from nepse_tms.terminal.modals.help_dialog import HelpModalScreen
from nepse_tms.terminal.modals.order_dialog import OrderModalScreen
from nepse_tms.terminal.screens.ai_assistant import AIAssistantScreen
from nepse_tms.terminal.screens.logs import LogsScreen
from nepse_tms.terminal.screens.market import MarketScreen
from nepse_tms.terminal.screens.orders import OrdersScreen
from nepse_tms.terminal.screens.positions import PositionsScreen
from nepse_tms.terminal.screens.risk import RiskScreen
from nepse_tms.terminal.screens.signals import SignalsScreen
from nepse_tms.terminal.screens.strategies import StrategiesScreen
from nepse_tms.terminal.screens.watchlist import WatchlistScreen

logger = logging.getLogger("nepse_tms.terminal.app")


class NepseQuantTerminal(App[None]):
    """Textual Terminal Trading Dashboard for NEPSE Fast Trader."""

    TITLE = "NEPSE QUANT TERMINAL"
    SUB_TITLE = "Institutional Multi-Asset Workstation"

    CSS = """
    Screen {
        background: #0f141c;
        color: #e6edf3;
    }

    #top-status-bar {
        dock: top;
        height: 3;
        background: #161b22;
        border-bottom: heavy #30363d;
        padding: 0 1;
        align: left middle;
    }

    .top-badge {
        margin-right: 2;
        text-style: bold;
    }

    .mode-paper {
        color: #3fb950;
        background: #0e4429;
        padding: 0 1;
    }

    .mode-live {
        color: #f85149;
        background: #490202;
        padding: 0 1;
    }

    TabbedContent {
        height: 1fr;
    }

    ContentSwitcher {
        height: 1fr;
    }

    TabPane {
        height: 1fr;
        padding: 0 1;
    }

    VerticalScroll {
        height: 1fr;
    }

    Footer {
        background: #161b22;
        color: #8b949e;
    }
    """

    BINDINGS = [
        Binding("1", "switch_tab('tab-market')", "1: Market"),
        Binding("2", "switch_tab('tab-watchlist')", "2: Watchlist"),
        Binding("3", "switch_tab('tab-signals')", "3: Signals"),
        Binding("4", "switch_tab('tab-positions')", "4: Positions"),
        Binding("5", "switch_tab('tab-orders')", "5: Orders"),
        Binding("6", "switch_tab('tab-strategies')", "6: Strategies"),
        Binding("7", "switch_tab('tab-risk')", "7: Risk"),
        Binding("8", "switch_tab('tab-ai')", "8: AI Assistant"),
        Binding("9", "switch_tab('tab-logs')", "9: Logs"),
        Binding("b", "buy_order", "B: Buy", show=True),
        Binding("s", "sell_order", "S: Sell", show=True),
        Binding("r", "refresh_all", "R: Refresh", show=True),
        Binding("w", "switch_tab('tab-watchlist')", "W: Watchlist", show=False),
        Binding("p", "switch_tab('tab-positions')", "P: Positions", show=False),
        Binding("h", "show_help", "H: Help", show=True),
        Binding("question_mark", "show_help", "Help", show=False),
        Binding("q", "quit_app", "Q: Quit", show=True),
    ]

    def __init__(
        self,
        service: Optional[TradingService] = None,
        mode: TradingMode = TradingMode.PAPER,
        user_id: str = "terminal_operator",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.service = service or TradingService(mode=mode)
        self.gateway = TerminalExecutionGateway(
            execution_engine=self.service.execution_engine,
            risk_engine=self.service.risk_engine,
            mode=self.service.mode,
            confirmation_manager=getattr(self.service.telegram_bot, "confirmation_manager", None),
            db_writer=self.service.db_writer,
            user_id=user_id,
        )

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)

        mode_badge_cls = "mode-live" if self.service.mode == TradingMode.LIVE else "mode-paper"
        with Horizontal(id="top-status-bar"):
            yield Static(f" [bold]MODE:[/bold] [{self.service.mode.value}] ", classes=f"top-badge {mode_badge_cls}", id="badge-mode")
            yield Static(" [bold cyan]BROKER:[/bold cyan] TMS-49 ", classes="top-badge")
            yield Static(" [bold cyan]KILL SWITCH:[/bold cyan] [bold green]OFF[/bold green] ", classes="top-badge", id="badge-kill-switch")
            yield Static(" [bold cyan]ENGINE:[/bold cyan] [bold green]HOTPATH ARMED[/bold green] ", classes="top-badge", id="badge-engine")
            yield Static(" [bold cyan]LATENCY:[/bold cyan] ~1.2ms ", classes="top-badge")

        with TabbedContent(initial="tab-market", id="main-tabs"):
            with TabPane("1: Market", id="tab-market"):
                yield MarketScreen(service=self.service, id="screen-market")

            with TabPane("2: Watchlist", id="tab-watchlist"):
                yield WatchlistScreen(service=self.service, id="screen-watchlist")

            with TabPane("3: Signals", id="tab-signals"):
                yield SignalsScreen(service=self.service, id="screen-signals")

            with TabPane("4: Positions", id="tab-positions"):
                yield PositionsScreen(service=self.service, id="screen-positions")

            with TabPane("5: Orders", id="tab-orders"):
                yield OrdersScreen(service=self.service, id="screen-orders")

            with TabPane("6: Strategies", id="tab-strategies"):
                yield StrategiesScreen(service=self.service, id="screen-strategies")

            with TabPane("7: Risk", id="tab-risk"):
                yield RiskScreen(service=self.service, id="screen-risk")

            with TabPane("8: AI Assistant", id="tab-ai"):
                yield AIAssistantScreen(service=self.service, id="screen-ai")

            with TabPane("9: Logs", id="tab-logs"):
                yield LogsScreen(service=self.service, gateway=self.gateway, id="screen-logs")

        yield Footer()

    def on_mount(self) -> None:
        self.set_interval(3.0, self.action_refresh_all)
        asyncio.create_task(self.gateway.log_event("SESSION_START", "MOUNTED", {"mode": self.service.mode.value}))

    def action_switch_tab(self, tab_id: str) -> None:
        try:
            self.query_one(TabbedContent).active = tab_id
        except Exception:
            pass

    def action_show_help(self) -> None:
        self.push_screen(HelpModalScreen())

    def action_quit_app(self) -> None:
        self.exit()

    def action_refresh_all(self) -> None:
        """Refresh data on all screens."""
        try:
            self.query_one(MarketScreen).refresh_data()
            self.query_one(WatchlistScreen).refresh_watchlist()
            self.query_one(SignalsScreen).refresh_signals()
            self.query_one(PositionsScreen).refresh_positions()
            self.query_one(OrdersScreen).refresh_orders()
            self.query_one(StrategiesScreen).refresh_strategies()
            self.query_one(RiskScreen).refresh_risk()
            self.query_one(LogsScreen).refresh_logs()
        except Exception:
            pass

    def action_buy_order(self) -> None:
        self._open_order_dialog(Side.BUY)

    def action_sell_order(self) -> None:
        self._open_order_dialog(Side.SELL)

    def _open_order_dialog(self, side: Side) -> None:
        wl_screen = self.query_one(WatchlistScreen)
        init_sym = getattr(wl_screen, "selected_symbol", "GCIL") or "GCIL"

        def on_order_dialog_result(order_spec: Optional[Dict[str, Any]]) -> None:
            if not order_spec:
                return
            asyncio.create_task(self._process_submitted_order(order_spec))

        self.push_screen(
            OrderModalScreen(gateway=self.gateway, side=side, initial_symbol=init_sym, initial_price=412.5),
            on_order_dialog_result,
        )

    async def _process_submitted_order(self, order_spec: Dict[str, Any]) -> None:
        sym = order_spec["symbol"]
        side = order_spec["side"]
        qty = order_spec["quantity"]
        price = order_spec["price"]
        order_mode = order_spec.get("order_mode", OrderMode.NORMAL)

        # Handle LIVE mode confirmation modal requirement
        if self.service.mode == TradingMode.LIVE:
            token = self.gateway.request_live_confirmation(
                symbol=sym, side=side, quantity=qty, price=price, order_mode=order_mode
            )

            def on_confirm_result(confirmed: bool) -> None:
                if not confirmed:
                    self.notify("LIVE order cancelled by operator.", severity="warning")
                    return
                asyncio.create_task(
                    self._dispatch_order_to_gateway(
                        sym=sym,
                        side=side,
                        qty=qty,
                        price=price,
                        order_mode=order_mode,
                        token=token.token_id,
                    )
                )

            self.push_screen(
                LiveConfirmModalScreen(
                    gateway=self.gateway,
                    token=token,
                    symbol=sym,
                    side=side,
                    quantity=qty,
                    price=price,
                    order_mode=order_mode,
                ),
                on_confirm_result,
            )
        else:
            await self._dispatch_order_to_gateway(
                sym=sym, side=side, qty=qty, price=price, order_mode=order_mode, token=None
            )

    async def _dispatch_order_to_gateway(
        self,
        sym: str,
        side: Side,
        qty: int,
        price: float,
        order_mode: OrderMode,
        token: Optional[str],
    ) -> None:
        rec = await self.gateway.submit_order(
            symbol=sym,
            side=side,
            quantity=qty,
            price=price,
            order_mode=order_mode,
            confirmation_token=token,
        )
        self.action_refresh_all()
        if rec.state.name in ("FILLED", "ACCEPTED"):
            self.notify(f"Order {rec.state.name}: {side.value} {qty} {sym} @ Rs. {price}", severity="information")
        else:
            self.notify(f"Order {rec.state.name}: {rec.message}", severity="error")
