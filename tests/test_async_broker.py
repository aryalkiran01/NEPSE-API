"""
Offline unit tests and local benchmarks for TmsAsyncClient & TmsAsyncBroker.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest

from nepse_tms import (
    AsyncBroker,
    AuthenticationError,
    BrokerConnectionError,
    BrokerTimeoutError,
    InsufficientQuantityError,
    InvalidPriceError,
    InvalidQuantityError,
    LatencyMetrics,
    NotAuthenticated,
    Order,
    OrderRejected,
    PriceBand,
    SecurityNotFound,
    Side,
    StalePrice,
    TmsAsyncBroker,
    TmsAsyncClient,
    UnknownOrderStateError,
    ValidationError,
)

BASE = "https://tms35.nepsetms.com.np"

CLIENT_BLOCK = {
    "id": 2157190,
    "clientMemberCode": "20210306395",
    "notsUniqueClientCode": "202103212103545",
    "displayName": "TEST ASYNC TRADER",
    "activeStatus": "A",
}

SECURITY = {
    "id": 210,
    "symbol": "CIT",
    "exchangeSecurityId": 210,
    "isin": "NPE119A00005",
    "tickSize": 0.1,
    "boardLotQuantity": 10,
    "maxAllowedQuantity": 100000,
    "dprRangeLow": 1447.55,
    "dprRangeHigh": 1958.45,
    "securityName": "Citizen Investment Trust",
    "marketProtectionPercentage": 0,
    "divisor": 100,
}

HOLDINGS = [
    {
        "scripCode": "CIT",
        "securityName": "Citizen Investment Trust",
        "totalQuantity": 390.0,
        "freeQuantity": 390.0,
        "boid": "1301370003090306",
    }
]

LTP = 1700.0


class AsyncSimulatedPortal:
    """Mock portal for testing async broker adapter behaviors, connection reuse, and timeouts."""

    def __init__(
        self,
        *,
        timeout_on_order: bool = False,
        network_err_on_order: bool = False,
        timeout_on_cancel: bool = False,
        expire_first: bool = False,
    ):
        self.timeout_on_order = timeout_on_order
        self.network_err_on_order = network_err_on_order
        self.timeout_on_cancel = timeout_on_cancel
        self.expire_first = expire_first
        self.orders: list[dict] = []
        self.cancelled_ids: list[str] = []
        self.request_count = 0

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.request_count += 1
        path = request.url.path

        if path == "/tmsapi/authApi/captcha/id":
            return httpx.Response(200, json={"id": "captcha-async-1"})

        if path.startswith("/tmsapi/authApi/captcha/image/"):
            return httpx.Response(200, content=b"\x89PNG fake")

        if path == "/tmsapi/authApi/authenticate":
            body = json.loads(request.content)
            if body["userName"] != "VALID_USER":
                return httpx.Response(
                    401, json={"status": "103", "message": "Bad credentials"}
                )
            return httpx.Response(
                200,
                json={
                    "status": "202",
                    "message": "userDetails",
                    "data": {
                        "sessionId": 99,
                        "user": {"id": 8888},
                        "clientDealerMember": {
                            "client": CLIENT_BLOCK,
                            "member": {"memberCode": "35"},
                        },
                    },
                },
                headers={"set-cookie": "XSRF-TOKEN=test-token; Path=/"},
            )

        if path == "/tmsapi/authApi/authenticate/refresh":
            return httpx.Response(
                200, json={"status": "200", "data": {"sessionId": 99, "suid": "suid-123"}}
            )

        if self.expire_first:
            self.expire_first = False
            return httpx.Response(
                401,
                json={
                    "status": "401",
                    "level": "OAUTH",
                    "message": "ACCESS_TOKEN_EXPIRED",
                },
            )

        if path.startswith("/tmsapi/dashboard/client/collateral/"):
            return httpx.Response(
                200,
                json={
                    "collateralAmount": 500000.0,
                    "utilizedcollateralAmount": 50000.0,
                    "collateralMultiplicationFactor": 1.0,
                },
            )

        if path.startswith("/tmsapi/dp-holding/"):
            return httpx.Response(200, json=HOLDINGS)

        if path == "/tmsapi/orderApi/stock/securities":
            return httpx.Response(200, json=[SECURITY])

        if path.startswith("/tmsapi/orderApi/stock/validation/ltp/"):
            return httpx.Response(200, json={"status": "200", "data": LTP})

        if path.startswith("/tmsapi/orderApi/stock/validation/stp/"):
            return httpx.Response(200, json={"code": "LTPCF", "value": "3.0"})

        if path.startswith("/tmsapi/orderApi/orderbook-v2/client/"):
            return httpx.Response(
                200,
                json=[
                    {
                        "exchangeOrderId": "20260901001",
                        "symbol": "CIT",
                        "buyOrSell": 1,
                        "orderPrice": 1650.0,
                        "orderQuantity": 20,
                        "totalTradedQuantity": 0,
                        "remainingOrderQuantity": 20,
                        "activeStatus": "OPEN",
                        "orderTime": "2026-09-01 11:30:00",
                    }
                ],
            )

        if path == "/tmsapi/orderApi/order/":
            if self.timeout_on_order:
                raise httpx.ReadTimeout("Async socket timed out waiting for TMS response")
            if self.network_err_on_order:
                raise httpx.ConnectError("TCP connection reset by peer")
            self.orders.append(json.loads(request.content))
            return httpx.Response(
                200, json={"status": "200", "message": "ORDER SUBMITTED TO MATCHING ENGINE"}
            )

        if path == "/tmsapi/orderApi/order/cancel/":
            if self.timeout_on_cancel:
                raise httpx.ReadTimeout("Cancel timed out")
            body = json.loads(request.content)
            self.cancelled_ids.append(body["exchangeOrderId"])
            return httpx.Response(200, json={"status": "200"})

        return httpx.Response(404, json={"status": "404"})


class MockSolver:
    class _Result:
        ok = True
        value = "captcha-solved"
    def solve(self, image):
        return self._Result()


@pytest.fixture
def portal() -> AsyncSimulatedPortal:
    return AsyncSimulatedPortal()


@pytest.fixture
async def async_broker(portal: AsyncSimulatedPortal) -> TmsAsyncBroker:
    b = TmsAsyncBroker(BASE, transport=portal.transport())
    await b.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())
    try:
        yield b
    finally:
        await b.close()


# ------------------------------------------------------------- Connection Reuse Tests


@pytest.mark.anyio
async def test_async_connection_reuse(portal: AsyncSimulatedPortal):
    async with TmsAsyncClient(BASE, transport=portal.transport()) as client:
        await client.login("VALID_USER", "PASSWORD", solver=MockSolver())
        transport_instance = client.http._transport

        # Execute multiple read requests
        sec1 = await client.security("CIT")
        sec2 = await client.security("CIT")

        # Transport / connection pool instance remains strictly identical across calls
        assert client.http._transport is transport_instance
        assert sec1.symbol == sec2.symbol == "CIT"


# ------------------------------------------------------------- Async Order Execution Tests


@pytest.mark.anyio
async def test_async_order_placement_and_latency(async_broker: TmsAsyncBroker):
    result = await async_broker.place_order("BUY", "CIT", quantity=20, price=1650.0)

    assert result.submitted is True
    assert result.latency is not None
    assert isinstance(result.latency, LatencyMetrics)
    assert result.latency.prep_latency_ns >= 0
    assert result.latency.network_latency_ns >= 0
    assert result.latency.total_latency_ns >= result.latency.prep_latency_ns
    assert result.latency.total_latency_ms >= 0.0


@pytest.mark.anyio
async def test_async_order_dry_run(async_broker: TmsAsyncBroker):
    result = await async_broker.place_order("BUY", "CIT", quantity=20, price=1650.0, dry_run=True)

    assert result.dry_run is True
    assert result.submitted is False
    assert result.latency is not None
    assert result.latency.total_latency_ns >= 0


# ------------------------------------------------------------- Timeout & Unknown State Tests


@pytest.mark.anyio
async def test_async_order_timeout_raises_unknown_order_state(portal: AsyncSimulatedPortal):
    portal.timeout_on_order = True
    async with TmsAsyncBroker(BASE, transport=portal.transport()) as broker:
        await broker.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())

        with pytest.raises(UnknownOrderStateError) as exc_info:
            await broker.place_order("BUY", "CIT", quantity=20, price=1650.0)

        err = exc_info.value
        assert err.symbol == "CIT"
        assert err.quantity == 20
        assert err.price == 1650.0
        assert isinstance(err.original_error, httpx.TimeoutException)


@pytest.mark.anyio
async def test_async_cancel_timeout_raises_unknown_order_state(portal: AsyncSimulatedPortal):
    portal.timeout_on_cancel = True
    async with TmsAsyncBroker(BASE, transport=portal.transport()) as broker:
        await broker.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())

        with pytest.raises(UnknownOrderStateError):
            await broker.cancel_order("20260901001")


# ------------------------------------------------------------- Auth Expiration Tests


@pytest.mark.anyio
async def test_async_auth_expiration_refreshes_safely(portal: AsyncSimulatedPortal):
    portal.expire_first = True
    async with TmsAsyncBroker(BASE, transport=portal.transport()) as broker:
        await broker.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())

        # Request triggers automatic token refresh and transparent retry exactly once
        positions = await broker.get_positions()
        assert len(positions) == 1
        assert positions[0].symbol == "CIT"


# ------------------------------------------------------------- Concurrent Non-Conflicting Requests


@pytest.mark.anyio
async def test_async_concurrent_non_conflicting_requests(async_broker: TmsAsyncBroker):
    # Dispatch non-conflicting queries concurrently
    account_task = async_broker.get_account()
    positions_task = async_broker.get_positions()
    orders_task = async_broker.get_orders()
    sec_task = async_broker.get_security("CIT")

    account, positions, orders, sec = await asyncio.gather(
        account_task, positions_task, orders_task, sec_task
    )

    assert account.client_id == 2157190
    assert len(positions) == 1
    assert len(orders) == 1
    assert sec.symbol == "CIT"


# ------------------------------------------------------------- Local Benchmark Test


@pytest.mark.anyio
async def test_local_order_path_benchmark(async_broker: TmsAsyncBroker):
    """
    Benchmark local execution path overhead for 50 dry-run order placements.
    """
    count = 50
    t_start = time.perf_counter_ns()
    for _ in range(count):
        res = await async_broker.place_order("BUY", "CIT", quantity=10, price=1650.0, dry_run=True)
        assert res.dry_run is True

    t_total_ns = time.perf_counter_ns() - t_start
    avg_ns = t_total_ns / count
    avg_ms = avg_ns / 1_000_000.0

    print(f"\nLocal Order Path Benchmark ({count} orders): total = {t_total_ns/1e6:.2f} ms, avg/order = {avg_ms:.3f} ms")
    assert avg_ms < 10.0  # Local overhead must be under 10ms per order
