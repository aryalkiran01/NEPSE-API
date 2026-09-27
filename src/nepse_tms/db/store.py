"""
Database-backed StateStore Implementation.

Bridges the low-latency StateStore interface to persistent SQLite storage.
Uses in-memory cache for zero-latency hot-path state reads, while asynchronously
writing updates to SQLite using AsyncDatabaseWriter.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Dict, Set, Optional

from nepse_tms.db.database import Database
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord
from nepse_tms.execution.reconciliation import InMemoryStateStore, StateStore
from nepse_tms.models import Side
from nepse_tms.strategy.enums import StrategyState
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg

logger = logging.getLogger("nepse_tms.db.store")


class DatabaseStateStore(StateStore):
    """
    Database-backed persistent StateStore.
    
    Combines InMemoryStateStore cache for hot-path speed with AsyncDatabaseWriter
    for background persistent storage in SQLite.
    """

    def __init__(self, db: Database, writer: Optional[AsyncDatabaseWriter] = None) -> None:
        self.db = db
        self.writer = writer or AsyncDatabaseWriter(db)
        self.in_memory = InMemoryStateStore()

    async def load_from_db(self) -> None:
        """Hydrate in-memory state cache from SQLite tables."""
        try:
            # 1. Load active/pending strategies
            strat_rows = await self.db.fetch_all("SELECT * FROM strategies")
            for row in strat_rows:
                r_dict = dict(row)
                sid = r_dict["strategy_id"]
                legs_raw = r_dict.get("legs_json")
                legs = []
                if legs_raw:
                    try:
                        leg_list = json.loads(legs_raw)
                        for l_data in leg_list:
                            leg = TriggerLeg(
                                leg_id=l_data["leg_id"],
                                side=Side.parse(l_data["side"]),
                                quantity=int(l_data["quantity"]),
                                target_value=float(l_data.get("target_value", l_data.get("target", 0.0))),
                                computed_trigger_price=float(l_data.get("computed_trigger_price", 0.0)),
                                triggered=bool(l_data.get("triggered", False)),
                                execution_id=l_data.get("execution_id"),
                                exchange_order_id=l_data.get("exchange_order_id"),
                                status=StrategyState(l_data.get("status", "CREATED")),
                            )
                            if leg.execution_id:
                                self.in_memory.executed_intents.add(leg.execution_id)
                            legs.append(leg)
                    except Exception as l_exc:
                        logger.warning("Failed parsing legs_json for strategy %s: %s", sid, l_exc)

                config = StrategyConfig(
                    strategy_id=sid,
                    symbol=r_dict["symbol"],
                    entry_price=float(r_dict["entry_price"]),
                    total_quantity=int(r_dict["total_quantity"]),
                    status=StrategyState(r_dict.get("state", "CREATED")),
                    oco_enabled=bool(r_dict.get("oco_enabled", True)),
                    legs=legs,
                )
                self.in_memory.strategies[sid] = config

            # 2. Load orders / executions
            order_rows = await self.db.fetch_all("SELECT * FROM orders")
            for row in order_rows:
                o_dict = dict(row)
                eid = o_dict["execution_id"]
                st_val = o_dict.get("state", "SUBMITTING")
                try:
                    state_enum = ExecutionOrderState(st_val)
                except ValueError:
                    state_enum = ExecutionOrderState.UNKNOWN

                intent = ExecutionIntent(
                    execution_id=eid,
                    strategy_id=o_dict.get("strategy_id") or "STRAT-0",
                    leg_id=o_dict.get("leg_id") or "L1",
                    trigger_id="T1",
                    symbol=o_dict["symbol"],
                    side=Side.parse(o_dict["side"]),
                    quantity=int(o_dict["quantity"]),
                    limit_price=float(o_dict.get("submitted_price") or o_dict.get("requested_price") or 0.0),
                    trigger_price=float(o_dict.get("requested_price") or 0.0),
                )


                rec = ExecutionRecord(
                    execution_id=eid,
                    strategy_id=o_dict.get("strategy_id") or "",
                    leg_id=o_dict.get("leg_id") or "",
                    symbol=o_dict["symbol"],
                    state=state_enum,
                    exchange_order_id=o_dict.get("tms_order_id"),
                    intent=intent,
                    reconciliation_required=bool(o_dict.get("reconciliation_req", False)),
                    message=o_dict.get("error_message"),
                )
                rec.filled_quantity = int(o_dict.get("filled_quantity", 0))
                self.in_memory.records[eid] = rec
                if state_enum not in (ExecutionOrderState.REJECTED, ExecutionOrderState.CANCELLED):
                    self.in_memory.executed_intents.add(eid)

            logger.info(
                "DatabaseStateStore hydrated: %d strategies, %d orders, %d executed intents.",
                len(self.in_memory.strategies),
                len(self.in_memory.records),
                len(self.in_memory.executed_intents),
            )
        except Exception as exc:
            logger.error("Failed to hydrate DatabaseStateStore: %s", exc)

    def _schedule_async(self, coro) -> None:
        """Schedule non-blocking fire-and-forget async write task."""
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            pass  # No running loop, e.g. synchronous setup

    def save_execution_record(self, record: ExecutionRecord) -> None:
        self.in_memory.save_execution_record(record)
        self._schedule_async(
            self.writer.save_order(
                execution_id=record.execution_id,
                symbol=record.symbol,
                side=record.intent.side.value if record.intent else "BUY",
                quantity=record.intent.quantity if record.intent else 0,
                requested_price=record.intent.limit_price if record.intent else 0.0,
                state=record.state.value,
                strategy_id=record.strategy_id,
                leg_id=record.leg_id,
                tms_order_id=record.exchange_order_id,
                filled_quantity=record.filled_quantity,
                reconciliation_req=record.reconciliation_required,
                error_message=record.message,
            )
        )

    def get_execution_records(self) -> Dict[str, ExecutionRecord]:
        return self.in_memory.get_execution_records()

    def save_strategy_config(self, config: StrategyConfig) -> None:
        self.in_memory.save_strategy_config(config)
        legs_json = json.dumps([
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
            for leg in config.legs
        ])
        self._schedule_async(
            self.writer.save_strategy(
                strategy_id=config.strategy_id,
                symbol=config.symbol,
                side=config.legs[0].side.value if config.legs else "BUY",
                total_quantity=config.total_quantity,
                entry_price=config.entry_price,
                state=config.status.value,
                oco_enabled=config.oco_enabled,
                legs_json=legs_json,
            )
        )

    def get_strategy_configs(self) -> Dict[str, StrategyConfig]:
        return self.in_memory.get_strategy_configs()

    def record_executed_intent(self, intent_id: str) -> None:
        self.in_memory.record_executed_intent(intent_id)

    def get_executed_intents(self) -> Set[str]:
        return self.in_memory.get_executed_intents()

    def remove_executed_intent(self, intent_id: str) -> None:
        self.in_memory.remove_executed_intent(intent_id)

    def clear(self) -> None:
        self.in_memory.clear()
        self._schedule_async(self._async_clear())

    async def _async_clear(self) -> None:
        try:
            await self.db.execute("DELETE FROM orders")
            await self.db.execute("DELETE FROM strategies")
            await self.db.execute("DELETE FROM fills")
            await self.db.execute("DELETE FROM executions")
        except Exception as exc:
            logger.error("Failed to clear DB tables in DatabaseStateStore: %s", exc)
