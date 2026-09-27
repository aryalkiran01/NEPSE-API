"""
Configurable Fee Schedules for NEPSE Trading.

Fees are computed per-fill so partial fills accumulate costs correctly.
The schedule is injected into the TradeLedger, making it easy to swap
for testing (zero-fee) or different broker fee structures.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class FeeSchedule(ABC):
    """Abstract fee calculator interface."""

    @abstractmethod
    def compute(self, quantity: int, price: float, turnover: float) -> "FeeBreakdown":
        """
        Compute all fees for a single fill.

        Args:
            quantity: Number of shares in this fill.
            price: Fill price per share.
            turnover: quantity × price (gross trade value).

        Returns:
            FeeBreakdown with each component and total.
        """


@dataclass(frozen=True)
class FeeBreakdown:
    """Itemised fee components for a single fill."""

    broker_commission: float
    sebon_fee: float
    dp_charge: float
    total: float

    @property
    def brokerage(self) -> float:
        return self.broker_commission

    @property
    def sebon(self) -> float:
        return self.sebon_fee

    @property
    def dp(self) -> float:
        return self.dp_charge

    @property
    def as_dict(self) -> dict[str, float]:
        return {
            "broker_commission": self.broker_commission,
            "brokerage": self.broker_commission,
            "sebon_fee": self.sebon_fee,
            "dp_charge": self.dp_charge,
            "total": self.total,
        }


class NepseFeeSchedule(FeeSchedule):
    """
    Standard NEPSE broker fee schedule with support for tiered commission slabs.

    Default NEPSE tiered commission rates:
    - turnover <= 50,000: 0.40%
    - 50,001 to 500,000: 0.37%
    - 500,001 to 2,000,000: 0.34%
    - 2,000,001 to 10,000,000: 0.30%
    - > 10,000,000: 0.27%

    If `broker_commission_pct` is provided, uses that flat percentage rate.
    - SEBON fee: 0.015% of turnover
    - DP charge: Rs 25.0 per transaction
    """

    def __init__(
        self,
        broker_commission_pct: float | None = None,
        sebon_fee_pct: float = 0.015,
        dp_charge: float = 25.0,
        dp_fee: float | None = None,
        currency: str = "NPR",
    ) -> None:
        self.broker_commission_pct = broker_commission_pct
        self.sebon_fee_pct = sebon_fee_pct
        self.dp_charge = dp_fee if dp_fee is not None else dp_charge
        self.currency = currency

    def _get_broker_rate(self, turnover: float) -> float:
        if self.broker_commission_pct is not None:
            return self.broker_commission_pct

        if turnover <= 50_000:
            return 0.36
        elif turnover <= 500_000:
            return 0.37
        elif turnover <= 2_000_000:
            return 0.34
        elif turnover <= 10_000_000:
            return 0.30
        else:
            return 0.27

    def compute(self, quantity: int, price: float, turnover: float) -> FeeBreakdown:
        rate = self._get_broker_rate(turnover)
        broker = round(turnover * rate / 100.0, 2)
        sebon = round(turnover * self.sebon_fee_pct / 100.0, 2)
        dp = self.dp_charge if quantity > 0 else 0.0
        total = round(broker + sebon + dp, 2)
        return FeeBreakdown(
            broker_commission=broker,
            sebon_fee=sebon,
            dp_charge=dp,
            total=total,
        )


class ZeroFeeSchedule(FeeSchedule):
    """Zero-fee schedule for testing and paper trading."""

    def compute(self, quantity: int, price: float, turnover: float) -> FeeBreakdown:
        return FeeBreakdown(
            broker_commission=0.0,
            sebon_fee=0.0,
            dp_charge=0.0,
            total=0.0,
        )


class FlatFeeSchedule(NepseFeeSchedule):
    """Flat percentage rate broker fee schedule."""

    def __init__(
        self,
        broker_commission_pct: float = 0.40,
        sebon_fee_pct: float = 0.015,
        dp_fee: float = 25.0,
        dp_charge: float = 25.0,
        currency: str = "NPR",
    ) -> None:
        dp = dp_fee if dp_fee != 25.0 else dp_charge
        super().__init__(
            broker_commission_pct=broker_commission_pct,
            sebon_fee_pct=sebon_fee_pct,
            dp_charge=dp,
            currency=currency,
        )

