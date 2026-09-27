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
