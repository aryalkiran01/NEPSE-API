"""
Risk Engine Enums.
"""

from enum import Enum


class KillSwitchState(Enum):
    """Kill switch states."""

    ENABLED = "ENABLED"  # Trading active
    DISABLED = "DISABLED"  # Kill switch tripped: block all new automated orders


class CircuitBreakerState(Enum):
    """Circuit breaker states."""

    CLOSED = "CLOSED"  # Normal operation
    OPEN = "OPEN"  # Tripped: blocking orders
