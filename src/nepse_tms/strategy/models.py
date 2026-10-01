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
    volatility_mode: str = "FIXED"  # "FIXED" or "VOLATILITY_ADJUSTED"
    atr_multiplier: Optional[float] = None
    min_volume: Optional[float] = None  # Minimum volume filter gate
    min_volume_ratio: Optional[float] = None  # Minimum ratio vs avg volume (e.g. 1.2 = 120%)
    breakout_level: Optional[float] = None  # Optional breakout price level confirmation
    status: StrategyState = StrategyState.CREATED

    def to_dict(self) -> Dict[str, Any]:
        """Serialize TriggerLeg to dictionary for database persistence."""
        return {
            "leg_id": self.leg_id,
            "trigger_type": self.trigger_type.value if hasattr(self.trigger_type, "value") else str(self.trigger_type),
            "target_type": self.target_type.value if hasattr(self.target_type, "value") else str(self.target_type),
            "side": self.side.name if hasattr(self.side, "name") else str(self.side),
            "quantity": self.quantity,
            "target_value": self.target_value,
            "computed_trigger_price": self.computed_trigger_price,
            "trailing_distance": self.trailing_distance,
            "is_trailing_pct": self.is_trailing_pct,
            "highest_price_seen": self.highest_price_seen,
            "lowest_price_seen": self.lowest_price_seen,
            "triggered": self.triggered,
            "triggered_at_ns": self.triggered_at_ns,
            "execution_id": self.execution_id,
            "exchange_order_id": self.exchange_order_id,
            "requires_technical_signal": self.requires_technical_signal,
            "volatility_mode": self.volatility_mode,
            "atr_multiplier": self.atr_multiplier,
            "min_volume": self.min_volume,
            "min_volume_ratio": self.min_volume_ratio,
            "breakout_level": self.breakout_level,
            "status": self.status.value if hasattr(self.status, "value") else str(self.status),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> TriggerLeg:
        """Deserialize TriggerLeg from dictionary."""
        raw_tt = data.get("trigger_type", "TAKE_PROFIT")
        tt = TriggerType(raw_tt) if isinstance(raw_tt, str) and raw_tt in TriggerType._value2member_map_ else (raw_tt if isinstance(raw_tt, TriggerType) else TriggerType.TAKE_PROFIT)

        raw_tgt = data.get("target_type", "EXACT_PRICE")
        tgt = TargetType(raw_tgt) if isinstance(raw_tgt, str) and raw_tgt in TargetType._value2member_map_ else (raw_tgt if isinstance(raw_tgt, TargetType) else TargetType.EXACT_PRICE)

        raw_side = data.get("side", "SELL")
        side = Side.parse(raw_side) if isinstance(raw_side, str) else (raw_side if isinstance(raw_side, Side) else Side.SELL)

        raw_st = data.get("status", "CREATED")
        st = StrategyState(raw_st) if isinstance(raw_st, str) and raw_st in StrategyState._value2member_map_ else (raw_st if isinstance(raw_st, StrategyState) else StrategyState.CREATED)

        return cls(
            leg_id=data.get("leg_id", str(uuid.uuid4())),
            trigger_type=tt,
            target_type=tgt,
            side=side,
            quantity=int(data.get("quantity", 0)),
            target_value=float(data.get("target_value", 0.0)),
            computed_trigger_price=float(data.get("computed_trigger_price", 0.0)),
            trailing_distance=float(data["trailing_distance"]) if data.get("trailing_distance") is not None else None,
            is_trailing_pct=bool(data.get("is_trailing_pct", False)),
            highest_price_seen=float(data["highest_price_seen"]) if data.get("highest_price_seen") is not None else None,
            lowest_price_seen=float(data["lowest_price_seen"]) if data.get("lowest_price_seen") is not None else None,
            triggered=bool(data.get("triggered", False)),
            triggered_at_ns=int(data["triggered_at_ns"]) if data.get("triggered_at_ns") is not None else None,
            execution_id=data.get("execution_id"),
            exchange_order_id=data.get("exchange_order_id"),
            requires_technical_signal=data.get("requires_technical_signal"),
            volatility_mode=str(data.get("volatility_mode", "FIXED")),
            atr_multiplier=float(data["atr_multiplier"]) if data.get("atr_multiplier") is not None else None,
            min_volume=float(data["min_volume"]) if data.get("min_volume") is not None else None,
            min_volume_ratio=float(data["min_volume_ratio"]) if data.get("min_volume_ratio") is not None else None,
            breakout_level=float(data["breakout_level"]) if data.get("breakout_level") is not None else None,
            status=st,
        )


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
    volatility_mode: str = "FIXED"  # "FIXED" or "VOLATILITY_ADJUSTED"
    atr_value: Optional[float] = None
    min_net_rr: Optional[float] = None
    end_of_session_cutoff: Optional[str] = None  # Configurable intraday cutoff (NPT HH:MM)
    auto_cooldown_on_sl: bool = True
    cooldown_duration_sec: float = 300.0  # 5 min cooldown after stop loss
    expires_at_ns: Optional[int] = None
    status: StrategyState = StrategyState.CREATED

    def to_dict(self) -> Dict[str, Any]:
        """Serialize StrategyConfig to dictionary for database persistence."""
        return {
            "strategy_id": self.strategy_id,
            "symbol": self.symbol,
            "entry_price": self.entry_price,
            "total_quantity": self.total_quantity,
            "oco_enabled": self.oco_enabled,
            "volatility_mode": self.volatility_mode,
            "atr_value": self.atr_value,
            "min_net_rr": self.min_net_rr,
            "end_of_session_cutoff": self.end_of_session_cutoff,
            "auto_cooldown_on_sl": self.auto_cooldown_on_sl,
            "cooldown_duration_sec": self.cooldown_duration_sec,
            "expires_at_ns": self.expires_at_ns,
            "status": self.status.value if hasattr(self.status, "value") else str(self.status),
            "legs": [leg.to_dict() for leg in self.legs],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> StrategyConfig:
        """Deserialize StrategyConfig from dictionary."""
        raw_st = data.get("status", "CREATED")
        st = StrategyState(raw_st) if isinstance(raw_st, str) and raw_st in StrategyState._value2member_map_ else (raw_st if isinstance(raw_st, StrategyState) else StrategyState.CREATED)
        legs_data = data.get("legs", [])
        legs = [TriggerLeg.from_dict(l) if isinstance(l, dict) else l for l in legs_data]
        return cls(
            strategy_id=data.get("strategy_id", str(uuid.uuid4())),
            symbol=str(data.get("symbol", "")).upper(),
            entry_price=float(data.get("entry_price", 0.0)),
            total_quantity=int(data.get("total_quantity", 0)),
            oco_enabled=bool(data.get("oco_enabled", True)),
            volatility_mode=str(data.get("volatility_mode", "FIXED")),
            atr_value=float(data["atr_value"]) if data.get("atr_value") is not None else None,
            min_net_rr=float(data["min_net_rr"]) if data.get("min_net_rr") is not None else None,
            end_of_session_cutoff=data.get("end_of_session_cutoff"),
            auto_cooldown_on_sl=bool(data.get("auto_cooldown_on_sl", True)),
            cooldown_duration_sec=float(data.get("cooldown_duration_sec", 300.0)),
            expires_at_ns=int(data["expires_at_ns"]) if data.get("expires_at_ns") is not None else None,
            status=st,
            legs=legs,
        )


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
