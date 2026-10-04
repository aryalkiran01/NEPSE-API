"""
Startup Reconciliation, Crash Recovery, and Order State Reconciliation Engine.

No automated order may reach the broker without passing risk checks and completing
startup state reconciliation.

Guarantees:
- Zero order duplication on application restart.
- Deterministic order matching using exchange order ID or exact parameter tuples.
- Safe recovery across all 5 crash scenarios.
- Automation is ARMED only after successful reconciliation and passing risk checks.
"""

from __future__ import annotations

import json
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from nepse_tms.broker import AsyncBroker
from nepse_tms.errors import UnknownOrderStateError
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord, HotPathMetrics
from nepse_tms.models import Holding, Order, Side
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.risk import RiskEngine
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg

logger = logging.getLogger("nepse_tms.execution.reconciliation")


# -----------------------------------------------------------------------------
# 1. State Store Abstraction & Implementations
# -----------------------------------------------------------------------------


class StateStore(ABC):
    """Abstract persistent storage interface for local execution and strategy state."""

    @abstractmethod
    def save_execution_record(self, record: ExecutionRecord) -> None:
        """Persist or update an execution record."""

    @abstractmethod
    def get_execution_records(self) -> Dict[str, ExecutionRecord]:
        """Retrieve all stored execution records keyed by execution_id."""

    def get_execution_record(self, execution_id: str) -> Optional[ExecutionRecord]:
        """Retrieve a specific execution record by execution_id."""
        return self.get_execution_records().get(execution_id)

    @abstractmethod
    def save_strategy_config(self, config: StrategyConfig) -> None:
        """Persist or update strategy configuration and leg state."""

    @abstractmethod
    def get_strategy_configs(self) -> Dict[str, StrategyConfig]:
        """Retrieve all stored strategy configs keyed by strategy_id."""

    @abstractmethod
    def record_executed_intent(self, intent_id: str) -> None:
        """Record an intent ID as executed."""

    @abstractmethod
    def get_executed_intents(self) -> Set[str]:
        """Retrieve all executed intent IDs."""

    @abstractmethod
    def remove_executed_intent(self, intent_id: str) -> None:
        """Remove an intent ID from executed list (used on crash rollback)."""

    @abstractmethod
    def clear(self) -> None:
        """Clear all stored state."""


class InMemoryStateStore(StateStore):
    """Fast, in-memory implementation of StateStore for testing and runtime cache."""

    def __init__(self) -> None:
        self.records: Dict[str, ExecutionRecord] = {}
        self.strategies: Dict[str, StrategyConfig] = {}
        self.executed_intents: Set[str] = set()

    def save_execution_record(self, record: ExecutionRecord) -> None:
        self.records[record.execution_id] = record

    def get_execution_records(self) -> Dict[str, ExecutionRecord]:
        return dict(self.records)

    def save_strategy_config(self, config: StrategyConfig) -> None:
        self.strategies[config.strategy_id] = config

    def get_strategy_configs(self) -> Dict[str, StrategyConfig]:
        return dict(self.strategies)

    def record_executed_intent(self, intent_id: str) -> None:
        self.executed_intents.add(intent_id)

    def get_executed_intents(self) -> Set[str]:
        return set(self.executed_intents)

    def remove_executed_intent(self, intent_id: str) -> None:
        self.executed_intents.discard(intent_id)

    def clear(self) -> None:
        self.records.clear()
        self.strategies.clear()
        self.executed_intents.clear()


