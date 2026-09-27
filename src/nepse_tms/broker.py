"""
Broker execution interface and TMS broker adapter.

The rest of the trading system (strategy engine, risk engine, ledger, telegram)
interacts with the broker strictly through the Broker interface, isolating the
low-level reverse-engineered TMS HTTP mechanics.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import httpx

from nepse_tms.client import TmsAsyncClient, TmsClient
from nepse_tms.errors import (
    AuthenticationError,
    BrokerConnectionError,
    BrokerTimeoutError,
    InsufficientQuantityError,
    InvalidPriceError,
    InvalidQuantityError,
    NetworkError,
    OrderRejected,
    SecurityNotFound,
    StalePrice,
    TmsApiError,
    TmsError,
    UnknownOrderStateError,
    ValidationError,
)
from nepse_tms.models import (
    Account,
    Holding,
    LatencyMetrics,
    Order,
    OrderResult,
    PriceBand,
    ReconciliationResult,
    Security,
    Side,
)

logger = logging.getLogger("nepse_tms.broker")


class Broker(ABC):
    """
    Abstract broker interface for execution, orders, positions, and reconciliation.
    """

    @abstractmethod
    def authenticate(
        self,
        username: str,
        password: str,
        captcha_id: str | None = None,
        captcha_text: str | None = None,
        *,
        attempts: int = 6,
        solver: Any | None = None,
    ) -> Account:
        """Authenticate with the broker portal."""

    @abstractmethod
    def save_session(self, path: str | Path) -> None:
        """Persist current session to disk."""

    @abstractmethod
    def restore_session(self, path: str | Path) -> bool:
        """Restore previous session from disk. Returns True if restored and authenticated."""

    @abstractmethod
    def is_authenticated(self) -> bool:
        """Check if broker session is active."""

    @abstractmethod
    def get_account(self) -> Account:
        """Fetch account identity and collateral limits."""

    @abstractmethod
    def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        """Fetch depository holdings."""

    @abstractmethod
    def get_free_quantity(self, symbol: str) -> float:
        """Fetch free (sellable) quantity for a symbol."""

    @abstractmethod
    def get_orders(self, symbol: str | None = None) -> list[Order]:
        """Fetch recent order book rows."""

    @abstractmethod
    def get_security(self, symbol: str) -> Security:
        """Fetch security metadata with exact symbol matching."""

    @abstractmethod
    def get_price_band(self, symbol: str) -> PriceBand:
        """Fetch live trading price band."""

    @abstractmethod
    def get_ltp(self, symbol: str) -> float:
        """Fetch last traded price."""

    @abstractmethod
    def place_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = False,
        allow_crossing: bool = True,
        check_band: bool = True,
    ) -> OrderResult:
        """Validate and place a limit order."""

    @abstractmethod
    def cancel_order(self, exchange_order_id: str) -> bool:
        """Cancel an open order by exchange order ID."""

    @abstractmethod
    def reconcile(self) -> ReconciliationResult:
        """Reconcile remote broker state (holdings, open orders, account limits)."""

    @abstractmethod
    def close(self) -> None:
        """Close underlying client connections."""


class TmsBroker(Broker):
    """
    Reverse-engineered TMS implementation of the Broker execution interface.
    
    Encapsulates all low-level HTTP behavior, error translations, pre-trade safety
    checks, and order state uncertainty protections.
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 40.0,
        transport: httpx.BaseTransport | None = None,
        client: TmsClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client or TmsClient(
            self.base_url, timeout=timeout, transport=transport
        )

    # ------------------------------------------------------------- Session / Auth

    def authenticate(
        self,
        username: str,
        password: str,
        captcha_id: str | None = None,
        captcha_text: str | None = None,
        *,
        attempts: int = 6,
        solver: Any | None = None,
    ) -> Account:
        try:
            if captcha_id is not None and captcha_text is not None:
                self.client.authenticate(
                    username, password, captcha_id, captcha_text
                )
                return self.get_account()
            return self.client.login(
                username, password, attempts=attempts, solver=solver
            )
        except AuthenticationError:
            raise
        except (httpx.TimeoutException, httpx.ConnectTimeout) as exc:
            raise BrokerTimeoutError(f"Authentication timed out: {exc}") from exc
        except (httpx.NetworkError, httpx.ConnectError) as exc:
            raise BrokerConnectionError(f"Network failure during authentication: {exc}") from exc
        except Exception as exc:
            raise TmsApiError(f"Authentication error: {exc}") from exc

    def save_session(self, path: str | Path) -> None:
        self.client.save(path)

    def restore_session(self, path: str | Path) -> bool:
        restored = TmsClient.restore(path, base_url=self.base_url)
        if restored is None:
            return False
        if hasattr(self.client, "http") and hasattr(self.client.http, "_transport"):
            restored.http._transport = self.client.http._transport
        self.client = restored
        return self.is_authenticated()

    def is_authenticated(self) -> bool:
        return self.client.authenticated

    # ------------------------------------------------------------- Account & Master

    def get_account(self) -> Account:
        try:
            return self.client.account()
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Account query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying account: {exc}") from exc

    def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        try:
            return self.client.holdings(held_only=held_only)
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Holdings query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying holdings: {exc}") from exc

    def get_free_quantity(self, symbol: str) -> float:
        try:
            return self.client.free_quantity(symbol)
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Free quantity query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying free quantity: {exc}") from exc

    def get_orders(self, symbol: str | None = None) -> list[Order]:
        try:
            return self.client.order_book(symbol=symbol)
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Order book query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying order book: {exc}") from exc

    def get_security(self, symbol: str) -> Security:
        try:
            return self.client.security(symbol)
        except SecurityNotFound:
            raise
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Security lookup timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure during security lookup: {exc}") from exc

    def get_price_band(self, symbol: str) -> PriceBand:
        try:
            return self.client.price_band(symbol)
        except (SecurityNotFound, StalePrice, AuthenticationError):
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Price band lookup timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure during price band lookup: {exc}") from exc

    def get_ltp(self, symbol: str) -> float:
        try:
            return self.client.ltp(symbol)
        except (SecurityNotFound, AuthenticationError):
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"LTP lookup timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure during LTP lookup: {exc}") from exc

    # ------------------------------------------------------------- Order Execution

    def place_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = False,
        allow_crossing: bool = True,
        check_band: bool = True,
    ) -> OrderResult:
        """
        Validate and submit a limit order to the TMS broker.
        
        Performs comprehensive pre-trade validation:
        1. Exact symbol verification
        2. Quantity checks (positive, board lot, max quantity)
        3. Price band & tick size checks
        4. Free holdings check on SELL orders
        5. Market crossing check when allow_crossing=False
        
        Safety Guarantee:
        If a timeout or network disconnect occurs after the request is dispatched,
        an `UnknownOrderStateError` is raised rather than assuming the order failed.
        """
        try:
            parsed_side = Side.parse(side)
        except ValueError as exc:
            raise ValidationError(str(exc), problems=[str(exc)]) from exc

        if quantity <= 0:
            raise InvalidQuantityError(
                "quantity must be positive", problems=["quantity <= 0"]
            )

        sec = self.get_security(symbol)
        band = self.get_price_band(sec.symbol) if check_band else None

        problems: list[str] = []

        # Quantity validation
        if sec.board_lot and quantity % sec.board_lot != 0:
            problems.append(f"quantity must be a multiple of {sec.board_lot}")
        if sec.max_quantity and quantity > sec.max_quantity:
            problems.append(f"quantity exceeds the maximum {sec.max_quantity}")

        # Price validation
        if price <= 0:
            problems.append("price must be positive")
        elif band is not None:
            if not band.on_tick(price):
                problems.append(f"price {price} is not on the {sec.tick_size} tick")
            if not band.contains(price):
                problems.append(
                    f"price {price} is outside the accepted band {band}; portal would reject it"
                )

        # Free quantity validation on SELL
        if parsed_side is Side.SELL:
            free = self.get_free_quantity(sec.symbol)
            if quantity > free:
                problems.append(
                    f"only {free:.0f} free {sec.symbol} available to sell"
                )

        # Market crossing validation
        if band is not None and not allow_crossing:
            crosses = (
                price >= band.ltp if parsed_side is Side.BUY else price <= band.ltp
            )
            if crosses:
                problems.append(
                    f"a {parsed_side} at {price} crosses the market (LTP {band.ltp}) and could execute immediately"
                )

        if problems:
            # Check specific error types for classification
            if any("free" in p for p in problems):
                raise InsufficientQuantityError(
                    f"{parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                    problems=problems,
                )
            if any("quantity" in p for p in problems):
                raise InvalidQuantityError(
                    f"{parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                    problems=problems,
                )
            if any("price" in p or "band" in p or "tick" in p for p in problems):
                raise InvalidPriceError(
                    f"{parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                    problems=problems,
                )
            raise OrderRejected(
                f"{parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                problems=problems,
            )

        payload = self.client.build_order(sec, parsed_side, quantity, price)

        if dry_run:
            return OrderResult(
                submitted=False,
                side=parsed_side,
                symbol=sec.symbol,
                quantity=quantity,
                price=price,
                band=band,
                dry_run=True,
                message="validated; dry-run mode (not submitted)",
                payload=payload,
            )

        # Submit order with critical timeout / unknown state protection
        try:
            response = self.client.request("POST", "/tmsapi/orderApi/order/", json=payload)
        except (httpx.TimeoutException, httpx.ConnectTimeout) as exc:
            raise UnknownOrderStateError(
                f"Order submission timed out while waiting for TMS response for {parsed_side} {quantity} {sec.symbol} @ {price}. "
                "The order state is UNCERTAIN and may have reached the exchange. Run reconcile() to confirm.",
                symbol=sec.symbol,
                side=parsed_side,
                quantity=quantity,
                price=price,
                payload=payload,
                original_error=exc,
            ) from exc
        except (httpx.NetworkError, httpx.ConnectError) as exc:
            raise UnknownOrderStateError(
                f"Network error during order submission for {parsed_side} {quantity} {sec.symbol} @ {price}. "
                "The order state is UNCERTAIN and may have reached the exchange. Run reconcile() to confirm.",
                symbol=sec.symbol,
                side=parsed_side,
                quantity=quantity,
                price=price,
                payload=payload,
                original_error=exc,
            ) from exc

        try:
            body = response.json()
            ok = response.status_code == 200 and str(body.get("status")) == "200"
            message = body.get("message")
        except Exception:
            ok, message = False, response.text[:300]

        return OrderResult(
            submitted=ok,
            side=parsed_side,
            symbol=sec.symbol,
            quantity=quantity,
            price=price,
            band=band,
            message=message,
            payload=payload,
        )

    def cancel_order(self, exchange_order_id: str) -> bool:
        """Cancel an open resting order by exchange order ID."""
        try:
            return self.client.cancel_order(exchange_order_id)
        except (httpx.TimeoutException, httpx.ConnectTimeout) as exc:
            raise UnknownOrderStateError(
                f"Cancellation request timed out for exchange order {exchange_order_id}. "
                "Cancellation state is UNCERTAIN. Reconcile order book.",
                payload={"exchangeOrderId": exchange_order_id},
                original_error=exc,
            ) from exc
        except (httpx.NetworkError, httpx.ConnectError) as exc:
            raise UnknownOrderStateError(
                f"Network error during cancellation for exchange order {exchange_order_id}. "
                "Cancellation state is UNCERTAIN. Reconcile order book.",
                payload={"exchangeOrderId": exchange_order_id},
                original_error=exc,
            ) from exc

    # ------------------------------------------------------------- Reconciliation

    def reconcile(self) -> ReconciliationResult:
        """
        Pull fresh account limits, holdings, and order book states to build
        a unified snapshot and detect any open order discrepancies.
        """
        account = self.get_account()
        orders = self.get_orders()
        open_orders = [o for o in orders if o.is_open]
        holdings = self.get_positions(held_only=False)

        discrepancies: list[str] = []
        # Check if any open order exceeds free holdings or available collateral
        for o in open_orders:
            if o.side is Side.SELL:
                matching_holding = next(
                    (h for h in holdings if h.symbol.upper() == o.symbol.upper()), None
                )
                free_qty = matching_holding.free_quantity if matching_holding else 0.0
                if o.remaining_quantity > free_qty:
                    discrepancies.append(
                        f"Open SELL order {o.exchange_order_id} ({o.remaining_quantity} {o.symbol}) exceeds free quantity ({free_qty})"
                    )

        return ReconciliationResult(
            account=account,
            orders=orders,
            open_orders=open_orders,
            holdings=[h for h in holdings if h.total_quantity > 0],
            discrepancies=discrepancies,
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "TmsBroker":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class AsyncBroker(ABC):
    """
    Abstract asynchronous broker interface for execution, orders, positions, and reconciliation.
    """

    @abstractmethod
    async def authenticate(
        self,
        username: str,
        password: str,
        captcha_id: str | None = None,
        captcha_text: str | None = None,
        *,
        attempts: int = 6,
        solver: Any | None = None,
    ) -> Account:
        """Authenticate with the broker portal."""

    @abstractmethod
    def save_session(self, path: str | Path) -> None:
        """Persist current session to disk."""

    @abstractmethod
    async def restore_session(self, path: str | Path) -> bool:
        """Restore previous session from disk. Returns True if restored and authenticated."""

    @abstractmethod
    async def is_authenticated(self) -> bool:
        """Check if broker session is active."""

    @abstractmethod
    async def get_account(self) -> Account:
        """Fetch account identity and collateral limits."""

    @abstractmethod
    async def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        """Fetch depository holdings."""

    @abstractmethod
    async def get_free_quantity(self, symbol: str) -> float:
        """Fetch free (sellable) quantity for a symbol."""

    @abstractmethod
    async def get_orders(self, symbol: str | None = None) -> list[Order]:
        """Fetch recent order book rows."""

    @abstractmethod
    async def get_security(self, symbol: str) -> Security:
        """Fetch security metadata with exact symbol matching."""

    @abstractmethod
    async def get_price_band(self, symbol: str) -> PriceBand:
        """Fetch live trading price band."""

    @abstractmethod
    async def get_ltp(self, symbol: str) -> float:
        """Fetch last traded price."""

    @abstractmethod
    async def place_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = False,
        allow_crossing: bool = True,
        check_band: bool = True,
    ) -> OrderResult:
        """Validate and place a limit order."""

    @abstractmethod
    async def cancel_order(self, exchange_order_id: str) -> bool:
        """Cancel an open order by exchange order ID."""

    @abstractmethod
    async def reconcile(self) -> ReconciliationResult:
        """Reconcile remote broker state (holdings, open orders, account limits)."""

    @abstractmethod
    async def close(self) -> None:
        """Close underlying client connections."""


