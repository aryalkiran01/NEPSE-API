"""
Strategy Engine Data Models.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from nepse_tms.models import Side
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType


@dataclass
class TriggerLeg:
    """
    A single target or stop leg inside a strategy configuration.
    """

    leg_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    trigger_type: TriggerType = TriggerType.TAKE_PROFIT
    target_type: TargetType = TargetType.EXACT_PRICE
    side: Side = Side.SELL
    quantity: int = 0
    target_value: float = 0.0  # Exact price or percentage (+8.0 or -4.0)
    computed_trigger_price: float = 0.0
    trailing_distance: Optional[float] = None  # Distance in price or percentage
    is_trailing_pct: bool = False
    highest_price_seen: Optional[float] = None
    lowest_price_seen: Optional[float] = None
    triggered: bool = False
    triggered_at_ns: Optional[int] = None
    execution_id: Optional[str] = None
    exchange_order_id: Optional[str] = None
    requires_technical_signal: Optional[str] = None  # Optional "BUY" or "SELL" filter condition
    status: StrategyState = StrategyState.CREATED


@dataclass
class StrategyConfig:
    """
    Deterministic configuration definition for a trading strategy instance.
    """

    symbol: str
    entry_price: float
    total_quantity: int
    strategy_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    legs: List[TriggerLeg] = field(default_factory=list)
    oco_enabled: bool = True  # One-Cancels-the-Other application logic
    expires_at_ns: Optional[int] = None
    status: StrategyState = StrategyState.CREATED


@dataclass(frozen=True)
class ExecutionIntent:
    """
    Deterministic order execution intent emitted when a trigger fires.
    """

    execution_id: str
    strategy_id: str
    leg_id: str
    trigger_id: str
    symbol: str
    side: Side
    quantity: int
    limit_price: float
    trigger_price: float
    timestamp_ns: int = field(default_factory=time.perf_counter_ns)
