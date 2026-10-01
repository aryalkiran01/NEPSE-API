"""
Trading Modes Enums.
"""

from enum import Enum


class TradingMode(str, Enum):
    """
    Supported execution and non-live testing modes.

    - SIMULATION: No TMS. ReplayMarketDataProvider + PaperBroker.
    - PAPER: Live Market Data + PaperBroker.
    - DRY_RUN: Live Market Data + TmsBroker(dry_run=True). Builds real TMS request but does not submit.
    - LIVE: Live Market Data + Real TmsBroker execution.
    """

    SIMULATION = "SIMULATION"
    PAPER = "PAPER"
    DRY_RUN = "DRY_RUN"
    LIVE = "LIVE"

    @classmethod
    def parse(cls, value: "TradingMode | str") -> "TradingMode":
        if isinstance(value, cls):
            return value
        text = str(value).strip().upper()
        if text in ("DEMO", "TEST", "PAPER"):
            return cls.PAPER
        if text in ("SIM", "SIMULATION", "REPLAY"):
            return cls.SIMULATION
        if text in ("DRY", "DRY_RUN", "DRYRUN"):
            return cls.DRY_RUN
        if text in ("LIVE", "REAL", "PROD"):
            return cls.LIVE
        return cls(text)
