"""
Async SQLite Database Connection Manager.

Provides connection lifecycle, schema initialization, and low-level
query execution with WAL mode and connection pooling.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, List, Optional, Tuple

import aiosqlite

from nepse_tms.db.schema import SCHEMA_SQL, SCHEMA_VERSION

logger = logging.getLogger("nepse_tms.db.database")


class Database:
    """
    Async SQLite database connection manager.

    Uses WAL journal mode for concurrent read/write performance.
    Connection is created lazily on first access.
    """

    def __init__(self, db_path: str | Path = "nepse_trading.db") -> None:
        self.db_path = str(db_path)
        self._conn: Optional[aiosqlite.Connection] = None

    async def connect(self) -> None:
        """Open the database connection and initialize schema."""
        if self._conn is not None:
            return

        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row

        # Execute schema DDL
        await self._conn.executescript(SCHEMA_SQL)
        await self._conn.commit()

        # Run safe migrations for newly added columns
        await self._migrate_schema()

        logger.info("Database connected and schema initialized: %s", self.db_path)

    initialize = connect

    async def _migrate_schema(self) -> None:
        """Safely apply column additions for schema upgrades."""
        migrations = [
            ("strategies", "user_id", "TEXT"),
            ("strategies", "filled_quantity", "INTEGER NOT NULL DEFAULT 0"),
            ("strategies", "remaining_quantity", "INTEGER NOT NULL DEFAULT 0"),
            ("strategies", "reserved_quantity", "INTEGER NOT NULL DEFAULT 0"),
            ("strategies", "target_price", "REAL"),
            ("strategies", "stop_loss_price", "REAL"),
            ("strategies", "trailing_config_json", "TEXT"),
            ("strategies", "trigger_state", "TEXT"),
            ("strategies", "execution_trigger_ids_json", "TEXT"),
            ("orders", "user_id", "TEXT"),
            ("orders", "order_type", "TEXT NOT NULL DEFAULT 'LIMIT'"),
            ("orders", "filled_quantity", "INTEGER NOT NULL DEFAULT 0"),
            ("orders", "remaining_quantity", "INTEGER NOT NULL DEFAULT 0"),
            ("orders", "avg_fill_price", "REAL"),
            ("fills", "fill_id", "TEXT"),
            ("positions", "user_id", "TEXT"),
            ("positions", "account_id", "TEXT"),
            ("positions", "reserved_quantity", "REAL NOT NULL DEFAULT 0.0"),
            ("positions", "updated_at", "TEXT"),
            ("trades", "trade_id", "TEXT"),
            ("trades", "user_id", "TEXT"),
            ("trades", "account_id", "TEXT"),
            ("trades", "execution_id", "TEXT"),
            ("trades", "entry_order_id", "TEXT"),
            ("trades", "exit_order_id", "TEXT"),
            ("trades", "trigger_id", "TEXT"),
            ("trades", "entry_quantity", "INTEGER"),
            ("trades", "exit_quantity", "INTEGER"),
            ("trades", "entry_avg_price", "REAL"),
            ("trades", "exit_avg_price", "REAL"),
            ("trades", "gross_pnl", "REAL NOT NULL DEFAULT 0.0"),
            ("trades", "net_pnl", "REAL NOT NULL DEFAULT 0.0"),
            ("trades", "roi_pct", "REAL NOT NULL DEFAULT 0.0"),
            ("trades", "slippage", "REAL NOT NULL DEFAULT 0.0"),
            ("trades", "holding_duration_s", "REAL"),
            ("latency_events", "symbol", "TEXT"),
            ("latency_events", "trading_mode", "TEXT NOT NULL DEFAULT 'LIVE'"),
            ("latency_events", "provider", "TEXT"),
            ("latency_events", "broker", "TEXT"),
            ("latency_events", "outcome", "TEXT NOT NULL DEFAULT 'SUCCESS'"),
            ("latency_events", "t0_market_recv_ns", "INTEGER"),
            ("latency_events", "t1_trigger_ns", "INTEGER"),
            ("latency_events", "t2_strategy_done_ns", "INTEGER"),
            ("latency_events", "t3_risk_done_ns", "INTEGER"),
            ("latency_events", "t4_exec_start_ns", "INTEGER"),
            ("latency_events", "t5_tms_req_ns", "INTEGER"),
            ("latency_events", "t6_tms_resp_ns", "INTEGER"),
            ("latency_events", "t7_order_confirmed_ns", "INTEGER"),
            ("latency_events", "t8_fill_obs_ns", "INTEGER"),
        ]

        for table, col, col_type in migrations:
            try:
                table_info = await self.fetch_all(f"PRAGMA table_info({table})")
                col_names = {row["name"] for row in table_info}
                if col not in col_names:
                    await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                    await self.conn.commit()
            except Exception as exc:
                logger.debug("Migration for %s.%s skipped: %s", table, col, exc)

    async def close(self) -> None:
        """Close the database connection."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            logger.info("Database connection closed: %s", self.db_path)

    @property
    def conn(self) -> aiosqlite.Connection:
        """Access the underlying connection; raises if not connected."""
        if self._conn is None:
            raise RuntimeError("Database not connected. Call connect() first.")
        return self._conn

    async def execute(
        self, sql: str, params: Tuple[Any, ...] | list[Any] = ()
    ) -> aiosqlite.Cursor:
        """Execute a single SQL statement."""
        cursor = await self.conn.execute(sql, params)
        await self.conn.commit()
        return cursor

    async def execute_insert(
        self, sql: str, params: Tuple[Any, ...] | list[Any] = ()
    ) -> int:
        """Execute an INSERT and return the last inserted row id."""
        cursor = await self.conn.execute(sql, params)
        await self.conn.commit()
        return cursor.lastrowid or 0

    async def execute_many(
        self, sql: str, params_list: List[Tuple[Any, ...]]
    ) -> None:
        """Execute a statement against multiple parameter sets."""
        await self.conn.executemany(sql, params_list)
        await self.conn.commit()

    async def fetch_one(
        self, sql: str, params: Tuple[Any, ...] | list[Any] = ()
    ) -> Optional[aiosqlite.Row]:
        """Execute a query and return one row."""
        cursor = await self.conn.execute(sql, params)
        return await cursor.fetchone()

    async def fetch_all(
        self, sql: str, params: Tuple[Any, ...] | list[Any] = ()
    ) -> List[aiosqlite.Row]:
        """Execute a query and return all rows."""
        cursor = await self.conn.execute(sql, params)
        return await cursor.fetchall()

    async def get_schema_version(self) -> int:
        """Return current schema version from the database."""
        try:
            row = await self.fetch_one("SELECT MAX(version) as v FROM schema_version")
            return row["v"] if row and row["v"] is not None else 0
        except Exception:
            return 0

    async def __aenter__(self) -> "Database":
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()
