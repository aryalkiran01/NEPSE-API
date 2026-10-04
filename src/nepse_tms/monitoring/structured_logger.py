"""
Structured Event Logging System.

CRITICAL PERFORMANCE RULE:
Do not perform expensive logging operations in the hot path.
All events are buffered in memory (O(1)) and asynchronously processed/flushed.

Event types:
- LOGIN
- SESSION_REFRESH
- MARKET_EVENT
- TRIGGER
- RISK_PASS
- RISK_FAIL
- ORDER_SUBMIT
- ORDER_RESPONSE
- ORDER_REJECT
- ORDER_FILL
- ORDER_CANCEL
- RECONCILIATION
- KILL_SWITCH
- CIRCUIT_BREAKER
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Union

from nepse_tms.monitoring.enums import StructuredEventType

logger = logging.getLogger("nepse_tms.monitoring.structured_events")

# Patterns for secret keys and string redactions
SENSITIVE_KEY_PATTERNS = re.compile(
    r"(password|pass|pwd|token|bot_token|access_token|refresh_token|cookie|cookies|session|xsrf|csrf|secret|client_secret|authorization|auth|credential|credentials)",
    re.IGNORECASE,
)

TELEGRAM_TOKEN_REGEX = re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")
KV_SECRET_REGEX = re.compile(
    r"(?i)\b(password|pass|pwd|token|bot_token|access_token|refresh_token|cookie|cookies|session|xsrf|csrf|secret|client_secret|authorization|auth|credential|credentials)\s*[:=]\s*([^\s&;,\"]+)"
)
BEARER_TOKEN_REGEX = re.compile(r"(?i)\b(bearer|jwt|token)\s+([a-zA-Z0-9\.\-_]+)")


def redact_secrets(val: Any) -> Any:
    """
    Recursively sanitize dictionaries, lists, tuples, and strings to strip secret credentials.
    """
    if isinstance(val, dict):
        sanitized = {}
        for k, v in val.items():
            if SENSITIVE_KEY_PATTERNS.search(str(k)):
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = redact_secrets(v)
        return sanitized
    elif isinstance(val, (list, tuple, set)):
        items = [redact_secrets(item) for item in val]
        return type(val)(items) if not isinstance(val, set) else set(items)
    elif isinstance(val, str):
        # Redact known string patterns
        s = TELEGRAM_TOKEN_REGEX.sub("[REDACTED_BOT_TOKEN]", val)
        s = KV_SECRET_REGEX.sub(r"\1=[REDACTED]", s)
        s = BEARER_TOKEN_REGEX.sub(r"\1[REDACTED]", s)
        return s
    return val


class RedactingFilter(logging.Filter):
    """Logging filter that redacts secrets from log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            record.args = redact_secrets(record.args)
        return True


@dataclass
class StructuredEvent:
    """High-speed structured event object with automatic secret redaction."""

    event_type: StructuredEventType
    timestamp_ns: int = field(default_factory=time.perf_counter_ns)
    symbol: Optional[str] = None
    strategy_id: Optional[str] = None
    execution_id: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_type": self.event_type.value,
            "timestamp_ns": self.timestamp_ns,
            "symbol": self.symbol,
            "strategy_id": self.strategy_id,
            "execution_id": self.execution_id,
            "details": redact_secrets(self.details),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict())