class TmsAsyncBroker(AsyncBroker):
    """
    Reverse-engineered asynchronous TMS implementation of the AsyncBroker execution interface.
    
    Encapsulates low-level async HTTP behavior, connection pooling, error translations,
    pre-trade safety checks, nanosecond latency instrumentation, and order state uncertainty protections.
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 40.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: TmsAsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client or TmsAsyncClient(
            self.base_url, timeout=timeout, transport=transport
        )

    # ------------------------------------------------------------- Session / Auth

    async def authenticate(
        self,
        username: str,
        password: str,
        captcha_id: str | None = None,
        captcha_text: str | None = None,
        *,
        attempts: int = 6,
        solver: Any | None = None,
    ) -> Account:
        try:
            if captcha_id is not None and captcha_text is not None:
                await self.client.authenticate(
                    username, password, captcha_id, captcha_text
                )
                return await self.get_account()
            return await self.client.login(
                username, password, attempts=attempts, solver=solver
            )
        except AuthenticationError:
            raise
        except (httpx.TimeoutException, httpx.ConnectTimeout) as exc:
            raise BrokerTimeoutError(f"Authentication timed out: {exc}") from exc
        except (httpx.NetworkError, httpx.ConnectError) as exc:
            raise BrokerConnectionError(f"Network failure during authentication: {exc}") from exc
        except Exception as exc:
            raise TmsApiError(f"Authentication error: {exc}") from exc

    def save_session(self, path: str | Path) -> None:
        self.client.save(path)

    async def restore_session(self, path: str | Path) -> bool:
        restored = TmsAsyncClient.restore(path, base_url=self.base_url)
        if restored is None:
            return False
        if hasattr(self.client, "http") and hasattr(self.client.http, "_transport"):
            restored.http._transport = self.client.http._transport
        self.client = restored
        return await self.is_authenticated()

    async def is_authenticated(self) -> bool:
        return await self.client.authenticated

    # ------------------------------------------------------------- Account & Master

    async def get_account(self) -> Account:
        try:
            return await self.client.account()
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Account query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying account: {exc}") from exc

    async def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        try:
            return await self.client.holdings(held_only=held_only)
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Holdings query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying holdings: {exc}") from exc

    async def get_free_quantity(self, symbol: str) -> float:
        try:
            return await self.client.free_quantity(symbol)
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Free quantity query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying free quantity: {exc}") from exc

    async def get_orders(self, symbol: str | None = None) -> list[Order]:
        try:
            return await self.client.order_book(symbol=symbol)
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Order book query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying order book: {exc}") from exc

    async def get_security(self, symbol: str) -> Security:
        try:
            return await self.client.security(symbol)
        except SecurityNotFound:
            raise
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Security lookup timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure during security lookup: {exc}") from exc

    async def get_price_band(self, symbol: str) -> PriceBand:
        try:
            return await self.client.price_band(symbol)
        except (SecurityNotFound, StalePrice, AuthenticationError):
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Price band lookup timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure during price band lookup: {exc}") from exc

    async def get_ltp(self, symbol: str) -> float:
        try:
            return await self.client.ltp(symbol)
        except (SecurityNotFound, AuthenticationError):
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"LTP lookup timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure during LTP lookup: {exc}") from exc

    # ------------------------------------------------------------- Order Execution

    async def place_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = False,
        allow_crossing: bool = True,
        check_band: bool = True,
    ) -> OrderResult:
        t0 = time.perf_counter_ns()
        try:
            parsed_side = Side.parse(side)
        except ValueError as exc:
            raise ValidationError(str(exc), problems=[str(exc)]) from exc

        if quantity <= 0:
            raise InvalidQuantityError(
                "quantity must be positive", problems=["quantity <= 0"]
            )

        sec = await self.get_security(symbol)
        band = await self.get_price_band(sec.symbol) if check_band else None

        problems: list[str] = []

        if sec.board_lot and quantity % sec.board_lot != 0:
            problems.append(f"quantity must be a multiple of {sec.board_lot}")
        if sec.max_quantity and quantity > sec.max_quantity:
            problems.append(f"quantity exceeds the maximum {sec.max_quantity}")

        if price <= 0:
            problems.append("price must be positive")
        elif band is not None:
            if not band.on_tick(price):
                problems.append(f"price {price} is not on the {sec.tick_size} tick")
            if not band.contains(price):
                problems.append(
                    f"price {price} is outside the accepted band {band}; portal would reject it"
                )

        if parsed_side is Side.SELL:
            free = await self.get_free_quantity(sec.symbol)
            if quantity > free:
                problems.append(
                    f"only {free:.0f} free {sec.symbol} available to sell"
                )

        if band is not None and not allow_crossing:
            crosses = (
                price >= band.ltp if parsed_side is Side.BUY else price <= band.ltp
            )
            if crosses:
                problems.append(
                    f"a {parsed_side} at {price} crosses the market (LTP {band.ltp}) and could execute immediately"
                )

        if problems:
            if any("free" in p for p in problems):
                raise InsufficientQuantityError(
                    f"{parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                    problems=problems,
                )
            if any("quantity" in p for p in problems):
                raise InvalidQuantityError(
                    f"{parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                    problems=problems,
                )
            if any("price" in p or "band" in p or "tick" in p for p in problems):
                raise InvalidPriceError(
                    f"{parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                    problems=problems,
                )
            raise OrderRejected(
                f"{parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                problems=problems,
            )

        payload = self.client.build_order(sec, parsed_side, quantity, price)
        t1 = time.perf_counter_ns()

        if dry_run:
            t2 = time.perf_counter_ns()
            latency = LatencyMetrics(t0_prep_start_ns=t0, t1_send_start_ns=t1, t2_recv_done_ns=t2)
            return OrderResult(
                submitted=False,
                side=parsed_side,
                symbol=sec.symbol,
                quantity=quantity,
                price=price,
                band=band,
                dry_run=True,
                message="validated; dry-run mode (not submitted)",
                payload=payload,
                latency=latency,
            )

        try:
            response = await self.client.request("POST", "/tmsapi/orderApi/order/", json=payload)
            t2 = time.perf_counter_ns()
        except (httpx.TimeoutException, httpx.ConnectTimeout) as exc:
            raise UnknownOrderStateError(
                f"Order submission timed out while waiting for TMS response for {parsed_side} {quantity} {sec.symbol} @ {price}. "
                "The order state is UNCERTAIN and may have reached the exchange. Run reconcile() to confirm.",
                symbol=sec.symbol,
                side=parsed_side,
                quantity=quantity,
                price=price,
                payload=payload,
                original_error=exc,
            ) from exc
        except (httpx.NetworkError, httpx.ConnectError) as exc:
            raise UnknownOrderStateError(
                f"Network error during order submission for {parsed_side} {quantity} {sec.symbol} @ {price}. "
                "The order state is UNCERTAIN and may have reached the exchange. Run reconcile() to confirm.",
                symbol=sec.symbol,
                side=parsed_side,
                quantity=quantity,
                price=price,
                payload=payload,
                original_error=exc,
            ) from exc

        latency = LatencyMetrics(t0_prep_start_ns=t0, t1_send_start_ns=t1, t2_recv_done_ns=t2)
        try:
            body = response.json()
            ok = response.status_code == 200 and str(body.get("status")) == "200"
            message = body.get("message")
        except Exception:
            ok, message = False, response.text[:300]

        return OrderResult(
            submitted=ok,
            side=parsed_side,
            symbol=sec.symbol,
            quantity=quantity,
            price=price,
            band=band,
            message=message,
            payload=payload,
            latency=latency,
        )

    async def cancel_order(self, exchange_order_id: str) -> bool:
        try:
            return await self.client.cancel_order(exchange_order_id)
        except (httpx.TimeoutException, httpx.ConnectTimeout) as exc:
            raise UnknownOrderStateError(
                f"Cancellation request timed out for exchange order {exchange_order_id}. "
                "Cancellation state is UNCERTAIN. Reconcile order book.",
                payload={"exchangeOrderId": exchange_order_id},
                original_error=exc,
            ) from exc
        except (httpx.NetworkError, httpx.ConnectError) as exc:
            raise UnknownOrderStateError(
                f"Network error during cancellation for exchange order {exchange_order_id}. "
                "Cancellation state is UNCERTAIN. Reconcile order book.",
                payload={"exchangeOrderId": exchange_order_id},
                original_error=exc,
            ) from exc

    # ------------------------------------------------------------- Reconciliation

    async def reconcile(self) -> ReconciliationResult:
        account = await self.get_account()
        orders = await self.get_orders()
        open_orders = [o for o in orders if o.is_open]
        holdings = await self.get_positions(held_only=False)

        discrepancies: list[str] = []
        for o in open_orders:
            if o.side is Side.SELL:
                matching_holding = next(
                    (h for h in holdings if h.symbol.upper() == o.symbol.upper()), None
                )
                free_qty = matching_holding.free_quantity if matching_holding else 0.0
                if o.remaining_quantity > free_qty:
                    discrepancies.append(
                        f"Open SELL order {o.exchange_order_id} ({o.remaining_quantity} {o.symbol}) exceeds free quantity ({free_qty})"
                    )

        return ReconciliationResult(
            account=account,
            orders=orders,
            open_orders=open_orders,
            holdings=[h for h in holdings if h.total_quantity > 0],
            discrepancies=discrepancies,
        )

    async def close(self) -> None:
        await self.client.close()

    async def __aenter__(self) -> "TmsAsyncBroker":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()
