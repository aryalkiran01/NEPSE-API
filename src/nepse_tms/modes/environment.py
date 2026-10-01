"""
Trading Environment Container and Factory.

ARCHITECTURAL PRINCIPLE:
The SAME Strategy and Risk engines must be used in every mode.
Only the market-data provider and broker implementation change per mode.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Optional, Union

from nepse_tms.broker import AsyncBroker, TmsAsyncBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.broker_resolver import BrokerConfigurationError, resolve_tms_base_url
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.market.base import MarketDataProvider
from nepse_tms.market.replay_provider import ReplayMarketDataProvider
from nepse_tms.market.rumess_provider import RumessMarketDataProvider
from nepse_tms.market.tms_provider import TmsMarketDataProvider
from nepse_tms.models import (
    Account,
    AccountSnapshot,
    Holding,
    Order,
    OrderResult,
    PriceBand,
    ReconciliationResult,
    Security,
    Side,
)
from nepse_tms.modes.enums import TradingMode
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.strategy.engine import StrategyEngine

logger = logging.getLogger("nepse_tms.modes.environment")


class DryRunBrokerWrapper(AsyncBroker):
    """
    Broker wrapper that enforces dry_run=True for all order placement calls.

    Builds the real execution request, validates symbols, quantity, price bands,
    and free quantity, but guarantees NO request reaches the live exchange.
    """

    def __init__(self, inner_broker: AsyncBroker) -> None:
        self.inner_broker = inner_broker

    async def authenticate(self, username: str, password: str, **kwargs: Any) -> Account:
        return await self.inner_broker.authenticate(username, password, **kwargs)

    def save_session(self, path: Any) -> None:
        self.inner_broker.save_session(path)

    async def restore_session(self, path: Any) -> bool:
        return await self.inner_broker.restore_session(path)

    async def is_authenticated(self) -> bool:
        return await self.inner_broker.is_authenticated()

    async def get_account(self) -> Account:
        return await self.inner_broker.get_account()

    async def get_account_snapshot(self) -> AccountSnapshot:
        return await self.inner_broker.get_account_snapshot()

    async def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        return await self.inner_broker.get_positions(held_only=held_only)

    async def get_free_quantity(self, symbol: str, *, use_cache: bool = False) -> float:
        return await self.inner_broker.get_free_quantity(symbol, use_cache=use_cache)

    async def get_orders(self, symbol: str | None = None) -> list[Order]:
        return await self.inner_broker.get_orders(symbol)

    async def get_security(self, symbol: str, *, use_cache: bool = False) -> Security:
        return await self.inner_broker.get_security(symbol, use_cache=use_cache)

    async def get_price_band(self, symbol: str, *, use_cache: bool = False) -> PriceBand:
        return await self.inner_broker.get_price_band(symbol, use_cache=use_cache)

    async def get_ltp(self, symbol: str) -> float:
        return await self.inner_broker.get_ltp(symbol)

    async def place_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = True,  # Always forced True
        allow_crossing: bool = True,
        check_band: bool = True,
        order_mode: str = "NORMAL",
    ) -> OrderResult:
        # Enforce dry_run=True
        return await self.inner_broker.place_order(
            side=side,
            symbol=symbol,
            quantity=quantity,
            price=price,
            dry_run=True,
            allow_crossing=allow_crossing,
            check_band=check_band,
            order_mode=order_mode,
        )

    async def after_market_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = True,
    ) -> OrderResult:
        return await self.inner_broker.after_market_order(
            side=side,
            symbol=symbol,
            quantity=quantity,
            price=price,
            dry_run=True,
        )

    async def cancel_order(self, exchange_order_id: str) -> bool:
        logger.info("DRY_RUN: Order cancellation request simulated for %s", exchange_order_id)
        return True

    async def reconcile(self) -> ReconciliationResult:
        return await self.inner_broker.reconcile()

    async def close(self) -> None:
        await self.inner_broker.close()


@dataclass
class TradingContainer:
    """
    Unified container bundling the active trading components for an environment.
    """

    mode: TradingMode
    market_provider: MarketDataProvider
    broker: AsyncBroker
    strategy_engine: StrategyEngine
    risk_engine: RiskEngine
    execution_engine: HotPathExecutionEngine

    def is_live(self) -> bool:
        return self.mode == TradingMode.LIVE


class TradingEnvironmentFactory:
    """
    Factory for creating configured TradingContainer instances.
    """

    @staticmethod
    def create_environment(
        mode: TradingMode | str = TradingMode.PAPER,
        tms_base_url: Optional[str] = None,
        tms_broker_id: Optional[Union[str, int]] = None,
        replay_events: Optional[list] = None,
        strategy_engine: Optional[StrategyEngine] = None,
        risk_engine: Optional[RiskEngine] = None,
        market_provider: Optional[MarketDataProvider] = None,
        broker: Optional[AsyncBroker] = None,
    ) -> TradingContainer:
        if isinstance(mode, TradingMode):
            parsed_mode = mode
        else:
            parsed_mode = TradingMode(str(mode).upper())

        resolved_tms_url = None
        try:
            resolved_tms_url = resolve_tms_base_url(broker_id=tms_broker_id, base_url=tms_base_url)
        except BrokerConfigurationError:
            if parsed_mode in (TradingMode.DRY_RUN, TradingMode.LIVE) and broker is None:
                raise

        # REUSE OR CREATE STRATEGY AND RISK ENGINES
        strat_eng = strategy_engine or StrategyEngine()
        risk_eng = risk_engine or RiskEngine()

        # Helper to instantiate configured default market provider
        def _get_default_provider() -> MarketDataProvider:
            provider_env = (os.getenv("MARKET_DATA_PROVIDER") or "rumess").strip().lower()
            if provider_env == "tms_ltp" and broker is not None:
                return TmsMarketDataProvider(broker=broker)
            elif provider_env in ("replay", "simulation"):
                return ReplayMarketDataProvider(events=replay_events or [])
            return RumessMarketDataProvider()

        # CONFIGURE MARKET PROVIDER & BROKER BASED ON MODE
        if parsed_mode == TradingMode.SIMULATION:
            m_provider = market_provider or ReplayMarketDataProvider(events=replay_events or [])
            b_broker = broker or PaperBroker()

        elif parsed_mode == TradingMode.PAPER:
            m_provider = market_provider or _get_default_provider()
            b_broker = broker or PaperBroker()

        elif parsed_mode == TradingMode.DRY_RUN:
            base_b = broker or (
                TmsAsyncBroker(base_url=resolved_tms_url) if resolved_tms_url else PaperBroker()
            )
            b_broker = DryRunBrokerWrapper(base_b)
            m_provider = market_provider or _get_default_provider()

        elif parsed_mode == TradingMode.LIVE:
            risk_eng.config.enforce_market_hours = True
            b_broker = broker or (
                TmsAsyncBroker(base_url=resolved_tms_url) if resolved_tms_url else PaperBroker()
            )
            m_provider = market_provider or _get_default_provider()

        else:
            raise ValueError(f"Unsupported trading mode: {mode}")

        # CONNECT HOT PATH EXECUTION ENGINE WITH SHARED STRATEGY AND RISK ENGINES
        exec_eng = HotPathExecutionEngine(
            strategy_engine=strat_eng,
            risk_engine=risk_eng,
            broker=b_broker,
        )

        # Wire market provider to push events into execution engine
        m_provider.add_handler(exec_eng.on_price_event)

        logger.info(
            "Initialized TradingEnvironment in mode=%s (MarketProvider=%s, Broker=%s)",
            parsed_mode.value,
            m_provider.__class__.__name__,
            b_broker.__class__.__name__,
        )

        return TradingContainer(
            mode=parsed_mode,
            market_provider=m_provider,
            broker=b_broker,
            strategy_engine=strat_eng,
            risk_engine=risk_eng,
            execution_engine=exec_eng,
        )

    create = create_environment
