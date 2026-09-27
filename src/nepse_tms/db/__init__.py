"""
Persistent Database Subsystem for NEPSE Trading System.

Provides async SQLite persistence for strategies, orders, fills, positions,
P&L snapshots, latency events, system events, and telegram commands.

CRITICAL PATH NON-BLOCKING RULE:
- All database writes are asynchronous.
- The hot path (PriceEvent -> Strategy -> Risk -> Broker) NEVER blocks on DB.
- A failed analytics insert MUST NOT duplicate an order.
- The system remains operational if a non-critical analytics write fails.
"""

from nepse_tms.db.database import Database
from nepse_tms.db.store import DatabaseStateStore
from nepse_tms.db.writer import AsyncDatabaseWriter

__all__ = [
    "AsyncDatabaseWriter",
    "Database",
    "DatabaseStateStore",
]

