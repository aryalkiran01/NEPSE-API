"""
Production-Hardened Trading Service & System Orchestrator.

Prepared for continuous 24/7 VPS deployment.

AUTOMATED STARTUP SEQUENCE:
1. Connect Persistent Database (SQLite)
2. Connect & Authenticate TMS Broker (or restore session)
3. Fetch TMS Holdings & Open Orders
4. Execute Startup Reconciliation (Resolve UNKNOWN orders, reconcile discrepancies)
5. Hydrate & Restore Armed Strategies from Database
6. Connect & Subscribe Market Data Provider
7. Perform System Health & Risk Pre-flight Verification
8. ARM Automated Execution Engine

PROCESS RELIABILITY & SAFETY GUARANTEES:
- Signal Handling: Handles SIGINT / SIGTERM for graceful shutdown.
- Shutdown Policy: Does NOT automatically cancel existing exchange orders unless explicitly configured.
- Re-authentication: Session expiration is detected and re-authenticated automatically without logging in before every order.
- Non-blocking Telegram: Telegram updates and alert failures are isolated from the hot-path execution pipeline.
- Watchdog Monitoring: Continuous monitoring of TMS, Market Data, Database, Telegram, Strategy Engine, and Risk Engine health.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import time
from typing import Any, Dict, List, Optional, Union

from nepse_tms.broker import AsyncBroker, TmsAsyncBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.broker_resolver import BrokerConfigurationError, resolve_tms_base_url
from nepse_tms.db.database import Database
from nepse_tms.db.store import DatabaseStateStore
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.errors import UnknownOrderStateError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.reconciliation import ReconciliationEngine
from nepse_tms.ledger.engine import TradeLedger
from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.replay_provider import ReplayMarketDataProvider
from nepse_tms.modes import TradingContainer, TradingEnvironmentFactory
from nepse_tms.modes.enums import TradingMode
from nepse_tms.monitoring.health import HealthMonitor
from nepse_tms.monitoring.structured_logger import StructuredLogger, redact_secrets
from nepse_tms.monitoring.watchdog import SystemWatchdog, WatchdogConfig
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.telegram.alerts import AlertNotifier
from nepse_tms.telegram.bot import TelegramControlBot

logger = logging.getLogger("nepse_tms.service")


class TradingService:
    """
    24/7 VPS Production System Orchestrator.
    """

    def __init__(
        self,
        mode: TradingMode | str = TradingMode.PAPER,
        db_path: str = "nepse_tms.db",
        tms_broker_id: Optional[Union[str, int]] = None,
        tms_base_url: Optional[str] = None,
        tms_username: Optional[str] = None,
        tms_password: Optional[str] = None,
        telegram_token: Optional[str] = None,
        telegram_chat_id: Optional[str] = None,
        cancel_orders_on_shutdown: bool = False,
        watchdog_check_interval_sec: float = 2.0,
    ) -> None:
        self.mode = TradingMode.parse(mode)
        self.db_path = db_path
        self.tms_broker_id = tms_broker_id or os.getenv("TMS_BROKER_ID")
        try:
            self.tms_base_url = resolve_tms_base_url(broker_id=self.tms_broker_id, base_url=tms_base_url)
        except BrokerConfigurationError:
            if self.mode in (TradingMode.DRY_RUN, TradingMode.LIVE):
                raise
            self.tms_base_url = None
        self.tms_username = tms_username or os.getenv("TMS_USERNAME")
        self.tms_password = tms_password or os.getenv("TMS_PASSWORD")
        self.telegram_token = telegram_token or os.getenv("TELEGRAM_BOT_TOKEN")
        self.telegram_chat_id = telegram_chat_id or os.getenv("TELEGRAM_CHAT_ID")
        self.cancel_orders_on_shutdown = cancel_orders_on_shutdown

        # Core Subsystem Instantiation
        self.db = Database(self.db_path)
        self.db_writer = AsyncDatabaseWriter(self.db)
        self.state_store = DatabaseStateStore(self.db, self.db_writer)

        self.strategy_engine = StrategyEngine()
        self.risk_engine = RiskEngine(db_path=self.db_path)
        if self.mode == TradingMode.LIVE:
            self.risk_engine.config.enforce_market_hours = True
        self.trade_ledger = TradeLedger()

        # Build environment container (Market Provider & Broker)
        self.container = TradingEnvironmentFactory.create_environment(
            mode=self.mode,
            tms_base_url=self.tms_base_url,
            tms_broker_id=self.tms_broker_id,
            strategy_engine=self.strategy_engine,
            risk_engine=self.risk_engine,
        )

        self.market_provider: MarketDataProvider = self.container.market_provider
        self.broker: AsyncBroker = self.container.broker
        self.execution_engine: HotPathExecutionEngine = self.container.execution_engine
        self.execution_engine.store = self.state_store

        self.reconciliation_engine = ReconciliationEngine(
            store=self.state_store,
            broker=self.broker,
            strategy_engine=self.strategy_engine,
            risk_engine=self.risk_engine,
        )

        # Health & Watchdog Subsystem
        self.health_monitor = HealthMonitor(
            broker=self.broker,
            market_provider=self.market_provider,
            database=self.db,
            reconciliation_engine=self.reconciliation_engine,
            execution_engine=self.execution_engine,
            strategy_engine=self.strategy_engine,
            risk_engine=self.risk_engine,
        )

        self.notifier = AlertNotifier(
            bot_token=self.telegram_token,
            chat_id=self.telegram_chat_id,
        )

        self.watchdog = SystemWatchdog(
            health_monitor=self.health_monitor,
            risk_engine=self.risk_engine,
            config=WatchdogConfig(check_interval_sec=watchdog_check_interval_sec),
            reconciliation_engine=self.reconciliation_engine,
            alert_notifier=self.notifier,
        )

        # Telegram Out-of-band Control Bot
        self.telegram_bot = TelegramControlBot(
            bot_token=self.telegram_token,
            chat_id=self.telegram_chat_id,
            risk_engine=self.risk_engine,
            strategy_engine=self.strategy_engine,
            execution_engine=self.execution_engine,
            market_provider=self.market_provider,
            broker=self.broker,
            trade_ledger=self.trade_ledger,
            db_writer=self.db_writer,
            alert_notifier=self.notifier,
            mode=self.mode,
        )

        self._running = False
        self._watchdog_task: Optional[asyncio.Task] = None
        self._telegram_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """
        Execute full 24/7 VPS Production Startup Sequence.
        """
        logger.info("Initializing NEPSE Fast Trader Service in mode=%s", self.mode.value)

        # 1. Connect Persistent Database
        await self.db.connect()
        logger.info("Database connected: %s", self.db_path)

        # 2. Authenticate TMS Broker / Restore Session
        if (
            self.mode in (TradingMode.DRY_RUN, TradingMode.LIVE)
            and self.tms_username
            and self.tms_password
            and self.tms_username != "your_tms_username"
        ):
            logger.info("Authenticating TMS broker session for user=%s...", self.tms_username[:2] + "***")
            try:
                await self.broker.authenticate(self.tms_username, self.tms_password)
                logger.info("TMS Broker authentication successful.")
            except Exception as exc:
                logger.error("TMS authentication failed on startup: %s", exc)
                if self.mode == TradingMode.LIVE:
                    raise RuntimeError(f"LIVE trading startup aborted due to TMS auth failure: {exc}")

        # 3. Load Persistent State & Perform Startup Reconciliation
        await self.state_store.load_from_db()
        if hasattr(self.telegram_bot, "rehydrate_strategies"):
            await self.telegram_bot.rehydrate_strategies()
        logger.info("Loaded persistent state and strategies from database.")

        recon_report = await self.reconciliation_engine.perform_startup_reconciliation()
        logger.info(
            "Startup reconciliation complete: %d orders reconciled, %d discrepancies",
            recon_report.reconciled_orders_count,
            len(recon_report.discrepancies),
        )

        # 4. Connect & Subscribe Market Data
        await self.market_provider.connect()
        self.market_provider.add_handler(self._on_market_price_event)
        logger.info("Market data provider connected and subscribed.")

        # 5. Verify Risk & ARM Automation
        if not recon_report.risk_checks_passed:
            logger.error("Risk pre-flight failed during startup reconciliation.")
            self.risk_engine.config.automation_enabled = False
        else:
            self.risk_engine.config.automation_enabled = True
            logger.info("Startup reconciliation PASSED. Execution Engine ARMED.")

        self._running = True

        # 6. Start Background Tasks (Watchdog & Telegram Polling)
        self._watchdog_task = asyncio.create_task(self.watchdog.start())
        if self.telegram_token:
            self._telegram_task = asyncio.create_task(self.telegram_bot.start_polling())
            logger.info("Telegram control bot polling started.")

    def _on_market_price_event(self, event: Any) -> None:
        """Forward market price ticks to watchdog for silence detection."""
        self.watchdog.record_market_event()

    async def stop(self) -> None:
        """
        Execute Production Graceful Shutdown Sequence.
        """
        if not self._running:
            return
        logger.info("Initiating graceful shutdown of NEPSE Fast Trader Service...")
        self._running = False

        # 1. Disarm Execution Engine Immediately
        self.risk_engine.config.automation_enabled = False
        logger.info("Execution Engine DISARMED.")

        # 2. Stop Background Tasks
        if self._watchdog_task and not self._watchdog_task.done():
            self.watchdog.stop()
            self._watchdog_task.cancel()

        if self._telegram_task and not self._telegram_task.done():
            self._telegram_task.cancel()
            await self.telegram_bot.close()

        # 3. Optional Shutdown Order Cancellation
        if self.cancel_orders_on_shutdown:
            logger.warning("cancel_orders_on_shutdown=True: Cancelling open exchange orders...")
            try:
                open_orders = await self.broker.get_orders()
                for o in open_orders:
                    if o.is_open:
                        await self.broker.cancel_order(o.exchange_order_id)
            except Exception as exc:
                logger.error("Error cancelling orders on shutdown: %s", exc)
        else:
            logger.info("Open exchange orders preserved on shutdown (cancel_orders_on_shutdown=False).")

        # 4. Close Subsystems & Database Connections
        await self.market_provider.close()
        await self.broker.close()
        await self.db.close()
        logger.info("NEPSE Fast Trader Service graceful shutdown complete.")

    def register_signal_handlers(self) -> None:
        """Register SIGINT and SIGTERM OS signal handlers for graceful exit."""
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, lambda: asyncio.create_task(self.stop()))
            except NotImplementedError:
                # Windows signal compatibility fallback
                signal.signal(sig, lambda s, f: asyncio.create_task(self.stop()))
