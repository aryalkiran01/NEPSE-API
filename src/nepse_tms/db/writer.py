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
        legs_json: str | None = None,
    ) -> int:
        try:
            row = await self.db.fetch_one(
                "SELECT id FROM strategies WHERE strategy_id = ?", (strategy_id,)
            )
            if row:
                await self.db.execute(
                    """UPDATE strategies SET state = ?, legs_json = ?,
                       updated_at = ? WHERE strategy_id = ?""",
                    (state, legs_json, _now_iso(), strategy_id),
                )
                return row["id"]
            else:
                return await self.db.execute_insert(
                    """INSERT INTO strategies
                       (strategy_id, symbol, side, total_quantity, entry_price,
                        oco_enabled, state, legs_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (strategy_id, symbol.upper(), side, total_quantity,
                     entry_price, 1 if oco_enabled else 0, state, legs_json),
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
        leg_id: str | None = None,
        tms_order_id: str | None = None,
        submitted_price: float | None = None,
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
                       reconciliation_req = ?, error_message = COALESCE(?, error_message),
                       updated_at = ? WHERE execution_id = ?""",
                    (state, tms_order_id, submitted_price,
                     1 if reconciliation_req else 0, error_message,
                     _now_iso(), execution_id),
                )
                return row["id"]
            else:
                return await self.db.execute_insert(
                    """INSERT INTO orders
                       (execution_id, strategy_id, leg_id, tms_order_id,
                        symbol, side, quantity, requested_price, submitted_price,
                        state, reconciliation_req, error_message)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (execution_id, strategy_id, leg_id, tms_order_id,
                     symbol.upper(), side, quantity, requested_price,
                     submitted_price, state,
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
    # Fills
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
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO fills
                   (execution_id, tms_order_id, symbol, side,
                    fill_quantity, fill_price, fee)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (execution_id, tms_order_id, symbol.upper(), side,
                 fill_quantity, fill_price, fee),
            )
        except Exception as exc:
            logger.error("Failed to record fill for %s: %s", execution_id, exc)
            return 0

    # -----------------------------------------------------------------
    # Positions
    # -----------------------------------------------------------------

    async def snapshot_positions(self, positions: list[dict[str, Any]]) -> None:
        """Snapshot current depository positions."""
        try:
            now = _now_iso()
            for pos in positions:
                await self.db.execute_insert(
                    """INSERT INTO positions
                       (symbol, total_quantity, free_quantity, avg_cost,
                        security_name, snapshot_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        pos.get("symbol", "").upper(),
                        pos.get("total_quantity", 0.0),
                        pos.get("free_quantity", 0.0),
                        pos.get("avg_cost"),
                        pos.get("security_name"),
                        now,
                    ),
                )
        except Exception as exc:
            logger.error("Failed to snapshot positions: %s", exc)

    # -----------------------------------------------------------------
    # Trades
    # -----------------------------------------------------------------

    async def record_trade(
        self,
        symbol: str,
        side: str,
        quantity: int,
        entry_price: float,
        exit_price: float | None = None,
        realized_pnl: float | None = None,
        fees: float = 0.0,
        strategy_id: str | None = None,
    ) -> int:
        try:
            return await self.db.execute_insert(
                """INSERT INTO trades
                   (strategy_id, symbol, side, quantity, entry_price,
                    exit_price, realized_pnl, fees)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (strategy_id, symbol.upper(), side, quantity, entry_price,
                 exit_price, realized_pnl, fees),
            )
        except Exception as exc:
            logger.error("Failed to record trade %s: %s", symbol, exc)
            return 0

    async def close_trade(
        self, trade_id: int, exit_price: float, realized_pnl: float
    ) -> None:
        try:
            await self.db.execute(
                "UPDATE trades SET exit_price = ?, realized_pnl = ?, closed_at = ? WHERE id = ?",
                (exit_price, realized_pnl, _now_iso(), trade_id),
            )
        except Exception as exc:
            logger.error("Failed to close trade %d: %s", trade_id, exc)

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
            return await self.db.execute_insert(
                """INSERT INTO telegram_commands
                   (chat_id, user_id, command, arguments, response, success)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (chat_id, user_id, command, arguments, response,
                 1 if success else 0),
            )
        except Exception as exc:
            logger.error("Failed to log telegram command %s: %s", command, exc)
            return 0

    # -----------------------------------------------------------------
    # Query helpers (for reconciliation & analytics)
    # -----------------------------------------------------------------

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
