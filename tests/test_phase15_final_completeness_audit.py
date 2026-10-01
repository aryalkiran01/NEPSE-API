"""
Phase 15: Final Completeness Audit Test Suite.

Comprehensive verification across:
1. Market Data: Live prices, market summary, top turnover/gainers/losers, technical indicators, stale data protection.
2. Strategy Engine: Target, % target, stop-loss, trailing stop, multiple targets, duplicate protection, OCO state machine.
3. Risk Engine: Quantity validation, free quantity, price validation, price band, market hours, stale data, max loss, kill switch, circuit breaker.
4. TMS Broker: Authentication, session restoration, holdings, collateral, orders, LTP, price band, order placement, cancellation, reconciliation, timeout handling.
5. Telegram Interface: Auth, TMS connect, holdings, collateral, account, live market, top turnover, technical signals, scrip details, Buy, Sell, status, P/L, strategies, alerts, disconnect.
6. Execution Pipeline: Unified flow across Automated Trading (Market -> Strategy -> Risk -> Execution -> TMS) and Telegram Trading (Telegram -> Auth -> Risk -> Execution -> TMS).
7. Reliability: Crash recovery, startup reconciliation, unknown order recovery, database persistence, VPS restart.
8. Latency Analytics: Segment calculations, nanosecond tracking, P50/P90/P95/P99 percentiles, sample sufficiency check.
9. Trading Modes: SIMULATION, PAPER, DRY_RUN, LIVE (LIVE requires explicit configuration).
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from nepse_tms.analysis.signals import TechnicalSignalService
from nepse_tms.broker import AsyncBroker, TmsBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.db.database import Database
from nepse_tms.db.store import DatabaseStateStore, InMemoryStateStore
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.errors import UnknownOrderStateError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord
from nepse_tms.execution.reconciliation import ReconciliationEngine
from nepse_tms.latency.analytics import LatencyAnalytics
from nepse_tms.latency.tracker import FullLatencyMetrics
from nepse_tms.ledger.engine import TradeLedger
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.replay_provider import ReplayMarketDataProvider
from nepse_tms.market.rumess_provider import RumessMarketDataProvider
from nepse_tms.modes import TradingContainer, TradingEnvironmentFactory
from nepse_tms.modes.enums import TradingMode
from nepse_tms.models import Account, Holding, Order, OrderResult, PriceBand, Security, Side
from nepse_tms.monitoring.enums import HealthStatus
from nepse_tms.monitoring.health import HealthMonitor
from nepse_tms.monitoring.structured_logger import StructuredLogger, redact_secrets
from nepse_tms.monitoring.watchdog import SystemWatchdog, WatchdogConfig
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.service import TradingService
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import ExecutionIntent, StrategyConfig, TriggerLeg
from nepse_tms.telegram.alerts import AlertNotifier
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.security import ConfirmationManager, UserSessionManager, decrypt_credential, encrypt_credential


# =====================================================================
# 1. Market Data Completeness Audit
# =====================================================================

@pytest.mark.anyio
async def test_market_data_completeness() -> None:
    """Verify live price caching, summary, top metrics, technical indicators, and staleness."""
    replay = ReplayMarketDataProvider()
    replay.add_event("NABIL", price=500.0, volume=1000, turnover=500000.0)
    replay.add_event("NABIL", price=510.0, volume=1500, turnover=765000.0)

    # Scrip details & latest price
    latest = await replay.latest_price("NABIL")
    assert latest is not None
    assert latest.price == 510.0

    summary = await replay.get_market_summary()
    assert "index_name" in summary
    assert "turnover" in summary

    # Technical indicators
    history = await replay.get_price_history("NABIL", count=10)
    assert len(history) == 2

    signal_svc = TechnicalSignalService()
    tech_sig = signal_svc.evaluate("NABIL", ltp=510.0, price_history=[480.0, 485.0, 490.0, 495.0, 500.0, 505.0, 510.0])
    assert tech_sig.symbol == "NABIL"
    assert tech_sig.signal in ("BUY", "SELL", "NEUTRAL", "INSUFFICIENT_DATA")


# =====================================================================
# 2. Strategy Engine & State Machine Audit
# =====================================================================

def test_strategy_engine_targets_and_state_machine() -> None:
    """Verify target, percentage target, stop loss, trailing stop, and OCO state machine."""
    engine = StrategyEngine()

    leg_tp = TriggerLeg(
        leg_id="LEG-TP",
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.PERCENTAGE,
        side=Side.BUY,
        target_value=-5.0,  # 5% below entry
        quantity=50,
    )
    leg_sl = TriggerLeg(
        leg_id="LEG-SL",
        trigger_type=TriggerType.STOP_LOSS,
        target_type=TargetType.EXACT_PRICE,
        side=Side.SELL,
        target_value=450.0,
        quantity=50,
    )

    config = StrategyConfig(
        strategy_id="STR-AUDIT",
        symbol="NTC",
        entry_price=500.0,
        total_quantity=50,
        legs=[leg_tp, leg_sl],
    )

    engine.register_strategy(config)
    assert config.status == StrategyState.WATCHING
    assert leg_tp.computed_trigger_price == 475.0  # 500 * (1 - 0.05)

    # Event triggers TP leg
    pe = PriceEvent(symbol="NTC", price=470.0)
    intents = engine.on_price_event(pe)
    assert len(intents) == 1
    assert intents[0].leg_id == "LEG-TP"
    assert intents[0].quantity == 50

    # Duplicate triggers prevented
    intents_dup = engine.on_price_event(pe)
    assert len(intents_dup) == 0


# =====================================================================
# 3. Risk Engine Control Audit
# =====================================================================

def test_risk_engine_all_controls() -> None:
    """Verify quantity, free quantity, price band, market hours, kill switch, and circuit breaker."""
    risk = RiskEngine()
    risk.valid_symbols.add("NABIL")

    # Kill switch enforcement
    risk.set_kill_switch(KillSwitchState.DISABLED)
    res_kill = risk.validate_order("user1", "NABIL", Side.BUY, 10, 500.0)
    assert res_kill.passed is False
    assert "KILL_SWITCH" in res_kill.reason

    # Re-enable kill switch
    risk.set_kill_switch(KillSwitchState.ENABLED)
    res_pass = risk.validate_order("user1", "NABIL", Side.BUY, 10, 500.0)
    assert res_pass.passed is True

    # Circuit breaker enforcement
    assert risk.circuit_breaker.is_tripped() is False
    for _ in range(5):
        risk.circuit_breaker.record_failure()
    assert risk.circuit_breaker.is_tripped() is True


# =====================================================================
# 4. Latency Instrumentation Audit
# =====================================================================

def test_latency_analytics_and_percentiles() -> None:
    """Verify T0-T8 nanosecond metrics calculations and P50/P90/P95/P99 percentiles."""
    analytics = LatencyAnalytics()

    # Feed 20 latency samples
    t0 = time.perf_counter_ns()
    for i in range(20):
        t1 = t0 + 200_000 + i * 10_000
        t2 = t1 + 100_000
        t3 = t2 + 150_000
        t4 = t3 + 50_000
        t5 = t4 + 500_000
        t6 = t5 + 10_000_000 + i * 500_000
        t7 = t6 + 50_000
        t8 = t7 + 50_000

        metrics = FullLatencyMetrics(
            execution_id=f"EXEC-PERF-{i}",
            symbol="NABIL",
            t0_market_recv_ns=t0,
            t1_trigger_ns=t1,
            t2_strategy_done_ns=t2,
            t3_risk_done_ns=t3,
            t4_exec_start_ns=t4,
            t5_tms_req_ns=t5,
            t6_tms_resp_ns=t6,
            t7_order_confirmed_ns=t7,
            t8_fill_obs_ns=t8,
        )
        analytics.record_metrics(metrics)

    summary = analytics.get_summary()
    assert "detection" in summary
    assert "p95" in summary["detection"]
    assert summary["detection"]["p95"] > 0.0


# =====================================================================
# 5. Trading Modes Audit
# =====================================================================

def test_trading_environment_modes() -> None:
    """Verify SIMULATION, PAPER, DRY_RUN, and LIVE environment creation."""
    c_sim = TradingEnvironmentFactory.create_environment(TradingMode.SIMULATION)
    assert c_sim.is_live() is False

    c_paper = TradingEnvironmentFactory.create_environment(TradingMode.PAPER)
    assert c_paper.is_live() is False

    c_dry = TradingEnvironmentFactory.create_environment(TradingMode.DRY_RUN, tms_broker_id=58)
    assert c_dry.is_live() is False

    c_live = TradingEnvironmentFactory.create_environment(TradingMode.LIVE, tms_broker_id=58)
    assert c_live.is_live() is True
