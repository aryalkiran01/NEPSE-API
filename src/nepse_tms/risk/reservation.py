"""
Quantity Reservation Manager.
"""

from __future__ import annotations

from typing import Dict


class QuantityReservationManager:
    """
    Prevents race conditions where multiple strategies simultaneously reserve
    more free depository quantity than is actually available.
    """

    def __init__(self) -> None:
        self._reservations: Dict[str, Dict[str, int]] = {}

    def reserve(
        self, symbol: str, reservation_id: str, quantity: int, free_quantity: int
    ) -> bool:
        """Attempt to reserve quantity for a symbol."""
        symbol = symbol.strip().upper()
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
        if symbol in self._reservations:
            self._reservations[symbol].pop(reservation_id, None)

    def get_available_free(
        self, symbol: str, total_free: int, exclude_reservation_id: str | None = None
    ) -> int:
        """Return remaining free quantity taking active reservations into account."""
        symbol = symbol.strip().upper()
        reserved = sum(
            v for k, v in self._reservations.get(symbol, {}).items()
            if exclude_reservation_id is None or k != exclude_reservation_id
        )
        return max(0, total_free - reserved)

    def clear(self) -> None:
        """Clear all active reservations."""
        self._reservations.clear()