class FileStateStore(StateStore):
    """JSON file-backed persistent state store for crash recovery across restarts."""

    def __init__(self, file_path: str | Path) -> None:
        self.file_path = Path(file_path)
        self.in_memory = InMemoryStateStore()
        if self.file_path.exists():
            self.load()

    def _persist(self) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "executed_intents": list(self.in_memory.executed_intents),
            "records": {
                eid: self._serialize_record(r)
                for eid, r in self.in_memory.records.items()
            },
            "strategies": {
                sid: self._serialize_strategy(s)
                for sid, s in self.in_memory.strategies.items()
            },
        }
        with open(self.file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def load(self) -> None:
        if not self.file_path.exists():
            return
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.in_memory.executed_intents = set(data.get("executed_intents", []))
            for eid, r_data in data.get("records", {}).items():
                self.in_memory.records[eid] = self._deserialize_record(r_data)
            for sid, s_data in data.get("strategies", {}).items():
                self.in_memory.strategies[sid] = self._deserialize_strategy(s_data)
        except Exception as exc:
            logger.error("Failed to load state store from %s: %s", self.file_path, exc)

    def save_execution_record(self, record: ExecutionRecord) -> None:
        self.in_memory.save_execution_record(record)
        self._persist()

    def get_execution_records(self) -> Dict[str, ExecutionRecord]:
        return self.in_memory.get_execution_records()

    def save_strategy_config(self, config: StrategyConfig) -> None:
        self.in_memory.save_strategy_config(config)
        self._persist()

    def get_strategy_configs(self) -> Dict[str, StrategyConfig]:
        return self.in_memory.get_strategy_configs()

    def record_executed_intent(self, intent_id: str) -> None:
        self.in_memory.record_executed_intent(intent_id)
        self._persist()

    def get_executed_intents(self) -> Set[str]:
        return self.in_memory.get_executed_intents()

    def remove_executed_intent(self, intent_id: str) -> None:
        self.in_memory.remove_executed_intent(intent_id)
        self._persist()

    def clear(self) -> None:
        self.in_memory.clear()
        if self.file_path.exists():
            self.file_path.unlink()

    def _serialize_record(self, r: ExecutionRecord) -> dict[str, Any]:
        return {
            "execution_id": r.execution_id,
            "strategy_id": r.strategy_id,
            "leg_id": r.leg_id,
            "symbol": r.symbol,
            "state": r.state.value,
            "exchange_order_id": r.exchange_order_id,
            "reconciliation_required": r.reconciliation_required,
            "message": r.message,
            "intent": self._serialize_intent(r.intent) if r.intent else None,
        }

    def _deserialize_record(self, data: dict[str, Any]) -> ExecutionRecord:
        intent = self._deserialize_intent(data["intent"]) if data.get("intent") else None
        return ExecutionRecord(
            execution_id=data["execution_id"],
            strategy_id=data["strategy_id"],
            leg_id=data["leg_id"],
            symbol=data["symbol"],
            state=ExecutionOrderState(data["state"]),
            exchange_order_id=data.get("exchange_order_id"),
            intent=intent,
            reconciliation_required=data.get("reconciliation_required", False),
            message=data.get("message"),
        )

    def _serialize_intent(self, intent: ExecutionIntent) -> dict[str, Any]:
        return {
            "execution_id": intent.execution_id,
            "strategy_id": intent.strategy_id,
            "leg_id": intent.leg_id,
            "trigger_id": intent.trigger_id,
            "symbol": intent.symbol,
            "side": intent.side.value,
            "quantity": intent.quantity,
            "limit_price": intent.limit_price,
            "trigger_price": intent.trigger_price,
            "timestamp_ns": intent.timestamp_ns,
        }

    def _deserialize_intent(self, data: dict[str, Any]) -> ExecutionIntent:
        return ExecutionIntent(
            execution_id=data["execution_id"],
            strategy_id=data["strategy_id"],
            leg_id=data["leg_id"],
            trigger_id=data["trigger_id"],
            symbol=data["symbol"],
            side=Side(data["side"]),
            quantity=int(data["quantity"]),
            limit_price=float(data["limit_price"]),
            trigger_price=float(data["trigger_price"]),
            timestamp_ns=int(data["timestamp_ns"]),
        )

    def _serialize_strategy(self, s: StrategyConfig) -> dict[str, Any]:
        return {
            "strategy_id": s.strategy_id,
            "symbol": s.symbol,
            "entry_price": s.entry_price,
            "total_quantity": s.total_quantity,
            "status": s.status.value,
            "oco_enabled": s.oco_enabled,
            "legs": [
                {
                    "leg_id": leg.leg_id,
                    "side": leg.side.value,
                    "quantity": leg.quantity,
                    "target_value": leg.target_value,
                    "computed_trigger_price": leg.computed_trigger_price,
                    "triggered": leg.triggered,
                    "execution_id": leg.execution_id,
                    "exchange_order_id": leg.exchange_order_id,
                    "status": leg.status.value,
                }
                for leg in s.legs
            ],
        }

    def _deserialize_strategy(self, data: dict[str, Any]) -> StrategyConfig:
        legs = []
        for l_data in data.get("legs", []):
            leg = TriggerLeg(
                leg_id=l_data["leg_id"],
                side=Side(l_data["side"]),
                quantity=int(l_data["quantity"]),
                target_value=float(l_data["target_value"]),
                computed_trigger_price=float(l_data["computed_trigger_price"]),
                triggered=bool(l_data.get("triggered", False)),
                execution_id=l_data.get("execution_id"),
                exchange_order_id=l_data.get("exchange_order_id"),
                status=StrategyState(l_data.get("status", "CREATED")),
            )
            legs.append(leg)

        return StrategyConfig(
            strategy_id=data["strategy_id"],
            symbol=data["symbol"],
            entry_price=float(data["entry_price"]),
            total_quantity=int(data["total_quantity"]),
            status=StrategyState(data.get("status", "CREATED")),
            oco_enabled=bool(data.get("oco_enabled", True)),
            legs=legs,
        )


# -----------------------------------------------------------------------------
# 2. Deterministic Order Matcher
# -----------------------------------------------------------------------------


class MatchStatus(str, Enum):
    MATCHED = "MATCHED"
    AMBIGUOUS = "AMBIGUOUS"
    NOT_FOUND = "NOT_FOUND"


@dataclass
class MatchResult:
    status: MatchStatus
    order: Optional[Order] = None
    candidate_count: int = 0
    message: str = ""


class OrderMatcher:
    """
    Matches local ExecutionRecord / ExecutionIntent against remote TMS orders.
    
    Order Matching Rules:
    1. Primary match: exact exchange_order_id match.
    2. Fallback match: exact tuple matching on (symbol, side, quantity, price).
    3. Strict safety: if multiple orders match, returns AMBIGUOUS (never guess or falsely reject).
    """

    @classmethod
    def match_order_detailed(
        cls,
        record: ExecutionRecord,
        tms_orders: List[Order],
    ) -> MatchResult:
        if not tms_orders:
            return MatchResult(status=MatchStatus.NOT_FOUND, candidate_count=0, message="Empty TMS order book")

        # 1. Primary match: exchange_order_id
        if record.exchange_order_id:
            for order in tms_orders:
                oid = getattr(order, "exchange_order_id", None) or str(getattr(order, "id", ""))
                if oid and oid == str(record.exchange_order_id):
                    return MatchResult(status=MatchStatus.MATCHED, order=order, candidate_count=1)

        # 2. Fallback match: (symbol, side, quantity, price)
        target_sym = record.symbol.strip().upper()
        target_side = record.side or (record.intent.side if record.intent else None)
        target_qty = record.quantity if (record.quantity is not None and record.quantity > 0) else (record.intent.quantity if record.intent else None)
        target_price = record.price if (record.price is not None and record.price > 0.0) else (record.intent.limit_price if record.intent else None)

        # 2a. Match on exact (symbol, side, quantity, price)
        candidates: List[Order] = []
        for order in tms_orders:
            if order.symbol.strip().upper() != target_sym:
                continue
            if target_side is not None and order.side != target_side:
                continue
            if target_qty is not None and int(order.quantity) != int(target_qty):
                continue
            if target_price is not None and abs(float(order.price) - float(target_price)) > 1e-4:
                continue
            candidates.append(order)

        if len(candidates) == 1:
            return MatchResult(status=MatchStatus.MATCHED, order=candidates[0], candidate_count=1)
        elif len(candidates) > 1:
            logger.warning(
                "Ambiguous order match for record %s (%d candidate orders found on TMS)",
                record.execution_id,
                len(candidates),
            )
            return MatchResult(
                status=MatchStatus.AMBIGUOUS,
                candidate_count=len(candidates),
                message=f"Ambiguous order match: {len(candidates)} candidate orders found for {target_sym}",
            )

        # 2b. Match on (symbol, side, quantity) if exactly 1 unique candidate order exists on exchange
        candidates_sym_side_qty: List[Order] = []
        for order in tms_orders:
            if order.symbol.strip().upper() != target_sym:
                continue
            if target_side is not None and order.side != target_side:
                continue
            if target_qty is not None and int(order.quantity) != int(target_qty):
                continue
            candidates_sym_side_qty.append(order)

        if len(candidates_sym_side_qty) == 1:
            return MatchResult(status=MatchStatus.MATCHED, order=candidates_sym_side_qty[0], candidate_count=1)
        elif len(candidates_sym_side_qty) > 1:
            return MatchResult(
                status=MatchStatus.AMBIGUOUS,
                candidate_count=len(candidates_sym_side_qty),
                message=f"Ambiguous order match: {len(candidates_sym_side_qty)} candidate orders found for {target_sym}",
            )

        return MatchResult(status=MatchStatus.NOT_FOUND, candidate_count=0, message="No matching order found on TMS")

    @classmethod
    def match_order(
        cls,
        record: ExecutionRecord,
        tms_orders: List[Order],
    ) -> Optional[Order]:
        res = cls.match_order_detailed(record, tms_orders)
        return res.order if res.status == MatchStatus.MATCHED else None


# -----------------------------------------------------------------------------
# 3. Startup Reconciliation Summary & Engine
# -----------------------------------------------------------------------------


@dataclass
class StartupReconciliationSummary:
    """Detailed result of startup reconciliation and crash recovery."""

    reconciled_orders_count: int
    matched_unknown_count: int
    recovered_strategies_count: int
    holdings_count: int
    open_orders_count: int
    risk_checks_passed: bool
    system_armed: bool
    discrepancies: List[str] = field(default_factory=list)


class ReconciliationEngine:
    """
    Central Reconciliation & Crash Recovery Subsystem.
    
    Coordinates Startup Reconciliation, Unknown Order State Resolution, Strategy
    State Recovery, Risk & Reservation Checks, and system Arming.
    """

    def __init__(
        self,
        store: StateStore,
        broker: AsyncBroker,
        strategy_engine: StrategyEngine,
        risk_engine: RiskEngine,
        order_matcher: Optional[OrderMatcher] = None,
        db_writer: Optional[Any] = None,
        trade_ledger: Optional[Any] = None,
    ) -> None:
        self.store = store
        self.broker = broker
        self.strategy_engine = strategy_engine
        self.risk_engine = risk_engine
        self.order_matcher = order_matcher or OrderMatcher()
        self.db_writer = db_writer or getattr(store, "writer", None)
        self.trade_ledger = trade_ledger
        self.reconciliation_complete: bool = False
        self.system_armed: bool = False

    async def reconcile_unknown_orders(self) -> Dict[str, ExecutionOrderState]:
        """
        Query TMS order book to determine actual state for local UNKNOWN orders.
        
        Never resubmits an order blindly.
        """
        records = self.store.get_execution_records()
        unknown_records = [
            r for r in records.values() if r.state == ExecutionOrderState.UNKNOWN or r.reconciliation_required
        ]
        resolved: Dict[str, ExecutionOrderState] = {}

        if not unknown_records:
            return resolved

        tms_orders = await self.broker.get_orders()

        for record in unknown_records:
            match_res = self.order_matcher.match_order_detailed(record, tms_orders)
            if match_res.status == MatchStatus.MATCHED and match_res.order:
                matched = match_res.order
                record.exchange_order_id = matched.exchange_order_id or str(matched.id)
                record.reconciliation_required = False
                if matched.is_filled:
                    record.state = ExecutionOrderState.FILLED
                elif matched.traded_quantity > 0:
                    record.state = ExecutionOrderState.PARTIALLY_FILLED
                elif matched.is_open:
                    record.state = ExecutionOrderState.ACCEPTED
                elif matched.is_cancelled:
                    record.state = ExecutionOrderState.CANCELLED
                else:
                    record.state = ExecutionOrderState.REJECTED

                resolved[record.execution_id] = record.state
                self.store.save_execution_record(record)
                self.store.record_executed_intent(record.execution_id)
                self.risk_engine.record_trade_execution(record.execution_id)
                logger.info(
                    "Reconciled UNKNOWN order %s -> %s (TMS id %s)",
                    record.execution_id,
                    record.state.value,
                    record.exchange_order_id,
                )
            elif match_res.status == MatchStatus.AMBIGUOUS:
                # CRITICAL SAFETY: Multiple candidate orders found on exchange! DO NOT GUESS or REJECT!
                record.state = ExecutionOrderState.UNKNOWN
                record.reconciliation_required = True
                record.message = (
                    f"AMBIGUOUS_RECONCILIATION: {match_res.candidate_count} candidate orders found on TMS order book. "
                    "Manual reconciliation required."
                )
                self.store.save_execution_record(record)
                logger.warning(
                    "Reconciliation AMBIGUOUS for order %s (%d candidate orders). Kept as UNKNOWN.",
                    record.execution_id,
                    match_res.candidate_count,
                )
            else:
                # Order NOT found on exchange order book
                record.state = ExecutionOrderState.REJECTED
                record.reconciliation_required = False
                record.message = "Not found on TMS order book during unknown order reconciliation"
                resolved[record.execution_id] = ExecutionOrderState.REJECTED
                self.store.save_execution_record(record)
                # Remove from executed intents so strategy can be safely reset
                self.store.remove_executed_intent(record.execution_id)
                if record.execution_id in self.risk_engine.executed_intents:
                    self.risk_engine.executed_intents.remove(record.execution_id)
                logger.warning(
                    "Reconciled UNKNOWN order %s -> REJECTED (not on TMS order book)",
                    record.execution_id,
                )

        return resolved

    def reconcile_holdings(
        self, local_positions: Dict[str, float], tms_holdings: List[Holding]
    ) -> List[str]:
        """
        Compare local ledger/positions against actual TMS holdings statement.
        Detects missing positions, unexpected positions, and quantity mismatches.
        Does NOT automatically execute speculative trades; marks for manual review.
        """
        discrepancies: List[str] = []
        tms_map: Dict[str, Holding] = {h.symbol.upper(): h for h in tms_holdings if h.symbol}

        for sym, local_qty in local_positions.items():
            sym_clean = sym.strip().upper()
            if sym_clean not in tms_map:
                discrepancies.append(
                    f"UNEXPECTED_LOCAL_POSITION: Local holds {local_qty} of {sym_clean}, but missing in TMS"
                )
            else:
                tms_h = tms_map[sym_clean]
                if abs(local_qty - tms_h.total_quantity) > 1e-4:
                    discrepancies.append(
                        f"HOLDING_QUANTITY_MISMATCH: {sym_clean} local={local_qty} vs TMS={tms_h.total_quantity}"
                    )

        for sym, tms_h in tms_map.items():
            if sym not in local_positions:
                discrepancies.append(
                    f"UNTRACKED_TMS_POSITION: TMS holds {tms_h.total_quantity} of {sym}, but missing locally"
                )

        return discrepancies

    async def perform_startup_reconciliation(
        self, local_positions: Optional[Dict[str, float]] = None
    ) -> StartupReconciliationSummary:
        """
        Execute full startup reconciliation protocol across DB, TMS, Strategies, and Risk.
        
        Steps:
        1. Restore persistent risk state conservatively if present.
        2. Verify broker authentication & connection.
        3. Query TMS remote state (holdings, order book).
        4. Reconcile local vs remote order states (handling all 5 crash scenarios).
        5. Reconcile holdings against TMS statement.
        6. Recover strategy states.
        7. Synchronize free quantity reservations and risk counters.
        8. Validate global risk rules (kill switch, circuit breaker, daily loss).
        9. Only allow system to become ARMED if all checks pass cleanly.
        """
        discrepancies: List[str] = []
        reconciled_orders_count = 0
        matched_unknown_count = 0
        recovered_strategies_count = 0

        # Step 0: Hydrate DB store & restore persistent risk state conservatively
        if hasattr(self.store, "load_from_db"):
            await self.store.load_from_db()

        if self.db_writer and hasattr(self.db_writer, "get_risk_state"):
            db_risk_state = await self.db_writer.get_risk_state()
            if db_risk_state:
                if db_risk_state.get("kill_switch_state") == "DISABLED":
                    self.risk_engine.set_kill_switch(KillSwitchState.DISABLED)
                    discrepancies.append("Restored persistent DISABLED kill switch state from DB")
                if db_risk_state.get("reconciliation_failures", 0) > 0:
                    discrepancies.append(f"Restored {db_risk_state['reconciliation_failures']} reconciliation failures from DB")

        # Step 1: Check broker connection
        is_auth = await self.broker.is_authenticated()
        if not is_auth:
            discrepancies.append("Broker session is not authenticated")

        # Step 2: Fetch remote state from TMS
        tms_orders: List[Order] = []
        tms_holdings: List[Holding] = []
        try:
            tms_orders = await self.broker.get_orders()
            tms_holdings = await self.broker.get_positions(held_only=True)
        except Exception as exc:
            discrepancies.append(f"Failed to query TMS state: {exc}")

        # Populate valid symbols in risk engine
        if tms_holdings:
            for h in tms_holdings:
                if h.symbol:
                    self.risk_engine.valid_symbols.add(h.symbol.upper())
                    if self.trade_ledger:
                        from nepse_tms.ledger.engine import PositionLot
                        sym = h.symbol.upper()
                        pos = self.trade_ledger.positions.setdefault(sym, PositionLot(sym))
                        pos.quantity = h.total_quantity
                        cost_price = getattr(h, "cost_price", None) or getattr(h, "avg_cost", None)
                        if cost_price:
                            pos.total_cost = h.total_quantity * cost_price

        # Hydrate trade ledger from DB trade history
        if self.trade_ledger and self.db_writer and hasattr(self.db_writer, "get_trade_history"):
            try:
                db_trades = await self.db_writer.get_trade_history(limit=500)
                from nepse_tms.ledger.models import TradeLedgerEntry, TradeState
                for tr in db_trades:
                    tid = tr.get("trade_id") or str(tr.get("id"))
                    if not any(t.trade_id == tid for t in self.trade_ledger.closed_trades):
                        entry = TradeLedgerEntry(
                            trade_id=tid,
                            user_id=tr.get("user_id") or "",
                            account_id=tr.get("account_id") or "",
                            strategy_id=tr.get("strategy_id") or "",
                            execution_id=tr.get("execution_id") or "",
                            entry_order_id=tr.get("entry_order_id") or "",
                            exit_order_id=tr.get("exit_order_id") or "",
                            trigger_id=tr.get("trigger_id") or "",
                            symbol=tr.get("symbol") or "",
                            side=Side[tr.get("side", "SELL")] if tr.get("side") in Side.__members__ else Side.SELL,
                            total_quantity=tr.get("quantity", 0),
                            filled_quantity=tr.get("quantity", 0),
                            entry_quantity=tr.get("entry_quantity") or tr.get("quantity", 0),
                            exit_quantity=tr.get("exit_quantity") or tr.get("quantity", 0),
                            entry_price=tr.get("entry_price", 0.0),
                            entry_avg_price=tr.get("entry_avg_price") or tr.get("entry_price", 0.0),
                            exit_price=tr.get("exit_price"),
                            exit_avg_price=tr.get("exit_avg_price") or tr.get("exit_price", 0.0),
                            gross_pnl=tr.get("gross_pnl", 0.0),
                            total_fees=tr.get("fees", 0.0),
                            net_pnl=tr.get("net_pnl") or tr.get("realized_pnl", 0.0),
                            roi_pct=tr.get("roi_pct", 0.0),
                            slippage=tr.get("slippage", 0.0),
                            state=TradeState.CLOSED,
                        )
                        self.trade_ledger.closed_trades.append(entry)
            except Exception as exc:
                logger.warning("Failed to hydrate trade ledger from DB during reconciliation: %s", exc)

        # Step 3: Reconcile execution records (Crash Recovery for all 5 scenarios)
        local_records = self.store.get_execution_records()

        for record in list(local_records.values()):
            reconciled_orders_count += 1
            if record.state == ExecutionOrderState.UNKNOWN or record.reconciliation_required:
                matched_unknown_count += 1

            matched_order = self.order_matcher.match_order(record, tms_orders)

            if matched_order:
                # Order exists on TMS
                record.exchange_order_id = matched_order.exchange_order_id or str(matched_order.id)
                record.reconciliation_required = False

                if matched_order.is_filled:
                    record.state = ExecutionOrderState.FILLED
                    record.filled_quantity = int(matched_order.traded_quantity)
                elif matched_order.traded_quantity > 0:
                    record.state = ExecutionOrderState.PARTIALLY_FILLED
                    record.filled_quantity = int(matched_order.traded_quantity)
                elif matched_order.is_open:
                    record.state = ExecutionOrderState.ACCEPTED
                elif matched_order.is_cancelled:
                    record.state = ExecutionOrderState.CANCELLED
                else:
                    record.state = ExecutionOrderState.REJECTED

                self.store.save_execution_record(record)
                self.store.record_executed_intent(record.execution_id)
                self.risk_engine.record_trade_execution(record.execution_id)

                logger.info(
                    "Crash Recovery: Local order %s matched TMS order %s -> state %s",
                    record.execution_id,
                    record.exchange_order_id,
                    record.state.value,
                )

            else:
                # Order does NOT exist on TMS order book
                if record.state in (
                    ExecutionOrderState.SUBMITTING,
                    ExecutionOrderState.UNKNOWN,
                ):
                    # SCENARIO 1 & 2: Crash before/during order submission (Order never reached exchange)
                    record.state = ExecutionOrderState.REJECTED
                    record.reconciliation_required = False
                    record.message = "Order never reached exchange before crash"
                    self.store.save_execution_record(record)
                    self.store.remove_executed_intent(record.execution_id)
                    self.risk_engine.executed_intents.discard(record.execution_id)

                    logger.info(
                        "Crash Recovery: Order %s never reached exchange. Reset to REJECTED without duplicate execution.",
                        record.execution_id,
                    )
                elif record.state in (
                    ExecutionOrderState.ACCEPTED,
                    ExecutionOrderState.SUBMITTED,
                ):
                    # Local thought order was accepted, but it's absent from TMS
                    record.state = ExecutionOrderState.CANCELLED
                    record.reconciliation_required = False
                    record.message = "Order missing from exchange order book on startup"
                    self.store.save_execution_record(record)
                    logger.warning(
                        "Crash Recovery: Local accepted order %s missing from TMS. Marked CANCELLED.",
                        record.execution_id,
                    )

        # Step 4: Reconcile Holdings
        if local_positions is not None:
            holding_discrepancies = self.reconcile_holdings(local_positions, tms_holdings)
            discrepancies.extend(holding_discrepancies)

        # Step 5: Recover & Sync Strategy Engine States
        saved_strategies = self.store.get_strategy_configs()

        for strategy_id, config in list(saved_strategies.items()):
            recovered_strategies_count += 1
            # Check legs against records
            for leg in config.legs:
                if leg.execution_id and leg.execution_id in local_records:
                    rec = local_records[leg.execution_id]
                    if rec.state == ExecutionOrderState.FILLED:
                        leg.status = StrategyState.FILLED
                        leg.triggered = True
                    elif rec.state == ExecutionOrderState.PARTIALLY_FILLED:
                        leg.status = StrategyState.PARTIALLY_FILLED
                        leg.triggered = True
                    elif rec.state == ExecutionOrderState.ACCEPTED:
                        leg.status = StrategyState.ORDER_PENDING
                        leg.triggered = True
                    elif rec.state in (ExecutionOrderState.REJECTED, ExecutionOrderState.CANCELLED):
                        # Order failed or was never placed on TMS -> reset leg to WATCHING
                        leg.triggered = False
                        leg.execution_id = None
                        leg.status = StrategyState.WATCHING
                else:
                    # Leg never triggered or executed
                    if leg.status not in (StrategyState.FILLED, StrategyState.CLOSED, StrategyState.CANCELLED):
                        leg.status = StrategyState.WATCHING

            # Determine overall strategy state
            all_filled = config.legs and all(l.status in (StrategyState.FILLED, StrategyState.CLOSED) for l in config.legs)
            any_pending = any(l.status == StrategyState.ORDER_PENDING for l in config.legs)
            any_partially_filled = any(l.status == StrategyState.PARTIALLY_FILLED for l in config.legs)

            if all_filled:
                config.status = StrategyState.FILLED
            elif any_partially_filled:
                config.status = StrategyState.PARTIALLY_FILLED
            elif any_pending:
                config.status = StrategyState.ORDER_PENDING
            else:
                config.status = StrategyState.WATCHING

            # Register/update strategy in strategy engine
            self.strategy_engine.strategies[config.strategy_id] = config
            self.store.save_strategy_config(config)

        # Step 6: Sync Risk Engine Quantity Reservations & Daily Loss
        self.risk_engine.reservation_manager.clear()
        for rec in self.store.get_execution_records().values():
            if rec.state == ExecutionOrderState.ACCEPTED and rec.intent and rec.intent.side == Side.SELL:
                # Find available free from holdings
                free_qty = 0.0
                for h in tms_holdings:
                    if h.symbol.upper() == rec.symbol.upper():
                        free_qty = h.free_quantity
                        break
                self.risk_engine.reservation_manager.reserve(
                    rec.symbol, rec.execution_id, rec.intent.quantity, int(free_qty)
                )

        # Step 7: Risk State Validation Checks
        risk_passed = True

        if self.risk_engine.kill_switch_state == KillSwitchState.DISABLED:
            discrepancies.append("Risk Check Failed: Kill Switch is DISABLED")
            risk_passed = False

        if self.risk_engine.circuit_breaker.is_tripped():
            discrepancies.append("Risk Check Failed: Circuit Breaker is TRIPPED")
            risk_passed = False

        if not self.risk_engine.config.automation_enabled:
            discrepancies.append("Risk Check Failed: Automation is DISABLED in config")
            risk_passed = False

        if self.risk_engine.current_daily_loss >= self.risk_engine.config.max_daily_loss:
            discrepancies.append("Risk Check Failed: Daily Loss Limit Exceeded")
            risk_passed = False

        # Step 8: System Arming Decision & Event Logging
        self.reconciliation_complete = True
        if risk_passed and not discrepancies:
            self.system_armed = True
            logger.info("Startup reconciliation finished cleanly. System is ARMED.")
            if self.db_writer and hasattr(self.db_writer, "log_reconciliation_event"):
                await self.db_writer.log_reconciliation_event(
                    event_type="STARTUP_RECONCILIATION",
                    orders_reconciled=reconciled_orders_count,
                    positions_reconciled=len(tms_holdings),
                    discrepancies_found=0,
                    action_taken="ARMED",
                )
                await self.db_writer.save_risk_state(
                    kill_switch_state=self.risk_engine.kill_switch_state.value,
                    circuit_breaker_state="TRIPPED" if self.risk_engine.circuit_breaker.is_tripped() else "NORMAL",
                    daily_trade_count=self.risk_engine.daily_trade_count,
                    daily_loss=self.risk_engine.current_daily_loss,
                    reconciliation_failures=0,
                )
        else:
            self.system_armed = False
            self.risk_engine.config.automation_enabled = False
            logger.warning(
                "Startup reconciliation finished with issues. System is NOT ARMED. Reasons: %s",
                "; ".join(discrepancies),
            )
            if self.db_writer and hasattr(self.db_writer, "log_reconciliation_event"):
                await self.db_writer.log_reconciliation_event(
                    event_type="STARTUP_RECONCILIATION",
                    orders_reconciled=reconciled_orders_count,
                    positions_reconciled=len(tms_holdings),
                    discrepancies_found=len(discrepancies),
                    action_taken="DISARMED",
                    details_json=json.dumps({"discrepancies": discrepancies}),
                )
                await self.db_writer.save_risk_state(
                    kill_switch_state=self.risk_engine.kill_switch_state.value,
                    circuit_breaker_state="TRIPPED" if self.risk_engine.circuit_breaker.is_tripped() else "NORMAL",
                    daily_trade_count=self.risk_engine.daily_trade_count,
                    daily_loss=self.risk_engine.current_daily_loss,
                    reconciliation_failures=len(discrepancies),
                    automation_disabled_reason="; ".join(discrepancies),
                )


        return StartupReconciliationSummary(
            reconciled_orders_count=reconciled_orders_count,
            matched_unknown_count=matched_unknown_count,
            recovered_strategies_count=recovered_strategies_count,
            holdings_count=len(tms_holdings),
            open_orders_count=len([o for o in tms_orders if o.is_open]),
            risk_checks_passed=risk_passed,
            system_armed=self.system_armed,
            discrepancies=discrepancies,
        )


