"""
NEPSE Quant Terminal CLI Entry Point.

Launch:
    uv run python -m nepse_tms.terminal
    uv run python -m nepse_tms.terminal --mode PAPER
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from nepse_tms.modes.enums import TradingMode
from nepse_tms.service import TradingService
from nepse_tms.terminal.app import NepseQuantTerminal


def main() -> None:
    parser = argparse.ArgumentParser(
        description="NEPSE Quant Terminal — Professional Textual Trading Workstation"
    )
    parser.add_argument(
        "--mode",
        choices=["SIMULATION", "PAPER", "DRY_RUN", "LIVE"],
        default=os.getenv("TRADING_MODE", "PAPER"),
        help="Trading execution mode (default: PAPER)",
    )
    parser.add_argument(
        "--db-path",
        default=os.getenv("DB_PATH", "nepse_tms.db"),
        help="SQLite database path",
    )
    parser.add_argument(
        "--broker-id",
        default=os.getenv("TMS_BROKER_ID"),
        help="TMS Broker Member ID (e.g. 49)",
    )

    args = parser.parse_args()
    mode = TradingMode.parse(args.mode)

    service = TradingService(
        mode=mode,
        db_path=args.db_path,
        tms_broker_id=args.broker_id,
    )

    app = NepseQuantTerminal(service=service, mode=mode)
    app.run()


if __name__ == "__main__":
    main()
