"""
Deterministic Strategy Engine Subsystem.
"""

from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import (
    ExecutionIntent,
    StrategyConfig,
    TriggerLeg,
)
from nepse_tms.strategy.state_machine import (
    InvalidStateTransitionError,
    StrategyStateMachine,
)
from nepse_tms.strategy.targets import (
    compute_initial_trigger_price,
    evaluate_trigger,
    update_trailing_stop,
)

__all__ = [
    "ExecutionIntent",
    "InvalidStateTransitionError",
    "StrategyConfig",
    "StrategyEngine",
    "StrategyState",
    "StrategyStateMachine",
    "TargetType",
    "TriggerLeg",
    "TriggerType",
    "compute_initial_trigger_price",
    "evaluate_trigger",
    "update_trailing_stop",
]
