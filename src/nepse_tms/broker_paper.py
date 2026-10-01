"""
In-Memory Paper Broker for pipeline testing and dry-run execution.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List

from nepse_tms.broker import AsyncBroker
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


class PaperBroker(AsyncBroker):
    """
    Simulated Paper Broker implementing the AsyncBroker interface.
    """

    def __init__(
        self,
        account: Account | None = None,
        holdings: List[Holding] | None = None,
        securities: List[Security] | None = None,
    ) -> None:
        self._account = account or Account(
            client_id=1001,
            user_id=2001,
            member_code="35",
            display_name="PAPER TRADER",
            collateral=1_000_000.0,
            utilized_collateral=0.0,
        )
        self._holdings: Dict[str, Holding] = {
            h.symbol.upper(): h for h in (holdings or [])
        }
        self._securities: Dict[str, Security] = {
            s.symbol.upper(): s for s in (securities or [])
        }
        self._orders: List[Order] = []
        self._order_counter = 1000
        self._authenticated = True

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
        self._authenticated = True
        return self._account

    def save_session(self, path: str | Path) -> None:
        pass

    async def restore_session(self, path: str | Path) -> bool:
        return True

    async def is_authenticated(self) -> bool:
        return self._authenticated

    async def get_account(self) -> Account:
        return self._account

    async def get_account_snapshot(self) -> AccountSnapshot:
        acc = await self.get_account()
        holdings = await self.get_positions(held_only=True)
        tot_col = float(acc.collateral or 0.0)
        util_col = float(acc.utilized_collateral or 0.0)
        avail_col = float(acc.available_collateral if acc.available_collateral is not None else tot_col)
        return AccountSnapshot(
            available_collateral=avail_col,
            total_collateral=tot_col,
            utilized_collateral=util_col,
            holdings=holdings,
            timestamp=time.time(),
            authenticated=self._authenticated,
            display_name=acc.display_name,
            client_id=acc.client_id,
            raw=getattr(acc, "raw", {}),
        )

    async def get_positions(self, *, held_only: bool = True) -> list[Holding]:
        rows = list(self._holdings.values())
        if held_only:
            rows = [h for h in rows if h.total_quantity > 0]
        return rows

    async def get_free_quantity(self, symbol: str, *, use_cache: bool = False) -> float:
        h = self._holdings.get(symbol.strip().upper())
        return h.free_quantity if h else 0.0

    async def get_orders(self, symbol: str | None = None) -> list[Order]:
        if symbol:
            want = symbol.strip().upper()
            return [o for o in self._orders if o.symbol.upper() == want]
        return list(self._orders)

    async def get_security(self, symbol: str, *, use_cache: bool = False) -> Security:
        symbol = symbol.strip().upper()
        if symbol in self._securities:
            return self._securities[symbol]
        return Security(
            symbol=symbol,
            id=100,
            exchange_security_id=100,
            isin="NPE100",
            tick_size=0.1,
            board_lot=1,
            max_quantity=100000,
            dpr_low=100.0,
            dpr_high=10000.0,
            name=f"Paper {symbol}",
        )

    async def get_price_band(self, symbol: str, *, use_cache: bool = False) -> PriceBand:
        return PriceBand(ltp=1000.0, low=900.0, high=1100.0, percent=10.0, tick_size=0.1)

    async def get_ltp(self, symbol: str) -> float:
        return 1000.0

    async def after_market_order(
        self,
        side: Side | str,
        symbol: str,
        quantity: int,
        price: float,
        *,
        dry_run: bool = False,
    ) -> OrderResult:
        """Simulated Paper Broker After Market Order execution."""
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
        parsed_side = Side.parse(side)
        is_amo = str(order_mode).upper() == "AMO"
        if dry_run:
            return OrderResult(
                submitted=False,
                side=parsed_side,
                symbol=symbol,
                quantity=quantity,
                price=price,
                dry_run=True,
                message="Paper dry-run OK",
                order_mode="AMO" if is_amo else "NORMAL",
            )
        self._order_counter += 1
        exchange_order_id = f"PAPER-AMO-{self._order_counter}" if is_amo else f"PAPER-{self._order_counter}"
        status_str = "AMO_SUBMITTED" if is_amo else "OPEN"
        order = Order(
            exchange_order_id=exchange_order_id,
            symbol=symbol,
            side=parsed_side,
            quantity=float(quantity),
            price=price,
            traded_quantity=0.0,
            remaining_quantity=float(quantity),
            status=status_str,
            order_mode="AMO" if is_amo else "NORMAL",
        )
        self._orders.append(order)
        msg = "Paper AMO order submitted" if is_amo else "Paper order accepted"
        return OrderResult(
            submitted=True,
            side=parsed_side,
            symbol=symbol,
            quantity=quantity,
            price=price,
            message=msg,
            exchange_order_id=exchange_order_id,
            order_mode="AMO" if is_amo else "NORMAL",
        )

    async def cancel_order(self, exchange_order_id: str) -> bool:
        import dataclasses
        found = False
        new_orders = []
        for o in self._orders:
            if o.exchange_order_id == exchange_order_id:
                new_orders.append(dataclasses.replace(o, status="CANCELLED"))
                found = True
            else:
                new_orders.append(o)
        self._orders = new_orders
        return found

    async def reconcile(self) -> ReconciliationResult:
        return ReconciliationResult(
            account=self._account,
            orders=self._orders,
            open_orders=[o for o in self._orders if o.is_open],
            holdings=list(self._holdings.values()),
            discrepancies=[],
        )

    async def close(self) -> None:
        pass
