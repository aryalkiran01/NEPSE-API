"""
Quantity Reservation Manager.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Dict, Optional


class QuantityReservationManager:
    """
    Prevents race conditions where multiple strategies or bot instances simultaneously reserve
    more free depository quantity than is actually available.
    Supports in-memory tracking as well as optional SQLite-backed atomic reservation coordination.
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._reservations: Dict[str, Dict[str, int]] = {}
        self.db_path = str(db_path) if db_path else None
        if self.db_path:
            self._init_db()

    def _init_db(self) -> None:
        if not self.db_path:
            return
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS quantity_reservations (
                    symbol          TEXT NOT NULL,
                    reservation_id  TEXT NOT NULL,
                    quantity        INTEGER NOT NULL,
                    created_at      REAL NOT NULL,
                    PRIMARY KEY (symbol, reservation_id)
                );
            """)
            conn.commit()

    def reserve(
        self, symbol: str, reservation_id: str, quantity: int, free_quantity: int
    ) -> bool:
        """Attempt to reserve quantity for a symbol across in-memory and database state."""
        symbol = symbol.strip().upper()
        now = time.time()

        if self.db_path:
            try:
                with sqlite3.connect(self.db_path, timeout=5.0) as conn:
                    # Clean up expired reservations older than 300s
                    conn.execute("DELETE FROM quantity_reservations WHERE created_at < ?", (now - 300.0,))
                    cursor = conn.execute(
                        "SELECT COALESCE(SUM(quantity), 0) FROM quantity_reservations WHERE symbol = ? AND reservation_id != ?",
                        (symbol, reservation_id),
                    )
                    row = cursor.fetchone()
                    db_reserved = row[0] if row else 0
                    if db_reserved + quantity > free_quantity:
                        return False
                    conn.execute(
                        """
                        INSERT INTO quantity_reservations (symbol, reservation_id, quantity, created_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(symbol, reservation_id) DO UPDATE SET quantity=excluded.quantity, created_at=excluded.created_at
                        """,
                        (symbol, reservation_id, quantity, now),
                    )
                    conn.commit()
            except Exception:
                pass

        current_reserved = sum(
            v for k, v in self._reservations.get(symbol, {}).items() if k != reservation_id
        )
        if current_reserved + quantity > free_quantity:
            return False
        if symbol not in self._reservations:
            self._reservations[symbol] = {}
        self._reservations[symbol][reservation_id] = quantity
        return True

    def release(self, symbol: str, reservation_id: str) -> None:
        """Release a previously held reservation."""
        symbol = symbol.strip().upper()
        if self.db_path:
            try:
                with sqlite3.connect(self.db_path, timeout=5.0) as conn:
                    conn.execute(
                        "DELETE FROM quantity_reservations WHERE symbol = ? AND reservation_id = ?",
                        (symbol, reservation_id),
                    )
                    conn.commit()
            except Exception:
                pass

        if symbol in self._reservations:
            self._reservations[symbol].pop(reservation_id, None)

    def get_available_free(
        self, symbol: str, total_free: int, exclude_reservation_id: str | None = None
    ) -> int:
        """Return remaining free quantity taking active reservations into account."""
        symbol = symbol.strip().upper()
        db_reserved = 0
        if self.db_path:
            try:
                with sqlite3.connect(self.db_path, timeout=5.0) as conn:
                    if exclude_reservation_id:
                        cursor = conn.execute(
                            "SELECT COALESCE(SUM(quantity), 0) FROM quantity_reservations WHERE symbol = ? AND reservation_id != ?",
                            (symbol, exclude_reservation_id),
                        )
                    else:
                        cursor = conn.execute(
                            "SELECT COALESCE(SUM(quantity), 0) FROM quantity_reservations WHERE symbol = ?",
                            (symbol,),
                        )
                    row = cursor.fetchone()
                    db_reserved = row[0] if row else 0
            except Exception:
                pass

        mem_reserved = sum(
            v for k, v in self._reservations.get(symbol, {}).items()
            if exclude_reservation_id is None or k != exclude_reservation_id
        )
        reserved = max(db_reserved, mem_reserved)
        return max(0, total_free - reserved)

    def clear(self) -> None:
        """Clear all active reservations."""
        if self.db_path:
            try:
                with sqlite3.connect(self.db_path, timeout=5.0) as conn:
                    conn.execute("DELETE FROM quantity_reservations")
                    conn.commit()
            except Exception:
                pass
        self._reservations.clear()

