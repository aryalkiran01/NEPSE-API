"""
Broker execution interface and TMS broker adapter.

The rest of the trading system (strategy engine, risk engine, ledger, telegram)
interacts with the broker strictly through the Broker interface, isolating the
low-level reverse-engineered TMS HTTP mechanics.
"""

from __future__ import annotations

import asyncio
import logging
import os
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
    AccountSnapshot,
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

    def get_account_snapshot(self) -> AccountSnapshot:
        """Fetch fresh account collateral and holdings snapshot."""
        acc = self.get_account()
        holdings = self.get_positions(held_only=True)
        tot_col = float(acc.collateral or 0.0) if acc else 0.0
        util_col = float(acc.utilized_collateral or 0.0) if acc else 0.0
        avail_col = float(acc.available_collateral if acc and acc.available_collateral is not None else tot_col)
        return AccountSnapshot(
            available_collateral=avail_col,
            total_collateral=tot_col,
            utilized_collateral=util_col,
            holdings=holdings or [],
            timestamp=time.time(),
            authenticated=self.is_authenticated(),
            display_name=getattr(acc, "display_name", None),
            client_id=getattr(acc, "client_id", None),
            raw=getattr(acc, "raw", {}),
        )

    @abstractmethod
    def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        """Fetch depository holdings."""

    @abstractmethod
    def get_free_quantity(self, symbol: str, *, use_cache: bool = False) -> float:
        """Fetch free (sellable) quantity for a symbol."""

    @abstractmethod
    def get_orders(self, symbol: str | None = None) -> list[Order]:
        """Fetch recent order book rows."""

    @abstractmethod
    def get_security(self, symbol: str, *, use_cache: bool = False) -> Security:
        """Fetch security metadata with exact symbol matching."""

    @abstractmethod
    def get_price_band(self, symbol: str, *, use_cache: bool = False) -> PriceBand:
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
        order_mode: str = "NORMAL",
    ) -> OrderResult:
        """Validate and place a limit order (NORMAL or AMO)."""

    @abstractmethod
    def after_market_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = False,
    ) -> OrderResult:
        """Validate and submit an After Market Order (AMO)."""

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
        self._holdings_cache: dict[str, Holding] = {}
        self._holdings_cache_ts: float = 0.0
        self._security_cache: dict[str, Security] = {}
        self._price_band_cache: dict[str, PriceBand] = {}
        self._price_band_cache_ts: dict[str, float] = {}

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

    def get_account_snapshot(self) -> AccountSnapshot:
        acc = self.get_account()
        holdings = self.get_positions(held_only=True)
        tot_col = float(acc.collateral or 0.0)
        util_col = float(acc.utilized_collateral or 0.0)
        avail_col = float(acc.available_collateral if acc.available_collateral is not None else tot_col)
        return AccountSnapshot(
            available_collateral=avail_col,
            total_collateral=tot_col,
            utilized_collateral=util_col,
            holdings=holdings,
            timestamp=time.time(),
            authenticated=self.is_authenticated(),
            display_name=acc.display_name,
            client_id=acc.client_id,
            raw=getattr(acc, "raw", {}),
        )

    def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        try:
            holdings = self.client.holdings(held_only=held_only)
            self._holdings_cache = {h.symbol.upper(): h for h in holdings}
            self._holdings_cache_ts = time.time()
            return holdings
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Holdings query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying holdings: {exc}") from exc

    def get_free_quantity(self, symbol: str, *, use_cache: bool = False) -> float:
        sym_clean = symbol.strip().upper()
        if sym_clean in self._holdings_cache:
            return self._holdings_cache[sym_clean].free_quantity
        if use_cache and bool(self._holdings_cache):
            return 0.0
        try:
            fq = self.client.free_quantity(symbol)
            if sym_clean in self._holdings_cache:
                h = self._holdings_cache[sym_clean]
                self._holdings_cache[sym_clean] = Holding(
                    symbol=h.symbol,
                    total_quantity=h.total_quantity,
                    free_quantity=fq,
                    isin=h.isin,
                    raw=h.raw,
                )
            return fq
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

    def get_security(self, symbol: str, *, use_cache: bool = False) -> Security:
        sym_clean = symbol.strip().upper()
        if use_cache and sym_clean in self._security_cache:
            return self._security_cache[sym_clean]
        try:
            sec = self.client.security(symbol)
            self._security_cache[sym_clean] = sec
            return sec
        except SecurityNotFound:
            raise
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Security lookup timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure during security lookup: {exc}") from exc

    def get_price_band(self, symbol: str, *, use_cache: bool = False) -> PriceBand:
        sym_clean = symbol.strip().upper()
        if use_cache and sym_clean in self._price_band_cache:
            if time.time() - self._price_band_cache_ts.get(sym_clean, 0.0) < 10.0:
                return self._price_band_cache[sym_clean]
        try:
            band = self.client.price_band(symbol)
            self._price_band_cache[sym_clean] = band
            self._price_band_cache_ts[sym_clean] = time.time()
            return band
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

    def after_market_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = False,
    ) -> OrderResult:
        """Validate and submit an After Market Order (AMO)."""
        return self.place_order(
            side=side,
            symbol=symbol,
            quantity=quantity,
            price=price,
            dry_run=dry_run,
            order_mode="AMO",
        )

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
        order_mode: str = "NORMAL",
    ) -> OrderResult:
        """
        Validate and submit a limit order (NORMAL or AMO) to the TMS broker.
        """
        is_amo = str(order_mode).upper() == "AMO"
        try:
            parsed_side = Side.parse(side)
        except ValueError as exc:
            raise ValidationError(str(exc), problems=[str(exc)]) from exc

        if quantity <= 0:
            raise InvalidQuantityError(
                "quantity must be positive", problems=["quantity <= 0"]
            )
        if price <= 0:
            raise InvalidPriceError("price must be positive", problems=["price <= 0"])

        sec = self.get_security(symbol)

        if is_amo:
            problems: list[str] = []
            if sec.tick_size and sec.tick_size > 0:
                if abs(round(price / sec.tick_size) * sec.tick_size - price) > 1e-9:
                    problems.append(f"price {price} is not on the {sec.tick_size} tick")
            prev_c = getattr(sec, "previous_close", None)
            if prev_c is not None and prev_c > 0:
                amo_low = round(prev_c * 0.85, 2)
                amo_high = round(prev_c * 1.15, 2)
                if price < amo_low - 1e-9 or price > amo_high + 1e-9:
                    problems.append(
                        f"price {price:.2f} is outside the AMO ±15% range [{amo_low:.2f}, {amo_high:.2f}] of previous close {prev_c:.2f}"
                    )
            elif sec.dpr_low and sec.dpr_high and sec.dpr_low > 0 and sec.dpr_high >= sec.dpr_low:
                if not (sec.dpr_low <= price <= sec.dpr_high):
                    problems.append(
                        f"price {price} is outside the daily price range {sec.dpr_low:.2f}-{sec.dpr_high:.2f}"
                    )
            if sec.board_lot and quantity % sec.board_lot != 0:
                problems.append(f"quantity must be a multiple of {sec.board_lot}")
            if sec.max_quantity and quantity > sec.max_quantity:
                problems.append(f"quantity exceeds the maximum {sec.max_quantity}")

            if parsed_side is Side.SELL:
                free = self.get_free_quantity(sec.symbol)
                if quantity > free:
                    problems.append(
                        f"only {free:.0f} free {sec.symbol} available to sell"
                    )

            if problems:
                if any("free" in p for p in problems):
                    raise InsufficientQuantityError(
                        f"AMO {parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                        problems=problems,
                    )
                if any("quantity" in p for p in problems):
                    raise InvalidQuantityError(
                        f"AMO {parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                        problems=problems,
                    )
                if any("price" in p or "tick" in p or "range" in p for p in problems):
                    raise InvalidPriceError(
                        f"AMO {parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                        problems=problems,
                    )
                raise OrderRejected(
                    f"AMO {parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                    problems=problems,
                )

            payload = self.client.build_amo_order(sec, parsed_side, quantity, price)

            if dry_run:
                return OrderResult(
                    submitted=False,
                    side=parsed_side,
                    symbol=sec.symbol,
                    quantity=quantity,
                    price=price,
                    band=None,
                    dry_run=True,
                    message="validated; dry-run mode (not submitted)",
                    payload=payload,
                    order_mode="AMO",
                )

            try:
                response = self.client.request("POST", "/tmsapi/orderApi/after-market-order", json=payload)
            except (httpx.TimeoutException, httpx.ConnectTimeout) as exc:
                raise UnknownOrderStateError(
                    f"AMO submission timed out while waiting for TMS response for {parsed_side} {quantity} {sec.symbol} @ {price}. "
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
                    f"Network error during AMO submission for {parsed_side} {quantity} {sec.symbol} @ {price}. "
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
                order_id = str(body.get("data")) if body.get("data") is not None else None
            except Exception:
                ok, message, order_id = False, response.text[:300], None

            return OrderResult(
                submitted=ok,
                side=parsed_side,
                symbol=sec.symbol,
                quantity=quantity,
                price=price,
                band=None,
                message=message,
                payload=payload,
                exchange_order_id=order_id,
                order_mode="AMO",
            )

        # NORMAL order path
        band = self.get_price_band(sec.symbol, use_cache=True) if check_band else None

        problems = []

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
            free = self.get_free_quantity(sec.symbol, use_cache=True)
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
                order_mode="NORMAL",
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
            order_mode="NORMAL",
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

    async def get_account_snapshot(self) -> AccountSnapshot:
        """Fetch fresh account collateral and holdings snapshot."""
        acc = await self.get_account()
        holdings = await self.get_positions(held_only=True)
        tot_col = float(acc.collateral or 0.0) if acc else 0.0
        util_col = float(acc.utilized_collateral or 0.0) if acc else 0.0
        avail_col = float(acc.available_collateral if acc and acc.available_collateral is not None else tot_col)
        is_auth = await self.is_authenticated()
        return AccountSnapshot(
            available_collateral=avail_col,
            total_collateral=tot_col,
            utilized_collateral=util_col,
            holdings=holdings or [],
            timestamp=time.time(),
            authenticated=is_auth,
            display_name=getattr(acc, "display_name", None),
            client_id=getattr(acc, "client_id", None),
            raw=getattr(acc, "raw", {}),
        )

    @abstractmethod
    async def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        """Fetch depository holdings."""

    @abstractmethod
    async def get_free_quantity(self, symbol: str, *, use_cache: bool = False) -> float:
        """Fetch free (sellable) quantity for a symbol."""

    @abstractmethod
    async def get_orders(self, symbol: str | None = None) -> list[Order]:
        """Fetch recent order book rows."""

    @abstractmethod
    async def get_security(self, symbol: str, *, use_cache: bool = False) -> Security:
        """Fetch security metadata with exact symbol matching."""

    @abstractmethod
    async def get_price_band(self, symbol: str, *, use_cache: bool = False) -> PriceBand:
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
        order_mode: str = "NORMAL",
    ) -> OrderResult:
        """Validate and place a limit order (NORMAL or AMO)."""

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
        broker_id: int | None = None,
        timeout: float = 40.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: TmsAsyncClient | None = None,
        holdings_cache_ttl: float | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.broker_id = broker_id
        self.client = client or TmsAsyncClient(
            self.base_url, timeout=timeout, transport=transport
        )
        self._holdings_cache: dict[str, Holding] = {}
        self._holdings_cache_ts: float = 0.0
        self.holdings_cache_ttl: float = (
            holdings_cache_ttl
            if holdings_cache_ttl is not None
            else float(os.getenv("HOLDINGS_CACHE_TTL_SECONDS", "5.0"))
        )
        self._security_cache: dict[str, Security] = {}
        self._price_band_cache: dict[str, PriceBand] = {}
        self._price_band_cache_ts: dict[str, float] = {}
        self._auth_lock = asyncio.Lock()
        self._authenticated: bool = False

    # ------------------------------------------------------------ Session / Auth

    async def _refresh_session_async(self) -> bool:
        """Internal refresh hook, wrapped by _ensure_authenticated_async with lock deduplication."""
        if hasattr(self.client, "refresh"):
            res = self.client.refresh()
            if asyncio.iscoroutine(res):
                ok = await res
            else:
                ok = bool(res)
            self._authenticated = ok
            return ok
        self._authenticated = True
        return True

    async def _ensure_authenticated_async(self) -> bool:
        """Concurrency-safe authentication/refresh gate preventing storm of simultaneous 401 refreshes."""
        if await self.is_authenticated():
            return True
        async with self._auth_lock:
            if await self.is_authenticated():
                return True
            ok = await self._refresh_session_async()
            if ok:
                self._authenticated = True
            return ok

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
                self._authenticated = True
                return await self.get_account()
            acc = await self.client.login(
                username, password, attempts=attempts, solver=solver
            )
            self._authenticated = True
            return acc
        except AuthenticationError:
            self._authenticated = False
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
        is_auth = await self.is_authenticated()
        self._authenticated = is_auth
        return is_auth

    async def is_authenticated(self) -> bool:
        if self._authenticated:
            return True
        import inspect
        auth = getattr(self.client, "authenticated", None)
        if auth is not None:
            if callable(auth):
                auth = auth()
            if inspect.isawaitable(auth):
                return await auth
            return bool(auth)
        if getattr(self.client, "user_id", None) is not None:
            return True
        return False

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

    async def get_account_snapshot(self) -> AccountSnapshot:
        acc = await self.get_account()
        holdings = await self.get_positions(held_only=True)
        tot_col = float(acc.collateral or 0.0)
        util_col = float(acc.utilized_collateral or 0.0)
        avail_col = float(acc.available_collateral if acc.available_collateral is not None else tot_col)
        is_auth = await self.is_authenticated()
        return AccountSnapshot(
            available_collateral=avail_col,
            total_collateral=tot_col,
            utilized_collateral=util_col,
            holdings=holdings,
            timestamp=time.time(),
            authenticated=is_auth,
            display_name=acc.display_name,
            client_id=acc.client_id,
            raw=getattr(acc, "raw", {}),
        )

    async def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        try:
            holdings = await self.client.holdings(held_only=held_only)
            self._holdings_cache = {h.symbol.upper(): h for h in holdings}
            self._holdings_cache_ts = time.time()
            return holdings
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Holdings query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying holdings: {exc}") from exc

    async def get_free_quantity(self, symbol: str, *, use_cache: bool = False) -> float:
        sym_clean = symbol.strip().upper()
        now = time.time()
        if self._holdings_cache and self._holdings_cache_ts == 0.0:
            self._holdings_cache_ts = now

        is_cache_fresh = (
            (now - self._holdings_cache_ts) <= self.holdings_cache_ttl
            if self._holdings_cache_ts > 0
            else False
        )

        if use_cache and is_cache_fresh:
            if sym_clean in self._holdings_cache:
                return self._holdings_cache[sym_clean].free_quantity
            elif bool(self._holdings_cache):
                return 0.0

        # Cache is expired, empty, or use_cache is False -> Query fresh from TMS
        try:
            fq = await self.client.free_quantity(symbol)
            if sym_clean in self._holdings_cache:
                h = self._holdings_cache[sym_clean]
                self._holdings_cache[sym_clean] = Holding(
                    symbol=h.symbol,
                    total_quantity=h.total_quantity,
                    free_quantity=fq,
                    isin=h.isin,
                    raw=h.raw,
                )
            return fq
        except AuthenticationError:
            raise
        except (httpx.TimeoutException, httpx.ConnectTimeout) as exc:
            raise BrokerTimeoutError(f"Free quantity query timed out: {exc}") from exc
        except (httpx.NetworkError, httpx.ConnectError) as exc:
            raise BrokerConnectionError(f"Network failure querying free quantity: {exc}") from exc
        except Exception as exc:
            raise TmsApiError(f"Failed to query fresh free quantity for {symbol}: {exc}") from exc

    async def get_orders(self, symbol: str | None = None) -> list[Order]:
        try:
            return await self.client.order_book(symbol=symbol)
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Order book query timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure querying order book: {exc}") from exc

    async def get_security(self, symbol: str, *, use_cache: bool = False) -> Security:
        sym_clean = symbol.strip().upper()
        if use_cache and sym_clean in self._security_cache:
            return self._security_cache[sym_clean]
        try:
            sec = await self.client.security(symbol)
            self._security_cache[sym_clean] = sec
            return sec
        except SecurityNotFound:
            raise
        except AuthenticationError:
            raise
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError(f"Security lookup timed out: {exc}") from exc
        except httpx.NetworkError as exc:
            raise BrokerConnectionError(f"Network failure during security lookup: {exc}") from exc

    async def get_price_band(self, symbol: str, *, use_cache: bool = False) -> PriceBand:
        sym_clean = symbol.strip().upper()
        if use_cache and sym_clean in self._price_band_cache:
            if time.time() - self._price_band_cache_ts.get(sym_clean, 0.0) < 10.0:
                return self._price_band_cache[sym_clean]
        try:
            band = await self.client.price_band(symbol)
            self._price_band_cache[sym_clean] = band
            self._price_band_cache_ts[sym_clean] = time.time()
            return band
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

    async def after_market_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = False,
    ) -> OrderResult:
        """
        Validate and submit an After Market Order (AMO) via /tmsapi/orderApi/after-market-order.
        Does NOT call normal get_price_band() or closed-market LTP placeholder endpoints.
        """
        return await self.place_order(
            side=side,
            symbol=symbol,
            quantity=quantity,
            price=price,
            dry_run=dry_run,
            order_mode="AMO",
        )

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
        order_mode: str = "NORMAL",
    ) -> OrderResult:
        t0 = time.perf_counter_ns()
        is_amo = str(order_mode).upper() == "AMO"
        try:
            parsed_side = Side.parse(side)
        except ValueError as exc:
            raise ValidationError(str(exc), problems=[str(exc)]) from exc

        if quantity <= 0:
            raise InvalidQuantityError(
                "quantity must be positive", problems=["quantity <= 0"]
            )
        if price <= 0:
            raise InvalidPriceError("price must be positive", problems=["price <= 0"])

        sec = await self.get_security(symbol, use_cache=True)

        if is_amo:
            problems: list[str] = []
            if sec.tick_size and sec.tick_size > 0:
                if abs(round(price / sec.tick_size) * sec.tick_size - price) > 1e-9:
                    problems.append(f"price {price} is not on the {sec.tick_size} tick")
            prev_c = getattr(sec, "previous_close", None)
            if prev_c is not None and prev_c > 0:
                amo_low = round(prev_c * 0.85, 2)
                amo_high = round(prev_c * 1.15, 2)
                if price < amo_low - 1e-9 or price > amo_high + 1e-9:
                    problems.append(
                        f"price {price:.2f} is outside the AMO ±15% range [{amo_low:.2f}, {amo_high:.2f}] of previous close {prev_c:.2f}"
                    )
            elif sec.dpr_low and sec.dpr_high and sec.dpr_low > 0 and sec.dpr_high >= sec.dpr_low:
                if not (sec.dpr_low <= price <= sec.dpr_high):
                    problems.append(
                        f"price {price} is outside the daily price range {sec.dpr_low:.2f}-{sec.dpr_high:.2f}"
                    )
            if sec.board_lot and quantity % sec.board_lot != 0:
                problems.append(f"quantity must be a multiple of {sec.board_lot}")
            if sec.max_quantity and quantity > sec.max_quantity:
                problems.append(f"quantity exceeds the maximum {sec.max_quantity}")

            if parsed_side is Side.SELL:
                free = await self.get_free_quantity(sec.symbol, use_cache=True)
                if quantity > free:
                    problems.append(
                        f"only {free:.0f} free {sec.symbol} available to sell"
                    )

            if problems:
                if any("free" in p for p in problems):
                    raise InsufficientQuantityError(
                        f"AMO {parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                        problems=problems,
                    )
                if any("quantity" in p for p in problems):
                    raise InvalidQuantityError(
                        f"AMO {parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                        problems=problems,
                    )
                if any("price" in p or "tick" in p or "range" in p for p in problems):
                    raise InvalidPriceError(
                        f"AMO {parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                        problems=problems,
                    )
                raise OrderRejected(
                    f"AMO {parsed_side} {quantity} {sec.symbol} @ {price} rejected: " + "; ".join(problems),
                    problems=problems,
                )

            return await self.client.after_market_order(
                side=parsed_side,
                symbol=sec.symbol,
                quantity=quantity,
                price=price,
                dry_run=dry_run,
            )

        # NORMAL order path
        band = await self.get_price_band(sec.symbol, use_cache=True) if check_band else None

        problems = []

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
            free = await self.get_free_quantity(sec.symbol, use_cache=True)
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
                order_mode="NORMAL",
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
            order_mode="NORMAL",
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
