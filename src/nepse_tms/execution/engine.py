"""
Hot-Path Execution Engine Integration.

Pipeline: PriceEvent -> Strategy -> Risk -> Broker
"""

from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional

from nepse_tms.broker import AsyncBroker
from nepse_tms.errors import (
    OrderRejected,
    UnknownOrderStateError,
    ValidationError,
)
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord, HotPathMetrics
from nepse_tms.market.events import PriceEvent
from nepse_tms.models import AccountSnapshot, Side
from nepse_tms.risk import RiskEngine
from nepse_tms.strategy import StrategyEngine
from nepse_tms.strategy.models import ExecutionIntent

logger = logging.getLogger("nepse_tms.execution.engine")


from nepse_tms.execution.reconciliation import StateStore


class HotPathExecutionEngine:
    """
    Minimal, high-speed execution coordinator connecting Market Data -> Strategy -> Risk -> Broker.

    CRITICAL PATH CONSTRAINTS:
    - Zero DB writes or reads
    - Zero Telegram / AI / UI calls
    - Minimal in-memory hot path dispatch
    - Unknown state on HTTP timeouts with mandatory reconciliation flag
    """

    def __init__(
        self,
        strategy_engine: StrategyEngine,
        risk_engine: RiskEngine,
        broker: AsyncBroker,
        store: StateStore | None = None,
    ) -> None:
        self.strategy_engine = strategy_engine
        self.risk_engine = risk_engine
        self.broker = broker
        self.store = store
        self.execution_records: Dict[str, ExecutionRecord] = {}

    async def on_price_event(self, event: PriceEvent) -> List[ExecutionRecord]:
        """
        Hot path entry point: Ingest PriceEvent and process end-to-end execution pipeline.
        """
        # 1. Strategy Engine trigger detection
        intents = self.strategy_engine.on_price_event(event)
        if not intents:
            return []

        records: List[ExecutionRecord] = []
        for intent in intents:
            record = await self._process_intent(intent, event)
            if record:
                records.append(record)

        return records

    async def _process_intent(
        self, intent: ExecutionIntent, price_event: PriceEvent
    ) -> ExecutionRecord:
        t_trigger = intent.timestamp_ns
        strategy = self.strategy_engine.strategies.get(intent.strategy_id)

        record = ExecutionRecord(
            execution_id=intent.execution_id,
            strategy_id=intent.strategy_id,
            leg_id=intent.leg_id,
            symbol=intent.symbol,
            side=intent.side,
            quantity=intent.quantity,
            price=intent.limit_price,
            state=ExecutionOrderState.SUBMITTING,
            intent=intent,
        )

        if not strategy:
            record.state = ExecutionOrderState.REJECTED
            record.message = f"Strategy {intent.strategy_id} not found"
            self.execution_records[record.execution_id] = record
            return record

        # 2. Risk Engine Validation
        try:
            try:
                free_qty = await self.broker.get_free_quantity(intent.symbol, use_cache=True)
            except TypeError:
                free_qty = await self.broker.get_free_quantity(intent.symbol)
        except Exception as exc:
            record.state = ExecutionOrderState.REJECTED
            record.message = f"Failed to retrieve free quantity for {intent.symbol}: {exc}"
            self.circuit_breaker_record_failure()
            self.execution_records[record.execution_id] = record
            return record

        try:
            try:
                sec = await self.broker.get_security(intent.symbol, use_cache=True)
            except TypeError:
                sec = await self.broker.get_security(intent.symbol)
        except Exception as exc:
            record.state = ExecutionOrderState.REJECTED
            record.message = f"Failed to retrieve security master for {intent.symbol}: {exc}"
            self.circuit_breaker_record_failure()
            self.execution_records[record.execution_id] = record
            return record

        risk_res = self.risk_engine.validate_intent(

            intent=intent,
            strategy=strategy,
            price_event=price_event,
            free_quantity=free_qty,
            board_lot=sec.board_lot,
            max_allowed_qty=sec.max_quantity,
        )

        t_risk_done = time.perf_counter_ns()

        if not risk_res.passed:
            record.state = ExecutionOrderState.REJECTED
            record.message = risk_res.reason
            self.circuit_breaker_record_failure()
            self.execution_records[record.execution_id] = record
            return record

        # 3. Order Placement via Broker Interface
        t_req_start = time.perf_counter_ns()
        try:
            order_res = await self.broker.place_order(
                side=intent.side,
                symbol=intent.symbol,
                quantity=intent.quantity,
                price=intent.limit_price,
            )
            t_resp_done = time.perf_counter_ns()

            metrics = HotPathMetrics(
                trigger_timestamp_ns=t_trigger,
                risk_completion_timestamp_ns=t_risk_done,
                request_timestamp_ns=t_req_start,
                response_timestamp_ns=t_resp_done,
            )
            record.metrics = metrics

            if order_res.submitted:
                record.state = ExecutionOrderState.SUBMITTED
                record.exchange_order_id = order_res.exchange_order_id
                record.message = order_res.message
                self.risk_engine.record_trade_execution(intent.execution_id)
                self.risk_engine.circuit_breaker.record_success()
            else:
                record.state = ExecutionOrderState.REJECTED
                record.message = order_res.message or "Broker refused submission"
                self.circuit_breaker_record_failure()

        except UnknownOrderStateError as exc:
            t_resp_done = time.perf_counter_ns()
            metrics = HotPathMetrics(
                trigger_timestamp_ns=t_trigger,
                risk_completion_timestamp_ns=t_risk_done,
                request_timestamp_ns=t_req_start,
                response_timestamp_ns=t_resp_done,
            )
            record.metrics = metrics

            # CRITICAL: UNKNOWN order state handling
            record.state = ExecutionOrderState.UNKNOWN
            record.reconciliation_required = True
            record.message = str(exc)
            logger.critical(
                "Order %s state UNKNOWN after timeout/network error: %s",
                intent.execution_id,
                exc,
            )
            self.circuit_breaker_record_failure()

        except (ValidationError, OrderRejected) as exc:
            t_resp_done = time.perf_counter_ns()
            record.state = ExecutionOrderState.REJECTED
            record.message = str(exc)
            self.circuit_breaker_record_failure()

        except Exception as exc:
            t_resp_done = time.perf_counter_ns()
            record.state = ExecutionOrderState.REJECTED
            record.message = f"Unexpected execution error: {exc}"
            self.circuit_breaker_record_failure()

        self.execution_records[record.execution_id] = record
        if self.store:
            self.store.save_execution_record(record)
        return record

    async def execute_manual_order(
        self,
        user_id: str,
        symbol: str,
        side: Side,
        quantity: int,
        price: float,
        price_event: Optional[PriceEvent] = None,
        free_quantity: Optional[float] = None,
        available_collateral: Optional[float] = None,
        order_mode: str = "NORMAL",
        previous_close: Optional[float] = None,
    ) -> ExecutionRecord:
        """
        Execute a manual order (e.g. from Telegram) through the exact same Risk Engine -> Broker pipeline.
        Tracks nanosecond metrics, order states (SUBMITTING, SUBMITTED, ACCEPTED, FILLED, REJECTED, UNKNOWN),
        and handles unknown timeout states safely.
        """
        t_trigger = time.perf_counter_ns()
        exec_id = f"exec-{user_id[:8] if user_id else 'anon'}-{time.perf_counter_ns()}"

        record = ExecutionRecord(
            execution_id=exec_id,
            symbol=symbol.strip().upper(),
            state=ExecutionOrderState.SUBMITTING,
            user_id=user_id,
            side=side,
            quantity=quantity,
            price=price,
            order_mode=order_mode,
        )

        dpr_low: Optional[float] = None
        dpr_high: Optional[float] = None
        tick_size: Optional[float] = None
        board_lot: int = 1
        max_allowed_qty: int = 100000

        # Refresh account data and security metadata from broker if available
        if self.broker:
            try:
                if hasattr(self.broker, "get_security"):
                    sec = await self.broker.get_security(symbol)
                    if sec:
                        dpr_low = sec.dpr_low
                        dpr_high = sec.dpr_high
                        tick_size = sec.tick_size
                        if sec.board_lot:
                            board_lot = sec.board_lot
                        if sec.max_quantity:
                            max_allowed_qty = sec.max_quantity
                        if previous_close is None and getattr(sec, "previous_close", None) is not None:
                            previous_close = sec.previous_close

                if previous_close is None and hasattr(self.broker, "get_previous_close"):
                    try:
                        pc = await self.broker.get_previous_close(symbol)
                        if pc is not None and isinstance(pc, (int, float)):
                            previous_close = float(pc)
                    except Exception:
                        pass

                snap = None
                if hasattr(self.broker, "get_account_snapshot"):
                    s = await self.broker.get_account_snapshot()
                    if isinstance(s, AccountSnapshot):
                        snap = s

                if side == Side.BUY:
                    if snap is not None:
                        available_collateral = snap.available_collateral
                    elif available_collateral is None and hasattr(self.broker, "get_account"):
                        acc = await self.broker.get_account()
                        if acc is not None and not isinstance(acc, tuple):
                            if getattr(acc, "available_collateral", None) is not None and isinstance(getattr(acc, "available_collateral", None), (int, float)):
                                available_collateral = float(acc.available_collateral)
                            elif getattr(acc, "collateral", None) is not None and isinstance(getattr(acc, "collateral", None), (int, float)):
                                available_collateral = float(acc.collateral)
                elif side == Side.SELL:
                    if free_quantity is None:
                        if snap is not None:
                            free_quantity = snap.get_free_quantity(symbol)
                        elif hasattr(self.broker, "get_free_quantity"):
                            fq = await self.broker.get_free_quantity(symbol)
                            if fq is not None and isinstance(fq, (int, float)):
                                free_quantity = float(fq)
            except Exception as exc:
                logger.debug("Failed to auto-refresh broker metadata in execution engine: %s", exc)

        if previous_close is None and price_event:
            if price_event.close_price is not None and price_event.close_price > 0:
                previous_close = price_event.close_price

        # 1. Risk Engine Validation
        risk_res = self.risk_engine.validate_order(
            user_id=user_id,
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=price,
            price_event=price_event,
            free_quantity=free_quantity,
            available_collateral=available_collateral,
            board_lot=board_lot,
            max_allowed_qty=max_allowed_qty,
            order_mode=order_mode,
            dpr_low=dpr_low,
            dpr_high=dpr_high,
            tick_size=tick_size,
            reservation_id=exec_id,
            previous_close=previous_close,
        )

        t_risk_done = time.perf_counter_ns()

        if not risk_res.passed:
            record.state = ExecutionOrderState.REJECTED
            record.message = risk_res.reason
            self.circuit_breaker_record_failure()
            self.execution_records[record.execution_id] = record
            if self.store:
                self.store.save_execution_record(record)
            return record

        # 2. Broker Order Submission
        t_req_start = time.perf_counter_ns()
        try:
            try:
                if str(order_mode).upper() == "AMO" and hasattr(self.broker, "after_market_order"):
                    order_res = await self.broker.after_market_order(
                        side=side,
                        symbol=symbol,
                        quantity=quantity,
                        price=price,
                    )
                else:
                    order_res = await self.broker.place_order(
                        side=side,
                        symbol=symbol,
                        quantity=quantity,
                        price=price,
                        order_mode=order_mode,
                    )
                t_resp_done = time.perf_counter_ns()

                metrics = HotPathMetrics(
                    trigger_timestamp_ns=t_trigger,
                    risk_completion_timestamp_ns=t_risk_done,
                    request_timestamp_ns=t_req_start,
                    response_timestamp_ns=t_resp_done,
                )
                record.metrics = metrics
                record.broker_response = getattr(order_res, "__dict__", {"submitted": getattr(order_res, "submitted", False)})

                if order_res.submitted:
                    record.state = ExecutionOrderState.SUBMITTED
                    record.exchange_order_id = order_res.exchange_order_id
                    record.message = order_res.message or "Order submitted to broker"
                    self.risk_engine.record_trade_execution(record.execution_id)
                    self.risk_engine.circuit_breaker.record_success()
                else:
                    record.state = ExecutionOrderState.REJECTED
                    record.message = order_res.message or "Broker refused submission"
                    self.circuit_breaker_record_failure()

            except UnknownOrderStateError as exc:
                t_resp_done = time.perf_counter_ns()
                metrics = HotPathMetrics(
                    trigger_timestamp_ns=t_trigger,
                    risk_completion_timestamp_ns=t_risk_done,
                    request_timestamp_ns=t_req_start,
                    response_timestamp_ns=t_resp_done,
                )
                record.metrics = metrics
                record.state = ExecutionOrderState.UNKNOWN
                record.reconciliation_required = True
                record.message = str(exc)
                logger.critical("Manual order %s state UNKNOWN after timeout: %s", exec_id, exc)
                self.circuit_breaker_record_failure()

            except (ValidationError, OrderRejected) as exc:
                t_resp_done = time.perf_counter_ns()
                record.state = ExecutionOrderState.REJECTED
                record.message = str(exc)
                self.circuit_breaker_record_failure()

            except Exception as exc:
                t_resp_done = time.perf_counter_ns()
                record.state = ExecutionOrderState.REJECTED
                record.message = f"Unexpected execution error: {exc}"
                self.circuit_breaker_record_failure()

        finally:
            if side == Side.SELL and self.risk_engine:
                user_key = f"{user_id}:{symbol.strip().upper()}"
                self.risk_engine.reservation_manager.release(user_key, exec_id)

        self.execution_records[record.execution_id] = record
        if self.store:
            self.store.save_execution_record(record)
        return record


    def circuit_breaker_record_failure(self) -> None:
        self.risk_engine.circuit_breaker.record_failure()

    async def reconcile_unknown_orders(self) -> Dict[str, ExecutionOrderState]:
        """
        Reconciliation handler to inspect TMS and resolve UNKNOWN orders.
        Never resubmits an order blindly.
        """
        unknown_records = [
            r for r in self.execution_records.values() if r.state == ExecutionOrderState.UNKNOWN
        ]
        resolved: Dict[str, ExecutionOrderState] = {}

        if not unknown_records:
            return resolved

        reconcile_report = await self.broker.reconcile()

        for rec in unknown_records:
            # Check open orders
            matching_order = next(
                (o for o in reconcile_report.orders if o.symbol.upper() == rec.symbol.upper()), None
            )
            if matching_order:
                rec.exchange_order_id = matching_order.exchange_order_id
                rec.state = ExecutionOrderState.ACCEPTED if matching_order.is_open else ExecutionOrderState.FILLED
                rec.reconciliation_required = False
                resolved[rec.execution_id] = rec.state
                logger.info("Reconciled UNKNOWN order %s -> %s", rec.execution_id, rec.state.value)
            else:
                # Order not present on exchange
                rec.state = ExecutionOrderState.REJECTED
                rec.reconciliation_required = False
                resolved[rec.execution_id] = ExecutionOrderState.REJECTED
                logger.info("Reconciled UNKNOWN order %s -> REJECTED (not on exchange)", rec.execution_id)

        return resolved
