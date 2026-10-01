"""
Deterministic Strategy Engine & OCO Coordinator.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Set

from nepse_tms.market.events import MAX_PRICE_AGE_MS, PriceEvent
from nepse_tms.strategy.enums import StrategyState, TriggerType
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg
from nepse_tms.strategy.state_machine import StrategyStateMachine
from nepse_tms.strategy.targets import (
    compute_initial_trigger_price,
    evaluate_trigger,
)

logger = logging.getLogger("nepse_tms.strategy.engine")


class StrategyEngine:
    """
    Deterministic Trigger Strategy Engine.

    GUARANTEE: No AI or non-deterministic decision making.
    Order execution intents are emitted purely based on explicit threshold evaluations.
    Duplicate execution is strictly prevented using strategy_id, leg_id, and execution_id.
    """

    def __init__(self, max_price_age_ms: float = MAX_PRICE_AGE_MS) -> None:
        self.max_price_age_ms = max_price_age_ms
        self.strategies: Dict[str, StrategyConfig] = {}
        self._execution_history: Set[str] = set()
        self._intent_handlers: List[Callable[[ExecutionIntent], Any]] = []

    def add_intent_handler(self, handler: Callable[[ExecutionIntent], Any]) -> None:
        """Register a handler callback for emitted ExecutionIntents."""
        if handler not in self._intent_handlers:
            self._intent_handlers.append(handler)

    def register_strategy(self, config: StrategyConfig) -> str:
        """
        Register and arm a new strategy.
        Computes initial trigger prices and transitions state CREATED -> ARMED -> WATCHING.
        """
        for leg in config.legs:
            compute_initial_trigger_price(config.entry_price, leg)
            leg.status = StrategyStateMachine.transition(leg.status, StrategyState.ARMED)
            leg.status = StrategyStateMachine.transition(leg.status, StrategyState.WATCHING)

        config.status = StrategyStateMachine.transition(config.status, StrategyState.ARMED)
        config.status = StrategyStateMachine.transition(config.status, StrategyState.WATCHING)

        self.strategies[config.strategy_id] = config
        logger.info(
            "Registered strategy %s for %s (%d legs)",
            config.strategy_id,
            config.symbol,
            len(config.legs),
        )
        return config.strategy_id

    def restore_strategy(self, config: StrategyConfig) -> None:
        """
        Restore a persisted strategy from database after process restart.
        Re-computes trigger prices if missing, populates execution history
        for already-triggered legs to prevent duplicate orders, and sets
        active watching state for un-triggered legs.
        Terminal strategies are skipped.
        """
        terminal_states = {
            StrategyState.CLOSED,
            StrategyState.CANCELLED,
            StrategyState.REJECTED,
            StrategyState.EXPIRED,
            StrategyState.FILLED,
            StrategyState.ERROR,
        }
        if config.status in terminal_states:
            logger.debug(
                "Skipping restoration of terminal strategy %s (state=%s)",
                config.strategy_id,
                config.status,
            )
            return

        for leg in config.legs:
            if leg.computed_trigger_price == 0.0 and config.entry_price > 0:
                compute_initial_trigger_price(config.entry_price, leg)

            # Prevent duplicate re-execution of legs that were already triggered
            if leg.triggered or leg.status in (StrategyState.TRIGGERED, StrategyState.ORDER_PENDING, StrategyState.FILLED):
                exec_key = f"{config.strategy_id}:{leg.leg_id}"
                self._execution_history.add(exec_key)
                if leg.execution_id:
                    self._execution_history.add(leg.execution_id)
            elif config.status in (StrategyState.ARMED, StrategyState.WATCHING) and leg.status not in terminal_states:
                leg.status = StrategyState.WATCHING

        if config.status in (StrategyState.ARMED, StrategyState.WATCHING):
            config.status = StrategyState.WATCHING

        self.strategies[config.strategy_id] = config
        logger.info(
            "Restored strategy %s for %s (%s, %d legs)",
            config.strategy_id,
            config.symbol,
            config.status.value if hasattr(config.status, "value") else str(config.status),
            len(config.legs),
        )

    def get_strategy(self, strategy_id: str) -> Optional[StrategyConfig]:
        """Retrieve strategy by ID."""
        return self.strategies.get(strategy_id)

    def get_all_strategies(self) -> List[StrategyConfig]:
        """Retrieve all currently registered strategies."""
        return list(self.strategies.values())

    def get_active_strategies(self) -> List[StrategyConfig]:
        """Retrieve all active (non-terminal) strategies."""
        terminal_states = {
            StrategyState.CLOSED,
            StrategyState.CANCELLED,
            StrategyState.REJECTED,
            StrategyState.EXPIRED,
            StrategyState.FILLED,
            StrategyState.ERROR,
        }
        return [s for s in self.strategies.values() if s.status not in terminal_states]

    def cancel_strategy(self, strategy_id: str, reason: str = "User cancelled") -> bool:
        """Cancel an active strategy and all its un-triggered legs."""
        config = self.strategies.get(strategy_id)
        if not config:
            return False

        for leg in config.legs:
            if not leg.triggered and StrategyStateMachine.can_transition(leg.status, StrategyState.CANCELLED):
                leg.status = StrategyStateMachine.transition(leg.status, StrategyState.CANCELLED)

        if StrategyStateMachine.can_transition(config.status, StrategyState.CANCELLED):
            config.status = StrategyStateMachine.transition(config.status, StrategyState.CANCELLED)

        logger.info("Strategy %s cancelled: %s", strategy_id, reason)
        return True

    def on_price_event(
        self, event: PriceEvent, technical_signal: Optional[str] = None
    ) -> List[ExecutionIntent]:
        """
        Ingest a market PriceEvent and evaluate active strategy triggers deterministically.
        """
        if event.is_stale(self.max_price_age_ms):
            logger.debug(
                "Strategy engine ignoring stale price for %s (age %.2f ms)",
                event.symbol,
                event.age_ms,
            )
            return []

        intents: List[ExecutionIntent] = []
        symbol = event.symbol.strip().upper()

        for config in list(self.strategies.values()):
            if config.symbol.strip().upper() != symbol:
                continue

            if config.status != StrategyState.WATCHING:
                continue

            # Check expiration
            if config.expires_at_ns and time.perf_counter_ns() > config.expires_at_ns:
                config.status = StrategyStateMachine.transition(config.status, StrategyState.EXPIRED)
                for leg in config.legs:
                    if not leg.triggered:
                        leg.status = StrategyStateMachine.transition(leg.status, StrategyState.EXPIRED)
                continue

            for leg in config.legs:
                if leg.triggered or leg.status != StrategyState.WATCHING:
                    continue

                # Deterministic trigger evaluation
                is_triggered = evaluate_trigger(leg, event.price, technical_signal=technical_signal)

                if is_triggered:
                    # DUPLICATE EXECUTION PROTECTION
                    exec_key = f"{config.strategy_id}:{leg.leg_id}"
                    if exec_key in self._execution_history:
                        logger.warning("Duplicate trigger blocked for %s", exec_key)
                        continue

                    self._execution_history.add(exec_key)

                    # Explicit state transition
                    leg.triggered = True
                    leg.triggered_at_ns = time.perf_counter_ns()
                    execution_id = str(uuid.uuid4())
                    trigger_id = f"trig-{uuid.uuid4().hex[:8]}"

                    leg.execution_id = execution_id
                    leg.status = StrategyStateMachine.transition(leg.status, StrategyState.TRIGGERED)

                    intent = ExecutionIntent(
                        execution_id=execution_id,
                        strategy_id=config.strategy_id,
                        leg_id=leg.leg_id,
                        trigger_id=trigger_id,
                        symbol=config.symbol,
                        side=leg.side,
                        quantity=leg.quantity,
                        limit_price=leg.computed_trigger_price,
                        trigger_price=event.price,
                        timestamp_ns=leg.triggered_at_ns,
                    )
                    intents.append(intent)

                    # OCO Application-Level Cancellation Logic
                    if config.oco_enabled:
                        self._apply_oco_cancellation(config, leg)

            # Check if all legs are processed
            active_legs = [l for l in config.legs if l.status == StrategyState.WATCHING]
            if not active_legs:
                all_triggered = all(l.triggered for l in config.legs if l.status != StrategyState.CANCELLED)
                target_state = StrategyState.TRIGGERED if all_triggered else StrategyState.CLOSED
                if StrategyStateMachine.can_transition(config.status, target_state):
                    config.status = StrategyStateMachine.transition(config.status, target_state)

        # Notify handlers
        for intent in intents:
            for handler in self._intent_handlers:
                try:
                    handler(intent)
                except Exception as exc:
                    logger.error("Error in intent handler: %s", exc)

        return intents

    def _apply_oco_cancellation(self, config: StrategyConfig, triggered_leg: TriggerLeg) -> None:
        """
        Application-level One-Cancels-the-Other (OCO) logic.
        If a Take Profit triggers, cancel opposing Stop Loss / Trailing Stop legs, and vice versa.
        """
        is_tp = triggered_leg.trigger_type == TriggerType.TAKE_PROFIT

        for leg in config.legs:
            if leg.leg_id == triggered_leg.leg_id or leg.triggered:
                continue

            if is_tp and leg.trigger_type in (TriggerType.STOP_LOSS, TriggerType.TRAILING_STOP):
                if StrategyStateMachine.can_transition(leg.status, StrategyState.CANCELLED):
                    leg.status = StrategyStateMachine.transition(leg.status, StrategyState.CANCELLED)
                    logger.info("OCO: Cancelled Stop leg %s after TP triggered", leg.leg_id)

            elif not is_tp and leg.trigger_type == TriggerType.TAKE_PROFIT:
                if StrategyStateMachine.can_transition(leg.status, StrategyState.CANCELLED):
                    leg.status = StrategyStateMachine.transition(leg.status, StrategyState.CANCELLED)
                    logger.info("OCO: Cancelled TP leg %s after Stop triggered", leg.leg_id)
