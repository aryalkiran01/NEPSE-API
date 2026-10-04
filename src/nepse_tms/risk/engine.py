"""
Centralized Risk Engine.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from nepse_tms.market.events import MAX_PRICE_AGE_MS, PriceEvent
from nepse_tms.market.session import get_nepse_market_status, is_nepse_open
from nepse_tms.models import Side
from nepse_tms.risk.circuit_breaker import CircuitBreaker
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.risk.reservation import QuantityReservationManager
from nepse_tms.strategy.enums import StrategyState
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig

logger = logging.getLogger("nepse_tms.risk.engine")


@dataclass
class RiskCheckResult:
    """Detailed result of risk engine validation."""

    passed: bool
    reason: str = "OK"
    failed_checks: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.passed


@dataclass
class RiskConfig:
    """Risk parameters and thresholds aligned with Technical Architecture Spec v1.0."""

    automation_enabled: bool = True
    market_open: bool = True
    enforce_market_hours: bool = False
    max_price_age_ms: float = MAX_PRICE_AGE_MS  # 1000.0 ms
    max_order_value: float = 100_000.0          # Rs 100,000 max order value
    max_daily_loss: float = 5_000.0             # Rs 5,000 max daily loss
    max_trades_per_day: int = 20                # 20 max trades per day
    circuit_breaker_failures: int = 5
    circuit_breaker_window_sec: float = 60.0
    feed_frozen_timeout_sec: float = 15.0



class RiskEngine:
    """
    Risk Engine evaluating all automated execution intents prior to broker submission.

    RULE: No automated order may reach the broker without passing all 15 risk checks.
    """

    def __init__(
        self,
        config: RiskConfig | None = None,
        reservation_manager: QuantityReservationManager | None = None,
        db_path: str | Path | None = None,
    ) -> None:
        self.config = config or RiskConfig()
        self.kill_switch_state = KillSwitchState.ENABLED
        self.circuit_breaker = CircuitBreaker(
            failure_threshold=self.config.circuit_breaker_failures,
            window_seconds=self.config.circuit_breaker_window_sec,
        )
        self.reservation_manager = reservation_manager or QuantityReservationManager(db_path=db_path)
        self.tms_connection_healthy = True
        self.valid_symbols: Set[str] = set()

        # Realized & unrealized P&L and daily trade counters
        self.current_daily_loss: float = 0.0
        self.daily_trade_count: int = 0
        self.executed_intents: Set[str] = set()
        self.automation_disable_reason: Optional[str] = None
        self.market_data_fresh: bool = True
        self.feed_frozen: bool = False
        self.database_healthy: bool = True

    @property
    def automation_enabled(self) -> bool:
        return (
            self.config.automation_enabled
            and self.market_data_fresh
            and not self.feed_frozen
            and self.database_healthy
            and self.tms_connection_healthy
        )

    @automation_enabled.setter
    def automation_enabled(self, val: bool) -> None:
        self.config.automation_enabled = val
        if not val and not self.automation_disable_reason:
            self.automation_disable_reason = "Manual / System disable"

    def disable_automation(self, reason: str = "Unspecified") -> None:
        """Disable automated trading with explicit reason."""
        self.config.automation_enabled = False
        self.automation_disable_reason = reason
        logger.warning("Automated trading DISABLED: %s", reason)

    def enable_automation(self, reason: str = "Explicit resume") -> None:
        """Enable automated trading."""
        self.config.automation_enabled = True
        self.automation_disable_reason = None
        logger.info("Automated trading ENABLED: %s", reason)

    def set_kill_switch(self, state: KillSwitchState) -> None:
        """Set global kill switch state."""
        self.kill_switch_state = state
        logger.warning("Kill switch set to %s", state.value)

    def record_trade_execution(self, intent_id: str, loss_amount: float = 0.0) -> None:
        """Record executed trade and update daily loss / trade count trackers."""
        self.executed_intents.add(intent_id)
        self.daily_trade_count += 1
        if loss_amount > 0:
            self.current_daily_loss += loss_amount

    def is_market_open(self, dt: Optional[datetime] = None) -> bool:
        """Check if market is open based on config and centralized session status (fails closed)."""
        if not self.config.market_open:
            return False
        if self.config.enforce_market_hours:
            try:
                return is_nepse_open(dt)
            except Exception as exc:
                logger.error("Error evaluating market hours: %s (failing closed)", exc)
                return False
        return True

    def validate_intent(
        self,
        intent: ExecutionIntent,
        strategy: StrategyConfig,
        price_event: PriceEvent,
        free_quantity: float,
        board_lot: int = 1,
        max_allowed_qty: int = 100000,
        feed_frozen: bool = False,
    ) -> RiskCheckResult:
        """
        Evaluate all 15 risk checks deterministically.
        """
        failed: List[str] = []

        # 1. Automation enabled
        if not self.config.automation_enabled:
            failed.append("AUTOMATION_DISABLED")

        # 2. Kill switch
        if self.kill_switch_state == KillSwitchState.DISABLED:
            failed.append("KILL_SWITCH_DISABLED")

        # 3. Circuit breaker
        if self.circuit_breaker.is_tripped():
            failed.append("CIRCUIT_BREAKER_TRIPPED")

        # 4. Market open
        if not self.is_market_open():
            failed.append("MARKET_CLOSED")

        # 5. Market data fresh & not frozen
        if price_event.is_stale(self.config.max_price_age_ms):
            failed.append(f"STALE_MARKET_DATA ({price_event.age_ms:.2f}ms)")
        if feed_frozen or self.feed_frozen:
            failed.append("FROZEN_MARKET_FEED")

        # 6. TMS connection healthy
        if not self.tms_connection_healthy:
            failed.append("TMS_CONNECTION_UNHEALTHY")

        # 7. Symbol valid
        if self.valid_symbols and intent.symbol.upper() not in self.valid_symbols:
            failed.append(f"INVALID_SYMBOL_{intent.symbol}")

        # 8. Quantity valid
        if intent.quantity <= 0:
            failed.append("QUANTITY_NON_POSITIVE")
        if board_lot > 0 and intent.quantity % board_lot != 0:
            failed.append(f"QUANTITY_NOT_BOARD_LOT_MULTIPLE_{board_lot}")
        if max_allowed_qty > 0 and intent.quantity > max_allowed_qty:
            failed.append(f"QUANTITY_EXCEEDS_MAX_{max_allowed_qty}")

        # 9. Sufficient free quantity & reservation check (for SELL)
        if intent.side == Side.SELL:
            available_free = self.reservation_manager.get_available_free(
                intent.symbol, int(free_quantity)
            )
            if intent.quantity > available_free:
                failed.append(
                    f"INSUFFICIENT_FREE_QUANTITY (available {available_free}, needed {intent.quantity})"
                )

        # 10. Strategy is armed / watching
        if strategy.status not in (StrategyState.ARMED, StrategyState.WATCHING, StrategyState.TRIGGERED):
            failed.append(f"STRATEGY_NOT_ARMED_{strategy.status.value}")

        # 11. Strategy has not already executed this intent
        if intent.execution_id in self.executed_intents:
            failed.append("STRATEGY_ALREADY_EXECUTED")

        # 12. Daily loss limit
        if self.current_daily_loss >= self.config.max_daily_loss:
            failed.append(f"DAILY_LOSS_LIMIT_EXCEEDED ({self.current_daily_loss:.2f})")

        # 13. Maximum order value
        order_value = intent.quantity * intent.limit_price
        if order_value > self.config.max_order_value:
            failed.append(f"MAX_ORDER_VALUE_EXCEEDED ({order_value:.2f} > {self.config.max_order_value:.2f})")

        # 14. Maximum trades per day
        if self.daily_trade_count >= self.config.max_trades_per_day:
            failed.append("MAX_DAILY_TRADES_EXCEEDED")

        if failed:
            reason = f"Risk checks failed: {'; '.join(failed)}"
            logger.warning("Intent %s rejected by Risk Engine: %s", intent.execution_id, reason)
            return RiskCheckResult(passed=False, reason=reason, failed_checks=failed)

        # Reserve quantity for SELL orders if passed
        if intent.side == Side.SELL:
            reserved_ok = self.reservation_manager.reserve(
                intent.symbol, intent.execution_id, intent.quantity, int(free_quantity)
            )
            if not reserved_ok:
                failed.append("QUANTITY_RESERVATION_RACE_FAILED")
                reason = f"Risk checks failed: {'; '.join(failed)}"
                return RiskCheckResult(passed=False, reason=reason, failed_checks=failed)

        return RiskCheckResult(passed=True, reason="OK")

    def validate_order(
        self,
        user_id: str,
        symbol: str,
        side: Side,
        quantity: int,
        price: float,
        price_event: Optional[PriceEvent] = None,
        free_quantity: Optional[float] = None,
        available_collateral: Optional[float] = None,
        board_lot: int = 1,
        max_allowed_qty: int = 100000,
        order_mode: str = "NORMAL",
        dpr_low: Optional[float] = None,
        dpr_high: Optional[float] = None,
        tick_size: Optional[float] = None,
        reservation_id: Optional[str] = None,
        previous_close: Optional[float] = None,
    ) -> RiskCheckResult:
        """
        Validate a manual order (e.g. from Telegram) against all risk limits.
        Enforces user isolation, quantity bounds, price bands (or AMO +-15% of previous close), collateral, kill switch,
        circuit breaker, stale market data, and quantity reservations.
        """
        failed: List[str] = []
        is_amo = str(order_mode).upper() == "AMO"

        market_ltp = price_event.price if price_event else None
        amo_low: Optional[float] = None
        amo_high: Optional[float] = None
        if is_amo:
            if previous_close is not None and previous_close > 0:
                amo_low = round(previous_close * 0.85, 2)
                amo_high = round(previous_close * 1.15, 2)
            elif dpr_low is not None and dpr_high is not None and dpr_low > 0:
                amo_low = dpr_low
                amo_high = dpr_high

            obs_ts = price_event.observation_timestamp if price_event else None
            logger.info(
                "[DIAGNOSTIC] AMO Risk Validation | symbol=%s, previous_close=%s, amo_low=%s, amo_high=%s, user_order_price=%.2f, market_ltp=%s, selected_observation_timestamp=%s",
                symbol,
                f"{previous_close:.2f}" if previous_close is not None else "None",
                f"{amo_low:.2f}" if amo_low is not None else "None",
                f"{amo_high:.2f}" if amo_high is not None else "None",
                price,
                market_ltp,
                obs_ts,
            )
        else:
            logger.info(
                "[DIAGNOSTIC] RiskEngine validation | market_ltp=%s, order_price=%.2f, draft.price=%.2f, risk_order.price=%.2f, order_mode=%s",
                market_ltp,
                price,
                price,
                price,
                order_mode,
            )

        # 1. Authenticated user isolation
        if not user_id or user_id.strip() == "":
            failed.append("UNAUTHENTICATED_USER")

        # 2. Kill switch
        if self.kill_switch_state == KillSwitchState.DISABLED:
            failed.append("KILL_SWITCH_DISABLED")

        # 3. Circuit breaker
        if self.circuit_breaker.is_tripped():
            failed.append("CIRCUIT_BREAKER_TRIPPED")

        # 4. Market open check (NORMAL requires market open; AMO is specifically designed for market closed)
        if not self.is_market_open():
            if not is_amo:
                failed.append("MARKET_CLOSED")

        # 5. TMS connection healthy
        if not self.tms_connection_healthy:
            failed.append("TMS_CONNECTION_UNHEALTHY")

        # 6. Market data fresh / feed not frozen
        if not is_amo and self.feed_frozen:
            failed.append("FROZEN_MARKET_FEED")
        if not is_amo and price_event and price_event.is_stale(self.config.max_price_age_ms):
            failed.append(f"MARKET_DATA_STALE ({price_event.age_ms:.2f}ms)")

        # 7. Valid symbol
        if self.valid_symbols and symbol.strip().upper() not in self.valid_symbols:
            failed.append(f"INVALID_SYMBOL_{symbol}")

        # 8. Quantity bounds
        if quantity <= 0:
            failed.append("QUANTITY_NON_POSITIVE")
        if board_lot > 0 and quantity % board_lot != 0:
            failed.append(f"QUANTITY_NOT_BOARD_LOT_MULTIPLE_{board_lot}")
        if max_allowed_qty > 0 and quantity > max_allowed_qty:
            failed.append(f"QUANTITY_EXCEEDS_MAX_{max_allowed_qty}")

        # 9. Valid price & price band
        if price <= 0:
            failed.append("PRICE_NON_POSITIVE")
        elif is_amo:
            # AMO Price Validation: enforce tick size and AMO +-15% price band around previous close
            if tick_size and tick_size > 0:
                if abs(round(price / tick_size) * tick_size - price) > 1e-9:
                    problems_tick = f"PRICE_NOT_ON_TICK_{tick_size}"
                    failed.append(problems_tick)
            if previous_close is not None and previous_close > 0:
                amo_low_bound = round(previous_close * 0.85, 2)
                amo_high_bound = round(previous_close * 1.15, 2)
                if price < amo_low_bound - 1e-9 or price > amo_high_bound + 1e-9:
                    failed.append(
                        f"PRICE_OUTSIDE_AMO_RANGE (Price Rs {price:.2f} outside ±15% [{amo_low_bound:.2f}, {amo_high_bound:.2f}] of previous close {previous_close:.2f})"
                    )
            elif dpr_low is not None and dpr_high is not None and dpr_low > 0 and dpr_high >= dpr_low:
                if not (dpr_low <= price <= dpr_high):
                    failed.append(
                        f"PRICE_OUTSIDE_DPR_RANGE (Price Rs {price:.2f} outside [{dpr_low:.2f}, {dpr_high:.2f}])"
                    )
            else:
                failed.append("MISSING_PREVIOUS_CLOSE_DATA (AMO requires genuine previous close price)")
        elif price_event and price_event.price > 0:
            lower_band = price_event.price * 0.90
            upper_band = price_event.price * 1.10
            if price < lower_band or price > upper_band:
                failed.append(
                    f"PRICE_OUTSIDE_CIRCUIT_BAND (Price Rs {price:.1f} outside [{lower_band:.1f}, {upper_band:.1f}])"
                )

        # 10. Maximum order value
        order_value = quantity * price
        if order_value > self.config.max_order_value:
            failed.append(f"MAX_ORDER_VALUE_EXCEEDED ({order_value:.2f} > {self.config.max_order_value:.2f})")

        # 11. Daily loss & trade limits
        if self.current_daily_loss >= self.config.max_daily_loss:
            failed.append(f"DAILY_LOSS_LIMIT_EXCEEDED ({self.current_daily_loss:.2f})")
        if self.daily_trade_count >= self.config.max_trades_per_day:
            failed.append("MAX_DAILY_TRADES_EXCEEDED")

        # 12. Available collateral (for BUY)
        if side == Side.BUY and available_collateral is not None:
            if order_value > available_collateral:
                failed.append(
                    f"INSUFFICIENT_COLLATERAL (Required Rs {order_value:.2f}, Available Rs {available_collateral:.2f})"
                )

        # 13. Available free quantity & reservation (for SELL)
        user_symbol_key = f"{user_id}:{symbol.upper()}"
        res_id = reservation_id or f"manual-{time.perf_counter_ns()}"
        if side == Side.SELL and free_quantity is not None:
            available_free = self.reservation_manager.get_available_free(
                user_symbol_key, int(free_quantity), exclude_reservation_id=res_id
            )
            if quantity > available_free:
                failed.append(
                    f"INSUFFICIENT_FREE_QUANTITY (Available {available_free}, Requested {quantity})"
                )

        if failed:
            reason = f"Risk checks failed: {'; '.join(failed)}"
            logger.warning("Order validation rejected for user %s (%s %s %d): %s", user_id, side.value, symbol, quantity, reason)
            return RiskCheckResult(passed=False, reason=reason, failed_checks=failed)

        # Reserve quantity for SELL orders
        if side == Side.SELL and free_quantity is not None:
            reserved_ok = self.reservation_manager.reserve(
                user_symbol_key, res_id, quantity, int(free_quantity)
            )
            if not reserved_ok:
                failed.append("QUANTITY_RESERVATION_RACE_FAILED")
                reason = f"Risk checks failed: {'; '.join(failed)}"
                return RiskCheckResult(passed=False, reason=reason, failed_checks=failed)

        return RiskCheckResult(passed=True, reason="OK")

