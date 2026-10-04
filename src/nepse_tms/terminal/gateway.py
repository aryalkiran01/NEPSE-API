"""
Shared Terminal Execution Gateway.

Connects the Textual Terminal UI exclusively to the shared HotPathExecutionEngine,
RiskEngine, ConfirmationManager, and AsyncDatabaseWriter.

CRITICAL ARCHITECTURAL CONSTRAINTS:
- ZERO direct broker calls.
- ZERO direct TMS POST calls.
- Enforces strict LIVE confirmation token generation, single-use validation, and expiration.
- Enforces LIVE SELL fresh holdings revalidation (LIVE_SELL_REVALIDATE_HOLDINGS=true).
- Logs structured execution events with source="terminal" (redacting secrets).
- Respects concurrent execution locks and idempotency.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from nepse_tms.errors import OrderRejected, UnknownOrderStateError, ValidationError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord
from nepse_tms.models import OrderMode, OrderType, Side
from nepse_tms.modes.enums import TradingMode
from nepse_tms.monitoring.structured_logger import redact_secrets
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.strategy.models import ExecutionIntent
from nepse_tms.telegram.security import ConfirmationManager, ConfirmationToken

logger = logging.getLogger("nepse_tms.terminal.gateway")


class TerminalExecutionGateway:
    """
    Shared gateway for all terminal-originated commands.
    Delegates strictly to HotPathExecutionEngine and RiskEngine.
    """

    def __init__(
        self,
        execution_engine: HotPathExecutionEngine,
        risk_engine: RiskEngine,
        mode: TradingMode = TradingMode.PAPER,
        confirmation_manager: Optional[ConfirmationManager] = None,
        db_writer: Optional[Any] = None,
        user_id: str = "terminal_user",
    ) -> None:
        self.execution_engine = execution_engine
        self.risk_engine = risk_engine
        self.mode = mode
        self.confirmation_manager = confirmation_manager or ConfirmationManager()
        self.db_writer = db_writer
        self.user_id = user_id
        self._audit_logs: List[Dict[str, Any]] = []

    def set_mode(self, mode: TradingMode) -> None:
        self.mode = mode

    async def log_event(self, event: str, result: str, details: Optional[Dict[str, Any]] = None) -> None:
        """Log a structured audit event originating from the terminal."""
        ts = time.strftime("%H:%M:%S")
        safe_details = redact_secrets(details or {})
        entry = {
            "time": ts,
            "source": "terminal",
            "event": event,
            "result": result,
            "details": safe_details,
        }
        self._audit_logs.append(entry)
        if len(self._audit_logs) > 500:
            self._audit_logs.pop(0)

        if self.db_writer:
            try:
                await self.db_writer.write_audit_log(
                    user_id=self.user_id,
                    action=f"TERMINAL_{event}",
                    details=f"result={result} data={safe_details}",
                    mode=self.mode.value,
                )
            except Exception as exc:
                logger.debug("Failed to record terminal audit log in db: %s", exc)

    def get_audit_logs(self) -> List[Dict[str, Any]]:
        return list(self._audit_logs)

    async def validate_preflight(
        self,
        symbol: str,
        side: Side,
        quantity: int,
        price: float,
        order_mode: OrderMode = OrderMode.NORMAL,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Run RiskEngine preflight checks prior to opening confirmation dialog or dispatching order.
        """
        sym = symbol.strip().upper()

        # Check LIVE gates if in LIVE mode
        if self.mode == TradingMode.LIVE:
            allow_live = os.getenv("ALLOW_LIVE_TRADING", "false").lower() in ("true", "1", "yes")
            if not allow_live:
                msg = "LIVE_TRADING_DISABLED: Set ALLOW_LIVE_TRADING=true in environment."
                await self.log_event("PREFLIGHT", "REJECTED", {"symbol": sym, "reason": msg})
                return False, msg, {}

            if not self.risk_engine.config.automation_enabled:
                msg = "RISK_GATE_FAIL: Execution automation is disarmed."
                await self.log_event("PREFLIGHT", "REJECTED", {"symbol": sym, "reason": msg})
                return False, msg, {}

        # 1. LIVE SELL fresh holdings revalidation gate
        if self.mode == TradingMode.LIVE and side == Side.SELL:
            revalidate = os.getenv("LIVE_SELL_REVALIDATE_HOLDINGS", "true").lower() in ("true", "1", "yes")
            if revalidate:
                try:
                    # Query fresh TMS holdings explicitly without relying on stale cache
                    if hasattr(self.execution_engine.broker, "get_free_quantity"):
                        free_qty = await self.execution_engine.broker.get_free_quantity(sym, use_cache=False)
                    else:
                        free_qty = 0
                except Exception as exc:
                    msg = f"LIVE_SELL_REVALIDATION_FAILED: Unable to query fresh TMS holdings: {exc}"
                    await self.log_event("PREFLIGHT", "REJECTED", {"symbol": sym, "reason": msg})
                    return False, msg, {}

                if free_qty is None or free_qty < quantity:
                    msg = (
                        f"LIVE_SELL_REJECTED: Insufficient available quantity ({free_qty or 0} < {quantity}) "
                        f"verified against fresh TMS holdings."
                    )
                    await self.log_event("PREFLIGHT", "REJECTED", {"symbol": sym, "reason": msg})
                    return False, msg, {"free_quantity": free_qty}

        # 2. Risk Engine Order Validation
        risk_res = self.risk_engine.validate_order(
            user_id=self.user_id,
            symbol=sym,
            side=side,
            quantity=quantity,
            price=price,
            order_mode=order_mode,
        )

        if not risk_res.passed:
            reasons = f"{risk_res.reason}: {', '.join(risk_res.failed_checks)}" if risk_res.failed_checks else risk_res.reason
            await self.log_event("RISK_CHECK", "REJECTED", {"symbol": sym, "reasons": reasons})
            return False, f"RISK_REJECTED: {reasons}", {"risk_result": risk_res}

        await self.log_event("RISK_CHECK", "PASSED", {"symbol": sym, "quantity": quantity, "price": price})
        return True, "Preflight checks passed", {"risk_result": risk_res}

    def request_live_confirmation(
        self,
        symbol: str,
        side: Side,
        quantity: int,
        price: float,
        order_mode: OrderMode = OrderMode.NORMAL,
    ) -> ConfirmationToken:
        """Generate a single-use bound confirmation token for LIVE order execution."""
        sym = symbol.strip().upper()
        token = self.confirmation_manager.create_token(
            user_id=self.user_id,
            action=f"{side.name}_{sym}",
            symbol=sym,
            side=str(side.name),
            quantity=quantity,
            price=price,
            order_mode=order_mode.value,
            ttl_sec=60.0,
        )
        return token

    async def submit_order(
        self,
        symbol: str,
        side: Side,
        quantity: int,
        price: float,
        order_mode: OrderMode = OrderMode.NORMAL,
        confirmation_token: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> ExecutionRecord:
        """
        Submit manual order strictly through HotPathExecutionEngine.
        """
        sym = symbol.strip().upper()

        # LIVE Confirmation Gate
        if self.mode == TradingMode.LIVE:
            if not confirmation_token:
                msg = "LIVE confirmation required. Single-use token missing."
                await self.log_event("ORDER_SUBMIT", "REJECTED", {"symbol": sym, "reason": msg})
                return ExecutionRecord(
                    execution_id=idempotency_key or f"term_err_{int(time.time()*1000)}",
                    strategy_id=None,
                    leg_id=None,
                    symbol=sym,
                    side=side,
                    quantity=quantity,
                    price=price,
                    state=ExecutionOrderState.REJECTED,
                    message=msg,
                )

            token_data = self.confirmation_manager.consume_token(
                token_id=confirmation_token, user_id=self.user_id
            )
            if not token_data:
                msg = "LIVE confirmation token is invalid, expired, or already used."
                await self.log_event("ORDER_SUBMIT", "REJECTED", {"symbol": sym, "reason": msg})
                return ExecutionRecord(
                    execution_id=idempotency_key or f"term_err_{int(time.time()*1000)}",
                    strategy_id=None,
                    leg_id=None,
                    symbol=sym,
                    side=side,
                    quantity=quantity,
                    price=price,
                    state=ExecutionOrderState.REJECTED,
                    message=msg,
                )

            # Strict Payload Binding Check
            if (
                token_data.symbol.upper() != sym
                or token_data.side.upper() not in (side.name, str(side.value))
                or token_data.quantity != quantity
                or token_data.price != price
            ):
                msg = "LIVE confirmation token payload mismatch (order parameters were modified)."
                await self.log_event("ORDER_SUBMIT", "REJECTED", {"symbol": sym, "reason": msg})
                return ExecutionRecord(
                    execution_id=idempotency_key or f"term_err_{int(time.time()*1000)}",
                    strategy_id=None,
                    leg_id=None,
                    symbol=sym,
                    side=side,
                    quantity=quantity,
                    price=price,
                    state=ExecutionOrderState.REJECTED,
                    message=msg,
                )

        exec_key = idempotency_key or f"term_{self.user_id}_{sym}_{side.value}_{int(time.time()*1000)}"

        try:
            # Enforce execution engine idempotency lock if idempotency_key is provided
            lock = self.execution_engine._get_exec_lock(exec_key)
            async with lock:
                if exec_key in self.execution_engine._in_flight_executions or exec_key in self.execution_engine._completed_executions:
                    msg = f"DUPLICATE_EXECUTION: Execution key {exec_key} is already in-flight or executed."
                    await self.log_event("ORDER_SUBMIT", "REJECTED", {"symbol": sym, "reason": msg})
                    return ExecutionRecord(
                        execution_id=exec_key,
                        strategy_id=None,
                        leg_id=None,
                        symbol=sym,
                        side=side,
                        quantity=quantity,
                        price=price,
                        state=ExecutionOrderState.REJECTED,
                        message=msg,
                    )

                self.execution_engine._in_flight_executions.add(exec_key)
                try:
                    await self.log_event(
                        "ORDER_SUBMIT",
                        f"DISPATCHING_{self.mode.value}",
                        {"symbol": sym, "side": side.value, "quantity": quantity, "price": price, "exec_id": exec_key},
                    )

                    mode_str = order_mode.value if hasattr(order_mode, "value") else str(order_mode)
                    record = await self.execution_engine.execute_manual_order(
                        user_id=self.user_id,
                        symbol=sym,
                        side=side,
                        quantity=quantity,
                        price=price,
                        order_mode=mode_str,
                    )
                    self.execution_engine._completed_executions.add(exec_key)

                    res_str = record.state.value
                    await self.log_event(
                        "ORDER_RESULT",
                        res_str,
                        {
                            "symbol": sym,
                            "exec_id": record.execution_id,
                            "tms_order_id": record.exchange_order_id,
                            "state": record.state.value,
                            "message": record.message,
                        },
                    )
                    return record
                finally:
                    self.execution_engine._in_flight_executions.discard(exec_key)

        except UnknownOrderStateError as exc:
            msg = f"ORDER STATUS UNKNOWN: TMS request timed out. Reconciliation required. {exc}"
            await self.log_event("ORDER_RESULT", "UNKNOWN", {"symbol": sym, "error": str(exc)})
            return ExecutionRecord(
                execution_id=exec_key,
                strategy_id=None,
                leg_id=None,
                symbol=sym,
                side=side,
                quantity=quantity,
                price=price,
                state=ExecutionOrderState.UNKNOWN,
                message=msg,
                reconciliation_required=True,
            )
        except Exception as exc:
            msg = f"Execution error: {exc}"
            await self.log_event("ORDER_RESULT", "ERROR", {"symbol": sym, "error": str(exc)})
            return ExecutionRecord(
                execution_id=exec_key,
                strategy_id=None,
                leg_id=None,
                symbol=sym,
                side=side,
                quantity=quantity,
                price=price,
                state=ExecutionOrderState.REJECTED,
                message=msg,
            )
