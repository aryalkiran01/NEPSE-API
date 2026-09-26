"""
Python client and execution foundation for NEPSE TMS broker portals.

    >>> from nepse_tms import TmsBroker
    >>> with TmsBroker("https://tms35.nepsetms.com.np") as broker:
    ...     broker.authenticate("USERNAME", "PASSWORD")
    ...     broker.get_positions()
"""

from nepse_tms.broker import Broker, TmsBroker
from nepse_tms.client import DEFAULT_BAND_PERCENT, USER_AGENT, TmsClient
from nepse_tms.errors import (
    AuthenticationError,
    BrokerConnectionError,
    BrokerTimeoutError,
    InsufficientQuantityError,
    InvalidPriceError,
    InvalidQuantityError,
    NetworkError,
    NotAuthenticated,
    OrderRejected,
    SecurityNotFound,
    StalePrice,
    StalePriceError,
    TmsApiError,
    TmsError,
    UnknownOrderStateError,
    ValidationError,
)
from nepse_tms.models import (
    Account,
    Holding,
    Order,
    OrderResult,
    PriceBand,
    ReconciliationResult,
    Security,
    Side,
)

__all__ = [
    "DEFAULT_BAND_PERCENT",
    "USER_AGENT",
    "Account",
    "AuthenticationError",
    "Broker",
    "BrokerConnectionError",
    "BrokerTimeoutError",
    "Holding",
    "InsufficientQuantityError",
    "InvalidPriceError",
    "InvalidQuantityError",
    "NetworkError",
    "NotAuthenticated",
    "Order",
    "OrderRejected",
    "OrderResult",
    "PriceBand",
    "ReconciliationResult",
    "Security",
    "SecurityNotFound",
    "Side",
    "StalePrice",
    "StalePriceError",
    "TmsApiError",
    "TmsBroker",
    "TmsClient",
    "TmsError",
    "UnknownOrderStateError",
    "ValidationError",
]

__version__ = "0.1.0"
