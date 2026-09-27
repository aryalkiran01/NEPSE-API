"""
Strategy Engine Enums and State Definitions.
"""

from enum import Enum


class StrategyState(Enum):
    """Explicit life-cycle states for automated strategy instances."""

    CREATED = "CREATED"
    ARMED = "ARMED"
    WATCHING = "WATCHING"
    TRIGGERED = "TRIGGERED"
    ORDER_PENDING = "ORDER_PENDING"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    ERROR = "ERROR"
    EXPIRED = "EXPIRED"


class TriggerType(Enum):
    """Categorization of trigger conditions."""

    TAKE_PROFIT = "TAKE_PROFIT"
    STOP_LOSS = "STOP_LOSS"
    TRAILING_STOP = "TRAILING_STOP"


class TargetType(Enum):
    """Specification method for trigger pricing."""

    EXACT_PRICE = "EXACT_PRICE"
    PERCENTAGE = "PERCENTAGE"
