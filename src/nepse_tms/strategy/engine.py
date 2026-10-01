"""
Deterministic Strategy Engine & OCO Coordinator.

DETERMINISTIC EXECUTION & RISK GUARANTEES:
1. Exact, Percentage, Volatility-Adjusted (ATR), and Trailing Stop triggers.
2. Symbol Cooldown management after Stop Loss, circuit breaker, or order rejection.
3. End-of-Session intraday position / trigger expiry protection.
4. Duplicate trigger prevention via deterministic state machine and execution history.
5. Application-level OCO (One-Cancels-the-Other) synchronization.
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
import logging
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from nepse_tms.market.events import MAX_PRICE_AGE_MS, PriceEvent
from nepse_tms.strategy.enums import StrategyState, TriggerType
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg
from nepse_tms.strategy.state_machine import StrategyStateMachine
from nepse_tms.strategy.targets import (
    compute_initial_trigger_price,
    evaluate_trigger,
)

logger = logging.getLogger("nepse_tms.strategy.engine")

# Nepal Standard Time (UTC+5:45)
NPT_OFFSET = timezone(timedelta(hours=5, minutes=45))


def get_current_npt_time() -> datetime:
    """Return current timestamp in Nepal Standard Time (UTC+5:45)."""
    return datetime.now(timezone.utc).astimezone(NPT_OFFSET)


def is_past_session_cutoff(cutoff_time_str: Optional[str], current_dt: Optional[datetime] = None) -> bool:
    """
    Check if current NPT time is at or past the configured session cutoff (e.g. '14:45').
    """
    if not cutoff_time_str:
        return False
    try:
        parts = cutoff_time_str.strip().split(":")
        cutoff_hour = int(parts[0])
        cutoff_minute = int(parts[1])
    except (ValueError, IndexError):
        logger.warning("Invalid session cutoff format '%s'; expected 'HH:MM'", cutoff_time_str)
        return False

    npt_now = current_dt or get_current_npt_time()
    cutoff_time = npt_now.replace(hour=cutoff_hour, minute=cutoff_minute, second=0, microsecond=0)
    return npt_now >= cutoff_time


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
        # Cooldown tracking: symbol -> {"until_ns": int, "reason": str, "started_at_ns": int}
        self._symbol_cooldowns: Dict[str, Dict[str, Any]] = {}

    def add_intent_handler(self, handler: Callable[[ExecutionIntent], Any]) -> None:
        """Register a handler callback for emitted ExecutionIntents."""
        if handler not in self._intent_handlers:
            self._intent_handlers.append(handler)

    # -------------------------------------------------------------------------
    # Symbol Cooldown Management
    # -------------------------------------------------------------------------

    def set_symbol_cooldown(
        self, symbol: str, duration_sec: float = 300.0, reason: str = "STOP_LOSS"
    ) -> None:
        """
        Put a security symbol into cooldown for the specified duration.
        During cooldown, strategy trigger evaluations for the symbol are suppressed.
        """
        sym = symbol.strip().upper()
        now_ns = time.perf_counter_ns()
        until_ns = now_ns + int(duration_sec * 1_000_000_000)
        self._symbol_cooldowns[sym] = {
            "until_ns": until_ns,
            "reason": reason,
            "started_at_ns": now_ns,
            "duration_sec": duration_sec,
        }
        logger.warning(
            "Symbol cooldown activated for %s for %.1f seconds (reason: %s)",
            sym,
            duration_sec,
            reason,
        )

    def is_symbol_in_cooldown(self, symbol: str) -> Tuple[bool, Optional[str], Optional[float]]:
        """
        Check if a security symbol is currently in cooldown.
        Returns: (is_in_cooldown, reason, remaining_seconds)
        """
        sym = symbol.strip().upper()
        record = self._symbol_cooldowns.get(sym)
        if not record:
            return False, None, None

        now_ns = time.perf_counter_ns()
        if now_ns >= record["until_ns"]:
            # Cooldown expired
            del self._symbol_cooldowns[sym]
            return False, None, None

        remaining_sec = round((record["until_ns"] - now_ns) / 1_000_000_000, 1)
        return True, record["reason"], remaining_sec

    def clear_symbol_cooldown(self, symbol: str) -> bool:
        """Clear active cooldown for a security symbol."""
        sym = symbol.strip().upper()
        if sym in self._symbol_cooldowns:
            del self._symbol_cooldowns[sym]
            logger.info("Cleared cooldown for %s", sym)
            return True
        return False

    def get_all_active_cooldowns(self) -> Dict[str, Dict[str, Any]]:
        """Return all active symbol cooldowns."""
        now_ns = time.perf_counter_ns()
        active = {}
        for sym, rec in list(self._symbol_cooldowns.items()):
            if now_ns < rec["until_ns"]:
                rem = round((rec["until_ns"] - now_ns) / 1_000_000_000, 1)
                active[sym] = {**rec, "remaining_sec": rem}
            else:
                del self._symbol_cooldowns[sym]
        return active

    # -------------------------------------------------------------------------
    # Strategy Registration & Restoration
    # -------------------------------------------------------------------------

    def register_strategy(self, config: StrategyConfig) -> str:
        """
        Register and arm a new strategy.
        Computes initial trigger prices (including ATR volatility adjustment if configured)
        and transitions state CREATED -> ARMED -> WATCHING.
        """
        for leg in config.legs:
            compute_initial_trigger_price(config.entry_price, leg, atr=config.atr_value)
            leg.status = StrategyStateMachine.transition(leg.status, StrategyState.ARMED)
            leg.status = StrategyStateMachine.transition(leg.status, StrategyState.WATCHING)

        config.status = StrategyStateMachine.transition(config.status, StrategyState.ARMED)
        config.status = StrategyStateMachine.transition(config.status, StrategyState.WATCHING)

        self.strategies[config.strategy_id] = config
        logger.info(
            "Registered strategy %s for %s (%d legs, volatility_mode=%s)",
            config.strategy_id,
            config.symbol,
            len(config.legs),
            config.volatility_mode,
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
                compute_initial_trigger_price(config.entry_price, leg, atr=config.atr_value)

            # Prevent duplicate re-execution of legs that were already triggered
            if leg.triggered or leg.status in (
                StrategyState.TRIGGERED,
                StrategyState.ORDER_PENDING,
                StrategyState.FILLED,
            ):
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

    # -------------------------------------------------------------------------
    # Core Hot-Path Price Ingestion & Trigger Evaluation
    # -------------------------------------------------------------------------

    def on_price_event(
        self,
        event: PriceEvent,
        technical_signal: Optional[str] = None,
        current_npt_time: Optional[datetime] = None,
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

        # Check symbol cooldown
        in_cooldown, cooldown_reason, rem_sec = self.is_symbol_in_cooldown(symbol)
        if in_cooldown:
            logger.debug(
                "Strategy engine skipping %s: in active cooldown (%.1fs remaining, reason=%s)",
                symbol,
                rem_sec,
                cooldown_reason,
            )
            return []

        for config in list(self.strategies.values()):
            if config.symbol.strip().upper() != symbol:
                continue

            if config.status != StrategyState.WATCHING:
                continue

            # End-of-Session Cutoff Protection
            if config.end_of_session_cutoff and is_past_session_cutoff(
                config.end_of_session_cutoff, current_dt=current_npt_time
            ):
                logger.info(
                    "Strategy %s expired due to End-of-Session cutoff (%s)",
                    config.strategy_id,
                    config.end_of_session_cutoff,
                )
                config.status = StrategyStateMachine.transition(config.status, StrategyState.EXPIRED)
                for leg in config.legs:
                    if not leg.triggered and StrategyStateMachine.can_transition(leg.status, StrategyState.EXPIRED):
                        leg.status = StrategyStateMachine.transition(leg.status, StrategyState.EXPIRED)
                continue

            # Absolute timestamp expiration
            if config.expires_at_ns and time.perf_counter_ns() > config.expires_at_ns:
                config.status = StrategyStateMachine.transition(config.status, StrategyState.EXPIRED)
                for leg in config.legs:
                    if not leg.triggered and StrategyStateMachine.can_transition(leg.status, StrategyState.EXPIRED):
                        leg.status = StrategyStateMachine.transition(leg.status, StrategyState.EXPIRED)
                continue

            for leg in config.legs:
                if leg.triggered or leg.status != StrategyState.WATCHING:
                    continue

                # Deterministic trigger evaluation with volume & breakout gates
                is_triggered = evaluate_trigger(
                    leg=leg,
                    current_price=event.price,
                    technical_signal=technical_signal,
                    volume=event.volume,
                    avg_volume=None,  # Event carries volume
                )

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

                    # Auto Cooldown on Stop Loss
                    if (
                        leg.trigger_type in (TriggerType.STOP_LOSS, TriggerType.TRAILING_STOP)
                        and config.auto_cooldown_on_sl
                    ):
                        self.set_symbol_cooldown(
                            symbol=config.symbol,
                            duration_sec=config.cooldown_duration_sec,
                            reason=f"STOP_LOSS_TRIGGERED_{leg.leg_id[:8]}",
                        )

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
