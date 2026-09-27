"""
Explicit State Machine and Transition Manager for Strategies and Legs.
"""

from __future__ import annotations

from typing import Set

from nepse_tms.strategy.enums import StrategyState


class InvalidStateTransitionError(ValueError):
    """Raised when an illegal strategy state transition is attempted."""


class StrategyStateMachine:
    """
    Enforces strict, deterministic state transitions across strategy lifecycle.
    """

    VALID_TRANSITIONS: dict[StrategyState, Set[StrategyState]] = {
        StrategyState.CREATED: {StrategyState.ARMED, StrategyState.CANCELLED, StrategyState.ERROR},
        StrategyState.ARMED: {StrategyState.WATCHING, StrategyState.CANCELLED, StrategyState.ERROR},
        StrategyState.WATCHING: {
            StrategyState.TRIGGERED,
            StrategyState.EXPIRED,
            StrategyState.CANCELLED,
            StrategyState.ERROR,
        },
        StrategyState.TRIGGERED: {
            StrategyState.ORDER_PENDING,
            StrategyState.ERROR,
            StrategyState.CANCELLED,
        },
        StrategyState.ORDER_PENDING: {
            StrategyState.PARTIALLY_FILLED,
            StrategyState.FILLED,
            StrategyState.REJECTED,
            StrategyState.ERROR,
            StrategyState.CANCELLED,
        },
        StrategyState.PARTIALLY_FILLED: {
            StrategyState.FILLED,
            StrategyState.CLOSED,
            StrategyState.CANCELLED,
            StrategyState.ERROR,
        },
        StrategyState.FILLED: {StrategyState.CLOSED, StrategyState.ERROR},
        StrategyState.CLOSED: set(),
        StrategyState.CANCELLED: set(),
        StrategyState.REJECTED: set(),
        StrategyState.ERROR: set(),
        StrategyState.EXPIRED: set(),
    }

    @classmethod
    def can_transition(cls, current: StrategyState, target: StrategyState) -> bool:
        if current == target:
            return True
        return target in cls.VALID_TRANSITIONS.get(current, set())

    @classmethod
    def transition(cls, current: StrategyState, target: StrategyState) -> StrategyState:
        if current == target:
            return target
        if not cls.can_transition(current, target):
            raise InvalidStateTransitionError(
                f"Illegal state transition from {current.value} to {target.value}"
            )
        return target
