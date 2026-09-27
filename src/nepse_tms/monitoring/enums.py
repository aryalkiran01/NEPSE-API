"""
Monitoring and Health Enums.
"""

from enum import Enum


class HealthStatus(str, Enum):
    """Subsystem and System Health Status."""

    ONLINE = "ONLINE"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"


class StructuredEventType(str, Enum):
    """Structured log event categories."""

    LOGIN = "LOGIN"
    SESSION_REFRESH = "SESSION_REFRESH"
    MARKET_EVENT = "MARKET_EVENT"
    TRIGGER = "TRIGGER"
    RISK_PASS = "RISK_PASS"
    RISK_FAIL = "RISK_FAIL"
    ORDER_SUBMIT = "ORDER_SUBMIT"
    ORDER_RESPONSE = "ORDER_RESPONSE"
    ORDER_REJECT = "ORDER_REJECT"
    ORDER_FILL = "ORDER_FILL"
    ORDER_CANCEL = "ORDER_CANCEL"
    RECONCILIATION = "RECONCILIATION"
    KILL_SWITCH = "KILL_SWITCH"
    CIRCUIT_BREAKER = "CIRCUIT_BREAKER"
