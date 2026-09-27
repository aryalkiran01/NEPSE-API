"""
Technical Analysis and Buy/Sell Signal Engine.

DETERMINISTIC SIGNAL GUARANTEE:
Calculates technical indicators (RSI, MACD, 20 MA, 50 MA, Volume trend, Price trend)
in a deterministic, high-speed manner. No AI/LLM is used in the trigger path.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from nepse_tms.market.price_cache import PriceCache

logger = logging.getLogger("nepse_tms.analysis.signals")


@dataclass
class TechnicalSignalReport:
    """Deterministic technical analysis report for a security."""

    symbol: str
    ltp: float
    rsi: float
    macd_status: str
    ma20: float
    ma50: float
    volume_vs_avg_pct: float
    signal: str  # BUY, SELL, NEUTRAL, INSUFFICIENT_DATA, MARKET_DATA_STALE
    macd_line: float = 0.0
    macd_signal: float = 0.0
    macd_hist: float = 0.0
    price_trend: str = "UNKNOWN"
    volume: float = 0.0
    avg_volume: float = 0.0
    reasons: List[str] = field(default_factory=list)
    is_stale: bool = False
    data_freshness_ms: float = 0.0
    confidence_pct: float = 0.0
    timestamp_ns: int = field(default_factory=time.perf_counter_ns)
    disclaimer: str = (
        "Technical signals are deterministic informational calculations and NOT guaranteed financial advice or trade predictions."
    )

    def to_formatted_str(self) -> str:
        if self.signal == "BUY":
            emoji = "🟢 BUY SIGNAL"
        elif self.signal == "SELL":
            emoji = "🔴 SELL SIGNAL"
        elif self.signal == "MARKET_DATA_STALE":
            emoji = "⚠️ MARKET DATA STALE"
        elif self.signal == "INSUFFICIENT_DATA":
            emoji = "⚠️ INSUFFICIENT DATA"
        else:
            emoji = "🟡 NEUTRAL SIGNAL"

        lines = [
            f"📈 <b>TECHNICAL SIGNAL: {self.symbol}</b>",
            f"LTP: Rs {self.ltp:.1f}",
            "",
            f"<b>{emoji}</b> (Confidence: {self.confidence_pct:.1f}%)",
            f"Data Freshness: {self.data_freshness_ms:.1f}ms {'(STALE)' if self.is_stale else '(FRESH)'}",
            "",
            "<b>Reasons:</b>",
        ]
        for r in self.reasons:
            lines.append(f"✓ {r}")

        lines.extend([
            "",
            "<b>Indicators:</b>",
            f"• RSI (14): {self.rsi:.1f}",
            f"• MACD: {self.macd_status} (Line: {self.macd_line:+.2f}, Signal: {self.macd_signal:+.2f})",
            f"• 20 MA: Rs {self.ma20:.1f}",
            f"• 50 MA: Rs {self.ma50:.1f}",
            f"• Price Trend: {self.price_trend}",
            f"• Volume vs Avg: {self.volume_vs_avg_pct:+.1f}%",
            "",
            f"<i>{self.disclaimer}</i>",
        ])
        return "\n".join(lines)


class TechnicalSignalService:
    """
    Independent Technical Signal Engine computing RSI, MACD, and Moving Averages.
    """

    @staticmethod
    def calculate_rsi(prices: List[float], period: int = 14) -> float:
        """Calculate Relative Strength Index (RSI)."""
        if len(prices) < period + 1:
            return 50.0  # Default neutral RSI if insufficient data

        gains: List[float] = []
        losses: List[float] = []

        for i in range(1, len(prices)):
            diff = prices[i] - prices[i - 1]
            if diff >= 0:
                gains.append(diff)
                losses.append(0.0)
            else:
                gains.append(0.0)
                losses.append(abs(diff))

        recent_gains = gains[-period:]
        recent_losses = losses[-period:]

        avg_gain = sum(recent_gains) / period
        avg_loss = sum(recent_losses) / period

        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return round(100.0 - (100.0 / (1.0 + rs)), 1)

    @staticmethod
    def calculate_ema(prices: List[float], period: int) -> float:
        """Calculate Exponential Moving Average (EMA)."""
        if not prices:
            return 0.0
        if len(prices) < period:
            return sum(prices) / len(prices)

        multiplier = 2.0 / (period + 1.0)
        ema = sum(prices[:period]) / period
        for p in prices[period:]:
            ema = (p - ema) * multiplier + ema
        return round(ema, 2)

    @classmethod
    def calculate_macd_full(cls, prices: List[float]) -> tuple[float, float, float, str]:
        """
        Calculate full MACD: (macd_line, signal_line, histogram, status_str).
        """
        if len(prices) < 26:
            return (0.0, 0.0, 0.0, "Neutral")

        ema12 = cls.calculate_ema(prices, 12)
        ema26 = cls.calculate_ema(prices, 26)
        macd_line = ema12 - ema26

        macd_series: List[float] = []
        for i in range(26, len(prices) + 1):
            sub_p = prices[:i]
            e12 = cls.calculate_ema(sub_p, 12)
            e26 = cls.calculate_ema(sub_p, 26)
            macd_series.append(e12 - e26)

        signal_line = cls.calculate_ema(macd_series, 9) if macd_series else 0.0
        histogram = macd_line - signal_line

        if macd_line > signal_line:
            status = "Bullish"
        elif macd_line < signal_line:
            status = "Bearish"
        else:
            status = "Neutral"

        return (round(macd_line, 2), round(signal_line, 2), round(histogram, 2), status)

    @classmethod
    def calculate_macd(cls, prices: List[float]) -> str:
        """Calculate MACD state string for backwards compatibility."""
        _, _, _, status = cls.calculate_macd_full(prices)
        return status

    @classmethod
    def evaluate(
        cls,
        symbol: str,
        ltp: float,
        price_history: Optional[List[float]] = None,
        volume: float = 0.0,
        avg_volume: float = 0.0,
        is_stale: bool = False,
        data_freshness_ms: float = 0.0,
    ) -> TechnicalSignalReport:
        """
        Evaluate deterministic technical buy/sell/neutral signal.
        """
        if is_stale:
            return TechnicalSignalReport(
                symbol=symbol.upper(),
                ltp=ltp,
                rsi=50.0,
                macd_status="Unknown",
                ma20=ltp,
                ma50=ltp,
                volume_vs_avg_pct=0.0,
                signal="MARKET_DATA_STALE",
                price_trend="UNKNOWN",
                volume=volume,
                avg_volume=avg_volume,
                reasons=["Market data feed is stale; signal calculation blocked for safety"],
                is_stale=True,
                data_freshness_ms=data_freshness_ms,
                confidence_pct=0.0,
            )

        history = price_history or []
        if len(history) < 5:
            return TechnicalSignalReport(
                symbol=symbol.upper(),
                ltp=ltp,
                rsi=50.0,
                macd_status="Insufficient Data",
                ma20=ltp,
                ma50=ltp,
                volume_vs_avg_pct=0.0,
                signal="INSUFFICIENT_DATA",
                price_trend="UNKNOWN",
                volume=volume,
                avg_volume=avg_volume,
                reasons=["Insufficient price history for technical analysis (minimum 5 ticks required)"],
                is_stale=False,
                data_freshness_ms=data_freshness_ms,
                confidence_pct=0.0,
            )

        ma20 = round(sum(history[-20:]) / max(1, len(history[-20:])), 1)
        ma50 = round(sum(history[-50:]) / max(1, len(history[-50:])), 1)

        rsi = cls.calculate_rsi(history)
        macd_line, macd_signal, macd_hist, macd_status = cls.calculate_macd_full(history)

        vol_pct = ((volume - avg_volume) / avg_volume * 100.0) if avg_volume > 0 else 0.0

        if ltp > ma20 and ma20 > ma50:
            price_trend = "BULLISH"
        elif ltp < ma20 and ma20 < ma50:
            price_trend = "BEARISH"
        else:
            price_trend = "SIDEWAYS"

        reasons: List[str] = []
        buy_score = 0
        sell_score = 0
        max_possible_score = 5

        if ltp >= ma20:
            reasons.append("Price above 20 MA")
            buy_score += 1
        else:
            reasons.append("Price below 20 MA")
            sell_score += 1

        if ltp >= ma50:
            reasons.append("Price above 50 MA")
            buy_score += 1
        else:
            reasons.append("Price below 50 MA")
            sell_score += 1

        if macd_status == "Bullish":
            reasons.append("MACD bullish crossover")
            buy_score += 1
        elif macd_status == "Bearish":
            reasons.append("MACD bearish crossover")
            sell_score += 1

        if 40.0 <= rsi <= 65.0:
            reasons.append("RSI within optimal buying range (40-65)")
            buy_score += 1
        elif rsi > 70.0:
            reasons.append("RSI overbought (> 70)")
            sell_score += 1
        elif rsi < 30.0:
            reasons.append("RSI oversold (< 30)")
            buy_score += 1

        if vol_pct > 10.0:
            reasons.append(f"Volume increasing ({vol_pct:+.1f}% vs avg)")
            buy_score += 1

        if buy_score >= 3:
            signal = "BUY"
            confidence = round((buy_score / max_possible_score) * 100.0, 1)
        elif sell_score >= 3:
            signal = "SELL"
            confidence = round((sell_score / max_possible_score) * 100.0, 1)
        else:
            signal = "NEUTRAL"
            confidence = round(max(buy_score, sell_score) / max_possible_score * 100.0, 1)

        return TechnicalSignalReport(
            symbol=symbol.upper(),
            ltp=ltp,
            rsi=rsi,
            macd_status=macd_status,
            macd_line=macd_line,
            macd_signal=macd_signal,
            macd_hist=macd_hist,
            ma20=ma20,
            ma50=ma50,
            price_trend=price_trend,
            volume=volume,
            avg_volume=avg_volume,
            volume_vs_avg_pct=round(vol_pct, 1),
            signal=signal,
            reasons=reasons,
            is_stale=is_stale,
            data_freshness_ms=round(data_freshness_ms, 2),
            confidence_pct=confidence,
        )

    @classmethod
    def evaluate_from_cache(
        cls,
        symbol: str,
        price_cache: PriceCache,
        min_history: int = 5,
        max_age_ms: float = 5000.0,
    ) -> TechnicalSignalReport:
        """
        Evaluate technical signals cleanly from a PriceCache instance.
        """
        symbol = symbol.strip().upper()
        scrip = price_cache.get_scrip_details(symbol, max_age_ms=max_age_ms)

        if scrip.get("status") == "NOT_FOUND":
            return TechnicalSignalReport(
                symbol=symbol,
                ltp=0.0,
                rsi=50.0,
                macd_status="Not Found",
                ma20=0.0,
                ma50=0.0,
                volume_vs_avg_pct=0.0,
                signal="INSUFFICIENT_DATA",
                reasons=[f"Security {symbol} not found in price cache"],
                is_stale=True,
                data_freshness_ms=0.0,
                confidence_pct=0.0,
            )

        if scrip.get("is_stale"):
            return TechnicalSignalReport(
                symbol=symbol,
                ltp=scrip.get("ltp", 0.0),
                rsi=50.0,
                macd_status="Stale",
                ma20=scrip.get("ltp", 0.0),
                ma50=scrip.get("ltp", 0.0),
                volume_vs_avg_pct=0.0,
                signal="MARKET_DATA_STALE",
                reasons=["Market data feed is stale; signal calculation blocked for safety"],
                is_stale=True,
                data_freshness_ms=scrip.get("age_ms", 0.0),
                confidence_pct=0.0,
            )

        raw_history = price_cache.get_history(symbol, count=100)
        prices = [p.price for p in raw_history]

        return cls.evaluate(
            symbol=symbol,
            ltp=scrip.get("ltp", 0.0),
            price_history=prices,
            volume=scrip.get("volume", 0.0),
            avg_volume=0.0,
            is_stale=False,
            data_freshness_ms=scrip.get("age_ms", 0.0),
        )
