"""
Execution Order States.
"""

from enum import Enum


class ExecutionOrderState(Enum):
    """Explicit lifecycle states for order executions."""

    SUBMITTING = "SUBMITTING"
    SUBMITTED = "SUBMITTED"
    ACCEPTED = "ACCEPTED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"  # State is uncertain (e.g. timeout during HTTP POST)
