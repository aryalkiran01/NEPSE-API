"""
Hot Stock Scanner computing Top 10 Hot Buy and Top 10 Hot Sell stocks.

INFORMATIONAL ONLY:
This scanner performs pure read-only technical analysis over cached market data.
It contains NO trading logic and NEVER submits orders or interacts with execution engines.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from nepse_tms.analysis.signals import TechnicalSignalReport, TechnicalSignalService
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.session import get_nepse_market_status

logger = logging.getLogger("nepse_tms.analysis.scanner")


@dataclass
class HotStockItem:
    """Scored security item for Hot Buy / Hot Sell ranking."""

    symbol: str
    ltp: float
    score: float  # 0 to 100
    rsi: Optional[float]
    rsi_direction: str  # "↑", "↓", or ""
    macd_status: str
    price_trend: str
    volume_vs_avg_pct: Optional[float]
    pct_change: float


class HotStockScanner:
    """
    Scans cached securities and ranks Top 10 Hot Buy and Top 10 Hot Sell stocks.
    Requires complete, fresh, and valid historical data.
    """

    @classmethod
    def calculate_buy_score(cls, report: TechnicalSignalReport, history_prices: List[float]) -> float:
        """Calculate transparent 0-100 Buy Score."""
        score = 0.0

        # 1. MACD (Up to 25 pts)
        if report.macd_status == "Bullish":
            score += 15.0
            if report.macd_hist > 0:
                score += 10.0
        elif report.macd_status == "Neutral":
            score += 5.0

        # 2. Moving Averages & Trend (Up to 25 pts)
        if report.ma20 is not None:
            if report.ltp >= report.ma20:
                score += 15.0
            if report.ma50 is not None and report.ma20 >= report.ma50:
                score += 10.0
            elif report.ma50 is None and report.ltp > report.ma20 * 1.01:
                score += 10.0

        # 3. RSI (Up to 25 pts)
        if report.rsi is not None:
            if 40.0 <= report.rsi <= 65.0:
                score += 25.0
            elif report.rsi < 30.0:
                score += 20.0
            elif 30.0 <= report.rsi < 40.0:
                score += 15.0
            elif 65.0 < report.rsi <= 70.0:
                score += 10.0

        # 4. Volume & Momentum (Up to 25 pts)
        if report.volume_vs_avg_pct is not None and report.volume_vs_avg_pct > 0:
            score += 15.0
            if report.volume_vs_avg_pct > 20.0:
                score += 5.0
        if history_prices and len(history_prices) >= 2:
            if history_prices[-1] > history_prices[-2]:
                score += 5.0

        return round(min(100.0, max(0.0, score)), 1)

    @classmethod
    def calculate_sell_score(cls, report: TechnicalSignalReport, history_prices: List[float]) -> float:
        """Calculate transparent 0-100 Sell Score."""
        score = 0.0

        # 1. MACD (Up to 25 pts)
        if report.macd_status == "Bearish":
            score += 15.0
            if report.macd_hist < 0:
                score += 10.0
        elif report.macd_status == "Neutral":
            score += 5.0

        # 2. Moving Averages & Trend (Up to 25 pts)
        if report.ma20 is not None:
            if report.ltp <= report.ma20:
                score += 15.0
            if report.ma50 is not None and report.ma20 <= report.ma50:
                score += 10.0
            elif report.ma50 is None and report.ltp < report.ma20 * 0.99:
                score += 10.0

        # 3. RSI (Up to 25 pts)
        if report.rsi is not None:
            if report.rsi >= 70.0:
                score += 25.0
            elif 65.0 <= report.rsi < 70.0:
                score += 20.0
            elif 30.0 < report.rsi <= 40.0:
                score += 15.0
            elif report.rsi <= 30.0:
                score += 10.0

        # 4. Volume & Momentum (Up to 25 pts)
        if report.volume_vs_avg_pct is not None and report.volume_vs_avg_pct > 0:
            score += 15.0
            if report.volume_vs_avg_pct > 20.0:
                score += 5.0
        if history_prices and len(history_prices) >= 2:
            if history_prices[-1] < history_prices[-2]:
                score += 5.0

        return round(min(100.0, max(0.0, score)), 1)

    @classmethod
    def scan(cls, price_cache: PriceCache, limit: int = 10) -> Dict[str, Any]:
        """
        Scan all cached securities and return Top 10 Hot Buy and Top 10 Hot Sell lists.
        Strictly excludes securities with stale data or insufficient history.
        """
        all_prices = price_cache.all_prices()
        session_info = get_nepse_market_status()
        is_market_open = session_info["is_open"]

        buy_items: List[HotStockItem] = []
        sell_items: List[HotStockItem] = []

        total_scanned = len(all_prices)
        valid_scanned = 0

        for symbol, event in all_prices.items():
            # Exclude stale entries
            if event.is_stale(price_cache.default_max_age_ms):
                continue

            diagnostics = price_cache.get_observation_diagnostics(symbol)
            if diagnostics["unique_observation_count"] < 20:
                continue

            history_events = price_cache.get_history(symbol, count=100)
            if len(history_events) < 20:
                continue

            prices = [e.price for e in history_events]
            volumes = [e.volume for e in history_events if e.volume is not None]

            report = TechnicalSignalService.evaluate(
                symbol=symbol,
                ltp=event.price,
                price_history=prices,
                volume_history=volumes,
                volume=event.volume or 0.0,
                is_stale=False,
            )

            # Strict Eligibility Rule: Require valid RSI, MA20, MA50, MACD, and Volume vs Avg
            if (
                report.rsi is None
                or report.ma20 is None
                or report.ma50 is None
                or report.macd_status in ("Insufficient Data", "Market Data Stale", "Unknown", "Not Found")
                or report.volume_vs_avg_pct is None
            ):
                continue


            valid_scanned += 1

            # Determine RSI direction arrow
            if len(prices) >= 2:
                prev_rsi = TechnicalSignalService.calculate_rsi(prices[:-1], period=14)
                if prev_rsi is not None and report.rsi > prev_rsi:
                    rsi_arrow = "↑"
                elif prev_rsi is not None and report.rsi < prev_rsi:
                    rsi_arrow = "↓"
                else:
                    rsi_arrow = ""
            else:
                rsi_arrow = ""

            buy_score = cls.calculate_buy_score(report, prices)
            sell_score = cls.calculate_sell_score(report, prices)

            if buy_score >= 50.0 and buy_score >= sell_score:
                buy_items.append(
                    HotStockItem(
                        symbol=symbol.upper(),
                        ltp=event.price,
                        score=buy_score,
                        rsi=report.rsi,
                        rsi_direction=rsi_arrow,
                        macd_status=report.macd_status,
                        price_trend=report.price_trend,
                        volume_vs_avg_pct=report.volume_vs_avg_pct,
                        pct_change=event.pct_change or 0.0,
                    )
                )
            elif sell_score >= 50.0 and sell_score > buy_score:
                sell_items.append(
                    HotStockItem(
                        symbol=symbol.upper(),
                        ltp=event.price,
                        score=sell_score,
                        rsi=report.rsi,
                        rsi_direction=rsi_arrow,
                        macd_status=report.macd_status,
                        price_trend=report.price_trend,
                        volume_vs_avg_pct=report.volume_vs_avg_pct,
                        pct_change=event.pct_change or 0.0,
                    )
                )


        buy_items.sort(key=lambda x: x.score, reverse=True)
        sell_items.sort(key=lambda x: x.score, reverse=True)

        return {
            "buy_stocks": buy_items[:limit],
            "sell_stocks": sell_items[:limit],
            "total_scanned": total_scanned,
            "valid_scanned": valid_scanned,
            "is_market_open": is_market_open,
            "session_status": session_info["status"],
        }
