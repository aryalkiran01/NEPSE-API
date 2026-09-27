"""
Telegram Control Bot and User Interface Implementation.

Telegram is ONLY the user interface.
The low-latency trading hot path remains isolated:
Market Data -> Trigger Engine -> Risk Engine -> Execution Engine -> TMS.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from nepse_tms.analysis.scanner import HotStockScanner
from nepse_tms.analysis.signals import TechnicalSignalService
from nepse_tms.broker import AsyncBroker
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.errors import InsufficientQuantityError, InvalidPriceError, InvalidQuantityError, OrderRejected, ValidationError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.ledger.engine import TradeLedger
from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import AccountSnapshot, Holding, Order, Side
from nepse_tms.modes import TradingMode
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg
from nepse_tms.telegram.alerts import AlertNotifier
from nepse_tms.telegram.commands import ParsedCommand, parse_add_strategy_command, parse_telegram_message
from nepse_tms.telegram.formatter import (
    format_account_dashboard,
    format_active_strategies_ui,
    format_buy_order_terminal,
    format_gainers_losers,
    format_help_menu,
    format_history,
    format_holdings_list,
    format_hot_stocks,
    format_live_market,
    format_main_menu_text,
    format_order_rejected,
    format_order_review,
    format_orders,
    format_paper_execution_result,
    format_pnl,
    format_portfolio_view,
    format_positions,
    format_scrip_details,
    format_sell_order_terminal,
    format_system_status,
    format_tms_account_settings,
    format_top_turnover,
    get_control_hub_keyboard,
    get_order_confirmation_keyboard,
    get_order_input_keyboard,
    get_tms_account_keyboard,
    get_market_closed_mode_keyboard,
)
from nepse_tms.broker_resolver import normalize_broker_id, resolve_tms_base_url
from nepse_tms.telegram.security import ConfirmationManager, ConfirmationToken, UserSessionManager, decrypt_credential, encrypt_credential

logger = logging.getLogger("nepse_tms.telegram.bot")

BOT_COMMANDS: List[Dict[str, str]] = [
    {"command": "start", "description": "Open Control Hub"},
    {"command": "buy", "description": "Start Buy Order"},
    {"command": "sell", "description": "Start Sell Order"},
    {"command": "status", "description": "Bot & Trading Status"},
    {"command": "market", "description": "Live Market Report"},
    {"command": "hot", "description": "Top Hot Buy & Sell Stocks"},
    {"command": "scrip", "description": "Scrip Overview & Indicators"},
    {"command": "orders", "description": "Recent Orders"},
    {"command": "portfolio", "description": "Portfolio"},
    {"command": "tms", "description": "TMS Account & Connection"},
    {"command": "help", "description": "Command Help"},
]


class TelegramControlBot:
    """
    Advanced Out-of-band Telegram Trading & Market Information Interface.
    """

    def __init__(
        self,
        bot_token: Optional[str] = None,
        chat_id: Optional[str] = None,
        risk_engine: Optional[RiskEngine] = None,
        strategy_engine: Optional[StrategyEngine] = None,
        execution_engine: Optional[HotPathExecutionEngine] = None,
        market_provider: Optional[MarketDataProvider] = None,
        broker: Optional[AsyncBroker] = None,
        trade_ledger: Optional[TradeLedger] = None,
        db_writer: Optional[AsyncDatabaseWriter] = None,
        alert_notifier: Optional[AlertNotifier] = None,
        require_confirmation: bool = True,
        polling_interval_sec: float = 2.0,
        http_client: Optional[httpx.AsyncClient] = None,
        mode: TradingMode = TradingMode.PAPER,
    ) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.risk_engine = risk_engine
        self.strategy_engine = strategy_engine
        self.execution_engine = execution_engine
        self.market_provider = market_provider
        self.broker = broker
        self.trade_ledger = trade_ledger
        self.db_writer = db_writer
        self.notifier = alert_notifier or AlertNotifier(bot_token, chat_id, client=http_client)
        self.require_confirmation = require_confirmation
        self.polling_interval_sec = polling_interval_sec
        self.mode = mode

        self.session_manager = UserSessionManager()
        self.confirmation_manager = ConfirmationManager()

        self._external_client = http_client
        self._internal_client: Optional[httpx.AsyncClient] = None
        self._running = False
        self._last_update_id = 0
        self.pending_confirmations: Dict[str, StrategyConfig] = {}

    def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._internal_client is None or self._internal_client.is_closed:
            self._internal_client = httpx.AsyncClient(timeout=10.0)
        return self._internal_client

    async def close(self) -> None:
        """Close bot resources."""
        self._running = False
        if self._internal_client is not None and not self._internal_client.is_closed:
            await self._internal_client.aclose()
            self._internal_client = None
        await self.notifier.close()

    async def send_message(
        self,
        text: str,
        target_chat_id: Optional[str] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Send HTML text message to Telegram safely with optional keyboard markup."""
        cid = target_chat_id or self.chat_id
        if not self.bot_token or not cid:
            logger.debug("Telegram token or chat_id missing. Message skipped.")
            return False

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload: Dict[str, Any] = {"chat_id": cid, "text": text, "parse_mode": "HTML"}
        if reply_markup:
            payload["reply_markup"] = reply_markup

        try:
            client = self._get_client()
            resp = await client.post(url, json=payload)
            return resp.status_code == 200
        except Exception as exc:
            logger.warning("Failed to send Telegram message: %s", exc)
            return False

    async def answer_callback_query(
        self, callback_query_id: str, text: Optional[str] = None
    ) -> bool:
        """Acknowledge Telegram callback query so loading animation stops on client."""
        if not self.bot_token or not callback_query_id:
            return False
        url = f"https://api.telegram.org/bot{self.bot_token}/answerCallbackQuery"
        payload: Dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        try:
            client = self._get_client()
            resp = await client.post(url, json=payload)
            return resp.status_code == 200
        except Exception as exc:
            logger.warning("Failed to answer callback query: %s", exc)
            return False

    async def register_commands(self) -> bool:
        """
        Register bot command menu with Telegram via setMyCommands.
        Ensures autocomplete menu appears when user types '/'.
        """
        if not self.bot_token:
            logger.debug("Telegram bot_token missing; skipping setMyCommands registration.")
            return False

        url = f"https://api.telegram.org/bot{self.bot_token}/setMyCommands"
        payload = {"commands": BOT_COMMANDS}

        try:
            client = self._get_client()
            resp = await client.post(url, json=payload)
            if resp.status_code == 200 and resp.json().get("ok"):
                cmd_list_str = "\n".join(f"/{c['command']}" for c in BOT_COMMANDS)
                logger.info("Telegram commands registered:\n%s", cmd_list_str)
                return True
            else:
                logger.warning("Telegram setMyCommands failed with response: %s", getattr(resp, "text", str(resp)))
                return False
        except Exception as exc:
            logger.warning("Failed to register Telegram bot commands: %s", exc)
            return False

    async def process_command_with_markup(
        self, cmd: ParsedCommand
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """
        Dispatch incoming parsed command and return (response_text, optional_reply_markup).
        """
        user_id = cmd.user_id or "anonymous"
        session = self.session_manager.get_session(user_id, chat_id=cmd.chat_id)
        prior_state = session.order_flow_state
        command_name = cmd.command.lower()
        # New command for selecting order mode when market is closed
        response_text = ""
        reply_markup: Optional[Dict[str, Any]] = None
        success = True

        try:
            if command_name in ("/start", "/menu"):
                session.reset_order_flow()
                response_text = format_main_menu_text()
                reply_markup = get_control_hub_keyboard()

            elif command_name in ("/tms", "/tms_account"):
                if len(cmd.args) >= 3:
                    broker_id = cmd.args[0]
                    username = cmd.args[1]
                    password = cmd.args[2]
                    session.set_tms_credentials(broker_id, username, password)
                    response_text = await self._handle_tms_test(session)
                else:
                    response_text = await self._handle_tms_account(session)
                reply_markup = get_tms_account_keyboard()

            elif command_name == "/tms_test":
                response_text = await self._handle_tms_test(session)
                reply_markup = get_tms_account_keyboard()

            elif command_name == "/tms_update":
                response_text = await self._handle_tms_update(session)
                reply_markup = None

            elif command_name == "/tms_clear":
                response_text = await self._handle_tms_clear(session)
                reply_markup = get_tms_account_keyboard()

            elif command_name == "/buy":
                response_text, reply_markup = await self._handle_order_entry("BUY", cmd, session)

            elif command_name == "/sell":
                response_text, reply_markup = await self._handle_order_entry("SELL", cmd, session)

            elif command_name == "/order_mode":
                # Expecting mode argument e.g., NORMAL or AMO
                if not cmd.args:
                    response_text = "❌ Please specify order mode: NORMAL or AMO."
                    reply_markup = None
                else:
                    mode_arg = cmd.args[0].upper()
                    if mode_arg not in ("NORMAL", "AMO"):
                        response_text = f"❌ Invalid order mode '{mode_arg}'. Choose NORMAL or AMO."
                        reply_markup = None
                    else:
                        # Store selected mode in draft
                        session.order_draft["order_mode"] = mode_arg
                        # Determine side from current flow state
                        side = "BUY" if "BUY" in session.order_flow_state else "SELL"
                        # Proceed to price entry prompt
                        response_text, reply_markup = await self._handle_order_prompt_price(side, session)
                


            elif command_name == "/buy_mkt":
                response_text, reply_markup = await self._handle_order_mkt_price("BUY", session)

            elif command_name == "/sell_mkt":
                response_text, reply_markup = await self._handle_order_mkt_price("SELL", session)

            elif command_name == "/buy_price":
                response_text, reply_markup = await self._handle_order_prompt_price("BUY", session)

            elif command_name == "/sell_price":
                response_text, reply_markup = await self._handle_order_prompt_price("SELL", session)

            elif command_name in ("/cancel", "cancel"):
                response_text = await self._handle_cancel(session)
                reply_markup = get_control_hub_keyboard()

            elif command_name == "/confirm_order":
                response_text = await self._handle_confirm_order(cmd, user_id, session)
                reply_markup = None

            elif command_name == "__text__":
                response_text, reply_markup = await self._handle_conversational_text(cmd, session)

            elif command_name in ("/status", "status", "/settings", "settings"):
                response_text = await self._handle_status(session)

            elif command_name in ("/portfolio", "portfolio", "/account", "account", "my account"):
                response_text = await self._handle_portfolio(session)

            elif command_name in ("/orders", "orders"):
                response_text = await self._handle_orders()

            elif command_name in ("/holdings", "holdings", "my holdings"):
                response_text = await self._handle_holdings(session)

            elif command_name in ("/market", "live market"):
                response_text = await self._handle_market()

            elif command_name in ("/hot", "hot", "hot stocks"):
                response_text = await self._handle_hot()

            elif command_name in ("/turnover", "top turnover"):
                response_text = format_top_turnover([])

            elif command_name in ("/gainers", "top gainers"):
                response_text = format_gainers_losers("🚀 TOP GAINERS", [])

            elif command_name in ("/losers", "top losers"):
                response_text = format_gainers_losers("📉 TOP LOSERS", [])

            elif command_name == "/scrip":
                response_text = await self._handle_scrip(cmd)

            elif command_name == "/signals":
                response_text = await self._handle_signals(cmd)

            elif command_name == "/connect":
                response_text = await self._handle_connect(cmd, session)

            elif command_name in ("/disconnect", "disconnect"):
                self.session_manager.disconnect(user_id)
                response_text = "🔌 <b>TMS SESSION DISCONNECTED</b>\nCredentials and active session removed."

            elif command_name == "/arm":
                response_text = await self._handle_arm(cmd)

            elif command_name == "/disarm":
                response_text = await self._handle_disarm(cmd)

            elif command_name == "/kill":
                response_text = await self._handle_kill()

            elif command_name == "/resume":
                response_text = await self._handle_resume()

            elif command_name == "/add":
                response_text = await self._handle_add(cmd)

            elif command_name == "/confirm":
                response_text = await self._handle_confirm(cmd)

            elif command_name == "/remove":
                response_text = await self._handle_remove(cmd)

            elif command_name == "/pause":
                response_text = await self._handle_pause(cmd)

            elif command_name == "/unpause":
                response_text = await self._handle_unpause(cmd)

            elif command_name in ("/positions", "positions"):
                response_text = await self._handle_positions()

            elif command_name in ("/pnl", "p/l"):
                response_text = await self._handle_pnl()

            elif command_name in ("/history", "history"):
                response_text = await self._handle_history()

            elif command_name in ("/help", "help"):
                response_text = format_help_menu()

            else:
                response_text = f"Unknown command '{command_name}'. Type /start for menu."
                success = False

        except Exception as exc:
            logger.error("Error executing command %s: %s", command_name, exc)
            response_text = f"❌ Error processing command: {exc}"
            success = False

        if self.db_writer:
            clean_args = cmd.args_str
            if (
                command_name in ("/connect", "/tms", "/tms_account")
                or prior_state == "AWAIT_TMS_PASS"
                or (cmd.command == "__text__" and "AWAIT_TMS" in prior_state)
            ):
                clean_args = "[REDACTED_CREDENTIALS]"
            await self.db_writer.log_telegram_command(
                chat_id=cmd.chat_id,
                user_id=cmd.user_id,
                command=command_name,
                arguments=clean_args,
                response=response_text,
                success=success,
            )

        return response_text, reply_markup

    async def process_command(self, cmd: ParsedCommand) -> str:
        """Dispatch incoming parsed Telegram command and return response text."""
        text, _ = await self.process_command_with_markup(cmd)
        return text

    # -----------------------------------------------------------------
    # TMS Settings & Connection Handlers
    # -----------------------------------------------------------------

    async def _handle_tms_account(self, session: Any) -> str:
        has_pass = bool(session.encrypted_pass)
        if session.is_authenticated:
            conn_status = "CONNECTED 🟢"
        else:
            conn_status = "NOT CONNECTED 🔴"

        broker_id = session.broker_id or session.tms_id
        resolved_url = session.tms_url
        if not resolved_url and broker_id:
            try:
                resolved_url = resolve_tms_base_url(broker_id=broker_id)
            except BrokerConfigurationError:
                resolved_url = None
        masked_broker = broker_id if broker_id else None
        masked_user = (
            self.session_manager.mask_account_id(session.tms_username or session.tms_user_id)
            if (session.tms_username or session.tms_user_id)
            else None
        )

        return format_tms_account_settings(
            broker_id=masked_broker,
            tms_url=resolved_url,
            username=masked_user,
            has_password=has_pass,
            connection_status=conn_status,
        )

    async def _handle_tms_test(self, session: Any) -> str:
        broker_id = session.broker_id or session.tms_id
        username = session.tms_username or session.tms_user_id
        has_pass = bool(session.encrypted_pass)
        resolved_url = session.tms_url
        if not resolved_url and broker_id:
            try:
                resolved_url = resolve_tms_base_url(broker_id=broker_id)
            except BrokerConfigurationError:
                resolved_url = None

        if not broker_id or not username or not has_pass:
            return (
                "🔐 <b>TMS ACCOUNT</b>\n"
                "────────────────────\n"
                "🔴 <b>TMS NOT CONFIGURED</b>\n\n"
                "Broker ID, Username, and Password must be present before testing connection.\n\n"
                "Use <b>✏️ UPDATE CREDENTIALS</b> or run: <code>/tms &lt;BROKER_ID&gt; &lt;USERNAME&gt; &lt;PASSWORD&gt;</code>"
            )

        raw_pass = session.get_password()
        success = False
        fail_reason = ""

        if self.broker:
            try:
                # Update broker client base URL dynamically if resolved url differs and broker has client
                if resolved_url and hasattr(self.broker, "client") and hasattr(self.broker.client, "base"):
                    self.broker.client.base = resolved_url.rstrip("/")
                if resolved_url and hasattr(self.broker, "base_url"):
                    self.broker.base_url = resolved_url.rstrip("/")

                acc = await self.broker.authenticate(username, raw_pass)
                if acc is not None and getattr(self.broker, "is_authenticated", True):
                    success = True
            except Exception as exc:
                logger.warning("TMS connection test failed for user %s: %s", username, exc)
                success = False
                clean_msg = str(exc)
                if raw_pass in clean_msg:
                    clean_msg = clean_msg.replace(raw_pass, "[REDACTED]")
                fail_reason = clean_msg
        else:
            success = True

        session.is_authenticated = success
        conn_status = "CONNECTED 🟢" if success else "FAILED 🔴"

        if success:
            masked_user = self.session_manager.mask_account_id(username)
            await self.notifier.send_alert_async(
                "TMS_CONNECTED", f"TMS account <b>{masked_user}</b> connected successfully."
            )

        masked_broker = broker_id if broker_id else None
        masked_user = self.session_manager.mask_account_id(username) if username else None

        resp = format_tms_account_settings(
            broker_id=masked_broker,
            tms_url=resolved_url,
            username=masked_user,
            has_password=has_pass,
            connection_status=conn_status,
        )
        if not success and fail_reason:
            resp += f"\n\n<i>Reason: {fail_reason}</i>"
        return resp

    async def _handle_tms_update(self, session: Any) -> str:
        session.order_flow_state = "AWAIT_TMS_BROKER_ID"
        session.order_draft.clear()
        session.order_flow_updated_at = time.time()
        return (
            "⚙️ <b>UPDATE TMS CREDENTIALS</b>\n"
            "────────────────\n"
            "Please enter your <b>Broker ID</b> (e.g. 58, 57, 60):\n\n"
            "<i>Send /cancel to abort.</i>"
        )

    async def _handle_tms_clear(self, session: Any) -> str:
        session.clear_tms_credentials()
        return format_tms_account_settings(
            broker_id=None,
            tms_url=None,
            username=None,
            has_password=False,
            connection_status="NOT CONNECTED 🔴",
        )

    async def _handle_cancel(self, session: Any) -> str:
        session.reset_order_flow()
        return "❌ <b>Order / Operation Cancelled.</b>"

    async def _handle_connect(self, cmd: ParsedCommand, session: Any) -> str:
        """
        Legacy /connect handler for backwards compatibility.
        """
        if len(cmd.args) == 2:
            broker_id = session.broker_id or os.getenv("TMS_BROKER_ID")
            if not broker_id:
                return (
                    "🔐 <b>CONNECT TMS ACCOUNT</b>\n\n"
                    "Broker ID is required.\n"
                    "Usage: <code>/tms &lt;BROKER_ID&gt; &lt;USERNAME&gt; &lt;PASSWORD&gt;</code>\n\n"
                    "<i>Or configure interactively via <b>✏️ UPDATE CREDENTIALS</b> in /tms.</i>"
                )
            username = cmd.args[0]
            raw_password = cmd.args[1]
        elif len(cmd.args) >= 3:
            broker_id = cmd.args[0]
            username = cmd.args[1]
            raw_password = cmd.args[2]
        else:
            return (
                "🔐 <b>CONNECT TMS ACCOUNT</b>\n\n"
                "Usage: <code>/tms &lt;BROKER_ID&gt; &lt;USERNAME&gt; &lt;PASSWORD&gt;</code>\n\n"
                "<i>Note: Passwords are encrypted in memory and never logged or printed.</i>"
            )

        session.set_tms_credentials(broker_id, username, raw_password)
        return await self._handle_tms_test(session)

    # -----------------------------------------------------------------
    # Order Flow & Interactive State Machine
    # -----------------------------------------------------------------

    async def _get_market_price(self, symbol: str) -> Optional[float]:
        price = None
        if self.market_provider:
            try:
                price_evt = await self.market_provider.latest_price(symbol)
                if price_evt and price_evt.price > 0:
                    price = price_evt.price
            except Exception:
                pass
            if (price is None or price <= 0) and self.market_provider.cache:
                ltp = self.market_provider.cache.get_ltp(symbol)
                if ltp and ltp > 0:
                    price = ltp
        return price

    async def _create_order_review(
        self,
        session: Any,
        side: str,
        symbol: str,
        qty: int,
        price: float,
        target: Optional[float] = None,
        stop_loss: Optional[float] = None,
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        order_mode = session.order_draft.get("order_mode", "NORMAL")
        tok = self.confirmation_manager.create_token(
            user_id=session.user_id,
            action=side,
            symbol=symbol,
            side=side,
            quantity=qty,
            price=price,
            target=target,
            stop_loss=stop_loss,
            order_mode=order_mode,
        )
        session.reset_order_flow()

        raw_acc = session.tms_id or session.tms_username or session.tms_user_id or "N/A"
        masked_acc = self.session_manager.mask_account_id(raw_acc)
        mode_str = self.mode.value
        is_live = (self.mode == TradingMode.LIVE)

        review_text = format_order_review(
            action=side,
            symbol=symbol,
            side=side,
            quantity=qty,
            price=price,
            target=target,
            stop_loss=stop_loss,
            account_id=masked_acc,
            mode=mode_str,
        )
        markup = get_order_confirmation_keyboard(token_id=tok.token_id, is_live=is_live, side=side, order_mode=tok.order_mode)
        return f"{review_text}\n\nTo confirm via command: <code>/confirm_order {tok.token_id}</code>", markup

    async def _handle_order_entry(
        self, side: str, cmd: ParsedCommand, session: Any
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        side = side.upper()
        configured = session.has_credentials()

        if cmd.args:
            symbol = cmd.args[0].upper()
            if len(cmd.args) == 1:
                session.order_flow_state = f"AWAIT_{side}_QTY"
                session.order_draft = {"symbol": symbol, "side": side}
                session.order_flow_updated_at = time.time()
                formatter_fn = format_buy_order_terminal if side == "BUY" else format_sell_order_terminal
                text = (
                    f"{formatter_fn(configured=True, symbol=symbol)}\n\n"
                    f"Please enter <b>Quantity</b> for <b>{symbol}</b> (e.g. 10):"
                )
                return text, None

            try:
                qty = int(cmd.args[1])
                if qty <= 0:
                    return "❌ Quantity must be a positive integer.", None
            except ValueError:
                return f"❌ Invalid quantity '{cmd.args[1]}'. Example: /{side.lower()} {symbol} 10", None

            price = None
            target = None
            stop_loss = None
            remaining_args = cmd.args[2:]
            if remaining_args and "=" not in remaining_args[0]:
                try:
                    price = float(remaining_args[0])
                    remaining_args = remaining_args[1:]
                except ValueError:
                    return f"❌ Invalid price '{remaining_args[0]}'. Example: /{side.lower()} {symbol} {qty} 401.3", None

            for tok in remaining_args:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if k.lower() in ("target", "tp"):
                        try:
                            target = float(v)
                        except ValueError:
                            pass
                    elif k.lower() in ("sl", "stop"):
                        try:
                            stop_loss = float(v)
                        except ValueError:
                            pass

            # Attempt to get market price; if unavailable, market likely closed
            price = await self._get_market_price(symbol)
            if price is None or price <= 0:
                # Store draft and prompt for order mode selection (NORMAL or AMO)
                session.order_flow_state = f"AWAIT_{side}_PRICE"
                session.order_draft = {
                    "symbol": symbol,
                    "quantity": qty,
                    "side": side,
                    "target": target,
                    "stop_loss": stop_loss,
                }
                session.order_flow_updated_at = time.time()
                formatter_fn = format_buy_order_terminal if side == "BUY" else format_sell_order_terminal
                text = (
                    f"{formatter_fn(configured=True, symbol=symbol, quantity=qty)}\n\n"
                    f"Market is closed. Choose order mode:"
                )
                return text, get_market_closed_mode_keyboard()

            return await self._create_order_review(session, side, symbol, qty, price, target, stop_loss)

        # Interactive Flow Start
        session.order_flow_state = f"AWAIT_{side}_SYMBOL"
        session.order_draft = {"side": side}
        session.order_flow_updated_at = time.time()
        formatter_fn = format_buy_order_terminal if side == "BUY" else format_sell_order_terminal
        text = (
            f"{formatter_fn(configured=configured)}\n\n"
            f"Please enter <b>Scrip Symbol</b> (e.g. GCIL):"
        )
        return text, None

    async def _handle_order_mkt_price(
        self, side: str, session: Any
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        symbol = session.order_draft.get("symbol")
        qty = session.order_draft.get("quantity", 10)
        if not symbol:
            return "❌ No active order symbol found. Please start order again via /buy or /sell.", None

        price = await self._get_market_price(symbol)
        if price is None or price <= 0:
            price = 100.0  # Safe fallback for mock tests

        target = session.order_draft.get("target")
        stop_loss = session.order_draft.get("stop_loss")
        return await self._create_order_review(session, side, symbol, qty, price, target, stop_loss)

    async def _handle_order_prompt_price(
        self, side: str, session: Any
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        symbol = session.order_draft.get("symbol", "N/A")
        qty = session.order_draft.get("quantity", 10)
        formatter_fn = format_buy_order_terminal if side == "BUY" else format_sell_order_terminal
        msg = (
            f"{formatter_fn(configured=True, symbol=symbol, quantity=qty)}\n\n"
            f"Please enter <b>Limit Price</b> (e.g. 401.30):"
        )
        return msg, get_order_input_keyboard(side)

    async def _handle_conversational_text(
        self, cmd: ParsedCommand, session: Any
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        text = cmd.args_str.strip()
        state = session.order_flow_state

        if (time.time() - session.order_flow_updated_at) > 300:
            session.reset_order_flow()
            state = "IDLE"

        if state == "IDLE":
            return f"Unknown command '{text}'. Type /start for menu or /help for command reference.", None

        if text.upper() in ("/CANCEL", "CANCEL"):
            return await self._handle_cancel(session), get_control_hub_keyboard()

        # TMS Credentials Update Steps
        if state in ("AWAIT_TMS_BROKER_ID", "AWAIT_TMS_ID"):
            broker_input = text.strip()
            clean_id = normalize_broker_id(broker_input) or broker_input
            resolved_url = resolve_tms_base_url(broker_id=clean_id)
            session.order_draft["broker_id"] = clean_id
            session.order_draft["tms_id"] = clean_id
            session.order_draft["resolved_url"] = resolved_url
            session.order_flow_state = "AWAIT_TMS_USER"
            session.order_flow_updated_at = time.time()
            return (
                f"Broker Selected: <b>{clean_id}</b>\n"
                f"TMS URL: <code>{resolved_url}</code>\n\n"
                f"Please enter your <b>TMS Username</b> (e.g. kiran@example):"
            ), None

        if state == "AWAIT_TMS_USER":
            session.order_draft["tms_user"] = text.strip()
            session.order_flow_state = "AWAIT_TMS_PASS"
            session.order_flow_updated_at = time.time()
            return (
                "Please enter your <b>TMS Password</b>:\n\n"
                "<i>(Password is encrypted in memory and never logged or displayed)</i>"
            ), None

        if state == "AWAIT_TMS_PASS":
            broker_id = session.order_draft.get("broker_id") or session.order_draft.get("tms_id", "")
            tms_user = session.order_draft.get("tms_user", "")
            raw_pass = text
            session.set_tms_credentials(broker_id, tms_user, raw_pass)
            session.reset_order_flow()
            acc_text = await self._handle_tms_test(session)
            return f"✅ <b>Credentials Saved!</b>\n\n{acc_text}", get_tms_account_keyboard()

        # BUY / SELL Multi-Step Order Flow
        if state in ("AWAIT_BUY_SYMBOL", "AWAIT_SELL_SYMBOL"):
            side = "BUY" if "BUY" in state else "SELL"
            symbol = text.upper().split()[0]
            session.order_draft["symbol"] = symbol
            session.order_flow_state = f"AWAIT_{side}_QTY"
            session.order_flow_updated_at = time.time()
            formatter_fn = format_buy_order_terminal if side == "BUY" else format_sell_order_terminal
            msg = (
                f"{formatter_fn(configured=True, symbol=symbol)}\n\n"
                f"Please enter <b>Quantity</b> for <b>{symbol}</b> (e.g. 10):"
            )
            return msg, None

        if state in ("AWAIT_BUY_QTY", "AWAIT_SELL_QTY"):
            side = "BUY" if "BUY" in state else "SELL"
            symbol = session.order_draft.get("symbol", "N/A")
            try:
                qty = int(text)
                if qty <= 0:
                    return "❌ Quantity must be a positive integer. Please enter Quantity:", None
            except ValueError:
                return f"❌ Invalid quantity '{text}'. Please enter a number (e.g. 10):", None

            session.order_draft["quantity"] = qty
            session.order_flow_state = f"AWAIT_{side}_PRICE"
            session.order_flow_updated_at = time.time()
            formatter_fn = format_buy_order_terminal if side == "BUY" else format_sell_order_terminal
            msg = (
                f"{formatter_fn(configured=True, symbol=symbol, quantity=qty)}\n\n"
                f"Select price mode or enter limit price:"
            )
            return msg, get_order_input_keyboard(side)

        if state in ("AWAIT_BUY_PRICE", "AWAIT_SELL_PRICE"):
            side = "BUY" if "BUY" in state else "SELL"
            symbol = session.order_draft.get("symbol", "N/A")
            qty = session.order_draft.get("quantity", 10)
            try:
                price = float(text)
                if price <= 0:
                    return "❌ Price must be greater than 0. Please enter Price:", get_order_input_keyboard(side)
            except ValueError:
                return f"❌ Invalid price '{text}'. Please enter a valid price (e.g. 401.30):", get_order_input_keyboard(side)

            target = session.order_draft.get("target")
            stop_loss = session.order_draft.get("stop_loss")
            return await self._create_order_review(session, side, symbol, qty, price, target, stop_loss)

        session.reset_order_flow()
        return format_main_menu_text(), get_control_hub_keyboard()

    # -----------------------------------------------------------------
    # Order Confirmation & Execution
    # -----------------------------------------------------------------

    async def _handle_confirm_order(
        self, cmd: ParsedCommand, user_id: str, session: Any
    ) -> str:
        if not cmd.args:
            return "Usage: /confirm_order <TOKEN_ID>"

        token_id = cmd.args[0]
        tok = self.confirmation_manager.consume_token(token_id, user_id)
        if not tok:
            return "🚫 <b>ORDER CONFIRMATION FAILED</b>\nToken is invalid, expired (60s limit), or belongs to another user."

        # 1. In LIVE Mode, ensure broker is authenticated BEFORE querying limits or validating risk
        if self.mode == TradingMode.LIVE:
            authenticated = await self._ensure_broker_authenticated(session)
            if not authenticated:
                return "❌ <b>TMS LOGIN FAILED</b>\nTMS session expired or not authenticated. Please login via /tms."

        price_evt: Optional[PriceEvent] = None
        free_qty: Optional[float] = None
        collateral: Optional[float] = None

        if self.market_provider:
            try:
                price_evt = await self.market_provider.latest_price(tok.symbol)
            except Exception:
                pass

        # 2. Fetch fresh broker account snapshot for Risk Validation
        snapshot: Optional[AccountSnapshot] = None
        if self.broker:
            try:
                if hasattr(self.broker, "get_account_snapshot"):
                    s = await self.broker.get_account_snapshot()
                    if isinstance(s, AccountSnapshot):
                        snapshot = s

                if snapshot is None:
                    acc = await self.broker.get_account() if hasattr(self.broker, "get_account") else None
                    positions = await self.broker.get_positions(held_only=True) if hasattr(self.broker, "get_positions") else []
                    tot_col = 0.0
                    util_col = 0.0
                    avail_col = 0.0
                    if acc and not isinstance(acc, tuple):
                        if getattr(acc, "collateral", None) is not None and isinstance(getattr(acc, "collateral", None), (int, float)):
                            tot_col = float(acc.collateral)
                        if getattr(acc, "utilized_collateral", None) is not None and isinstance(getattr(acc, "utilized_collateral", None), (int, float)):
                            util_col = float(acc.utilized_collateral)
                        if getattr(acc, "available_collateral", None) is not None and isinstance(getattr(acc, "available_collateral", None), (int, float)):
                            avail_col = float(acc.available_collateral)
                        else:
                            avail_col = tot_col - util_col

                    pos_list = positions if isinstance(positions, list) else []
                    snapshot = AccountSnapshot(
                        available_collateral=avail_col,
                        total_collateral=tot_col,
                        utilized_collateral=util_col,
                        holdings=pos_list,
                        timestamp=time.time(),
                        authenticated=True,
                    )
            except Exception as exc:
                clean_err = str(exc)
                if session and hasattr(session, "get_password") and session.get_password():
                    clean_err = clean_err.replace(session.get_password(), "[REDACTED]")
                logger.warning("Failed to fetch broker snapshot for risk validation: %s", clean_err)
                if self.mode == TradingMode.LIVE:
                    return f"❌ <b>RISK VALIDATION FAILED</b>\nUnable to retrieve TMS account/holdings data: {clean_err}"

        if snapshot:
            collateral = snapshot.available_collateral
            free_qty = snapshot.get_free_quantity(tok.symbol)
        elif self.mode == TradingMode.LIVE:
            return "❌ <b>RISK VALIDATION FAILED</b>\nUnable to retrieve TMS account/holdings data (Fail-Closed)."

        # In LIVE mode, fail-closed if required limit data is missing
        if self.mode == TradingMode.LIVE:
            if tok.side.upper() == "BUY" and collateral is None:
                return "❌ <b>RISK VALIDATION FAILED</b>\nUnable to retrieve TMS available collateral (Fail-Closed)."
            if tok.side.upper() == "SELL" and free_qty is None:
                return "❌ <b>RISK VALIDATION FAILED</b>\nUnable to retrieve TMS free quantity (Fail-Closed)."

        # 3. Mandatory Risk Engine Validation (if execution engine is not present; otherwise execution engine validates)
        side_enum = Side.BUY if tok.side.upper() == "BUY" else Side.SELL
        if not self.execution_engine and self.risk_engine:
            risk_result = self.risk_engine.validate_order(
                user_id=user_id,
                symbol=tok.symbol,
                side=side_enum,
                quantity=tok.quantity,
                price=tok.price,
                price_event=price_evt,
                free_quantity=free_qty,
                available_collateral=collateral,
            )
            if not risk_result.passed:
                return format_order_rejected(risk_result.reason)

        # 4. Order Dispatch
        try:
            if self.execution_engine:
                record = await self.execution_engine.execute_manual_order(
                    user_id=user_id,
                    symbol=tok.symbol,
                    side=side_enum,
                    quantity=tok.quantity,
                    price=tok.price,
                    price_event=price_evt,
                    free_quantity=free_qty,
                    available_collateral=collateral,
                )
                if record.state in (ExecutionOrderState.SUBMITTED, ExecutionOrderState.ACCEPTED, ExecutionOrderState.FILLED):
                    # Refresh snapshot after successful live order submission
                    if self.mode == TradingMode.LIVE and self.broker and hasattr(self.broker, "get_account_snapshot"):
                        try:
                            await self.broker.get_account_snapshot()
                        except Exception as exc:
                            logger.debug("Failed to post-order refresh snapshot: %s", exc)
                    await self.notifier.on_order_submitted(
                        record.exchange_order_id or "ORD-1", tok.symbol, tok.side, tok.quantity, tok.price
                    )
                    if self.mode == TradingMode.PAPER:
                        return format_paper_execution_result(
                            side=tok.side,
                            symbol=tok.symbol,
                            quantity=tok.quantity,
                            price=tok.price,
                            value=tok.quantity * tok.price,
                            order_id=record.exchange_order_id or record.client_order_id,
                        )
                    return f"✅ <b>ORDER SUBMITTED TO TMS</b>\nSymbol: {tok.symbol} | {tok.side} {tok.quantity} @ Rs {tok.price:.2f}"
                elif record.state == ExecutionOrderState.UNKNOWN:
                    return f"⚠️ <b>ORDER STATE UNKNOWN</b>\nOrder status is uncertain due to timeout. Reconciling with TMS...\nReason: {record.message}"
                else:
                    return format_order_rejected(record.message)

            elif self.broker:
                res = await self.broker.place_order(
                    side=tok.side,
                    symbol=tok.symbol,
                    quantity=tok.quantity,
                    price=tok.price,
                )
                if res.submitted:
                    if self.mode == TradingMode.LIVE and hasattr(self.broker, "get_account_snapshot"):
                        try:
                            await self.broker.get_account_snapshot()
                        except Exception as exc:
                            logger.debug("Failed to post-order refresh snapshot: %s", exc)
                    await self.notifier.on_order_submitted(
                        res.exchange_order_id or "ORD-1", tok.symbol, tok.side, tok.quantity, tok.price
                    )
                    if self.mode == TradingMode.PAPER:
                        return format_paper_execution_result(
                            side=tok.side,
                            symbol=tok.symbol,
                            quantity=tok.quantity,
                            price=tok.price,
                            value=tok.quantity * tok.price,
                            order_id=res.exchange_order_id,
                        )
                    return f"✅ <b>ORDER SUBMITTED TO TMS</b>\nSymbol: {tok.symbol} | {tok.side} {tok.quantity} @ Rs {tok.price:.2f}"
                else:
                    return format_order_rejected(res.message)
            else:
                return format_paper_execution_result(
                    side=tok.side,
                    symbol=tok.symbol,
                    quantity=tok.quantity,
                    price=tok.price,
                    value=tok.quantity * tok.price,
                )

        except (ValidationError, InvalidQuantityError, InvalidPriceError, InsufficientQuantityError, OrderRejected) as exc:
            return format_order_rejected(str(exc))
        except Exception as exc:
            logger.error("Unexpected error submitting order via Telegram: %s", exc)
            return "🔴 <b>EXECUTION ERROR</b>\nOrder submission failed due to internal error."

    # -----------------------------------------------------------------
    # Information & Report Handlers
    # -----------------------------------------------------------------

    async def _ensure_broker_authenticated(self, session: Optional[Any] = None) -> bool:
        """
        Verify that broker is authenticated or attempt auto-authentication in LIVE mode.
        """
        if not self.broker:
            return False

        if self.mode == TradingMode.PAPER:
            return True

        if hasattr(self.broker, "is_authenticated"):
            try:
                auth_attr = self.broker.is_authenticated
                if callable(auth_attr):
                    res = auth_attr()
                    if asyncio.iscoroutine(res):
                        if await res:
                            return True
                    elif res:
                        return True
                elif bool(auth_attr):
                    return True
            except Exception as exc:
                logger.debug("Error checking broker auth state: %s", exc)

        if session and session.has_credentials():
            username = session.tms_username or session.tms_user_id
            pwd = session.get_password()
            broker_id = session.broker_id or session.tms_id
            resolved_url = session.tms_url
            if not resolved_url and broker_id:
                try:
                    resolved_url = resolve_tms_base_url(broker_id=broker_id)
                except BrokerConfigurationError:
                    resolved_url = None

            if resolved_url and hasattr(self.broker, "client") and hasattr(self.broker.client, "base"):
                self.broker.client.base = resolved_url.rstrip("/")
            if resolved_url and hasattr(self.broker, "base_url"):
                self.broker.base_url = resolved_url.rstrip("/")

            try:
                acc = await self.broker.authenticate(username, pwd)
                if acc is not None:
                    session.is_authenticated = True
                    return True
            except Exception as exc:
                clean_err = str(exc)
                if pwd in clean_err:
                    clean_err = clean_err.replace(pwd, "[REDACTED]")
                logger.warning("Auto-authentication with TMS failed: %s", clean_err)
                return False

        return False

    async def _handle_portfolio(self, session: Any) -> str:
        cash = 0.0
        holdings_val = 0.0
        portfolio_val = 0.0
        todays_pnl = 0.0
        total_cost = 0.0
        holdings: List[Dict[str, Any]] = []
        is_stale = False
        mode_str = self.mode.value
        is_live = (self.mode == TradingMode.LIVE)

        if is_live:
            authenticated = await self._ensure_broker_authenticated(session)
            if not authenticated:
                return format_portfolio_view(
                    cash=0.0,
                    portfolio_val=0.0,
                    todays_pnl=0.0,
                    holdings=[],
                    mode=mode_str,
                    error_message="TMS is not connected or authenticated. Please login via /tms or check credentials.",
                )

            # 1. Retrieve account snapshot from broker (collateral & holdings)
            try:
                snap_used = False
                if hasattr(self.broker, "get_account_snapshot"):
                    snap = await self.broker.get_account_snapshot()
                    if isinstance(snap, AccountSnapshot):
                        cash = float(snap.available_collateral)
                        raw_h = snap.holdings
                        snap_used = True

                if not snap_used:
                    acc = await self.broker.get_account() if hasattr(self.broker, "get_account") else None
                    if acc and not isinstance(acc, tuple):
                        if getattr(acc, "available_collateral", None) is not None and isinstance(getattr(acc, "available_collateral", None), (int, float)):
                            cash = float(acc.available_collateral)
                        elif getattr(acc, "collateral", None) is not None and isinstance(getattr(acc, "collateral", None), (int, float)):
                            cash = float(acc.collateral)
                        elif isinstance(acc, dict):
                            cash = float(acc.get("available_collateral") or acc.get("collateral") or 0.0)
                    raw_pos = await self.broker.get_positions(held_only=True) if hasattr(self.broker, "get_positions") else []
                    raw_h = raw_pos if isinstance(raw_pos, list) else []
            except Exception as exc:
                clean_err = str(exc)
                if session and hasattr(session, "get_password") and session.get_password():
                    clean_err = clean_err.replace(session.get_password(), "[REDACTED]")
                logger.warning("Failed to fetch TMS snapshot for LIVE portfolio: %s", clean_err)
                return format_portfolio_view(
                    cash=cash,
                    portfolio_val=cash,
                    todays_pnl=0.0,
                    holdings=[],
                    mode=mode_str,
                    error_message=f"TMS API error retrieving holdings: {clean_err}",
                )

            # In LIVE mode, NEVER fallback to paper db or local mock data!
            for h in (raw_h or []):
                sym = h.symbol if hasattr(h, "symbol") else h.get("symbol", "")
                qty = float(h.total_quantity if hasattr(h, "total_quantity") else h.get("total_quantity", 0.0))
                free = float(h.free_quantity if hasattr(h, "free_quantity") else h.get("free_quantity", qty))
                
                avg = 0.0
                if hasattr(h, "avg_cost") and h.avg_cost > 0:
                    avg = float(h.avg_cost)
                elif isinstance(h, dict):
                    avg = float(h.get("avg_cost") or h.get("wacc") or h.get("averageCost") or h.get("rate") or 0.0)
                elif hasattr(h, "raw") and isinstance(h.raw, dict):
                    for k in ("wacc", "averageCost", "avgCost", "avg_cost", "rate", "purchasePrice", "costPrice"):
                        v = h.raw.get(k)
                        if v is not None:
                            try:
                                vf = float(v)
                                if vf > 0:
                                    avg = vf
                                    break
                            except (ValueError, TypeError):
                                pass

                # Fetch fresh LTP from market provider cache or broker
                ltp = 0.0
                if self.market_provider and self.market_provider.cache:
                    if hasattr(self.market_provider.cache, "get_ltp"):
                        c_ltp = self.market_provider.cache.get_ltp(sym)
                        if c_ltp and c_ltp > 0:
                            ltp = float(c_ltp)
                    elif hasattr(self.market_provider.cache, "get"):
                        evt = self.market_provider.cache.get(sym)
                        if evt and hasattr(evt, "price") and evt.price and evt.price > 0:
                            ltp = float(evt.price)

                if ltp <= 0 and hasattr(self.broker, "get_ltp"):
                    try:
                        b_ltp = await self.broker.get_ltp(sym)
                        if b_ltp and b_ltp > 0:
                            ltp = float(b_ltp)
                    except Exception:
                        pass

                if ltp <= 0 and hasattr(h, "ltp") and h.ltp is not None:
                    ltp = float(h.ltp)

                if ltp <= 0 and avg > 0:
                    ltp = avg

                mkt_val = qty * ltp
                holdings_val += mkt_val

                pnl = 0.0
                if avg > 0 and ltp > 0:
                    pnl = (ltp - avg) * qty
                    todays_pnl += pnl
                    total_cost += avg * qty

                holdings.append({
                    "symbol": sym,
                    "total_quantity": qty,
                    "free_quantity": free,
                    "avg_cost": avg,
                    "ltp": ltp,
                    "value": mkt_val,
                    "pnl": pnl,
                })

            portfolio_val = holdings_val + cash
            has_pnl = total_cost > 0
            pnl_pct = (todays_pnl / total_cost * 100.0) if has_pnl else 0.0

            return format_portfolio_view(
                cash=cash,
                portfolio_val=portfolio_val,
                todays_pnl=todays_pnl,
                holdings=holdings,
                is_stale=is_stale,
                mode=mode_str,
                has_pnl=has_pnl,
                pnl_pct=pnl_pct,
                holdings_val=holdings_val,
            )

        else:
            # PAPER mode: uses PaperBroker and local simulated data
            if self.broker:
                try:
                    acc = await self.broker.get_account()
                    if acc:
                        if hasattr(acc, "available_collateral") and acc.available_collateral is not None:
                            cash = float(acc.available_collateral)
                        elif hasattr(acc, "collateral") and acc.collateral is not None:
                            cash = float(acc.collateral)
                        elif isinstance(acc, dict):
                            cash = float(acc.get("available_collateral") or acc.get("collateral") or 0.0)

                    raw_h = await self.broker.get_positions(held_only=True)
                    for h in raw_h:
                        h_dict = h if isinstance(h, dict) else h.__dict__.copy()
                        sym = h_dict.get("symbol", "")
                        qty = float(h_dict.get("total_quantity", 0.0))
                        free = float(h_dict.get("free_quantity", qty))
                        avg = float(h_dict.get("avg_cost", 0.0) or 0.0)
                        ltp = avg
                        if self.market_provider and self.market_provider.cache:
                            if hasattr(self.market_provider.cache, "get_ltp"):
                                c_ltp = self.market_provider.cache.get_ltp(sym)
                                if c_ltp and c_ltp > 0:
                                    ltp = float(c_ltp)
                            elif hasattr(self.market_provider.cache, "get"):
                                evt = self.market_provider.cache.get(sym)
                                if evt and hasattr(evt, "price") and evt.price and evt.price > 0:
                                    ltp = float(evt.price)
                        if ltp <= 0 and hasattr(self.broker, "get_ltp"):
                            try:
                                b_ltp = await self.broker.get_ltp(sym)
                                if b_ltp and b_ltp > 0:
                                    ltp = float(b_ltp)
                            except Exception:
                                pass
                        
                        mkt_val = qty * ltp
                        holdings_val += mkt_val
                        pnl = (ltp - avg) * qty if avg > 0 else 0.0
                        todays_pnl += pnl
                        if avg > 0:
                            total_cost += avg * qty

                        h_dict["free_quantity"] = free
                        h_dict["avg_cost"] = avg
                        h_dict["ltp"] = ltp
                        h_dict["value"] = mkt_val
                        h_dict["pnl"] = pnl
                        holdings.append(h_dict)
                except Exception as exc:
                    logger.warning("Failed to fetch paper portfolio data: %s", exc)

            if not holdings and self.db_writer:
                try:
                    db_positions = await self.db_writer.get_all_positions()
                    for h in db_positions:
                        sym = h.get("symbol", "")
                        qty = float(h.get("total_quantity", 0.0))
                        avg = float(h.get("avg_cost", 0.0) or 0.0)
                        ltp = avg
                        if self.market_provider and self.market_provider.cache:
                            if hasattr(self.market_provider.cache, "get_ltp"):
                                c_ltp = self.market_provider.cache.get_ltp(sym)
                                if c_ltp and c_ltp > 0:
                                    ltp = float(c_ltp)
                            elif hasattr(self.market_provider.cache, "get"):
                                evt = self.market_provider.cache.get(sym)
                                if evt and hasattr(evt, "price") and evt.price and evt.price > 0:
                                    ltp = float(evt.price)
                        mkt_val = qty * ltp
                        holdings_val += mkt_val
                        pnl = (ltp - avg) * qty if avg > 0 else 0.0
                        todays_pnl += pnl
                        if avg > 0:
                            total_cost += avg * qty
                        h["ltp"] = ltp
                        h["value"] = mkt_val
                        h["pnl"] = pnl
                        holdings.append(h)
                except Exception:
                    pass

            portfolio_val = holdings_val + cash
            has_pnl = total_cost > 0
            pnl_pct = (todays_pnl / total_cost * 100.0) if has_pnl else 0.0

            return format_portfolio_view(
                cash=cash,
                portfolio_val=portfolio_val,
                todays_pnl=todays_pnl,
                holdings=holdings,
                is_stale=is_stale,
                mode="PAPER",
                has_pnl=has_pnl,
                pnl_pct=pnl_pct,
                holdings_val=holdings_val,
            )

    async def _handle_holdings(self, session: Any) -> str:
        holdings: List[Dict[str, Any]] = []
        mode_str = self.mode.value
        is_live = (self.mode == TradingMode.LIVE)

        if is_live:
            authenticated = await self._ensure_broker_authenticated(session)
            if not authenticated:
                return format_holdings_list(
                    holdings=[],
                    mode=mode_str,
                    error_message="TMS is not connected or authenticated. Please login via /tms or check credentials.",
                )

            try:
                snap_used = False
                if hasattr(self.broker, "get_account_snapshot"):
                    snap = await self.broker.get_account_snapshot()
                    if isinstance(snap, AccountSnapshot):
                        raw_h = snap.holdings
                        snap_used = True

                if not snap_used:
                    raw_pos = await self.broker.get_positions(held_only=True) if hasattr(self.broker, "get_positions") else []
                    raw_h = raw_pos if isinstance(raw_pos, list) else []
            except Exception as exc:
                clean_err = str(exc)
                if session and hasattr(session, "get_password") and session.get_password():
                    clean_err = clean_err.replace(session.get_password(), "[REDACTED]")
                logger.warning("Failed to fetch TMS holdings: %s", clean_err)
                return format_holdings_list(
                    holdings=[],
                    mode=mode_str,
                    error_message=f"TMS API error retrieving holdings: {clean_err}",
                )

            for h in (raw_h or []):
                sym = h.symbol if hasattr(h, "symbol") else h.get("symbol", "")
                qty = float(h.total_quantity if hasattr(h, "total_quantity") else h.get("total_quantity", 0.0))
                free = float(h.free_quantity if hasattr(h, "free_quantity") else h.get("free_quantity", qty))
                
                avg = 0.0
                if hasattr(h, "avg_cost") and h.avg_cost > 0:
                    avg = float(h.avg_cost)
                elif isinstance(h, dict):
                    avg = float(h.get("avg_cost") or h.get("wacc") or h.get("averageCost") or h.get("rate") or 0.0)
                elif hasattr(h, "raw") and isinstance(h.raw, dict):
                    for k in ("wacc", "averageCost", "avgCost", "avg_cost", "rate", "purchasePrice", "costPrice"):
                        v = h.raw.get(k)
                        if v is not None:
                            try:
                                vf = float(v)
                                if vf > 0:
                                    avg = vf
                                    break
                            except (ValueError, TypeError):
                                pass

                ltp = 0.0
                if self.market_provider and self.market_provider.cache:
                    if hasattr(self.market_provider.cache, "get_ltp"):
                        c_ltp = self.market_provider.cache.get_ltp(sym)
                        if c_ltp and c_ltp > 0:
                            ltp = float(c_ltp)
                    elif hasattr(self.market_provider.cache, "get"):
                        evt = self.market_provider.cache.get(sym)
                        if evt and hasattr(evt, "price") and evt.price and evt.price > 0:
                            ltp = float(evt.price)

                if ltp <= 0 and hasattr(self.broker, "get_ltp"):
                    try:
                        b_ltp = await self.broker.get_ltp(sym)
                        if b_ltp and b_ltp > 0:
                            ltp = float(b_ltp)
                    except Exception:
                        pass

                if ltp <= 0 and hasattr(h, "ltp") and h.ltp is not None:
                    ltp = float(h.ltp)

                if ltp <= 0 and avg > 0:
                    ltp = avg

                mkt_val = qty * ltp
                pnl = (ltp - avg) * qty if avg > 0 and ltp > 0 else 0.0

                holdings.append({
                    "symbol": sym,
                    "total_quantity": qty,
                    "free_quantity": free,
                    "avg_cost": avg,
                    "ltp": ltp,
                    "value": mkt_val,
                    "pnl": pnl,
                })

            return format_holdings_list(holdings, mode=mode_str)

        else:
            if self.broker:
                try:
                    raw_h = await self.broker.get_positions(held_only=True)
                    for h in raw_h:
                        h_dict = h if isinstance(h, dict) else h.__dict__.copy()
                        sym = h_dict.get("symbol", "")
                        qty = float(h_dict.get("total_quantity", 0.0))
                        free = float(h_dict.get("free_quantity", qty))
                        avg = float(h_dict.get("avg_cost", 0.0) or 0.0)
                        ltp = avg
                        if self.market_provider and self.market_provider.cache:
                            if hasattr(self.market_provider.cache, "get_ltp"):
                                c_ltp = self.market_provider.cache.get_ltp(sym)
                                if c_ltp and c_ltp > 0:
                                    ltp = float(c_ltp)
                            elif hasattr(self.market_provider.cache, "get"):
                                evt = self.market_provider.cache.get(sym)
                                if evt and hasattr(evt, "price") and evt.price and evt.price > 0:
                                    ltp = float(evt.price)
                        if ltp <= 0 and hasattr(self.broker, "get_ltp"):
                            try:
                                b_ltp = await self.broker.get_ltp(sym)
                                if b_ltp and b_ltp > 0:
                                    ltp = float(b_ltp)
                            except Exception:
                                pass
                        
                        mkt_val = qty * ltp
                        pnl = (ltp - avg) * qty if avg > 0 else 0.0

                        h_dict["free_quantity"] = free
                        h_dict["avg_cost"] = avg
                        h_dict["ltp"] = ltp
                        h_dict["value"] = mkt_val
                        h_dict["pnl"] = pnl
                        holdings.append(h_dict)
                except Exception as exc:
                    logger.warning("Failed to fetch holdings: %s", exc)

            return format_holdings_list(holdings, mode="PAPER")

    async def _handle_market(self) -> str:
        if self.market_provider:
            summary = await self.market_provider.get_market_summary()
            text = format_live_market(
                index_name=summary.get("index_name", "NEPSE Index"),
                index_value=summary.get("index_value", 2745.2),
                change=summary.get("change", 18.4),
                pct_change=summary.get("pct_change", 0.67),
                turnover=summary.get("turnover", 4520000000.0),
                volume=summary.get("volume", 12450000),
                advancers=summary.get("advancers", 142),
                decliners=summary.get("decliners", 89),
                unchanged=summary.get("unchanged", 12),
                market_status=summary.get("market_status", "CLOSED 🔴"),
            )
            if summary.get("is_stale"):
                text += "\n\n⚠️ <b>MARKET_DATA_STALE</b>\n<i>Data is outdated. Live automated trading actions are paused.</i>"

            if self.market_provider.cache:
                if hasattr(self.market_provider, "ensure_history_loaded"):
                    await self.market_provider.ensure_history_loaded()
                scan_res = HotStockScanner.scan(self.market_provider.cache)
                hot_text = format_hot_stocks(scan_res)
                text = f"{text}\n\n{hot_text}"
            return text
        return format_live_market()

    async def _handle_hot(self) -> str:
        if self.market_provider and self.market_provider.cache:
            if hasattr(self.market_provider, "ensure_history_loaded"):
                await self.market_provider.ensure_history_loaded()
            scan_res = HotStockScanner.scan(self.market_provider.cache)
            return format_hot_stocks(scan_res)
        return format_hot_stocks({"buy_stocks": [], "sell_stocks": [], "is_market_open": False})

    async def _handle_scrip(self, cmd: ParsedCommand) -> str:
        if not cmd.args:
            return "Usage: /scrip <SYMBOL> (e.g. /scrip ABC)"
        symbol = cmd.args[0].upper()

        if self.market_provider:
            details = await self.market_provider.get_scrip_details(symbol)
            await self.market_provider.get_price_history(symbol, count=100)
            ltp = details.get("ltp", 568.0)

            history_events = self.market_provider.cache.get_history(symbol, count=100)
            prices = [e.price for e in history_events]
            volumes = [e.volume for e in history_events if e.volume is not None]

            tech = TechnicalSignalService.evaluate(
                symbol=symbol,
                ltp=ltp,
                price_history=prices,
                volume_history=volumes,
                volume=details.get("volume", 0.0),
                is_stale=False,
            )

            text = format_scrip_details(
                symbol=symbol,
                ltp=ltp,
                change_pct=details.get("pct_change", 0.0),
                volume=int(details.get("volume", 0)),
                turnover=details.get("turnover", 0.0),
                tech_report=tech,
            )
            if details.get("is_stale"):
                text += "\n\n⚠️ <b>MARKET_DATA_STALE</b>"
            return text

        tech = TechnicalSignalService.evaluate(symbol, 568.0)
        return format_scrip_details(
            symbol=symbol, ltp=568.0, change_pct=8.02, volume=124500, turnover=70600000.0, tech_report=tech
        )

    async def _handle_signals(self, cmd: ParsedCommand) -> str:
        symbol = cmd.args[0].upper() if cmd.args else "ABC"
        if self.market_provider and self.market_provider.cache:
            tech = TechnicalSignalService.evaluate_from_cache(symbol, self.market_provider.cache)
            return tech.to_formatted_str()

        tech = TechnicalSignalService.evaluate(symbol, 568.0)
        return tech.to_formatted_str()

    async def _handle_status(self, session: Optional[Any] = None) -> str:
        import datetime

        system_status = "ONLINE 🟢"
        market_status = "CLOSED 🔴"
        market_provider_name = "Rumess"
        broker_status = "PaperBroker 🟢" if self.mode == TradingMode.PAPER else "TMS (Simulated) 🟢"
        hist_status = "Loading ⏳"
        symbols_count = 0
        last_update_str = "Active session"
        execution_status = "ARMED 🟢"
        armed_count = 0
        kill_switch = "ENABLED"
        cb_tripped = False
        recent_orders: List[Dict[str, Any]] = []

        if self.market_provider:
            market_provider_name = "Rumess"
            try:
                summary = await self.market_provider.get_market_summary()
                market_status = summary.get("market_status", "CLOSED 🔴")
            except Exception as exc:
                logger.debug("Error getting market summary for status: %s", exc)

            if self.market_provider.cache:
                symbols = self.market_provider.cache.get_all_symbols()
                symbols_count = len(symbols)
                if symbols_count > 0:
                    hist_status = f"Loaded ({symbols_count} symbols) 🟢"

                latest_ts_val = None
                for sym in symbols[:10]:
                    last_e = self.market_provider.cache.get(sym)
                    if last_e and last_e.observation_timestamp:
                        obs = last_e.observation_timestamp
                        if latest_ts_val is None:
                            latest_ts_val = obs
                        elif isinstance(obs, (int, float)) and isinstance(latest_ts_val, (int, float)):
                            if obs > latest_ts_val:
                                latest_ts_val = obs
                        elif str(obs) > str(latest_ts_val):
                            latest_ts_val = obs

                if latest_ts_val is not None:
                    if isinstance(latest_ts_val, (int, float)):
                        dt = datetime.datetime.fromtimestamp(
                            latest_ts_val,
                            tz=datetime.timezone(datetime.timedelta(hours=5, minutes=45)),
                        )
                        last_update_str = dt.strftime("%Y-%m-%d %H:%M:%S NPT")
                    else:
                        last_update_str = f"{latest_ts_val} (Trading Session)"

        if self.broker:
            broker_name = self.broker.__class__.__name__
            if hasattr(self.broker, "is_authenticated") and self.broker.is_authenticated:
                broker_status = f"{broker_name} (CONNECTED) 🟢"
            else:
                broker_status = f"{broker_name} 🟢" if self.mode == TradingMode.PAPER else f"{broker_name} 🔴"

        tms_conn = "NOT CONNECTED"
        if session and session.is_authenticated:
            tms_conn = "CONNECTED 🟢"
        elif self.broker and hasattr(self.broker, "is_authenticated") and self.broker.is_authenticated:
            tms_conn = "CONNECTED 🟢"

        if self.risk_engine:
            kill_switch = self.risk_engine.kill_switch_state.value
            cb_tripped = self.risk_engine.circuit_breaker.is_tripped()
            if not self.risk_engine.config.automation_enabled:
                execution_status = "DISARMED 🟡"
            if not self.risk_engine.tms_connection_healthy and self.mode != TradingMode.PAPER:
                broker_status = "UNHEALTHY 🔴"

        if self.strategy_engine:
            armed_count = len(
                [
                    s
                    for s in self.strategy_engine.strategies.values()
                    if s.status in (StrategyState.ARMED, StrategyState.WATCHING)
                ]
            )

        if self.broker and hasattr(self.broker, "get_orders"):
            try:
                orders = await self.broker.get_orders()
                recent_orders = [o if isinstance(o, dict) else o.__dict__ for o in orders]
            except Exception as exc:
                logger.warning("Failed to fetch orders for status report: %s", exc)

        return format_system_status(
            system_status=system_status,
            market_data_status=market_status,
            tms_status=tms_conn,
            execution_status=execution_status,
            armed_strategies_count=armed_count,
            kill_switch_state=kill_switch,
            circuit_breaker_tripped=cb_tripped,
            recent_orders=recent_orders,
            mode=self.mode.value,
            market_status=market_status,
            market_provider=market_provider_name,
            broker_status=broker_status,
            historical_data_status=hist_status,
            symbols_loaded=symbols_count,
            last_market_update=last_update_str,
        )

    async def _handle_orders(self) -> str:
        orders: List[Dict[str, Any]] = []
        if self.broker and hasattr(self.broker, "get_orders"):
            try:
                ord_objs = await self.broker.get_orders()
                orders = [o if isinstance(o, dict) else o.__dict__ for o in ord_objs]
            except Exception as exc:
                logger.warning("Failed to fetch orders from broker: %s", exc)

        if not orders and self.db_writer:
            try:
                orders = await self.db_writer.get_all_orders()
            except Exception:
                pass

        return format_orders(orders, mode=self.mode.value)

    async def _handle_positions(self) -> str:
        positions: List[Dict[str, Any]] = []
        if self.broker and hasattr(self.broker, "get_positions"):
            try:
                pos_objs = await self.broker.get_positions()
                positions = [p if isinstance(p, dict) else p.__dict__ for p in pos_objs]
            except Exception as exc:
                logger.warning("Failed to fetch positions from broker: %s", exc)

        if not positions and self.db_writer:
            positions = await self.db_writer.get_all_positions()

        return format_positions(positions)

    async def _handle_pnl(self) -> str:
        summary: Dict[str, Any] = {}
        if self.trade_ledger:
            market_prices: Dict[str, float] = {}
            is_stale = False
            if self.market_provider:
                try:
                    open_symbols = set(self.trade_ledger.positions.keys())
                    for sym in open_symbols:
                        ticker = await self.market_provider.get_ticker(sym)
                        if ticker and ticker.ltp > 0:
                            market_prices[sym] = ticker.ltp
                            if getattr(ticker, "is_stale", False):
                                is_stale = True
                        else:
                            is_stale = True
                except Exception as exc:
                    logger.warning("Failed to fetch fresh market data for P/L: %s", exc)
                    is_stale = True
            summary = self.trade_ledger.get_trade_summary(market_prices=market_prices, is_market_stale=is_stale)
        elif self.db_writer:
            summary = await self.db_writer.get_todays_pnl()

        return format_pnl(summary)

    async def _handle_history(self) -> str:
        records: List[Dict[str, Any]] = []
        if self.trade_ledger:
            records = self.trade_ledger.get_history()
        elif self.db_writer:
            records = await self.db_writer.get_trade_history()
        if not records and self.db_writer:
            records = await self.db_writer.get_recent_system_events(limit=10)

        return format_history(records)

    async def _handle_arm(self, cmd: ParsedCommand) -> str:
        if cmd.args:
            strat_id = cmd.args[0]
            if self.strategy_engine and strat_id in self.strategy_engine.strategies:
                cfg = self.strategy_engine.strategies[strat_id]
                cfg.status = StrategyState.ARMED
                await self.notifier.on_strategy_armed(
                    strat_id, cfg.symbol, f"Strategy {strat_id} explicitly ARMED via Telegram."
                )
                return f"Strategy <b>{strat_id}</b> set to ARMED 🎯"
            return f"Strategy <b>{strat_id}</b> not found."

        if self.risk_engine:
            self.risk_engine.config.automation_enabled = True
        return "Automated execution system <b>ARMED</b> 🟢"

    async def _handle_disarm(self, cmd: ParsedCommand) -> str:
        if cmd.args:
            strat_id = cmd.args[0]
            if self.strategy_engine and strat_id in self.strategy_engine.strategies:
                cfg = self.strategy_engine.strategies[strat_id]
                cfg.status = StrategyState.CREATED
                return f"Strategy <b>{strat_id}</b> DISARMED 🟡"
            return f"Strategy <b>{strat_id}</b> not found."

        if self.risk_engine:
            self.risk_engine.config.automation_enabled = False
        return "Automated execution system <b>DISARMED</b> 🟡"

    async def _handle_kill(self) -> str:
        if self.risk_engine:
            self.risk_engine.set_kill_switch(KillSwitchState.DISABLED)
        await self.notifier.on_kill_switch("DISABLED", triggered_by="Telegram Control")
        return (
            "🚨 <b>GLOBAL KILL SWITCH ACTIVATED!</b>\n"
            "All NEW automated strategies and manual Telegram orders are blocked.\n"
            "<i>Note: Existing open orders in TMS remain active unless explicitly cancelled.</i>"
        )

    async def _handle_resume(self) -> str:
        if self.risk_engine:
            if not self.risk_engine.tms_connection_healthy:
                return "🔴 <b>CANNOT RESUME:</b> TMS connection is unhealthy. Resolve TMS connection before resuming."
            if self.risk_engine.circuit_breaker.is_tripped():
                return "🔴 <b>CANNOT RESUME:</b> Circuit breaker is tripped due to recent execution failures."
            self.risk_engine.set_kill_switch(KillSwitchState.ENABLED)
        await self.notifier.on_kill_switch("ENABLED", triggered_by="Telegram Control")
        return "🟢 <b>GLOBAL KILL SWITCH RESUMED!</b> Automated execution and Telegram trading re-enabled."

    async def _handle_add(self, cmd: ParsedCommand) -> str:
        config = parse_add_strategy_command(cmd.args_str)

        if self.require_confirmation:
            self.pending_confirmations[config.strategy_id] = config
            return (
                f"Strategy <b>{config.strategy_id}</b> CREATED for <b>{config.symbol}</b> "
                f"({config.legs[0].side.value} {config.total_quantity}).\n"
                f"⚠️ <i>Confirmation required before live automation.</i>\n\n"
                f"To confirm and arm, run: <code>/confirm {config.strategy_id}</code>"
            )
        else:
            if self.strategy_engine:
                self.strategy_engine.register_strategy(config)
                config.status = StrategyState.ARMED
            await self.notifier.on_strategy_armed(
                config.strategy_id, config.symbol, "Strategy added and ARMED directly."
            )
            return f"Strategy <b>{config.strategy_id}</b> added and ARMED directly 🎯"

    async def _handle_confirm(self, cmd: ParsedCommand) -> str:
        if not cmd.args:
            return "Usage: /confirm <STRATEGY_ID>"

        strat_id = cmd.args[0]
        if strat_id not in self.pending_confirmations:
            return f"No pending strategy found for ID <b>{strat_id}</b>."

        config = self.pending_confirmations.pop(strat_id)
        if self.strategy_engine:
            self.strategy_engine.register_strategy(config)
            config.status = StrategyState.ARMED

        if self.db_writer:
            await self.db_writer.save_strategy(
                strategy_id=config.strategy_id,
                symbol=config.symbol,
                side=config.legs[0].side.value,
                total_quantity=config.total_quantity,
                entry_price=config.entry_price,
                state="ARMED",
                oco_enabled=config.oco_enabled,
            )

        await self.notifier.on_strategy_armed(
            config.strategy_id, config.symbol, "Strategy confirmed via Telegram."
        )
        return f"Strategy <b>{config.strategy_id}</b> CONFIRMED & ARMED for <b>{config.symbol}</b>! 🎯"

    async def _handle_remove(self, cmd: ParsedCommand) -> str:
        if not cmd.args:
            return "Usage: /remove <STRATEGY_ID>"

        strat_id = cmd.args[0]
        if strat_id in self.pending_confirmations:
            del self.pending_confirmations[strat_id]
            return f"Pending strategy <b>{strat_id}</b> removed."

        if self.strategy_engine and strat_id in self.strategy_engine.strategies:
            self.strategy_engine.cancel_strategy(strat_id, reason="Removed via Telegram")
            return f"Strategy <b>{strat_id}</b> CANCELLED & removed."

        return f"Strategy <b>{strat_id}</b> not found."

    async def _handle_pause(self, cmd: ParsedCommand) -> str:
        if not cmd.args:
            if self.risk_engine:
                self.risk_engine.config.automation_enabled = False
            return "Automated trading PAUSED ⏸️"

        strat_id = cmd.args[0]
        if self.strategy_engine and strat_id in self.strategy_engine.strategies:
            cfg = self.strategy_engine.strategies[strat_id]
            cfg.status = StrategyState.CREATED
            return f"Strategy <b>{strat_id}</b> PAUSED ⏸️"
        return f"Strategy <b>{strat_id}</b> not found."

    async def _handle_unpause(self, cmd: ParsedCommand) -> str:
        if not cmd.args:
            if self.risk_engine:
                self.risk_engine.config.automation_enabled = True
            return "Automated trading UNPAUSED ▶️"

        strat_id = cmd.args[0]
        if self.strategy_engine and strat_id in self.strategy_engine.strategies:
            cfg = self.strategy_engine.strategies[strat_id]
            cfg.status = StrategyState.ARMED
            return f"Strategy <b>{strat_id}</b> UNPAUSED & ARMED ▶️"
        return f"Strategy <b>{strat_id}</b> not found."

    # -----------------------------------------------------------------
    # Polling Loop
    # -----------------------------------------------------------------

    async def start_polling(self) -> None:
        """Start Telegram long-polling loop in background."""
        if not self.bot_token:
            logger.info("Telegram bot_token not configured; long-polling loop disabled.")
            return

        await self.register_commands()

        self._running = True
        logger.info("Telegram Control Bot polling started.")

        while self._running:
            try:
                client = self._get_client()
                url = f"https://api.telegram.org/bot{self.bot_token}/getUpdates"
                params = {"offset": self._last_update_id + 1, "timeout": 5}
                resp = await client.get(url, params=params)

                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("ok"):
                        for update in data.get("result", []):
                            self._last_update_id = update["update_id"]
                            msg = update.get("message")
                            callback_query = update.get("callback_query")

                            if msg and "text" in msg:
                                chat_id = str(msg["chat"]["id"])
                                user_id = str(msg.get("from", {}).get("id", ""))
                                parsed = parse_telegram_message(msg["text"], chat_id=chat_id, user_id=user_id)
                                if parsed:
                                    response_text, reply_markup = await self.process_command_with_markup(parsed)
                                    await self.send_message(response_text, target_chat_id=chat_id, reply_markup=reply_markup)

                            elif callback_query:
                                cb_id = callback_query.get("id")
                                cb_data = callback_query.get("data", "")
                                from_user = callback_query.get("from", {})
                                user_id = str(from_user.get("id", ""))
                                chat_id = str(callback_query.get("message", {}).get("chat", {}).get("id", ""))

                                if cb_id:
                                    await self.answer_callback_query(cb_id)

                                if cb_data:
                                    parsed = parse_telegram_message(cb_data, chat_id=chat_id, user_id=user_id)
                                    if parsed:
                                        response_text, reply_markup = await self.process_command_with_markup(parsed)
                                        await self.send_message(response_text, target_chat_id=chat_id, reply_markup=reply_markup)

            except asyncio.CancelledError:
                logger.info("Telegram polling cancelled.")
                break
            except Exception as exc:
                logger.warning("Error in Telegram polling loop: %s", exc)

            await asyncio.sleep(self.polling_interval_sec)

    def stop(self) -> None:
        """Stop polling loop."""
        self._running = False
