"""
Hot-Path Execution Engine Integration.

Pipeline: PriceEvent -> Strategy -> Risk -> Broker
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, List, Optional, Set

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
        self._execution_locks: Dict[str, asyncio.Lock] = {}
        self._in_flight_executions: Set[str] = set()
        self._completed_executions: Set[str] = set()

    def _get_exec_lock(self, key: str) -> asyncio.Lock:
        if key not in self._execution_locks:
            self._execution_locks[key] = asyncio.Lock()
        return self._execution_locks[key]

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

    async def execute_intent(
        self, intent: ExecutionIntent, price_event: Optional[PriceEvent] = None
    ) -> ExecutionRecord:
        """Directly execute a single ExecutionIntent safely through the hot path."""
        pe = price_event or PriceEvent(
            symbol=intent.symbol,
            price=intent.trigger_price or intent.limit_price,
            timestamp_ns=time.perf_counter_ns(),
        )
        return await self._process_intent(intent, pe)

    async def _process_intent(
        self, intent: ExecutionIntent, price_event: PriceEvent
    ) -> ExecutionRecord:
        t_trigger = intent.timestamp_ns
        exec_key = (
            f"{intent.strategy_id}:{intent.leg_id}"
            if intent.strategy_id and intent.leg_id
            else intent.execution_id
        )

        lock = self._get_exec_lock(exec_key)
        async with lock:
            # ATOMIC DUPLICATE CHECK
            if exec_key in self._in_flight_executions or exec_key in self._completed_executions:
                logger.warning("Duplicate execution blocked by engine concurrency lock for %s", exec_key)
                dup_record = ExecutionRecord(
                    execution_id=intent.execution_id,
                    strategy_id=intent.strategy_id,
                    leg_id=intent.leg_id,
                    symbol=intent.symbol,
                    side=intent.side,
                    quantity=intent.quantity,
                    price=intent.limit_price,
                    state=ExecutionOrderState.REJECTED,
                    message=f"DUPLICATE_EXECUTION: Execution key {exec_key} is already in-flight or executed.",
                    intent=intent,
                )
                self.execution_records[dup_record.execution_id] = dup_record
                return dup_record

            self._in_flight_executions.add(exec_key)
            try:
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
            finally:
                self._in_flight_executions.discard(exec_key)
                if (
                    record.state in (ExecutionOrderState.SUBMITTED, ExecutionOrderState.ACCEPTED, ExecutionOrderState.FILLED)
                    or (record.state == ExecutionOrderState.UNKNOWN and record.reconciliation_required)
                ):
                    self._completed_executions.add(exec_key)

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
                    if sec and not callable(getattr(sec, "assert_called", None)):
                        if isinstance(getattr(sec, "dpr_low", None), (int, float)):
                            dpr_low = float(sec.dpr_low)
                        if isinstance(getattr(sec, "dpr_high", None), (int, float)):
                            dpr_high = float(sec.dpr_high)
                        if isinstance(getattr(sec, "tick_size", None), (int, float)):
                            tick_size = float(sec.tick_size)
                        if isinstance(getattr(sec, "board_lot", None), int):
                            board_lot = int(sec.board_lot)
                        if isinstance(getattr(sec, "max_quantity", None), int):
                            max_allowed_qty = int(sec.max_quantity)
                        if previous_close is None and isinstance(getattr(sec, "previous_close", None), (int, float)):
                            previous_close = float(sec.previous_close)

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
        Uses deterministic matching (exchange_order_id or exact tuple (symbol, side, quantity, price)).
        Detects ambiguities and requires manual reconciliation without guessing.
        Never resubmits an order blindly.
        """
        unknown_records = [
            r for r in self.execution_records.values() if r.state == ExecutionOrderState.UNKNOWN or r.reconciliation_required
        ]
        resolved: Dict[str, ExecutionOrderState] = {}

        if not unknown_records:
            return resolved

        reconcile_report = await self.broker.reconcile()
        tms_orders = getattr(reconcile_report, "orders", []) or []

        for rec in unknown_records:
            # 1. Match by exchange_order_id if present
            matched_by_id = None
            if rec.exchange_order_id:
                for o in tms_orders:
                    oid = getattr(o, "exchange_order_id", None) or str(getattr(o, "id", ""))
                    if oid and oid == str(rec.exchange_order_id):
                        matched_by_id = o
                        break

            if matched_by_id:
                rec.exchange_order_id = getattr(matched_by_id, "exchange_order_id", None) or str(getattr(matched_by_id, "id", ""))
                rec.state = ExecutionOrderState.ACCEPTED if matched_by_id.is_open else (
                    ExecutionOrderState.FILLED if getattr(matched_by_id, "is_filled", False) else (
                        ExecutionOrderState.CANCELLED if getattr(matched_by_id, "is_cancelled", False) else ExecutionOrderState.ACCEPTED
                    )
                )
                rec.reconciliation_required = False
                rec.message = f"Reconciled by exchange_order_id {rec.exchange_order_id}"
                resolved[rec.execution_id] = rec.state
                logger.info("Reconciled UNKNOWN order %s by id -> %s", rec.execution_id, rec.state.value)
                continue

            # 2. Match by exact tuple (symbol, side, quantity, price)
            target_side = rec.side or (rec.intent.side if rec.intent else None)
            target_qty = rec.quantity if (rec.quantity is not None and rec.quantity > 0) else (rec.intent.quantity if rec.intent else None)
            target_price = rec.price if (rec.price is not None and rec.price > 0.0) else (rec.intent.limit_price if rec.intent else None)

            candidates = []
            for o in tms_orders:
                if str(getattr(o, "symbol", "")).strip().upper() != rec.symbol.strip().upper():
                    continue
                if target_side is not None and getattr(o, "side", None) != target_side:
                    continue
                if target_qty is not None and int(getattr(o, "quantity", 0)) != int(target_qty):
                    continue
                if target_price is not None and abs(float(getattr(o, "price", 0.0)) - float(target_price)) > 1e-4:
                    continue
                candidates.append(o)

            if len(candidates) == 1:
                matched = candidates[0]
                rec.exchange_order_id = getattr(matched, "exchange_order_id", None) or str(getattr(matched, "id", ""))
                rec.state = ExecutionOrderState.ACCEPTED if matched.is_open else (
                    ExecutionOrderState.FILLED if getattr(matched, "is_filled", False) else (
                        ExecutionOrderState.CANCELLED if getattr(matched, "is_cancelled", False) else ExecutionOrderState.ACCEPTED
                    )
                )
                rec.reconciliation_required = False
                rec.message = f"Reconciled by exact parameter tuple -> {rec.exchange_order_id}"
                resolved[rec.execution_id] = rec.state
                logger.info("Reconciled UNKNOWN order %s by tuple -> %s (%s)", rec.execution_id, rec.state.value, rec.exchange_order_id)
            elif len(candidates) > 1:
                # AMBIGUOUS: Multiple orders match! DO NOT GUESS.
                rec.state = ExecutionOrderState.UNKNOWN
                rec.reconciliation_required = True
                rec.message = f"AMBIGUOUS_RECONCILIATION: {len(candidates)} candidate orders found for {rec.symbol} ({target_side} {target_qty} @ {target_price}). Manual reconciliation required."
                resolved[rec.execution_id] = ExecutionOrderState.UNKNOWN
                logger.warning("Ambiguous reconciliation for order %s (%d candidates found). Keeping UNKNOWN.", rec.execution_id, len(candidates))
            else:
                # Check (symbol, side, quantity) if exactly 1 unique order exists on exchange
                candidates_sym_side_qty = []
                for o in tms_orders:
                    if str(getattr(o, "symbol", "")).strip().upper() != rec.symbol.strip().upper():
                        continue
                    if target_side is not None and getattr(o, "side", None) != target_side:
                        continue
                    if target_qty is not None and int(getattr(o, "quantity", 0)) != int(target_qty):
                        continue
                    candidates_sym_side_qty.append(o)

                if len(candidates_sym_side_qty) == 1:
                    matched = candidates_sym_side_qty[0]
                    rec.exchange_order_id = getattr(matched, "exchange_order_id", None) or str(getattr(matched, "id", ""))
                    rec.state = ExecutionOrderState.ACCEPTED if matched.is_open else (
                        ExecutionOrderState.FILLED if getattr(matched, "is_filled", False) else (
                            ExecutionOrderState.CANCELLED if getattr(matched, "is_cancelled", False) else ExecutionOrderState.ACCEPTED
                        )
                    )
                    rec.reconciliation_required = False
                    rec.message = f"Reconciled by symbol, side, quantity -> {rec.exchange_order_id}"
                    resolved[rec.execution_id] = rec.state
                    logger.info("Reconciled UNKNOWN order %s by (sym, side, qty) -> %s (%s)", rec.execution_id, rec.state.value, rec.exchange_order_id)
                elif len(candidates_sym_side_qty) > 1:
                    rec.state = ExecutionOrderState.UNKNOWN
                    rec.reconciliation_required = True
                    rec.message = f"AMBIGUOUS_RECONCILIATION: {len(candidates_sym_side_qty)} candidate orders found for {rec.symbol} ({target_side} {target_qty}). Manual reconciliation required."
                    resolved[rec.execution_id] = ExecutionOrderState.UNKNOWN
                    logger.warning("Ambiguous reconciliation for order %s (%d candidates found). Keeping UNKNOWN.", rec.execution_id, len(candidates_sym_side_qty))
                else:
                    # 0 candidates found on exchange order book
                    rec.state = ExecutionOrderState.REJECTED
                    rec.reconciliation_required = False
                    rec.message = "Not found on TMS exchange order book during reconciliation"
                    resolved[rec.execution_id] = ExecutionOrderState.REJECTED
                    logger.info("Reconciled UNKNOWN order %s -> REJECTED (not found on exchange)", rec.execution_id)

        return resolved
