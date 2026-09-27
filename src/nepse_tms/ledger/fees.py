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
    def as_dict(self) -> dict[str, float]:
        return {
            "broker_commission": self.broker_commission,
            "sebon_fee": self.sebon_fee,
            "dp_charge": self.dp_charge,
            "total": self.total,
        }


class NepseFeeSchedule(FeeSchedule):
    """
    Standard NEPSE broker fee schedule.

    Default rates (configurable):
    - Broker commission: 0.36% of turnover (typical for secondary market)
    - SEBON fee: 0.015% of turnover
    - DP charge: Rs 25 per SELL transaction (flat)

    All rates are configurable at construction time.
    """

    def __init__(
        self,
        broker_commission_pct: float = 0.36,
        sebon_fee_pct: float = 0.015,
        dp_charge: float = 25.0,
    ) -> None:
        self.broker_commission_pct = broker_commission_pct
        self.sebon_fee_pct = sebon_fee_pct
        self.dp_charge = dp_charge

    def compute(self, quantity: int, price: float, turnover: float) -> FeeBreakdown:
        broker = round(turnover * self.broker_commission_pct / 100.0, 2)
        sebon = round(turnover * self.sebon_fee_pct / 100.0, 2)
        total = round(broker + sebon + self.dp_charge, 2)
        return FeeBreakdown(
            broker_commission=broker,
            sebon_fee=sebon,
            dp_charge=self.dp_charge,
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
