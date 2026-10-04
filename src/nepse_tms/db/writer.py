"""
Async Non-Blocking Database Writer for the Trading System.

CRITICAL PATH NON-BLOCKING RULE:
- Every write method is fire-and-forget safe.
- All writes are wrapped in try/except to prevent DB errors from
  propagating to the hot path or causing order duplication.
- The system remains operational if a non-critical analytics write fails.
- A failed analytics insert MUST NOT duplicate an order.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from nepse_tms.db.database import Database
from nepse_tms.models import Side
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg

logger = logging.getLogger("nepse_tms.db.writer")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class AsyncDatabaseWriter:
    """
    Non-blocking async writer for all 14 database tables.

    Every public method is safe to call from the hot path:
    failures are logged but never propagated.
    """

    def __init__(self, db: Database) -> None:
        self.db = db
        self.write_failure_count = 0
        self.critical_failure_count = 0

    # -----------------------------------------------------------------
    # Users
    # -----------------------------------------------------------------

    async def upsert_user(
        self,
        username: str,
        display_name: str | None = None,
        member_code: str | None = None,
    ) -> int:
        try:
            row = await self.db.fetch_one(
                "SELECT id FROM users WHERE username = ?", (username,)
            )
            if row:
                await self.db.execute(
                    "UPDATE users SET display_name = ?, member_code = ?, updated_at = ? WHERE username = ?",
                    (display_name, member_code, _now_iso(), username),
                )
                return row["id"]
            else:
                return await self.db.execute_insert(
                    "INSERT INTO users (username, display_name, member_code) VALUES (?, ?, ?)",
                    (username, display_name, member_code),
                )
        except Exception as exc:
            logger.error("Failed to upsert user %s: %s", username, exc)
            return 0

    # -----------------------------------------------------------------
    # Accounts
    # -----------------------------------------------------------------

    async def upsert_account(
        self,
        user_id: int,
        client_id: int,
        broker_user_id: int,
        member_code: str,
        display_name: str | None = None,
        collateral: float | None = None,
        utilized_collateral: float | None = None,
        raw_json: str | None = None,
    ) -> int:
        try:
            row = await self.db.fetch_one(
                "SELECT id FROM accounts WHERE client_id = ? AND broker_user_id = ?",
                (client_id, broker_user_id),
            )
            if row:
                await self.db.execute(
                    """UPDATE accounts SET member_code = ?, display_name = ?,
                       collateral = ?, utilized_collateral = ?, raw_json = ?,
                       updated_at = ? WHERE id = ?""",
                    (member_code, display_name, collateral, utilized_collateral,
                     raw_json, _now_iso(), row["id"]),
                )
                return row["id"]
            else:
                return await self.db.execute_insert(
                    """INSERT INTO accounts
                       (user_id, client_id, broker_user_id, member_code,
                        display_name, collateral, utilized_collateral, raw_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (user_id, client_id, broker_user_id, member_code,
                     display_name, collateral, utilized_collateral, raw_json),
                )
        except Exception as exc:
            logger.error("Failed to upsert account client_id=%s: %s", client_id, exc)
            return 0

    # -----------------------------------------------------------------
    # Securities
    # -----------------------------------------------------------------

    async def upsert_security(
        self,
        symbol: str,
        security_id: int,
        exchange_security_id: int,
        isin: str | None = None,
        tick_size: float = 0.1,
        board_lot: int = 1,
        max_quantity: int = 100000,
        dpr_low: float = 0.0,
        dpr_high: float = 0.0,
        security_name: str | None = None,
        raw_json: str | None = None,
    ) -> int:
        try:
            row = await self.db.fetch_one(
                "SELECT id FROM securities WHERE symbol = ?", (symbol.upper(),)
            )
            if row:
                await self.db.execute(
                    """UPDATE securities SET security_id = ?, exchange_security_id = ?,
                       isin = ?, tick_size = ?, board_lot = ?, max_quantity = ?,
                       dpr_low = ?, dpr_high = ?, security_name = ?, raw_json = ?,
                       updated_at = ? WHERE id = ?""",
                    (security_id, exchange_security_id, isin, tick_size, board_lot,
                     max_quantity, dpr_low, dpr_high, security_name, raw_json,
                     _now_iso(), row["id"]),
                )
                return row["id"]
            else:
                return await self.db.execute_insert(
                    """INSERT INTO securities
                       (symbol, security_id, exchange_security_id, isin,
                        tick_size, board_lot, max_quantity, dpr_low, dpr_high,
                        security_name, raw_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (symbol.upper(), security_id, exchange_security_id, isin,
                     tick_size, board_lot, max_quantity, dpr_low, dpr_high,
                     security_name, raw_json),
                )
        except Exception as exc:
            logger.error("Failed to upsert security %s: %s", symbol, exc)
            return 0

    # -----------------------------------------------------------------
    # Strategies
    # -----------------------------------------------------------------

    async def save_strategy(
        self,
        strategy_id: str,
        symbol: str,
        side: str,
        total_quantity: int,
        entry_price: float,
        state: str = "CREATED",
        oco_enabled: bool = True,
        user_id: str | None = None,
        target_price: float | None = None,
        stop_loss_price: float | None = None,
        trailing_config_json: str | None = None,
        filled_quantity: int = 0,
        remaining_quantity: int = 0,
        reserved_quantity: int = 0,
        trigger_state: str | None = None,
        execution_trigger_ids_json: str | None = None,
        legs_json: str | None = None,
    ) -> int:
        try:
            row = await self.db.fetch_one(
                "SELECT id FROM strategies WHERE strategy_id = ?", (strategy_id,)
            )
            if row:
                await self.db.execute(
                    """UPDATE strategies SET state = ?, legs_json = ?,
                       user_id = COALESCE(?, user_id),
                       filled_quantity = ?, remaining_quantity = ?, reserved_quantity = ?,
                       target_price = COALESCE(?, target_price),
                       stop_loss_price = COALESCE(?, stop_loss_price),
                       trailing_config_json = COALESCE(?, trailing_config_json),
                       trigger_state = COALESCE(?, trigger_state),
                       execution_trigger_ids_json = COALESCE(?, execution_trigger_ids_json),
                       updated_at = ? WHERE strategy_id = ?""",
                    (state, legs_json, user_id, filled_quantity, remaining_quantity, reserved_quantity,
                     target_price, stop_loss_price, trailing_config_json, trigger_state,
                     execution_trigger_ids_json, _now_iso(), strategy_id),
                )
                return row["id"]
            else:
                return await self.db.execute_insert(
                    """INSERT INTO strategies
                       (strategy_id, user_id, symbol, side, total_quantity, filled_quantity,
                        remaining_quantity, reserved_quantity, entry_price, target_price,
                        stop_loss_price, trailing_config_json, oco_enabled, state,
                        trigger_state, execution_trigger_ids_json, legs_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (strategy_id, user_id, symbol.upper(), side, total_quantity, filled_quantity,
                     remaining_quantity, reserved_quantity, entry_price, target_price,
                     stop_loss_price, trailing_config_json, 1 if oco_enabled else 0, state,
                     trigger_state, execution_trigger_ids_json, legs_json),
                )
        except Exception as exc:
            logger.error("Failed to save strategy %s: %s", strategy_id, exc)
            return 0

    async def update_strategy_state(
        self, strategy_id: str, new_state: str, legs_json: str | None = None
    ) -> None:
        try:
            now = _now_iso()
            closed_at = now if new_state in ("FILLED", "CLOSED", "CANCELLED", "REJECTED", "ERROR", "EXPIRED") else None
            await self.db.execute(
                """UPDATE strategies SET state = ?, legs_json = COALESCE(?, legs_json),
                   updated_at = ?, closed_at = COALESCE(?, closed_at)
                   WHERE strategy_id = ?""",
                (new_state, legs_json, now, closed_at, strategy_id),
            )
        except Exception as exc:
            logger.error("Failed to update strategy state %s -> %s: %s", strategy_id, new_state, exc)

    async def save_strategy_config(
        self, config: StrategyConfig, user_id: str | None = None
    ) -> int:
        """
        Save complete StrategyConfig object into database/WAL.
        Serializes all target legs, stop losses, trailing stops, per-leg quantities,
        OCO config, expiration TTL, and status.
        """
        try:
            side_str = config.legs[0].side.name if (config.legs and hasattr(config.legs[0].side, "name")) else (str(config.legs[0].side) if config.legs else "BUY")
            state_str = config.status.value if hasattr(config.status, "value") else str(config.status)
            legs_json = json.dumps([leg.to_dict() for leg in config.legs])

            # Extract TP and SL prices if available
            tp_price: Optional[float] = None
            sl_price: Optional[float] = None
            for leg in config.legs:
                if leg.trigger_type == TriggerType.TAKE_PROFIT and tp_price is None:
                    tp_price = leg.computed_trigger_price or leg.target_value
                elif leg.trigger_type == TriggerType.STOP_LOSS and sl_price is None:
                    sl_price = leg.computed_trigger_price or leg.target_value

            trailing_cfg_data = {}
            if config.expires_at_ns is not None:
                trailing_cfg_data["expires_at_ns"] = config.expires_at_ns

            trailing_cfg_json = json.dumps(trailing_cfg_data) if trailing_cfg_data else None

            filled_qty = sum(l.quantity for l in config.legs if l.triggered)
            rem_qty = max(0, config.total_quantity - filled_qty)

            return await self.save_strategy(
                strategy_id=config.strategy_id,
                symbol=config.symbol,
                side=side_str,
                total_quantity=config.total_quantity,
                entry_price=config.entry_price,
                state=state_str,
                oco_enabled=config.oco_enabled,
                user_id=user_id,
                target_price=tp_price,
                stop_loss_price=sl_price,
                trailing_config_json=trailing_cfg_json,
                filled_quantity=filled_qty,
                remaining_quantity=rem_qty,
                legs_json=legs_json,
            )
        except Exception as exc:
            logger.error("Failed to save StrategyConfig %s: %s", config.strategy_id, exc)
            return 0

    async def get_active_strategy_configs(self) -> list[StrategyConfig]:
        """Fetch all active (non-terminal) strategies deserialized as StrategyConfig objects."""
        try:
            rows = await self.get_active_strategies()
            configs: list[StrategyConfig] = []
            for r in rows:
                cfg = self._row_to_strategy_config(r)
                if cfg:
                    configs.append(cfg)
            return configs
        except Exception as exc:
            logger.error("Failed to get active StrategyConfigs: %s", exc)
            return []

    async def get_all_strategy_configs(self, user_id: str | None = None) -> list[StrategyConfig]:
        """Fetch all strategies deserialized as StrategyConfig objects."""
        try:
            rows = await self.get_all_strategies(user_id=user_id)
            configs: list[StrategyConfig] = []
            for r in rows:
                cfg = self._row_to_strategy_config(r)
                if cfg:
                    configs.append(cfg)
            return configs
        except Exception as exc:
            logger.error("Failed to get all StrategyConfigs: %s", exc)
            return []

    def _row_to_strategy_config(self, row: dict[str, Any]) -> Optional[StrategyConfig]:
        try:
            strat_id = row.get("strategy_id")
            if not strat_id:
                return None

            state_str = str(row.get("state", "CREATED")).upper()
            legs: list[TriggerLeg] = []
            legs_json = row.get("legs_json")

            if legs_json:
                try:
                    legs_data = json.loads(legs_json) if isinstance(legs_json, str) else legs_json
                    if isinstance(legs_data, list):
                        for ld in legs_data:
                            legs.append(TriggerLeg.from_dict(ld))
                    elif isinstance(legs_data, dict) and "legs" in legs_data:
                        for ld in legs_data["legs"]:
                            legs.append(TriggerLeg.from_dict(ld))
                except Exception as exc:
                    logger.warning("Failed to deserialize legs_json in _row_to_strategy_config: %s", exc)

            if not legs:
                side_val = Side.parse(row.get("side", "SELL"))
                tp_p = row.get("target_price")
                sl_p = row.get("stop_loss_price")
                qty = int(row.get("total_quantity", 0))
                if tp_p and float(tp_p) > 0:
                    legs.append(TriggerLeg(
                        trigger_type=TriggerType.TAKE_PROFIT,
                        target_type=TargetType.EXACT_PRICE,
                        side=side_val,
                        quantity=qty,
                        target_value=float(tp_p),
                        computed_trigger_price=float(tp_p),
                    ))
                if sl_p and float(sl_p) > 0:
                    legs.append(TriggerLeg(
                        trigger_type=TriggerType.STOP_LOSS,
                        target_type=TargetType.EXACT_PRICE,
                        side=side_val,
                        quantity=qty,
                        target_value=float(sl_p),
                        computed_trigger_price=float(sl_p),
                    ))

            exp_ns = None
            trailing_cfg = row.get("trailing_config_json")
            if trailing_cfg:
                try:
                    tc_data = json.loads(trailing_cfg) if isinstance(trailing_cfg, str) else trailing_cfg
                    if isinstance(tc_data, dict) and "expires_at_ns" in tc_data:
                        exp_ns = int(tc_data["expires_at_ns"])
                except Exception:
                    pass

            st = StrategyState(state_str) if state_str in StrategyState._value2member_map_ else StrategyState.CREATED

            return StrategyConfig(
                strategy_id=strat_id,
                symbol=str(row.get("symbol", "")).upper(),
                entry_price=float(row.get("entry_price", 0.0)),
                total_quantity=int(row.get("total_quantity", 0)),
                oco_enabled=bool(row.get("oco_enabled", 1)),
                expires_at_ns=exp_ns,
                status=st,
                legs=legs,
            )
        except Exception as exc:
            logger.error("Failed to convert row to StrategyConfig: %s", exc)
            return None

    # -----------------------------------------------------------------
    # Strategy Events
    # -----------------------------------------------------------------

    async def log_strategy_event(
        self, strategy_id: str, from_state: str, to_state: str, reason: str | None = None
    ) -> None:
        try:
            await self.db.execute_insert(
                """INSERT INTO strategy_events (strategy_id, from_state, to_state, reason)
                   VALUES (?, ?, ?, ?)""",
                (strategy_id, from_state, to_state, reason),
            )
        except Exception as exc:
            logger.error("Failed to log strategy event %s: %s", strategy_id, exc)

    # -----------------------------------------------------------------
    # Orders
    # -----------------------------------------------------------------

    async def save_order(
        self,
        execution_id: str,
        symbol: str,
        side: str,
        quantity: int,
        requested_price: float,
        state: str = "SUBMITTING",
        strategy_id: str | None = None,
        user_id: str | None = None,
        leg_id: str | None = None,
        tms_order_id: str | None = None,
        order_type: str = "LIMIT",
        filled_quantity: int = 0,
        remaining_quantity: int = 0,
        submitted_price: float | None = None,
        avg_fill_price: float | None = None,
        reconciliation_req: bool = False,
        error_message: str | None = None,
    ) -> int:
        try:
            row = await self.db.fetch_one(
                "SELECT id FROM orders WHERE execution_id = ?", (execution_id,)
            )
            if row:
                await self.db.execute(
                    """UPDATE orders SET state = ?, tms_order_id = COALESCE(?, tms_order_id),
                       submitted_price = COALESCE(?, submitted_price),
                       avg_fill_price = COALESCE(?, avg_fill_price),
                       filled_quantity = ?, remaining_quantity = ?,
                       user_id = COALESCE(?, user_id),
                       reconciliation_req = ?, error_message = COALESCE(?, error_message),
                       updated_at = ? WHERE execution_id = ?""",
                    (state, tms_order_id, submitted_price, avg_fill_price,
                     filled_quantity, remaining_quantity, user_id,
                     1 if reconciliation_req else 0, error_message,
                     _now_iso(), execution_id),
                )
                return row["id"]
            else:
                rem_q = remaining_quantity if remaining_quantity > 0 else (quantity - filled_quantity)
                return await self.db.execute_insert(
                    """INSERT INTO orders
                       (execution_id, strategy_id, user_id, leg_id, tms_order_id,
                        symbol, side, order_type, quantity, filled_quantity, remaining_quantity,
                        requested_price, submitted_price, avg_fill_price,
                        state, reconciliation_req, error_message)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (execution_id, strategy_id, user_id, leg_id, tms_order_id,
                     symbol.upper(), side, order_type, quantity, filled_quantity, rem_q,
                     requested_price, submitted_price, avg_fill_price, state,
                     1 if reconciliation_req else 0, error_message),
                )
        except Exception as exc:
            logger.error("Failed to save order %s: %s", execution_id, exc)
            return 0

    async def update_order_state(
        self,
        execution_id: str,
        new_state: str,
        tms_order_id: str | None = None,
        error_message: str | None = None,
        reconciliation_req: bool | None = None,
    ) -> None:
        try:
            parts = ["state = ?", "updated_at = ?"]
            params: list[Any] = [new_state, _now_iso()]
            if tms_order_id is not None:
                parts.append("tms_order_id = ?")
                params.append(tms_order_id)
            if error_message is not None:
                parts.append("error_message = ?")
                params.append(error_message)
            if reconciliation_req is not None:
                parts.append("reconciliation_req = ?")
                params.append(1 if reconciliation_req else 0)
            params.append(execution_id)
            sql = f"UPDATE orders SET {', '.join(parts)} WHERE execution_id = ?"
            await self.db.execute(sql, tuple(params))
        except Exception as exc:
            logger.error("Failed to update order state %s -> %s: %s", execution_id, new_state, exc)

    # -----------------------------------------------------------------
    # Order Events
    # -----------------------------------------------------------------

    async def log_order_event(
        self, execution_id: str, from_state: str, to_state: str, reason: str | None = None
    ) -> None:
        try:
            await self.db.execute_insert(
                """INSERT INTO order_events (execution_id, from_state, to_state, reason)
                   VALUES (?, ?, ?, ?)""",
                (execution_id, from_state, to_state, reason),
            )
        except Exception as exc:
            logger.error("Failed to log order event %s: %s", execution_id, exc)

    # -----------------------------------------------------------------
    # Executions
    # -----------------------------------------------------------------

    async def save_execution(
        self,
        execution_id: str,
        symbol: str,
        side: str,
        quantity: int,
        limit_price: float,
        trigger_price: float | None = None,
        strategy_id: str | None = None,
        trigger_id: str | None = None,
        user_id: str | None = None,
        status: str = "PENDING",
        raw_payload_json: str | None = None,
        timestamp_ns: int | None = None,
    ) -> int:
        try:
            row = await self.db.fetch_one(
                "SELECT id FROM executions WHERE execution_id = ?", (execution_id,)
            )
            if row:
                await self.db.execute(
                    """UPDATE executions SET status = ?, raw_payload_json = COALESCE(?, raw_payload_json),
                       updated_at = ? WHERE execution_id = ?""",
                    (status, raw_payload_json, _now_iso(), execution_id),
                )
                return row["id"]
            else:
                return await self.db.execute_insert(
                    """INSERT INTO executions
                       (execution_id, strategy_id, trigger_id, user_id, symbol, side,
                        quantity, limit_price, trigger_price, status, raw_payload_json, timestamp_ns)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (execution_id, strategy_id, trigger_id, user_id, symbol.upper(), side,
                     quantity, limit_price, trigger_price, status, raw_payload_json, timestamp_ns),
                )
        except Exception as exc:
            logger.error("Failed to save execution %s: %s", execution_id, exc)
            return 0

    async def update_execution_status(self, execution_id: str, status: str) -> None:
        try:
            await self.db.execute(
                "UPDATE executions SET status = ?, updated_at = ? WHERE execution_id = ?",
                (status, _now_iso(), execution_id),
            )
        except Exception as exc:
            logger.error("Failed to update execution status %s -> %s: %s", execution_id, status, exc)

    async def get_execution(self, execution_id: str) -> dict[str, Any] | None:
        try:
            row = await self.db.fetch_one(
                "SELECT * FROM executions WHERE execution_id = ?", (execution_id,)
            )
            return dict(row) if row else None
        except Exception as exc:
            logger.error("Failed to fetch execution %s: %s", execution_id, exc)
            return None

    # -----------------------------------------------------------------
    # Fills & Fees
    # -----------------------------------------------------------------

    async def record_fill(
        self,
        execution_id: str,
        symbol: str,
        side: str,
        fill_quantity: int,
        fill_price: float,
        fee: float = 0.0,
        tms_order_id: str | None = None,
        fill_id: str | None = None,
        timestamp: str | None = None,
    ) -> int:
        """
        Independently record each fill.
        Duplicate prevention: If an exact fill record exists, returns existing id without duplicating.
        """
        try:
            ts = timestamp or _now_iso()
            # Duplicate fill check
            check_sql = """SELECT id FROM fills
                           WHERE execution_id = ?
                             AND fill_quantity = ?
                             AND fill_price = ?
                             AND (fill_id = ? OR fill_id IS NULL)
                             AND (tms_order_id = ? OR tms_order_id IS NULL)"""
            existing = await self.db.fetch_one(check_sql, (execution_id, fill_quantity, fill_price, fill_id, tms_order_id))
            if existing:
                logger.info("Duplicate fill detected for execution %s; skipping insert.", execution_id)
                return existing["id"]

            fid = await self.db.execute_insert(
                """INSERT INTO fills
                   (fill_id, execution_id, tms_order_id, symbol, side,
                    fill_quantity, fill_price, fee, timestamp)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (fill_id, execution_id, tms_order_id, symbol.upper(), side,
                 fill_quantity, fill_price, fee, ts),
            )

            # Record fee if applicable
            if fee > 0:
                await self.record_fee(
                    execution_id=execution_id,
                    fill_id=fill_id,
                    tms_order_id=tms_order_id,
                    symbol=symbol,
                    amount=fee,
                )

            return fid
        except Exception as exc:
            logger.error("Failed to record fill for %s: %s", execution_id, exc)
            return 0

    async def record_fee(
        self,
        execution_id: str | None,
        fill_id: str | None,
        tms_order_id: str | None,
        symbol: str | None,
        amount: float,
        fee_type: str = "BROKERAGE",
        currency: str = "NPR",
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO fees
                   (execution_id, fill_id, tms_order_id, symbol, fee_type, amount, currency)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (execution_id, fill_id, tms_order_id, symbol.upper() if symbol else None,
                 fee_type, amount, currency),
            )
        except Exception as exc:
            logger.error("Failed to record fee: %s", exc)
            return 0

    async def get_fees_by_execution(self, execution_id: str) -> list[dict[str, Any]]:
        try:
            rows = await self.db.fetch_all(
                "SELECT * FROM fees WHERE execution_id = ? ORDER BY timestamp",
                (execution_id,),
            )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch fees for %s: %s", execution_id, exc)
            return []

    # -----------------------------------------------------------------
    # Positions
    # -----------------------------------------------------------------

    async def snapshot_positions(
        self,
        positions: list[dict[str, Any]],
        user_id: str | None = None,
        account_id: str | None = None,
    ) -> None:
        """Snapshot current depository positions with user context."""
        try:
            now = _now_iso()
            for pos in positions:
                await self.db.execute_insert(
                    """INSERT INTO positions
                       (user_id, account_id, symbol, total_quantity, free_quantity,
                        reserved_quantity, avg_cost, security_name, updated_at, snapshot_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        user_id or pos.get("user_id"),
                        account_id or pos.get("account_id"),
                        pos.get("symbol", "").upper(),
                        pos.get("total_quantity", 0.0),
                        pos.get("free_quantity", 0.0),
                        pos.get("reserved_quantity", 0.0),
                        pos.get("avg_cost"),
                        pos.get("security_name"),
                        now,
                        now,
                    ),
                )
        except Exception as exc:
            logger.error("Failed to snapshot positions: %s", exc)

    # -----------------------------------------------------------------
    # Risk Events & Risk State
    # -----------------------------------------------------------------

    async def log_risk_event(
        self,
        event_type: str,
        user_id: str | None = None,
        symbol: str | None = None,
        passed: bool = True,
        reason: str | None = None,
        kill_switch_active: bool = False,
        circuit_breaker_active: bool = False,
        daily_loss: float = 0.0,
        daily_trade_count: int = 0,
        details_json: str | None = None,
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO risk_events
                   (user_id, event_type, symbol, passed, reason, kill_switch_active,
                    circuit_breaker_active, daily_loss, daily_trade_count, details_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, event_type, symbol.upper() if symbol else None,
                 1 if passed else 0, reason, 1 if kill_switch_active else 0,
                 1 if circuit_breaker_active else 0, daily_loss, daily_trade_count, details_json),
            )
        except Exception as exc:
            logger.error("Failed to log risk event %s: %s", event_type, exc)
            return 0

    async def save_risk_state(
        self,
        kill_switch_state: str = "ENABLED",
        circuit_breaker_state: str = "NORMAL",
        daily_trade_count: int = 0,
        daily_loss: float = 0.0,
        reserved_quantities_json: str | None = None,
        reconciliation_failures: int = 0,
        automation_disabled_reason: str | None = None,
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO risk_state
                   (id, kill_switch_state, circuit_breaker_state, daily_trade_count,
                    daily_loss, reserved_quantities_json, reconciliation_failures,
                    automation_disabled_reason, updated_at)
                   VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                    kill_switch_state = excluded.kill_switch_state,
                    circuit_breaker_state = excluded.circuit_breaker_state,
                    daily_trade_count = excluded.daily_trade_count,
                    daily_loss = excluded.daily_loss,
                    reserved_quantities_json = excluded.reserved_quantities_json,
                    reconciliation_failures = excluded.reconciliation_failures,
                    automation_disabled_reason = excluded.automation_disabled_reason,
                    updated_at = excluded.updated_at""",
                (kill_switch_state, circuit_breaker_state, daily_trade_count, daily_loss,
                 reserved_quantities_json, reconciliation_failures, automation_disabled_reason, _now_iso()),
            )
        except Exception as exc:
            logger.error("Failed to save risk state: %s", exc)
            return 0

    async def get_risk_state(self) -> dict[str, Any] | None:
        try:
            row = await self.db.fetch_one("SELECT * FROM risk_state WHERE id = 1")
            return dict(row) if row else None
        except Exception as exc:
            logger.error("Failed to fetch risk state: %s", exc)
            return None

    # -----------------------------------------------------------------
    # Reconciliation Events
    # -----------------------------------------------------------------

    async def log_reconciliation_event(
        self,
        event_type: str,
        orders_reconciled: int = 0,
        positions_reconciled: int = 0,
        discrepancies_found: int = 0,
        action_taken: str | None = None,
        details_json: str | None = None,
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO reconciliation_events
                   (event_type, orders_reconciled, positions_reconciled,
                    discrepancies_found, action_taken, details_json)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (event_type, orders_reconciled, positions_reconciled,
                 discrepancies_found, action_taken, details_json),
            )
        except Exception as exc:
            logger.error("Failed to log reconciliation event %s: %s", event_type, exc)
            return 0

    # -----------------------------------------------------------------
    # Trades & P&L
    # -----------------------------------------------------------------

    async def record_trade(
        self,
        symbol: str,
        side: str,
        quantity: int,
        entry_price: float,
        exit_price: float | None = None,
        realized_pnl: float | None = None,
        gross_pnl: float = 0.0,
        net_pnl: float = 0.0,
        roi_pct: float = 0.0,
        fees: float = 0.0,
        strategy_id: str | None = None,
        trade_id: str | None = None,
        user_id: str | None = None,
        account_id: str | None = None,
        execution_id: str | None = None,
        entry_order_id: str | None = None,
        exit_order_id: str | None = None,
        trigger_id: str | None = None,
        entry_quantity: int | None = None,
        exit_quantity: int | None = None,
        entry_avg_price: float | None = None,
        exit_avg_price: float | None = None,
        slippage: float = 0.0,
        holding_duration_s: float | None = None,
    ) -> int:
        try:
            rpnl = realized_pnl if realized_pnl is not None else net_pnl
            return await self.db.execute_insert(
                """INSERT INTO trades
                   (trade_id, user_id, account_id, strategy_id, execution_id,
                    entry_order_id, exit_order_id, trigger_id, symbol, side,
                    quantity, entry_quantity, exit_quantity, entry_price, entry_avg_price,
                    exit_price, exit_avg_price, gross_pnl, realized_pnl, net_pnl,
                    roi_pct, slippage, fees, holding_duration_s)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    trade_id, user_id, account_id, strategy_id, execution_id,
                    entry_order_id, exit_order_id, trigger_id, symbol.upper(), side,
                    quantity, entry_quantity or quantity, exit_quantity, entry_price,
                    entry_avg_price or entry_price, exit_price, exit_avg_price or exit_price,
                    gross_pnl, rpnl, net_pnl, roi_pct, slippage, fees, holding_duration_s,
                ),
            )
        except Exception as exc:
            logger.error("Failed to record trade %s: %s", symbol, exc)
            return 0

    async def close_trade(
        self,
        trade_id: int | str,
        exit_price: float,
        realized_pnl: float,
        gross_pnl: float | None = None,
        net_pnl: float | None = None,
        fees: float | None = None,
        roi_pct: float | None = None,
        holding_duration_s: float | None = None,
        exit_quantity: int | None = None,
        exit_avg_price: float | None = None,
    ) -> None:
        try:
            gpnl = gross_pnl if gross_pnl is not None else realized_pnl
            npnl = net_pnl if net_pnl is not None else realized_pnl
            if isinstance(trade_id, int):
                sql = """UPDATE trades SET exit_price = ?, exit_avg_price = COALESCE(?, ?),
                         realized_pnl = ?, gross_pnl = COALESCE(?, gross_pnl),
                         net_pnl = COALESCE(?, net_pnl), fees = COALESCE(?, fees),
                         roi_pct = COALESCE(?, roi_pct), holding_duration_s = COALESCE(?, holding_duration_s),
                         exit_quantity = COALESCE(?, exit_quantity), closed_at = ?
                         WHERE id = ?"""
                params = (
                    exit_price, exit_avg_price, exit_price, realized_pnl, gpnl,
                    npnl, fees, roi_pct, holding_duration_s, exit_quantity, _now_iso(), trade_id
                )
            else:
                sql = """UPDATE trades SET exit_price = ?, exit_avg_price = COALESCE(?, ?),
                         realized_pnl = ?, gross_pnl = COALESCE(?, gross_pnl),
                         net_pnl = COALESCE(?, net_pnl), fees = COALESCE(?, fees),
                         roi_pct = COALESCE(?, roi_pct), holding_duration_s = COALESCE(?, holding_duration_s),
                         exit_quantity = COALESCE(?, exit_quantity), closed_at = ?
                         WHERE trade_id = ?"""
                params = (
                    exit_price, exit_avg_price, exit_price, realized_pnl, gpnl,
                    npnl, fees, roi_pct, holding_duration_s, exit_quantity, _now_iso(), trade_id
                )
            await self.db.execute(sql, params)
        except Exception as exc:
            logger.error("Failed to close trade %s: %s", trade_id, exc)

    async def get_trade_history(
        self, user_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        try:
            if user_id:
                rows = await self.db.fetch_all(
                    "SELECT * FROM trades WHERE user_id = ? ORDER BY opened_at DESC LIMIT ?",
                    (user_id, limit),
                )
            else:
                rows = await self.db.fetch_all(
                    "SELECT * FROM trades ORDER BY opened_at DESC LIMIT ?", (limit,)
                )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch trade history: %s", exc)
            return []

    # -----------------------------------------------------------------
    # P&L Snapshots
    # -----------------------------------------------------------------

    async def save_pnl_snapshot(
        self,
        snapshot_date: str,
        realized_pnl: float = 0.0,
        unrealized_pnl: float = 0.0,
        total_fees: float = 0.0,
        trade_count: int = 0,
        win_count: int = 0,
        loss_count: int = 0,
        portfolio_value: float | None = None,
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO pnl_snapshots
                   (snapshot_date, realized_pnl, unrealized_pnl, total_fees,
                    trade_count, win_count, loss_count, portfolio_value)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (snapshot_date, realized_pnl, unrealized_pnl, total_fees,
                 trade_count, win_count, loss_count, portfolio_value),
            )
        except Exception as exc:
            logger.error("Failed to save P&L snapshot: %s", exc)
            return 0

    # -----------------------------------------------------------------
    # Latency Events
    # -----------------------------------------------------------------

    async def record_latency_event(
        self,
        execution_id: str,
        trigger_timestamp_ns: int | None = None,
        risk_completion_ns: int | None = None,
        request_timestamp_ns: int | None = None,
        response_timestamp_ns: int | None = None,
        total_hot_path_ns: int | None = None,
        total_hot_path_ms: float | None = None,
        prep_latency_ns: int | None = None,
        network_latency_ns: int | None = None,
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO latency_events
                   (execution_id, trigger_timestamp_ns, risk_completion_ns,
                    request_timestamp_ns, response_timestamp_ns,
                    total_hot_path_ns, total_hot_path_ms,
                    prep_latency_ns, network_latency_ns)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (execution_id, trigger_timestamp_ns, risk_completion_ns,
                 request_timestamp_ns, response_timestamp_ns,
                 total_hot_path_ns, total_hot_path_ms,
                 prep_latency_ns, network_latency_ns),
            )
        except Exception as exc:
            logger.error("Failed to record latency event %s: %s", execution_id, exc)
            return 0

    # -----------------------------------------------------------------
    # System Events
    # -----------------------------------------------------------------

    async def log_system_event(
        self,
        event_type: str,
        message: str,
        severity: str = "INFO",
        details_json: str | None = None,
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO system_events
                   (event_type, severity, message, details_json)
                   VALUES (?, ?, ?, ?)""",
                (event_type, severity, message, details_json),
            )
        except Exception as exc:
            logger.error("Failed to log system event %s: %s", event_type, exc)
            return 0

    # -----------------------------------------------------------------
    # Telegram Commands
    # -----------------------------------------------------------------

    async def log_telegram_command(
        self,
        chat_id: str,
        command: str,
        user_id: str | None = None,
        arguments: str | None = None,
        response: str | None = None,
        success: bool = True,
    ) -> int:
        try:
            from nepse_tms.monitoring.structured_logger import redact_secrets

            clean_args = arguments
            if clean_args:
                cmd_lower = (command or "").lower()
                if cmd_lower in ("/tms", "tms", "/connect", "connect", "/login", "login"):
                    parts = clean_args.strip().split()
                    if len(parts) >= 3:
                        clean_args = f"{parts[0]} {parts[1]} [REDACTED]"
                clean_args = str(redact_secrets(clean_args))

            clean_resp = str(redact_secrets(response)) if response is not None else None

            return await self.db.execute_insert(
                """INSERT INTO telegram_commands
                   (chat_id, user_id, command, arguments, response, success)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (chat_id, user_id, command, clean_args, clean_resp,
                 1 if success else 0),
            )
        except Exception as exc:
            logger.error("Failed to log telegram command %s: %s", command, exc)
            return 0

    async def get_all_orders(self, user_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        try:
            if user_id:
                rows = await self.db.fetch_all(
                    "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit),
                )
            else:
                rows = await self.db.fetch_all(
                    "SELECT * FROM orders ORDER BY created_at DESC LIMIT ?", (limit,)
                )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch orders: %s", exc)
            return []

    async def get_all_positions(self, user_id: str | None = None) -> list[dict[str, Any]]:
        try:
            if user_id:
                rows = await self.db.fetch_all(
                    """SELECT p1.* FROM positions p1
                       INNER JOIN (
                           SELECT symbol, MAX(id) as max_id FROM positions
                           WHERE user_id = ? GROUP BY symbol
                       ) p2 ON p1.id = p2.max_id ORDER BY p1.symbol""",
                    (user_id,),
                )
            else:
                rows = await self.db.fetch_all(
                    """SELECT p1.* FROM positions p1
                       INNER JOIN (
                           SELECT symbol, MAX(id) as max_id FROM positions GROUP BY symbol
                       ) p2 ON p1.id = p2.max_id ORDER BY p1.symbol"""
                )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch positions: %s", exc)
            return []

    async def get_all_strategies(self, user_id: str | None = None) -> list[dict[str, Any]]:
        try:
            if user_id:
                rows = await self.db.fetch_all(
                    "SELECT * FROM strategies WHERE user_id = ? ORDER BY created_at DESC",
                    (user_id,),
                )
            else:
                rows = await self.db.fetch_all("SELECT * FROM strategies ORDER BY created_at DESC")
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch strategies: %s", exc)
            return []

    async def get_reconciliation_status(self) -> dict[str, Any]:
        try:
            row = await self.db.fetch_one(
                "SELECT * FROM reconciliation_events ORDER BY timestamp DESC LIMIT 1"
            )
            return dict(row) if row else {"status": "UNKNOWN", "discrepancies": 0}
        except Exception as exc:
            logger.error("Failed to fetch reconciliation status: %s", exc)
            return {"status": "ERROR", "error": str(exc)}

    async def get_risk_status(self) -> dict[str, Any]:
        try:
            state = await self.get_risk_state()
            recent_events = await self.get_recent_risk_events(limit=5)
            return {
                "state": state or {"kill_switch_state": "ENABLED", "circuit_breaker_state": "NORMAL"},
                "recent_events": recent_events,
            }
        except Exception as exc:
            logger.error("Failed to fetch risk status: %s", exc)
            return {"error": str(exc)}

    async def get_active_strategies(self) -> list[dict[str, Any]]:
        """Fetch strategies in active states for recovery."""
        try:
            rows = await self.db.fetch_all(
                """SELECT * FROM strategies
                   WHERE state IN ('CREATED', 'ARMED', 'WATCHING',
                                   'TRIGGERED', 'ORDER_PENDING', 'PARTIALLY_FILLED')
                   ORDER BY created_at""",
            )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch active strategies: %s", exc)
            return []

    async def get_pending_orders(self) -> list[dict[str, Any]]:
        """Fetch orders in unresolved states for reconciliation."""
        try:
            rows = await self.db.fetch_all(
                """SELECT * FROM orders
                   WHERE state IN ('SUBMITTING', 'SUBMITTED', 'ACCEPTED', 'UNKNOWN')
                   ORDER BY created_at""",
            )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch pending orders: %s", exc)
            return []

    async def get_orders_by_strategy(self, strategy_id: str) -> list[dict[str, Any]]:
        """Fetch all orders for a given strategy."""
        try:
            rows = await self.db.fetch_all(
                "SELECT * FROM orders WHERE strategy_id = ? ORDER BY created_at",
                (strategy_id,),
            )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch orders for strategy %s: %s", strategy_id, exc)
            return []

    async def get_fills_by_order(self, execution_id: str) -> list[dict[str, Any]]:
        """Fetch all fills for a given order."""
        try:
            rows = await self.db.fetch_all(
                "SELECT * FROM fills WHERE execution_id = ? ORDER BY timestamp",
                (execution_id,),
            )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch fills for order %s: %s", execution_id, exc)
            return []

    async def get_todays_pnl(self) -> dict[str, Any]:
        """Fetch today's P&L summary."""
        try:
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            row = await self.db.fetch_one(
                "SELECT * FROM pnl_snapshots WHERE snapshot_date = ? ORDER BY created_at DESC LIMIT 1",
                (today,),
            )
            return dict(row) if row else {}
        except Exception as exc:
            logger.error("Failed to fetch today's P&L: %s", exc)
            return {}

    async def record_latency_event(
        self,
        execution_id: str,
        trigger_timestamp_ns: int | None = None,
        risk_completion_ns: int | None = None,
        request_timestamp_ns: int | None = None,
        response_timestamp_ns: int | None = None,
        total_hot_path_ns: int | None = None,
        total_hot_path_ms: float | None = None,
        prep_latency_ns: int | None = None,
        network_latency_ns: int | None = None,
        symbol: str | None = None,
        trading_mode: str | None = "LIVE",
        provider: str | None = None,
        broker: str | None = None,
        outcome: str | None = "SUCCESS",
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO latency_events
                   (execution_id, trigger_timestamp_ns, risk_completion_ns,
                    request_timestamp_ns, response_timestamp_ns, total_hot_path_ns,
                    total_hot_path_ms, prep_latency_ns, network_latency_ns,
                    symbol, trading_mode, provider, broker, outcome)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    execution_id,
                    trigger_timestamp_ns,
                    risk_completion_ns,
                    request_timestamp_ns,
                    response_timestamp_ns,
                    total_hot_path_ns,
                    total_hot_path_ms,
                    prep_latency_ns,
                    network_latency_ns,
                    symbol,
                    trading_mode,
                    provider,
                    broker,
                    outcome,
                ),
            )
        except Exception as exc:
            logger.error("Failed to record latency event %s: %s", execution_id, exc)
            return 0

    async def get_recent_latency_events(self, limit: int = 50) -> list[dict[str, Any]]:
        """Fetch recent latency events for monitoring."""
        try:
            rows = await self.db.fetch_all(
                "SELECT * FROM latency_events ORDER BY timestamp DESC LIMIT ?",
                (limit,),
            )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch latency events: %s", exc)
            return []

    async def get_recent_system_events(
        self, limit: int = 100, severity: str | None = None
    ) -> list[dict[str, Any]]:
        """Fetch recent system events."""
        try:
            if severity:
                rows = await self.db.fetch_all(
                    "SELECT * FROM system_events WHERE severity = ? ORDER BY timestamp DESC LIMIT ?",
                    (severity, limit),
                )
            else:
                rows = await self.db.fetch_all(
                    "SELECT * FROM system_events ORDER BY timestamp DESC LIMIT ?",
                    (limit,),
                )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch system events: %s", exc)
            return []

    async def get_recent_risk_events(
        self, user_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        try:
            if user_id:
                rows = await self.db.fetch_all(
                    "SELECT * FROM risk_events WHERE user_id = ? ORDER BY timestamp DESC LIMIT ?",
                    (user_id, limit),
                )
            else:
                rows = await self.db.fetch_all(
                    "SELECT * FROM risk_events ORDER BY timestamp DESC LIMIT ?", (limit,)
                )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch risk events: %s", exc)
            return []

    async def get_recent_reconciliation_events(self, limit: int = 50) -> list[dict[str, Any]]:
        try:
            rows = await self.db.fetch_all(
                "SELECT * FROM reconciliation_events ORDER BY timestamp DESC LIMIT ?", (limit,)
            )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("Failed to fetch reconciliation events: %s", exc)
            return []

