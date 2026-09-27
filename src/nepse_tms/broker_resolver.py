"""
NEPSE TMS Multi-Broker URL Resolution Engine.

Resolves TMS Base URLs dynamically based on Broker ID, explicit overrides,
and exceptional broker mappings (e.g. Nepal Stock Dealer / Broker 60).
Never guesses or silently defaults to a broker.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Dict, Optional, Union

from nepse_tms.errors import BrokerConfigurationError

logger = logging.getLogger("nepse_tms.broker_resolver")

# Explicit mapping for exceptional broker / dealer hostnames
EXCEPTIONAL_BROKER_URLS: Dict[str, str] = {
    "60": "https://nsd.nepsetms.com.np",
    "nsd": "https://nsd.nepsetms.com.np",
}


def normalize_broker_id(broker_id: Optional[Union[str, int]]) -> Optional[str]:
    """
    Normalize broker ID input into a clean string representation.
    Handles inputs like 58, "58", "broker 58", "tms58", "broker-58", "#58".
    """
    if broker_id is None:
        return None
    raw = str(broker_id).strip()
    if not raw:
        return None

    # Check direct name matches first (e.g. "nsd")
    lower = raw.lower()
    if lower in EXCEPTIONAL_BROKER_URLS:
        return lower

    # Strip prefixes such as "broker", "tms", "#", etc.
    cleaned = re.sub(r"^(broker|tms|#|\s|-|_)+", "", raw, flags=re.IGNORECASE).strip()
    if not cleaned:
        return raw.strip()

    # If it's pure digits, strip leading zeros (e.g. "058" -> "58", but preserve "0" if single 0)
    if cleaned.isdigit():
        int_val = int(cleaned)
        return str(int_val)

    return cleaned


def resolve_tms_base_url(
    broker_id: Optional[Union[str, int]] = None,
    base_url: Optional[str] = None,
) -> str:
    """
    Resolve the fully qualified HTTPS Base URL for a NEPSE TMS Broker.

    Resolution Precedence:
    1. Explicit `base_url` argument (override for custom domains / proxy / mock servers)
    2. Explicit `broker_id` argument (normal or exceptional mapping)
    3. `TMS_BASE_URL` environment variable override
    4. `TMS_BROKER_ID` environment variable

    Normal Broker Format:
        https://tms{broker_id}.nepsetms.com.np

    Exceptional Brokers:
        Broker 60 / NSD -> https://nsd.nepsetms.com.np

    Raises:
        BrokerConfigurationError: When neither Broker ID nor TMS Base URL is configured.
            NEPSE Fast Trader NEVER silently guesses or defaults to a broker.
    """
    # 1. Explicit base_url argument override
    if base_url is not None and str(base_url).strip():
        url = str(base_url).strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        return url

    # 2. Explicit broker_id argument
    if broker_id is not None and str(broker_id).strip():
        clean_id = normalize_broker_id(broker_id)
        if clean_id:
            if clean_id in EXCEPTIONAL_BROKER_URLS:
                return EXCEPTIONAL_BROKER_URLS[clean_id].rstrip("/")
            return f"https://tms{clean_id}.nepsetms.com.np"

    # 3. Environment variable TMS_BASE_URL override
    env_base_url = os.getenv("TMS_BASE_URL", "").strip()
    if env_base_url:
        url = env_base_url.rstrip("/")
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        return url

    # 4. Environment variable TMS_BROKER_ID
    env_broker_id = os.getenv("TMS_BROKER_ID", "").strip()
    if env_broker_id:
        clean_id = normalize_broker_id(env_broker_id)
        if clean_id:
            if clean_id in EXCEPTIONAL_BROKER_URLS:
                return EXCEPTIONAL_BROKER_URLS[clean_id].rstrip("/")
            return f"https://tms{clean_id}.nepsetms.com.np"

    # 5. Missing configuration safety gate
    raise BrokerConfigurationError(
        "TMS Broker is not configured. Please specify a Broker ID (e.g. TMS_BROKER_ID=58) "
        "or an explicit TMS Base URL (TMS_BASE_URL). NEPSE Fast Trader never guesses a user's broker."
    )
