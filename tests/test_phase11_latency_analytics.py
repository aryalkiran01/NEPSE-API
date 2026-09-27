"""
Comprehensive Unit Tests for Phase 11 — Latency Analytics Update.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from nepse_tms.db.database import Database
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.latency.analytics import LatencyAnalytics, TelegramLatencyTracker
from nepse_tms.latency.stats import LatencyStats, calculate_stats
from nepse_tms.latency.tracker import FullLatencyMetrics, LatencyTracker
from nepse_tms.telegram.formatter import format_latency_report


# ---------------------------------------------------------------------
# 1. T0 - T8 Timestamps & Ordering Validation
# ---------------------------------------------------------------------

def test_t0_to_t8_timestamps_and_ordering() -> None:
    t0 = 1_000_000_000
    t1 = t0 + 1_000_000     # 1 ms
    t2 = t1 + 500_000       # 0.5 ms
    t3 = t2 + 400_000       # 0.4 ms
    t4 = t3 + 300_000       # 0.3 ms
    t5 = t4 + 200_000       # 0.2 ms
    t6 = t5 + 80_000_000    # 80 ms
    t7 = t6 + 5_000_000     # 5 ms
    t8 = t7 + 20_000_000    # 20 ms

    metrics = FullLatencyMetrics(
        execution_id="EXEC-T0-T8",
        t0_market_recv_ns=t0,
        t1_trigger_ns=t1,
        t2_strategy_done_ns=t2,
        t3_risk_done_ns=t3,
        t4_exec_start_ns=t4,
        t5_tms_req_ns=t5,
        t6_tms_resp_ns=t6,
        t7_order_confirmed_ns=t7,
        t8_fill_obs_ns=t8,
        trading_mode="LIVE",
        symbol="NABIL",
    )

    assert metrics.validate_ordering() is True

    # Segment Latencies
    assert metrics.detection_latency_ns == 1_000_000       # T1 - T0
    assert metrics.strategy_latency_ns == 500_000          # T2 - T1
    assert metrics.risk_latency_ns == 400_000              # T3 - T2
    assert metrics.exec_prep_latency_ns == 300_000         # T4 - T3
    assert metrics.tms_network_latency_ns == 80_000_000    # T6 - T5
    assert metrics.order_confirmation_latency_ns == 5_000_000  # T7 - T6
    assert metrics.fill_latency_ns == 20_000_000           # T8 - T7
    assert metrics.market_to_fill_latency_ns == 107_400_000 # T8 - T0

    # Millisecond helper properties
    assert metrics.detection_latency_ms == 1.0
    assert metrics.strategy_latency_ms == 0.5
    assert metrics.risk_latency_ms == 0.4
    assert metrics.tms_network_latency_ms == 80.0
    assert metrics.order_confirmation_latency_ms == 5.0
    assert metrics.fill_latency_ms == 20.0


def test_missing_timestamps_handling() -> None:
    t0 = 1_000_000_000
    t1 = t0 + 1_000_000
    t5 = t1 + 500_000
    t6 = t5 + 50_000_000

    metrics = FullLatencyMetrics(
        execution_id="EXEC-MISSING",
        t0_market_recv_ns=t0,
        t1_trigger_ns=t1,
        t5_tms_req_ns=t5,
        t6_tms_resp_ns=t6,
    )

    assert metrics.validate_ordering() is True
    assert metrics.detection_latency_ms == 1.0
    assert metrics.tms_network_latency_ms == 50.0
    assert metrics.order_confirmation_latency_ms is None
    assert metrics.fill_latency_ms is None


# ---------------------------------------------------------------------
# 2. Percentile Statistics & Sample Sufficiency
# ---------------------------------------------------------------------

def test_percentiles_calculation() -> None:
    samples = [float(i) for i in range(1, 101)]  # 1 to 100 ms
    stats = calculate_stats(samples, min_samples=5)

    assert stats.count == 100
    assert stats.minimum == 1.0
    assert stats.maximum == 100.0
    assert stats.average == 50.5
    assert stats.median == 50.5
    assert 89.0 <= stats.p90 <= 91.0
    assert 94.0 <= stats.p95 <= 96.0
    assert 98.0 <= stats.p99 <= 100.0
    assert stats.has_sufficient_samples is True


def test_insufficient_samples_handling() -> None:
    samples = [10.0, 20.0, 30.0]  # Only 3 samples < min_samples 5
    stats = calculate_stats(samples, min_samples=5)

    assert stats.count == 3
    assert stats.has_sufficient_samples is False


# ---------------------------------------------------------------------
# 3. Outcomes & Non-Success Latency Handling
# ---------------------------------------------------------------------

def test_rejected_and_timeout_order_outcomes() -> None:
    tracker = LatencyTracker(execution_id="EXEC-REJ", trading_mode="LIVE")
    tracker.mark_t1_trigger()
    tracker.mark_t5_tms_req()
    tracker.set_outcome("REJECTED")
    m = tracker.build()

    assert m.outcome == "REJECTED"
    assert m.trading_mode == "LIVE"


# ---------------------------------------------------------------------
# 4. Telegram Latency Tracker Separation
# ---------------------------------------------------------------------

def test_telegram_latency_tracker_isolation() -> None:
    tg_tracker = TelegramLatencyTracker(command="/quote NABIL", chat_id="1001")
    time.sleep(0.002)
    tg_tracker.mark_parsed()
    tg_tracker.mark_response_sent()

    assert tg_tracker.total_duration_ms > 0.0

    analytics = LatencyAnalytics()
    analytics.record_telegram_latency(tg_tracker)

    # Hot path market analytics remain empty
    summary = analytics.get_summary(trading_mode="LIVE")
    assert summary["total"]["count"] == 0


# ---------------------------------------------------------------------
# 5. Trading Mode Separation
# ---------------------------------------------------------------------

def test_trading_mode_latency_isolation() -> None:
    analytics = LatencyAnalytics()

    # Record 10 simulation metrics
    for i in range(10):
        t0 = 1_000_000_000
        m = FullLatencyMetrics(
            execution_id=f"SIM-{i}",
            t0_market_recv_ns=t0,
            t1_trigger_ns=t0 + 100_000,
            t5_tms_req_ns=t0 + 200_000,
            t6_tms_resp_ns=t0 + 500_000,
            trading_mode="SIMULATION",
        )
        analytics.record_metrics(m)

    # Record 5 live metrics
    for i in range(5):
        t0 = 1_000_000_000
        m = FullLatencyMetrics(
            execution_id=f"LIVE-{i}",
            t0_market_recv_ns=t0,
            t1_trigger_ns=t0 + 1_000_000,
            t5_tms_req_ns=t0 + 2_000_000,
            t6_tms_resp_ns=t0 + 80_000_000,
            trading_mode="LIVE",
        )
        analytics.record_metrics(m)

    sim_summary = analytics.get_summary(trading_mode="SIMULATION")
    live_summary = analytics.get_summary(trading_mode="LIVE")

    assert sim_summary["total"]["count"] == 10
    assert live_summary["total"]["count"] == 5
    assert live_summary["tms_network"]["median"] == 78.0  # ~78 ms live vs ~0.3 ms sim


# ---------------------------------------------------------------------
# 6. Async Persistence & Deduplication
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_async_latency_persistence_and_deduplication() -> None:
    mock_writer = MagicMock()
    mock_writer.record_latency_event = AsyncMock(return_value=1)

    analytics = LatencyAnalytics(db_writer=mock_writer)

    t0 = 1_000_000_000
    m = FullLatencyMetrics(
        execution_id="EXEC-DUP-1",
        t0_market_recv_ns=t0,
        t1_trigger_ns=t0 + 100_000,
        t5_tms_req_ns=t0 + 200_000,
        t6_tms_resp_ns=t0 + 1_000_000,
        trading_mode="PAPER",
    )

    # Record first time
    analytics.record_metrics(m)
    await asyncio.sleep(0.02)
    mock_writer.record_latency_event.assert_called_once()

    # Record second time (duplicate)
    analytics.record_metrics(m)
    await asyncio.sleep(0.02)
    # Call count remains 1 due to deduplication
    assert mock_writer.record_latency_event.call_count == 1


# ---------------------------------------------------------------------
# 7. Latency Alert Threshold Checks
# ---------------------------------------------------------------------

def test_latency_degradation_alerts() -> None:
    analytics = LatencyAnalytics()

    # Record 5 metrics with high TMS latency (600ms)
    for i in range(5):
        t0 = 1_000_000_000
        m = FullLatencyMetrics(
            execution_id=f"HIGH-{i}",
            t0_market_recv_ns=t0,
            t1_trigger_ns=t0 + 1_000_000,
            t5_tms_req_ns=t0 + 2_000_000,
            t6_tms_resp_ns=t0 + 600_000_000,  # 600 ms TMS latency
            trading_mode="LIVE",
        )
        analytics.record_metrics(m)

    alerts = analytics.check_latency_alerts(max_p95_tms_ms=500.0, trading_mode="LIVE")

    assert len(alerts) > 0
    assert alerts[0]["alert_type"] == "LATENCY_DEGRADED"
    assert alerts[0]["p95_ms"] > 500.0


# ---------------------------------------------------------------------
# 8. Telegram Latency Formatter
# ---------------------------------------------------------------------

def test_format_latency_report() -> None:
    analytics = LatencyAnalytics()
    for i in range(10):
        t0 = 1_000_000_000
        m = FullLatencyMetrics(
            execution_id=f"FMT-{i}",
            t0_market_recv_ns=t0,
            t1_trigger_ns=t0 + 1_000_000,
            t5_tms_req_ns=t0 + 2_000_000,
            t6_tms_resp_ns=t0 + 80_000_000,
            trading_mode="LIVE",
        )
        analytics.record_metrics(m)

    summary = analytics.get_summary(trading_mode="LIVE")
    report_text = format_latency_report(summary, trading_mode="LIVE")

    assert "EXECUTION LATENCY" in report_text
    assert "Samples:" in report_text
    assert "TMS Request" in report_text
    assert "P50:" in report_text
