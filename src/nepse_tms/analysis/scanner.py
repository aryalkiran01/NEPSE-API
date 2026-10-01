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
    Analyzes genuine persistent historical data combined with current live market observations.
    Tolerates individual symbol errors gracefully without aborting the universe scan.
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
        Combines current live price with genuine historical technical indicators.
        Strictly excludes securities with insufficient history or failing indicators.
        """
        all_symbols = price_cache.get_all_symbols()
        session_info = get_nepse_market_status()
        is_market_open = session_info["is_open"]

        buy_items: List[HotStockItem] = []
        sell_items: List[HotStockItem] = []

        total_eligible_symbols = len(all_symbols)
        symbols_found_in_cache = 0
        symbols_missing_from_cache = 0
        symbols_with_valid_observations = 0
        failing_rsi_count = 0
        failing_ma20_count = 0
        failing_ma50_count = 0
        failing_macd_count = 0
        failing_volume_avg_count = 0
        all_indicators_valid_count = 0
        non_none_score_count = 0

        for symbol in all_symbols:
            try:
                history_events = price_cache.get_history(symbol, count=100)
                cached_event = price_cache.get(symbol)

                if not history_events and not cached_event:
                    symbols_missing_from_cache += 1
                    continue
                symbols_found_in_cache += 1

                # Extract base historical series
                prices = [e.price for e in history_events if e.price is not None and e.price > 0]
                volumes = [e.volume for e in history_events if e.volume is not None]

                current_ltp: Optional[float] = None
                current_vol: float = 0.0
                current_pct: float = 0.0
                is_stale: bool = False

                if cached_event and cached_event.price is not None and cached_event.price > 0:
                    current_ltp = cached_event.price
                    current_vol = cached_event.volume or 0.0
                    current_pct = cached_event.pct_change or 0.0
                    is_stale = cached_event.is_stale(price_cache.default_max_age_ms)
                elif history_events:
                    latest_e = history_events[-1]
                    current_ltp = latest_e.price
                    current_vol = latest_e.volume or 0.0
                    current_pct = latest_e.pct_change or 0.0

                if current_ltp is None or current_ltp <= 0:
                    continue

                # Merge live price into price series for indicator evaluation if it's a new observation
                if cached_event and cached_event.source != "NEPSE_HISTORICAL":
                    if not prices or prices[-1] != current_ltp:
                        if history_events and history_events[-1].source == "NEPSE_HISTORICAL":
                            prices = prices + [current_ltp]
                            if current_vol > 0:
                                volumes = volumes + [current_vol]

                if len(prices) >= 1:
                    symbols_with_valid_observations += 1

                n_p = len(prices)
                n_v = len(volumes)

                # Check individual indicator history requirements
                rsi_valid = (n_p >= 15)
                ma20_valid = (n_p >= 20)
                macd_valid = (n_p >= 26)
                ma50_valid = (n_p >= 50)
                vol_avg_valid = (n_v >= 20)

                if not rsi_valid:
                    failing_rsi_count += 1
                if not ma20_valid:
                    failing_ma20_count += 1
                if not macd_valid:
                    failing_macd_count += 1
                if not ma50_valid:
                    failing_ma50_count += 1
                if not vol_avg_valid:
                    failing_volume_avg_count += 1

                # Strict Eligibility Rule: Require valid RSI(14) >= 15, MA20 >= 20, MA50 >= 50, MACD >= 26, Vol Avg >= 20
                if not (rsi_valid and ma20_valid and macd_valid and ma50_valid and vol_avg_valid):
                    continue

                report = TechnicalSignalService.evaluate(
                    symbol=symbol,
                    ltp=current_ltp,
                    price_history=prices,
                    volume_history=volumes,
                    volume=current_vol,
                    is_stale=is_stale,
                )

                # Require valid non-None indicators across the board
                if (
                    report.rsi is None
                    or report.ma20 is None
                    or report.ma50 is None
                    or report.macd_status in ("Insufficient Data", "Market Data Stale", "Unknown", "Not Found")
                    or report.volume_vs_avg_pct is None
                ):
                    continue

                all_indicators_valid_count += 1
                non_none_score_count += 1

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

                item = HotStockItem(
                    symbol=symbol.upper(),
                    ltp=current_ltp,
                    score=buy_score,
                    rsi=report.rsi,
                    rsi_direction=rsi_arrow,
                    macd_status=report.macd_status,
                    price_trend=report.price_trend,
                    volume_vs_avg_pct=report.volume_vs_avg_pct,
                    pct_change=current_pct,
                )

                if buy_score >= 50.0 and buy_score >= sell_score:
                    buy_items.append(item)
                elif sell_score >= 50.0 and sell_score > buy_score:
                    item.score = sell_score
                    sell_items.append(item)
            except Exception as sym_exc:
                logger.warning("Error scanning symbol %s: %s", symbol, sym_exc)
                continue

        buy_items.sort(key=lambda x: x.score, reverse=True)
        sell_items.sort(key=lambda x: x.score, reverse=True)

        diagnostics = {
            "total_eligible_symbols": total_eligible_symbols,
            "symbols_found_in_cache": symbols_found_in_cache,
            "symbols_missing_from_cache": symbols_missing_from_cache,
            "symbols_with_valid_observations": symbols_with_valid_observations,
            "failing_rsi_count": failing_rsi_count,
            "failing_ma20_count": failing_ma20_count,
            "failing_ma50_count": failing_ma50_count,
            "failing_macd_count": failing_macd_count,
            "failing_volume_avg_count": failing_volume_avg_count,
            "all_indicators_valid_count": all_indicators_valid_count,
            "non_none_score_count": non_none_score_count,
            "buy_candidates_count": len(buy_items),
            "sell_candidates_count": len(sell_items),
        }

        logger.info("HotStockScanner diagnostics: %s", diagnostics)

        return {
            "buy_stocks": buy_items[:limit],
            "sell_stocks": sell_items[:limit],
            "total_scanned": total_eligible_symbols,
            "valid_scanned": all_indicators_valid_count,
            "is_market_open": is_market_open,
            "session_status": session_info["status"],
            "diagnostics": diagnostics,
        }
