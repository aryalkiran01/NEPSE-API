"""
NEPSE Fast Trader Production Application Entry Point.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from typing import Optional

from nepse_tms.modes.enums import TradingMode
from nepse_tms.service import TradingService

logger = logging.getLogger("nepse_tms.main")


async def run_app(stop_event: Optional[asyncio.Event] = None) -> TradingService:
    """
    Initialize, start, and manage the life cycle of the TradingService.

    Loads configuration from environment variables:
    - TRADING_MODE (default: PAPER)
    - NEPSE_DB_PATH (default: nepse_tms.db)
    - TMS & Telegram settings passed automatically via TradingService.
    """
    mode_str = os.getenv("TRADING_MODE", "PAPER")
    db_path = os.getenv("NEPSE_DB_PATH", "nepse_tms.db")

    logger.info("Initializing application in mode=%s with db_path=%s", mode_str, db_path)

    service = TradingService(
        mode=mode_str,
        db_path=db_path,
    )

    # Register OS signal handlers provided by TradingService
    service.register_signal_handlers()

    await service.start()
    logger.info("TradingService started successfully. Engine ARMED.")

    stop_evt = stop_event or asyncio.Event()

    try:
        while service._running and not stop_evt.is_set():
            await asyncio.sleep(0.5)
    except (asyncio.CancelledError, KeyboardInterrupt):
        logger.info("Shutdown requested via signal or cancellation.")
    finally:
        await service.stop()
        logger.info("TradingService stopped.")

    return service


def main() -> None:
    """
    CLI/module entry point for python -m nepse_tms.main
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        asyncio.run(run_app())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
