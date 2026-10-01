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
from nepse_tms.strategy.sizing import (
    NetRiskRewardReport,
    PositionSizeResult,
    calculate_net_risk_reward,
    calculate_risk_based_position_size,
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
    "NetRiskRewardReport",
    "PositionSizeResult",
    "StrategyConfig",
    "StrategyEngine",
    "StrategyState",
    "StrategyStateMachine",
    "TargetType",
    "TriggerLeg",
    "TriggerType",
    "calculate_net_risk_reward",
    "calculate_risk_based_position_size",
    "compute_initial_trigger_price",
    "evaluate_trigger",
    "update_trailing_stop",
]
