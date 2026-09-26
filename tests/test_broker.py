"""
Offline unit tests for the TmsBroker execution adapter.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from nepse_tms import (
    AuthenticationError,
    BrokerConnectionError,
    BrokerTimeoutError,
    InsufficientQuantityError,
    InvalidPriceError,
    InvalidQuantityError,
    NotAuthenticated,
    Order,
    OrderRejected,
    PriceBand,
    SecurityNotFound,
    Side,
    StalePrice,
    TmsBroker,
    UnknownOrderStateError,
    ValidationError,
)

BASE = "https://tms35.nepsetms.com.np"

CLIENT_BLOCK = {
    "id": 2157190,
    "clientMemberCode": "20210306395",
    "notsUniqueClientCode": "202103212103545",
    "displayName": "TEST TRADER",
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
    },
    {
        "scripCode": "SOLD",
        "securityName": "Fully Sold Ltd",
        "totalQuantity": 0.0,
        "freeQuantity": 0.0,
        "boid": "1301370003090306",
    },
]

LTP = 1700.0


class BrokerSimulatedPortal:
    """Mock portal for testing broker adapter behaviors and network edges."""

    def __init__(
        self,
        *,
        timeout_on_order: bool = False,
        network_err_on_order: bool = False,
        timeout_on_cancel: bool = False,
        reject_order: bool = False,
    ):
        self.timeout_on_order = timeout_on_order
        self.network_err_on_order = network_err_on_order
        self.timeout_on_cancel = timeout_on_cancel
        self.reject_order = reject_order
        self.orders: list[dict] = []
        self.cancelled_ids: list[str] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path

        if path == "/tmsapi/authApi/captcha/id":
            return httpx.Response(200, json={"id": "captcha-broker-1"})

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
                raise httpx.ReadTimeout("Socket timed out waiting for TMS response")
            if self.network_err_on_order:
                raise httpx.ConnectError("TCP connection reset by peer")
            if self.reject_order:
                return httpx.Response(
                    200, json={"status": "400", "message": "ORDER REJECTED BY BROKER RISK"}
                )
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
def portal() -> BrokerSimulatedPortal:
    return BrokerSimulatedPortal()


@pytest.fixture
def broker(portal: BrokerSimulatedPortal) -> TmsBroker:
    b = TmsBroker(BASE, transport=portal.transport())
    b.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())
    return b


# ------------------------------------------------------------- Authentication Tests


def test_broker_authentication_success(portal: BrokerSimulatedPortal):
    broker = TmsBroker(BASE, transport=portal.transport())
    account = broker.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())

    assert broker.is_authenticated()
    assert account.client_id == 2157190
    assert account.member_code == "35"
    assert account.display_name == "TEST TRADER"
    assert account.available_collateral == 450000.0


def test_broker_authentication_failure_bad_credentials(portal: BrokerSimulatedPortal):
    broker = TmsBroker(BASE, transport=portal.transport())
    with pytest.raises(AuthenticationError) as exc_info:
        broker.authenticate("WRONG_USER", "PASS", solver=MockSolver())
    assert exc_info.value.code == "103"


def test_broker_session_save_and_restore(
    broker: TmsBroker, portal: BrokerSimulatedPortal, tmp_path: Path
):
    session_file = tmp_path / "tms_session.json"
    broker.save_session(session_file)
    assert session_file.exists()

    new_broker = TmsBroker(BASE, transport=portal.transport())
    assert new_broker.restore_session(session_file) is True
    assert new_broker.is_authenticated()
    assert new_broker.get_account().client_id == 2157190


def test_broker_restore_missing_file(tmp_path: Path):
    broker = TmsBroker(BASE)
    assert broker.restore_session(tmp_path / "non_existent.json") is False


# ------------------------------------------------------------- Data Queries Tests


def test_broker_get_positions(broker: TmsBroker):
    positions = broker.get_positions()
    assert len(positions) == 1
    assert positions[0].symbol == "CIT"
    assert positions[0].free_quantity == 390.0


def test_broker_get_free_quantity(broker: TmsBroker):
    assert broker.get_free_quantity("cit") == 390.0
    assert broker.get_free_quantity("UNKNOWN") == 0.0


def test_broker_get_orders(broker: TmsBroker):
    orders = broker.get_orders()
    assert len(orders) == 1
    assert orders[0].symbol == "CIT"
    assert orders[0].is_open is True
    assert orders[0].exchange_order_id == "20260901001"


def test_broker_get_security_exact_matching(broker: TmsBroker):
    sec = broker.get_security("CIT")
    assert sec.symbol == "CIT"
    assert sec.board_lot == 10

    with pytest.raises(SecurityNotFound):
        broker.get_security("CI")


def test_broker_get_price_band_and_ltp(broker: TmsBroker):
    ltp = broker.get_ltp("CIT")
    assert ltp == LTP

    band = broker.get_price_band("CIT")
    assert band.ltp == LTP
    assert band.contains(1700.0)


# ------------------------------------------------------------- Pre-Trade Safety Validation Tests


def test_broker_invalid_quantity_rejected(broker: TmsBroker):
    # Non-positive quantity
    with pytest.raises(InvalidQuantityError):
        broker.place_order("BUY", "CIT", quantity=0, price=1650.0)

    # Board lot violation (board lot is 10 for CIT in mock)
    with pytest.raises(InvalidQuantityError, match="multiple of 10"):
        broker.place_order("BUY", "CIT", quantity=15, price=1650.0)


def test_broker_invalid_price_rejected(broker: TmsBroker):
    # Non-positive price
    with pytest.raises(InvalidPriceError):
        broker.place_order("BUY", "CIT", quantity=10, price=-10.0)

    # Off-tick price (tick size is 0.1)
    with pytest.raises(InvalidPriceError, match="tick"):
        broker.place_order("BUY", "CIT", quantity=10, price=1650.05)

    # Outside band (band is 1649 - 1751)
    with pytest.raises(InvalidPriceError, match="outside the accepted band"):
        broker.place_order("BUY", "CIT", quantity=10, price=1800.0)


def test_broker_insufficient_free_quantity_rejected(broker: TmsBroker):
    # Available free is 390
    with pytest.raises(InsufficientQuantityError, match="only 390 free CIT available"):
        broker.place_order("SELL", "CIT", quantity=400, price=1750.0)


def test_broker_allow_crossing_false(broker: TmsBroker):
    # BUY at or above LTP (1700) would cross market
    with pytest.raises(ValidationError, match="crosses the market"):
        broker.place_order("BUY", "CIT", quantity=10, price=1710.0, allow_crossing=False)


# ------------------------------------------------------------- Execution & Dry Run Tests


def test_broker_place_order_dry_run(broker: TmsBroker, portal: BrokerSimulatedPortal):
    result = broker.place_order("BUY", "CIT", quantity=20, price=1650.0, dry_run=True)
    assert result.dry_run is True
    assert result.submitted is False
    assert portal.orders == []
    assert result.payload["orderBook"]["buyOrSell"] == 1


def test_broker_place_order_success(broker: TmsBroker, portal: BrokerSimulatedPortal):
    result = broker.place_order("BUY", "CIT", quantity=20, price=1650.0)
    assert result.submitted is True
    assert bool(result) is True
    assert len(portal.orders) == 1
    assert portal.orders[0]["orderBook"]["orderBookExtensions"][0]["orderQuantity"] == 20


def test_broker_place_order_rejected_by_broker(portal: BrokerSimulatedPortal):
    portal.reject_order = True
    broker = TmsBroker(BASE, transport=portal.transport())
    broker.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())

    result = broker.place_order("BUY", "CIT", quantity=20, price=1650.0)
    assert result.submitted is False
    assert "REJECTED BY BROKER RISK" in str(result.message)


def test_broker_cancel_order(broker: TmsBroker, portal: BrokerSimulatedPortal):
    ok = broker.cancel_order("20260901001")
    assert ok is True
    assert "20260901001" in portal.cancelled_ids


# ------------------------------------------------------------- Critical Timeout & Unknown State Tests


def test_broker_order_timeout_raises_unknown_order_state(portal: BrokerSimulatedPortal):
    portal.timeout_on_order = True
    broker = TmsBroker(BASE, transport=portal.transport())
    broker.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())

    # CRITICAL: A timeout must raise UnknownOrderStateError, NOT a simple failure
    with pytest.raises(UnknownOrderStateError) as exc_info:
        broker.place_order("BUY", "CIT", quantity=20, price=1650.0)

    err = exc_info.value
    assert err.symbol == "CIT"
    assert err.quantity == 20
    assert err.price == 1650.0
    assert isinstance(err.original_error, httpx.TimeoutException)


def test_broker_order_network_error_raises_unknown_order_state(portal: BrokerSimulatedPortal):
    portal.network_err_on_order = True
    broker = TmsBroker(BASE, transport=portal.transport())
    broker.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())

    with pytest.raises(UnknownOrderStateError) as exc_info:
        broker.place_order("BUY", "CIT", quantity=20, price=1650.0)

    err = exc_info.value
    assert err.symbol == "CIT"
    assert isinstance(err.original_error, httpx.NetworkError)


def test_broker_cancel_timeout_raises_unknown_order_state(portal: BrokerSimulatedPortal):
    portal.timeout_on_cancel = True
    broker = TmsBroker(BASE, transport=portal.transport())
    broker.authenticate("VALID_USER", "PASSWORD", solver=MockSolver())

    with pytest.raises(UnknownOrderStateError):
        broker.cancel_order("20260901001")


# ------------------------------------------------------------- Reconciliation Tests


def test_broker_reconciliation(broker: TmsBroker):
    report = broker.reconcile()
    assert report.account.client_id == 2157190
    assert len(report.open_orders) == 1
    assert len(report.holdings) == 1
    assert report.discrepancies == []
