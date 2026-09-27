"""
Telegram Control Bot and User Interface Implementation.

Telegram is ONLY the user interface.
The low-latency trading hot path remains isolated:
Market Data -> Trigger Engine -> Risk Engine -> Execution Engine -> TMS.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

import httpx

from nepse_tms.analysis.signals import TechnicalSignalService
from nepse_tms.broker import AsyncBroker
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.errors import InsufficientQuantityError, InvalidPriceError, InvalidQuantityError, OrderRejected, ValidationError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState

from nepse_tms.ledger.engine import TradeLedger
from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import Holding, Order, Side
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
    format_gainers_losers,
    format_history,
    format_holdings_list,
    format_live_market,
    format_main_menu_text,
    format_order_review,
    format_orders,
    format_pnl,
    format_positions,
    format_scrip_details,
    format_system_status,
    format_top_turnover,
)
from nepse_tms.telegram.security import ConfirmationManager, ConfirmationToken, UserSessionManager, decrypt_credential, encrypt_credential

logger = logging.getLogger("nepse_tms.telegram.bot")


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

    async def send_message(self, text: str, target_chat_id: Optional[str] = None) -> bool:
        """Send HTML text message to Telegram safely."""
        cid = target_chat_id or self.chat_id
        if not self.bot_token or not cid:
            logger.debug("Telegram token or chat_id missing. Message skipped.")
            return False

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {"chat_id": cid, "text": text, "parse_mode": "HTML"}

        try:
            client = self._get_client()
            resp = await client.post(url, json=payload)
            return resp.status_code == 200
        except Exception as exc:
            logger.warning("Failed to send Telegram message: %s", exc)
            return False

    async def process_command(self, cmd: ParsedCommand) -> str:
        """
        Dispatch incoming parsed Telegram command.
        """
        user_id = cmd.user_id or "anonymous"
        session = self.session_manager.get_session(user_id, chat_id=cmd.chat_id)

        command_name = cmd.command
        response_text = ""
        success = True

        try:
            if command_name in ("/start", "/menu"):
                response_text = format_main_menu_text()

            elif command_name in ("/status", "status"):
                response_text = await self._handle_status()

            elif command_name == "/connect":
                response_text = await self._handle_connect(cmd, session)

            elif command_name in ("/disconnect", "disconnect"):
                self.session_manager.disconnect(user_id)
                response_text = "🔌 <b>TMS SESSION DISCONNECTED</b>\nCredentials and active session removed."

            elif command_name in ("/account", "account", "my account"):
                response_text = await self._handle_account(session)

            elif command_name in ("/holdings", "holdings", "my holdings"):
                response_text = await self._handle_holdings(session)

            elif command_name in ("/market", "live market"):
                response_text = await self._handle_market()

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

            elif command_name == "/buy":
                response_text = await self._handle_buy_review(cmd, session)

            elif command_name == "/sell":
                response_text = await self._handle_sell_review(cmd, session)

            elif command_name == "/confirm_order":
                response_text = await self._handle_confirm_order(cmd, user_id)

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

            elif command_name in ("/orders", "orders"):
                response_text = await self._handle_orders()

            elif command_name in ("/pnl", "p/l"):
                response_text = await self._handle_pnl()

            elif command_name in ("/history", "history"):
                response_text = await self._handle_history()

            else:
                response_text = f"Unknown command '{command_name}'. Type /start for menu."
                success = False

        except Exception as exc:
            logger.error("Error executing command %s: %s", command_name, exc)
            response_text = f"❌ Error processing command: {exc}"
            success = False

        if self.db_writer:
            await self.db_writer.log_telegram_command(
                chat_id=cmd.chat_id,
                user_id=cmd.user_id,
                command=command_name,
                arguments=cmd.args_str,
                response=response_text,
                success=success,
            )

        return response_text

    # -----------------------------------------------------------------
    # Command & Workflow Handlers
    # -----------------------------------------------------------------

    async def _handle_connect(self, cmd: ParsedCommand, session: Any) -> str:
        """
        Connect TMS account securely.
        NEVER logs or prints password in plaintext.
        """
        if len(cmd.args) < 2:
            return (
                "🔐 <b>CONNECT TMS ACCOUNT</b>\n\n"
                "Usage: <code>/connect &lt;USERNAME&gt; &lt;PASSWORD&gt;</code>\n\n"
                "<i>Note: Passwords are encrypted in memory and never logged or printed.</i>"
            )

        username = cmd.args[0]
        raw_password = cmd.args[1]

        try:
            if self.broker:
                account = await self.broker.authenticate(username, raw_password)
                session.is_authenticated = True
                session.tms_user_id = username
                session.encrypted_pass = encrypt_credential(raw_password)
                masked_user = self.session_manager.mask_account_id(username)
                await self.notifier.send_alert_async("TMS_CONNECTED", f"TMS account <b>{masked_user}</b> connected successfully.")
                return f"🟢 <b>TMS CONNECTED SUCCESSFULLY!</b>\nAccount: <code>{masked_user}</code>"
            else:
                session.is_authenticated = True
                session.tms_user_id = username
                session.encrypted_pass = encrypt_credential(raw_password)
                masked_user = self.session_manager.mask_account_id(username)
                return f"🟢 <b>TMS CONNECTED (Simulated)!</b>\nAccount: <code>{masked_user}</code>"

        except Exception as exc:
            logger.warning("TMS connection failed for user %s: %s", username, exc)
            return f"🔴 <b>TMS CONNECTION FAILED</b>\nCould not authenticate account. Please check your credentials."

    async def _handle_account(self, session: Any) -> str:
        connected = session.is_authenticated
        account_id = self.session_manager.mask_account_id(session.tms_user_id or "N/A")

        total_collat = 250_000.0
        avail_collat = 118_500.0
        used_collat = 131_500.0
        port_val = 372_400.0
        pnl = 8_240.0

        if self.broker and connected:
            try:
                acc = await self.broker.get_account()
                total_collat = acc.collateral or total_collat
                used_collat = acc.utilized_collateral or used_collat
                avail_collat = acc.available_collateral or (total_collat - used_collat)
            except Exception as exc:
                logger.warning("Failed to fetch account info from broker: %s", exc)

        return format_account_dashboard(
            connected=connected,
            account_id=account_id,
            collateral_total=total_collat,
            collateral_avail=avail_collat,
            collateral_used=used_collat,
            portfolio_val=port_val,
            todays_pnl=pnl,
        )

    async def _handle_holdings(self, session: Any) -> str:
        holdings: List[Dict[str, Any]] = []
        if self.broker:
            try:
                raw_h = await self.broker.get_positions(held_only=True)
                holdings = [h if isinstance(h, dict) else h.__dict__ for h in raw_h]
            except Exception as exc:
                logger.warning("Failed to fetch holdings: %s", exc)

        return format_holdings_list(holdings)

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
                market_status=summary.get("market_status", "OPEN 🟢"),
            )
            if summary.get("is_stale"):
                text += "\n\n⚠️ <b>MARKET_DATA_STALE</b>\n<i>Data is outdated. Live automated trading actions are paused.</i>"
            return text
        return format_live_market()

    async def _handle_scrip(self, cmd: ParsedCommand) -> str:
        if not cmd.args:
            return "Usage: /scrip <SYMBOL> (e.g. /scrip ABC)"
        symbol = cmd.args[0].upper()

        if self.market_provider:
            details = await self.market_provider.get_scrip_details(symbol)
            history = await self.market_provider.get_price_history(symbol)
            ltp = details.get("ltp", 568.0)
            tech = TechnicalSignalService.evaluate(symbol, ltp, price_history=history if history else None)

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
        return format_scrip_details(symbol=symbol, ltp=568.0, change_pct=8.02, volume=124500, turnover=70600000.0, tech_report=tech)

    async def _handle_signals(self, cmd: ParsedCommand) -> str:
        symbol = cmd.args[0].upper() if cmd.args else "ABC"
        if self.market_provider and self.market_provider.cache:
            tech = TechnicalSignalService.evaluate_from_cache(symbol, self.market_provider.cache)
            return tech.to_formatted_str()

        tech = TechnicalSignalService.evaluate(symbol, 568.0)
        return tech.to_formatted_str()


    async def _handle_buy_review(self, cmd: ParsedCommand, session: Any) -> str:
        if len(cmd.args) < 3:
            return "Usage: /buy <SYMBOL> <QUANTITY> <PRICE> [target=X] [sl=Y]"

        symbol = cmd.args[0].upper()
        try:
            qty = int(cmd.args[1])
            price = float(cmd.args[2])
        except ValueError:
            return "Invalid quantity or price. Example: /buy ABC 100 568"

        target = None
        stop_loss = None
        for tok in cmd.args[3:]:
            if "=" in tok:
                k, v = tok.split("=", 1)
                if k.lower() in ("target", "tp"):
                    target = float(v)
                elif k.lower() in ("sl", "stop"):
                    stop_loss = float(v)

        tok = self.confirmation_manager.create_token(
            user_id=session.user_id,
            action="BUY",
            symbol=symbol,
            side="BUY",
            quantity=qty,
            price=price,
            target=target,
            stop_loss=stop_loss,
        )

        review_text = format_order_review("BUY", symbol, "BUY", qty, price, target, stop_loss)
        return (
            f"{review_text}\n\n"
            f"To confirm buy order, run: <code>/confirm_order {tok.token_id}</code>"
        )

    async def _handle_sell_review(self, cmd: ParsedCommand, session: Any) -> str:
        if len(cmd.args) < 3:
            return "Usage: /sell <SYMBOL> <QUANTITY> <PRICE>"

        symbol = cmd.args[0].upper()
        try:
            qty = int(cmd.args[1])
            price = float(cmd.args[2])
        except ValueError:
            return "Invalid quantity or price. Example: /sell ABC 100 568"

        tok = self.confirmation_manager.create_token(
            user_id=session.user_id,
            action="SELL",
            symbol=symbol,
            side="SELL",
            quantity=qty,
            price=price,
        )

        review_text = format_order_review("SELL", symbol, "SELL", qty, price)
        return (
            f"{review_text}\n\n"
            f"To confirm sell order, run: <code>/confirm_order {tok.token_id}</code>"
        )

    async def _handle_confirm_order(self, cmd: ParsedCommand, user_id: str) -> str:
        if not cmd.args:
            return "Usage: /confirm_order <TOKEN_ID>"

        token_id = cmd.args[0]
        tok = self.confirmation_manager.consume_token(token_id, user_id)
        if not tok:
            return "🚫 <b>ORDER CONFIRMATION FAILED</b>\nToken is invalid, expired (60s limit), or belongs to another user."

        # Mandatory Risk Engine Validation
        if self.risk_engine:
            price_evt = None
            if self.market_provider:
                price_evt = await self.market_provider.latest_price(tok.symbol)

            free_qty = None
            collateral = None
            if self.broker:
                try:
                    positions = await self.broker.get_positions(held_only=True)
                    for pos in positions:
                        p_sym = pos.symbol if hasattr(pos, "symbol") else pos.get("symbol", "")
                        if p_sym.upper() == tok.symbol.upper():
                            free_qty = float(pos.free_quantity if hasattr(pos, "free_quantity") else pos.get("free_quantity", 0))
                            break
                    account_info = await self.broker.get_account()
                    if account_info and hasattr(account_info, "collateral"):
                        collateral = float(account_info.collateral)
                    elif isinstance(account_info, dict):
                        collateral = float(account_info.get("collateral", 0.0))
                except Exception as exc:
                    logger.debug("Non-critical error fetching account/positions for risk check: %s", exc)

            side_enum = Side.BUY if tok.side.upper() == "BUY" else Side.SELL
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
                return f"🚫 <b>ORDER BLOCKED BY RISK ENGINE</b>\n{risk_result.reason}"

        # Dispatch order via Execution Engine (or direct Broker fallback)
        try:
            side_enum = Side.BUY if tok.side.upper() == "BUY" else Side.SELL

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
                    await self.notifier.on_order_submitted(
                        record.exchange_order_id or "ORD-1", tok.symbol, tok.side, tok.quantity, tok.price
                    )
                    return f"✅ <b>ORDER SUBMITTED TO TMS</b>\nSymbol: {tok.symbol} | {tok.side} {tok.quantity} @ Rs {tok.price:.1f}"
                elif record.state == ExecutionOrderState.UNKNOWN:
                    return f"⚠️ <b>ORDER STATE UNKNOWN</b>\nOrder status is uncertain due to timeout. Reconciling with TMS...\nReason: {record.message}"
                else:
                    return f"🚫 <b>ORDER BLOCKED BY RISK ENGINE</b>\n{record.message}"

            elif self.broker:
                res = await self.broker.place_order(
                    side=tok.side,
                    symbol=tok.symbol,
                    quantity=tok.quantity,
                    price=tok.price,
                )
                if res.submitted:
                    await self.notifier.on_order_submitted(
                        res.exchange_order_id or "ORD-1", tok.symbol, tok.side, tok.quantity, tok.price
                    )
                    return f"✅ <b>ORDER SUBMITTED TO TMS</b>\nSymbol: {tok.symbol} | {tok.side} {tok.quantity} @ Rs {tok.price:.1f}"
                else:
                    return f"🚫 <b>ORDER BLOCKED BY BROKER</b>\nReason: {res.message}"
            else:
                return f"✅ <b>ORDER SUBMITTED (Paper)!</b>\nSymbol: {tok.symbol} | {tok.side} {tok.quantity} @ Rs {tok.price:.1f}"


        except (ValidationError, InvalidQuantityError, InvalidPriceError, InsufficientQuantityError, OrderRejected) as exc:
            return f"🚫 <b>ORDER BLOCKED BY RISK ENGINE</b>\nReason: {exc}"
        except Exception as exc:
            logger.error("Unexpected error submitting order via Telegram: %s", exc)
            return "🔴 <b>EXECUTION ERROR</b>\nOrder submission failed due to internal error."

    async def _handle_status(self) -> str:
        system_status = "RUNNING 🟢"
        market_data_status = "OK 🟢"
        tms_status = "CONNECTED 🟢"
        execution_status = "ACTIVE 🟢"
        armed_count = 0
        kill_switch = "ENABLED"
        cb_tripped = False
        recent_orders: List[Dict[str, Any]] = []

        if self.risk_engine:
            kill_switch = self.risk_engine.kill_switch_state.value
            cb_tripped = self.risk_engine.circuit_breaker.is_tripped()
            if not self.risk_engine.config.automation_enabled:
                execution_status = "DISARMED 🟡"
            if not self.risk_engine.tms_connection_healthy:
                tms_status = "UNHEALTHY 🔴"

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
            market_data_status=market_data_status,
            tms_status=tms_status,
            execution_status=execution_status,
            armed_strategies_count=armed_count,
            kill_switch_state=kill_switch,
            circuit_breaker_tripped=cb_tripped,
            recent_orders=recent_orders,
        )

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
                config.strategy_id, config.symbol, f"Strategy added and ARMED directly."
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

    async def _handle_orders(self) -> str:
        orders: List[Dict[str, Any]] = []
        if self.broker and hasattr(self.broker, "get_orders"):
            try:
                ord_objs = await self.broker.get_orders()
                orders = [o if isinstance(o, dict) else o.__dict__ for o in ord_objs]
            except Exception as exc:
                logger.warning("Failed to fetch orders from broker: %s", exc)

        if not orders and self.db_writer:
            orders = await self.db_writer.get_all_orders()

        return format_orders(orders)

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


    # -----------------------------------------------------------------
    # Polling Loop
    # -----------------------------------------------------------------

    async def start_polling(self) -> None:
        """Start Telegram long-polling loop in background."""
        if not self.bot_token:
            logger.info("Telegram bot_token not configured; long-polling loop disabled.")
            return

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
                            if msg and "text" in msg:
                                chat_id = str(msg["chat"]["id"])
                                user_id = str(msg.get("from", {}).get("id", ""))
                                parsed = parse_telegram_message(msg["text"], chat_id=chat_id, user_id=user_id)
                                if parsed:
                                    response_text = await self.process_command(parsed)
                                    await self.send_message(response_text, target_chat_id=chat_id)

            except asyncio.CancelledError:
                logger.info("Telegram polling cancelled.")
                break
            except Exception as exc:
                logger.warning("Error in Telegram polling loop: %s", exc)

            await asyncio.sleep(self.polling_interval_sec)

    def stop(self) -> None:
        """Stop polling loop."""
        self._running = False
