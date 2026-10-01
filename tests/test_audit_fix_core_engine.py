"""
Comprehensive verification tests for NEPSE FastTrader Audit Fix 1/2:
Core Trading Engine, Market Data, Risk Controls, Execution Hot-Path, and Reconciliation.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, List
import pytest

from nepse_tms.broker import AsyncBroker, TmsAsyncBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.errors import (
    InsufficientQuantityError,
    InvalidPriceError,
    UnknownOrderStateError,
    ValidationError,
)
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.market.events import MAX_PRICE_AGE_MS, PriceEvent
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.modes.enums import TradingMode
from nepse_tms.modes.environment import DryRunBrokerWrapper, TradingEnvironmentFactory
from nepse_tms.models import Account, Holding, Order, OrderResult, PriceBand, ReconciliationResult, Security, Side
from nepse_tms.risk.engine import KillSwitchState, RiskConfig, RiskEngine
from nepse_tms.risk.reservation import QuantityReservationManager
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg


# ==============================================================================
# 1. Stale Price (1000ms) Rejection across Strategy & Risk Engines
# ==============================================================================

def test_max_price_age_constant_is_1000ms():
    """Verify that MAX_PRICE_AGE_MS is exactly 1000.0 ms across the entire system."""
    assert MAX_PRICE_AGE_MS == 1000.0
    cache = PriceCache()
    assert cache.default_max_age_ms == 1000.0
    strat_eng = StrategyEngine()
    assert strat_eng.max_price_age_ms == 1000.0
    risk_eng = RiskEngine()
    assert risk_eng.config.max_price_age_ms == 1000.0


def test_price_event_staleness_at_1000ms():
    """Verify PriceEvent.is_stale evaluates correctly at > 1000ms."""
    now_ns = time.perf_counter_ns()
    # 500ms old: fresh
    evt_fresh = PriceEvent(
        symbol="NABIL",
        price=500.0,
        timestamp_ns=now_ns - int(500 * 1_000_000),
    )
    assert not evt_fresh.is_stale()

    # 1500ms old: stale
    evt_stale = PriceEvent(
        symbol="NABIL",
        price=500.0,
        timestamp_ns=now_ns - int(1500 * 1_000_000),
    )
    assert evt_stale.is_stale()


def test_strategy_engine_rejects_stale_price():
    """Verify StrategyEngine does not trigger execution intents on stale prices (> 1000ms)."""
    strat_eng = StrategyEngine(max_price_age_ms=1000.0)
    config = StrategyConfig(
        strategy_id="strat-tp-1",
        symbol="NABIL",
        entry_price=500.0,
        total_quantity=100,
        legs=[
            TriggerLeg(
                trigger_type=TriggerType.TAKE_PROFIT,
                target_type=TargetType.EXACT_PRICE,
                side=Side.SELL,
                quantity=100,
                target_value=550.0,
            )
        ],
    )
    strat_eng.register_strategy(config)

    # Trigger with stale price (> 1000ms old)
    now_ns = time.perf_counter_ns()
    stale_event = PriceEvent(
        symbol="NABIL",
        price=560.0,
        timestamp_ns=now_ns - int(2000 * 1_000_000),  # 2000ms old
    )
    intents = strat_eng.on_price_event(stale_event)
    assert len(intents) == 0, "StrategyEngine must not trigger intents on stale prices"


def test_risk_engine_rejects_stale_price():
    """Verify RiskEngine rejects orders evaluated with stale price events."""
    risk_eng = RiskEngine(RiskConfig(max_price_age_ms=1000.0))
    now_ns = time.perf_counter_ns()
    stale_event = PriceEvent(
        symbol="NABIL",
        price=500.0,
        timestamp_ns=now_ns - int(1200 * 1_000_000),
    )

    res = risk_eng.validate_order(
        user_id="user1",
        symbol="NABIL",
        side=Side.BUY,
        quantity=10,
        price=500.0,
        price_event=stale_event,
    )
    assert not res.passed
    assert "stale" in res.reason.lower()


# ==============================================================================
# 2. Frozen Market Feed Detection & Auto-Disarm
# ==============================================================================

def test_price_cache_frozen_feed_detection():
    """Verify PriceCache detects silence > 15s when feed ticks cease."""
    cache = PriceCache(default_max_age_ms=1000.0)
    # Initially no ticks -> frozen
    assert cache.is_feed_frozen(timeout_sec=15.0, require_market_open=False)

    # Tick arrives
    now_ns = time.perf_counter_ns()
    cache.record_feed_tick(timestamp_ns=now_ns)
    assert not cache.is_feed_frozen(timeout_sec=15.0, require_market_open=False)

    # Simulated 20s elapsed
    past_ns = now_ns - int(20.0 * 1_000_000_000)
    cache.record_feed_tick(timestamp_ns=past_ns)
    assert cache.is_feed_frozen(timeout_sec=15.0, require_market_open=False)


def test_risk_engine_frozen_feed_disarm():
    """Verify RiskEngine disarms automation when feed_frozen is True."""
    risk_eng = RiskEngine()
    assert risk_eng.automation_enabled

    risk_eng.feed_frozen = True
    assert not risk_eng.automation_enabled, "Automation must be disarmed when market feed is frozen"

    # Validation must fail with frozen feed reason
    res = risk_eng.validate_order(
        user_id="user1",
        symbol="NABIL",
        side=Side.BUY,
        quantity=10,
        price=500.0,
    )
    assert not res.passed
    assert "frozen" in res.reason.lower() or "automation" in res.reason.lower()


# ==============================================================================
# 3. Market Hours Enforcement (Fail Closed)
# ==============================================================================

def test_market_hours_enforcement_fail_closed(monkeypatch):
    """Verify RiskEngine fails closed when market hours enforcement is active."""
    risk_eng = RiskEngine(RiskConfig(enforce_market_hours=True))

    # Mock market status to closed
    from nepse_tms.market import base as market_base
    monkeypatch.setattr(
        market_base,
        "get_nepse_market_status",
        lambda: {"status": "CLOSED", "status_formatted": "CLOSED 🔴", "is_open": False},
    )

    res = risk_eng.validate_order(
        user_id="user1",
        symbol="NABIL",
        side=Side.BUY,
        quantity=10,
        price=500.0,
        order_mode="NORMAL",
    )
    assert not res.passed
    assert "closed" in res.reason.lower() or "market_closed" in res.reason.lower()


def test_amo_allowed_when_market_closed(monkeypatch):
    """Verify AMO orders are permitted when market is closed."""
    risk_eng = RiskEngine(RiskConfig(enforce_market_hours=True, max_order_value=500_000.0))

    from nepse_tms.market import base as market_base
    monkeypatch.setattr(
        market_base,
        "get_nepse_market_status",
        lambda: {"status": "CLOSED", "status_formatted": "CLOSED 🔴", "is_open": False},
    )

    res = risk_eng.validate_order(
        user_id="user1",
        symbol="NABIL",
        side=Side.BUY,
        quantity=10,
        price=500.0,
        order_mode="AMO",
        previous_close=500.0,
    )
    assert res.passed, f"AMO should pass when market closed, got: {res.reason}"


# ==============================================================================
# 4. In-Memory Holdings & Price Band Caching on Hot Path
# ==============================================================================

def test_tms_async_broker_in_memory_holdings_cache():
    """Verify TmsAsyncBroker caches holdings and satisfies get_free_quantity without network."""
    async def _run():
        broker = TmsAsyncBroker(base_url="https://tms57.nepalstock.com.np")
        broker._holdings_cache = {
            "NABIL": Holding(symbol="NABIL", total_quantity=100, free_quantity=80, isin="NPE001")
        }

        free = await broker.get_free_quantity("NABIL", use_cache=True)
        assert free == 80.0

        free_unknown = await broker.get_free_quantity("UNKNOWN", use_cache=True)
        assert free_unknown == 0.0

    asyncio.run(_run())


def test_hot_path_execution_uses_cached_broker_lookups():
    """Verify HotPathExecutionEngine processes intent via cached broker without blocking network."""
    async def _run():
        strat_eng = StrategyEngine()
        risk_eng = RiskEngine(RiskConfig(max_order_value=500_000.0))
        paper_broker = PaperBroker(
            holdings=[Holding(symbol="NABIL", total_quantity=100, free_quantity=100, isin="NPE001")],
            securities=[Security(symbol="NABIL", id=1, exchange_security_id=1, isin="NPE001", tick_size=0.1, board_lot=1, max_quantity=100000, dpr_low=450.0, dpr_high=550.0)],
        )

        engine = HotPathExecutionEngine(
            strategy_engine=strat_eng,
            risk_engine=risk_eng,
            broker=paper_broker,
        )

        config = StrategyConfig(
            strategy_id="strat-sell-1",
            symbol="NABIL",
            entry_price=500.0,
            total_quantity=50,
            legs=[
                TriggerLeg(
                    trigger_type=TriggerType.TAKE_PROFIT,
                    target_type=TargetType.EXACT_PRICE,
                    side=Side.SELL,
                    quantity=50,
                    target_value=520.0,
                )
            ],
        )
        strat_eng.register_strategy(config)

        now_ns = time.perf_counter_ns()
        price_evt = PriceEvent(symbol="NABIL", price=525.0, timestamp_ns=now_ns)

        records = await engine.on_price_event(price_evt)
        assert len(records) == 1
        assert records[0].state == ExecutionOrderState.SUBMITTED
        assert records[0].quantity == 50
        assert records[0].price == 520.0

    asyncio.run(_run())


# ==============================================================================
# 5. Multi-Instance SQLite Quantity Reservation Safety
# ==============================================================================

def test_quantity_reservation_manager_multi_instance(tmp_path: Path):
    """Verify QuantityReservationManager coordinates reservations across two instances sharing a SQLite DB."""
    db_file = tmp_path / "shared_reservations.db"

    mgr1 = QuantityReservationManager(db_path=db_file)
    mgr2 = QuantityReservationManager(db_path=db_file)

    # Total free NABIL shares = 100
    # Instance 1 reserves 70 shares
    res1 = mgr1.reserve(symbol="NABIL", reservation_id="res-bot1-1", quantity=70, free_quantity=100)
    assert res1 is True

    # Instance 2 attempts to reserve 40 shares (70 + 40 = 110 > 100) -> MUST FAIL
    res2 = mgr2.reserve(symbol="NABIL", reservation_id="res-bot2-1", quantity=40, free_quantity=100)
    assert res2 is False, "Instance 2 must not be able to over-reserve depository quantity"

    # Instance 2 attempts to reserve 30 shares (70 + 30 = 100 <= 100) -> MUST SUCCEED
    res3 = mgr2.reserve(symbol="NABIL", reservation_id="res-bot2-2", quantity=30, free_quantity=100)
    assert res3 is True

    # Instance 1 releases its 70 shares
    mgr1.release(symbol="NABIL", reservation_id="res-bot1-1")

    # Instance 2 can now reserve additional 50 shares
    res4 = mgr2.reserve(symbol="NABIL", reservation_id="res-bot2-3", quantity=50, free_quantity=100)
    assert res4 is True


# ==============================================================================
# 6. UNKNOWN Order State on Timeout & Reconciliation Recovery
# ==============================================================================

class TimeoutMockBroker(AsyncBroker):
    """Mock broker simulating HTTP timeout on place_order."""
    def __init__(self):
        self.orders: List[Order] = []

    async def authenticate(self, username, password, **kwargs): return Account(client_id=1, user_id=1, member_code="57")
    def save_session(self, path): pass
    async def restore_session(self, path): return True
    async def is_authenticated(self): return True
    async def get_account(self): return Account(client_id=1, user_id=1, member_code="57", collateral=1000000.0)
    async def get_positions(self, held_only=True): return [Holding(symbol="NABIL", total_quantity=100, free_quantity=100, isin="NPE001")]
    async def get_free_quantity(self, symbol, **kwargs): return 100.0
    async def get_orders(self, symbol=None): return self.orders
    async def get_security(self, symbol, **kwargs): return Security(symbol=symbol, id=1, exchange_security_id=1, isin="NPE001", tick_size=0.1, board_lot=1, max_quantity=100000, dpr_low=400.0, dpr_high=600.0)
    async def get_price_band(self, symbol, **kwargs): return PriceBand(ltp=500.0, low=450.0, high=550.0, percent=10.0, tick_size=0.1)
    async def get_ltp(self, symbol): return 500.0
    async def cancel_order(self, exchange_order_id): return True
    async def close(self): pass

    async def place_order(self, side, symbol, quantity, price, **kwargs):
        raise UnknownOrderStateError(
            "TMS connection timed out waiting for order submission ACK",
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=price,
        )

    async def after_market_order(self, side, symbol, quantity, price, **kwargs):
        return await self.place_order(side, symbol, quantity, price)

    async def reconcile(self):
        return ReconciliationResult(
            account=await self.get_account(),
            orders=self.orders,
            open_orders=[o for o in self.orders if o.is_open],
            holdings=await self.get_positions(held_only=False),
            discrepancies=[],
        )


def test_unknown_order_state_on_timeout_and_reconciliation():
    """Verify that a timeout marks order UNKNOWN and reconciliation recovers it without duplicate order."""
    async def _run():
        strat_eng = StrategyEngine()
        risk_eng = RiskEngine(RiskConfig(max_order_value=500_000.0))
        timeout_broker = TimeoutMockBroker()

        engine = HotPathExecutionEngine(
            strategy_engine=strat_eng,
            risk_engine=risk_eng,
            broker=timeout_broker,
        )

        config = StrategyConfig(
            strategy_id="strat-timeout-1",
            symbol="NABIL",
            entry_price=500.0,
            total_quantity=20,
            legs=[
                TriggerLeg(
                    trigger_type=TriggerType.TAKE_PROFIT,
                    target_type=TargetType.EXACT_PRICE,
                    side=Side.SELL,
                    quantity=20,
                    target_value=520.0,
                )
            ],
        )
        strat_eng.register_strategy(config)

        now_ns = time.perf_counter_ns()
        price_evt = PriceEvent(symbol="NABIL", price=525.0, timestamp_ns=now_ns)

        records = await engine.on_price_event(price_evt)
        assert len(records) == 1
        record = records[0]

        # Verify state is UNKNOWN and reconciliation_required is True
        assert record.state == ExecutionOrderState.UNKNOWN
        assert record.reconciliation_required is True

        # Now simulate exchange confirming the order during reconciliation
        timeout_broker.orders.append(
            Order(
                exchange_order_id="ex-12345",
                symbol="NABIL",
                side=Side.SELL,
                quantity=20,
                price=525.0,
                traded_quantity=0,
                remaining_quantity=20,
                status="OPEN",
            )
        )

        resolved = await engine.reconcile_unknown_orders()
        assert record.execution_id in resolved
        assert resolved[record.execution_id] == ExecutionOrderState.ACCEPTED
        assert record.state == ExecutionOrderState.ACCEPTED
        assert record.reconciliation_required is False
        assert record.exchange_order_id == "ex-12345"

    asyncio.run(_run())


# ==============================================================================
# 7. Trading Mode Isolation
# ==============================================================================

def test_mode_isolation_dry_run_never_submits_live():
    """Verify DryRunBrokerWrapper strictly enforces dry_run=True and never submits live orders."""
    async def _run():
        paper = PaperBroker()
        dry_broker = DryRunBrokerWrapper(paper)

        res = await dry_broker.place_order(
            side=Side.BUY,
            symbol="NABIL",
            quantity=10,
            price=500.0,
            dry_run=False,  # Caller passes False
        )
        assert res.dry_run is True, "DryRunBrokerWrapper must override dry_run to True"
        assert res.submitted is False
        assert "dry-run" in res.message.lower()

    asyncio.run(_run())


def test_trading_mode_defaults_to_paper():
    """Verify default trading mode is PAPER."""
    container = TradingEnvironmentFactory.create_environment()
    assert container.mode == TradingMode.PAPER
    assert isinstance(container.broker, PaperBroker)
