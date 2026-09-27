"""
Python client and execution foundation for NEPSE TMS broker portals.

    >>> from nepse_tms import TmsBroker
    >>> with TmsBroker("https://tms35.nepsetms.com.np") as broker:
    ...     broker.authenticate("USERNAME", "PASSWORD")
    ...     broker.get_positions()
"""

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from nepse_tms.broker import AsyncBroker, Broker, TmsAsyncBroker, TmsBroker
from nepse_tms.broker_resolver import (
    EXCEPTIONAL_BROKER_URLS,
    normalize_broker_id,
    resolve_tms_base_url,
)
from nepse_tms.client import (
    DEFAULT_BAND_PERCENT,
    USER_AGENT,
    TmsAsyncClient,
    TmsClient,
)
from nepse_tms.errors import (
    AuthenticationError,
    BrokerConfigurationError,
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
    AccountSnapshot,
    Holding,
    LatencyMetrics,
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
    "AccountSnapshot",
    "AsyncBroker",
    "AuthenticationError",
    "Broker",
    "BrokerConfigurationError",
    "BrokerConnectionError",
    "BrokerTimeoutError",
    "EXCEPTIONAL_BROKER_URLS",
    "Holding",
    "InsufficientQuantityError",
    "InvalidPriceError",
    "InvalidQuantityError",
    "LatencyMetrics",
    "NetworkError",
    "NotAuthenticated",
    "normalize_broker_id",
    "Order",
    "OrderRejected",
    "OrderResult",
    "PriceBand",
    "ReconciliationResult",
    "resolve_tms_base_url",
    "Security",
    "SecurityNotFound",
    "Side",
    "StalePrice",
    "StalePriceError",
    "TmsApiError",
    "TmsAsyncBroker",
    "TmsAsyncClient",
    "TmsBroker",
    "TmsClient",
    "TmsError",
    "UnknownOrderStateError",
    "ValidationError",
]

__version__ = "0.1.0"
