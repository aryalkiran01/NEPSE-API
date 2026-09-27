"""
Unit Tests for Latency Measurement, Timestamp Ordering, and Analytics.
"""

from __future__ import annotations

import time

import pytest

from nepse_tms.db.database import Database
from nepse_tms.db.writer import AsyncDatabaseWriter
from nepse_tms.latency.analytics import LatencyAnalytics
from nepse_tms.latency.stats import LatencyStats, calculate_stats
from nepse_tms.latency.tracker import FullLatencyMetrics, LatencyTracker


# ---------------------------------------------------------------------
# Timestamp Ordering & Derived Latencies Tests
# ---------------------------------------------------------------------

def test_timestamp_ordering_validation() -> None:
    t0 = 1_000_000_000
    t1 = 1_000_100_000
    t2 = 1_000_200_000
    t3 = 1_000_300_000
    t4 = 1_010_000_000
    t5 = 1_010_500_000
    t6 = 1_012_000_000

    metrics = FullLatencyMetrics(
        execution_id="EXEC-1",
        t0_market_recv_ns=t0,
        t1_trigger_ns=t1,
        t2_risk_done_ns=t2,
        t3_req_start_ns=t3,
        t4_resp_recv_ns=t4,
        t5_order_obs_ns=t5,
        t6_fill_obs_ns=t6,
    )

    assert metrics.validate_ordering() is True

    # Derived latencies test
    assert metrics.detection_latency_ns == 100_000  # T1 - T0
    assert metrics.decision_latency_ns == 100_000   # T2 - T1
    assert metrics.api_network_latency_ns == 9_700_000  # T4 - T3
    assert metrics.tms_response_latency_ns == 9_700_000
    assert metrics.order_confirmation_latency_ns == 500_000  # T5 - T4
    assert metrics.fill_latency_ns == 1_500_000  # T6 - T5
    assert metrics.total_latency_ns == 12_000_000  # T6 - T0

    # Millisecond conversions
    assert metrics.detection_latency_ms == 0.1
    assert metrics.decision_latency_ms == 0.1
    assert metrics.api_network_latency_ms == 9.7
    assert metrics.total_latency_ms == 12.0


def test_invalid_timestamp_ordering() -> None:
    t0 = 1_000_000_000
    t1 = 1_000_100_000
    t2 = 1_000_050_000  # Out of order! (T2 < T1)
    t3 = 1_000_300_000
    t4 = 1_010_000_000

    metrics = FullLatencyMetrics(
        execution_id="EXEC-BAD",
        t0_market_recv_ns=t0,
        t1_trigger_ns=t1,
        t2_risk_done_ns=t2,
        t3_req_start_ns=t3,
        t4_resp_recv_ns=t4,
    )

    assert metrics.validate_ordering() is False


# ---------------------------------------------------------------------
# Latency Tracker Builder Test
# ---------------------------------------------------------------------

def test_latency_tracker_builder() -> None:
    tracker = LatencyTracker(execution_id="EXEC-BUILD")
    time.sleep(0.001)

    tracker.mark_t1_trigger()
    time.sleep(0.001)

    tracker.mark_t2_risk_done()
    time.sleep(0.001)

    tracker.mark_t3_req_start()
    time.sleep(0.002)

    tracker.mark_t4_resp_recv()

    metrics = tracker.build()

    assert metrics.execution_id == "EXEC-BUILD"
    assert metrics.validate_ordering() is True
    assert metrics.total_latency_ns > 0
    assert metrics.detection_latency_ns > 0
    assert metrics.decision_latency_ns > 0
    assert metrics.api_network_latency_ns > 0


# ---------------------------------------------------------------------
# Percentile Statistics Tests
# ---------------------------------------------------------------------

def test_calculate_stats_percentiles() -> None:
    # 100 samples from 1.0 to 100.0 ms
    samples = [float(i) for i in range(1, 101)]

    stats = calculate_stats(samples)

    assert stats.count == 100
    assert stats.average == 50.5
    assert stats.minimum == 1.0
    assert stats.maximum == 100.0
    assert stats.median == 50.5
    assert 94.0 <= stats.p95 <= 96.0
    assert 98.0 <= stats.p99 <= 100.0


def test_calculate_stats_empty() -> None:
    stats = calculate_stats([])
    assert stats.count == 0
    assert stats.average == 0.0
    assert stats.median == 0.0


# ---------------------------------------------------------------------
# Latency Analytics Integration & Async Persistence
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_latency_analytics_summary_and_db(tmp_path) -> None:
    db_path = str(tmp_path / "test_lat.db")
    db = Database(db_path)
    await db.connect()
    writer = AsyncDatabaseWriter(db)

    analytics = LatencyAnalytics(db_writer=writer)

    # Record sample metrics
    for i in range(1, 11):
        t0 = 1_000_000_000
        t1 = t0 + (i * 100_000)
        t2 = t1 + (i * 100_000)
        t3 = t2 + (i * 100_000)
        t4 = t3 + (i * 1_000_000)

        m = FullLatencyMetrics(
            execution_id=f"EXEC-{i}",
            t0_market_recv_ns=t0,
            t1_trigger_ns=t1,
            t2_risk_done_ns=t2,
            t3_req_start_ns=t3,
            t4_resp_recv_ns=t4,
        )
        analytics.record_metrics(m)

    summary = analytics.get_full_summary(unit="ms")

    assert "detection" in summary
    assert "decision" in summary
    assert "api_network" in summary
    assert "total" in summary

    assert summary["total"]["count"] == 10.0
    assert summary["total"]["minimum"] > 0.0

    # Yield to event loop for background tasks to complete
    import asyncio
    await asyncio.sleep(0.05)

    # Verify DB persistence
    rows = await db.fetch_all("SELECT * FROM latency_events")
    assert len(rows) == 10
    assert rows[0]["execution_id"] == "EXEC-1"

    await db.close()