class StructuredLogger:
    """
    Non-blocking structured event logger with an in-memory ring buffer.

    Hot-path calls take nanoseconds to append to buffer.
    Background loop flushes events to standard log / database asynchronously.
    """

    def __init__(
        self,
        buffer_capacity: int = 10000,
        db_writer: Optional[Any] = None,
    ) -> None:
        self._buffer: deque[StructuredEvent] = deque(maxlen=buffer_capacity)
        self.db_writer = db_writer
        self._running = False
        self._flush_task: Optional[asyncio.Task] = None

    def emit(
        self,
        event_type: StructuredEventType,
        symbol: Optional[str] = None,
        strategy_id: Optional[str] = None,
        execution_id: Optional[str] = None,
        **details: Any,
    ) -> StructuredEvent:
        """
        Hot path O(1) non-blocking event emission. Automatically redacts secrets.
        """
        sanitized_details = redact_secrets(details)
        evt = StructuredEvent(
            event_type=event_type,
            timestamp_ns=time.perf_counter_ns(),
            symbol=symbol,
            strategy_id=strategy_id,
            execution_id=execution_id,
            details=sanitized_details,
        )
        self._buffer.append(evt)
        return evt

    def get_buffered_events(self) -> List[StructuredEvent]:
        """Return snapshot of currently buffered events."""
        return list(self._buffer)

    def clear(self) -> None:
        """Clear internal buffer."""
        self._buffer.clear()

    # -----------------------------------------------------------------
    # Helper Methods for standard Event Types
    # -----------------------------------------------------------------

    def log_login(self, username: str, success: bool, client_id: Optional[int] = None) -> StructuredEvent:
        return self.emit(StructuredEventType.LOGIN, username=username, success=success, client_id=client_id)

    def log_session_refresh(self, success: bool, duration_ms: float) -> StructuredEvent:
        return self.emit(StructuredEventType.SESSION_REFRESH, success=success, duration_ms=duration_ms)

    def log_market_event(self, symbol: str, price: float, source: str = "LTP") -> StructuredEvent:
        return self.emit(StructuredEventType.MARKET_EVENT, symbol=symbol, price=price, source=source)

    def log_trigger(self, strategy_id: str, symbol: str, trigger_price: float, trigger_type: str) -> StructuredEvent:
        return self.emit(
            StructuredEventType.TRIGGER,
            symbol=symbol,
            strategy_id=strategy_id,
            trigger_price=trigger_price,
            trigger_type=trigger_type,
        )

    def log_risk_pass(self, execution_id: str, strategy_id: str, symbol: str) -> StructuredEvent:
        return self.emit(
            StructuredEventType.RISK_PASS,
            symbol=symbol,
            strategy_id=strategy_id,
            execution_id=execution_id,
        )

    def log_risk_fail(self, execution_id: str, strategy_id: str, symbol: str, reason: str) -> StructuredEvent:
        return self.emit(
            StructuredEventType.RISK_FAIL,
            symbol=symbol,
            strategy_id=strategy_id,
            execution_id=execution_id,
            reason=reason,
        )

    def log_order_submit(self, execution_id: str, symbol: str, side: str, qty: int, price: float) -> StructuredEvent:
        return self.emit(
            StructuredEventType.ORDER_SUBMIT,
            symbol=symbol,
            execution_id=execution_id,
            side=side,
            quantity=qty,
            price=price,
        )

    def log_order_response(self, execution_id: str, exchange_order_id: str, status: str) -> StructuredEvent:
        return self.emit(
            StructuredEventType.ORDER_RESPONSE,
            execution_id=execution_id,
            exchange_order_id=exchange_order_id,
            status=status,
        )

    def log_order_reject(self, execution_id: str, symbol: str, reason: str) -> StructuredEvent:
        return self.emit(
            StructuredEventType.ORDER_REJECT,
            symbol=symbol,
            execution_id=execution_id,
            reason=reason,
        )

    def log_order_fill(self, execution_id: str, symbol: str, fill_qty: int, fill_price: float) -> StructuredEvent:
        return self.emit(
            StructuredEventType.ORDER_FILL,
            symbol=symbol,
            execution_id=execution_id,
            fill_quantity=fill_qty,
            fill_price=fill_price,
        )

    def log_order_cancel(self, execution_id: str, symbol: str, reason: str) -> StructuredEvent:
        return self.emit(
            StructuredEventType.ORDER_CANCEL,
            symbol=symbol,
            execution_id=execution_id,
            reason=reason,
        )

    def log_reconciliation(self, summary: str, discrepancies: List[str]) -> StructuredEvent:
        return self.emit(
            StructuredEventType.RECONCILIATION,
            summary=summary,
            discrepancies=discrepancies,
        )

    def log_kill_switch(self, state: str, reason: str) -> StructuredEvent:
        return self.emit(
            StructuredEventType.KILL_SWITCH,
            state=state,
            reason=reason,
        )

    def log_circuit_breaker(self, failure_count: int, tripped: bool) -> StructuredEvent:
        return self.emit(
            StructuredEventType.CIRCUIT_BREAKER,
            failure_count=failure_count,
            tripped=tripped,
        )

    # -----------------------------------------------------------------
    # Background Flushing
    # -----------------------------------------------------------------

    async def flush(self) -> int:
        """
        Flush buffered events to logger or database writer asynchronously.
        """
        count = 0
        while self._buffer:
            evt = self._buffer.popleft()
            logger.info("STRUCTURED_EVENT: %s", evt.to_json())
            count += 1
            if self.db_writer and hasattr(self.db_writer, "log_system_event"):
                try:
                    await self.db_writer.log_system_event(
                        event_type=evt.event_type.value,
                        message=evt.to_json(),
                        severity="INFO",
                    )
                except Exception as exc:
                    logger.warning("Failed to flush event to DB: %s", exc)
        return count

    async def start_background_flush(self, interval_sec: float = 1.0) -> None:
        """Start async background flushing loop."""
        self._running = True
        while self._running:
            try:
                await self.flush()
            except Exception as exc:
                logger.error("Error in background event flush: %s", exc)
            await asyncio.sleep(interval_sec)

    def stop(self) -> None:
        self._running = False

