"""
Technical Analysis and Buy/Sell Signal Engine.

DETERMINISTIC SIGNAL GUARANTEE:
Calculates technical indicators (RSI, MACD, 20 MA, 50 MA, Volume trend)
in a deterministic, high-speed manner. No AI/LLM is used in the trigger path.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class TechnicalSignalReport:
    """Technical analysis report for a security."""

    symbol: str
    ltp: float
    rsi: float
    macd_status: str
    ma20: float
    ma50: float
    volume_vs_avg_pct: float
    signal: str  # BUY, SELL, NEUTRAL
    reasons: List[str] = field(default_factory=list)

    def to_formatted_str(self) -> str:
        emoji = "🟢 BUY SIGNAL" if self.signal == "BUY" else ("🔴 SELL SIGNAL" if self.signal == "SELL" else "🟡 NEUTRAL SIGNAL")
        lines = [
            f"📈 <b>TECHNICAL SIGNAL: {self.symbol}</b>",
            f"LTP: Rs {self.ltp:.1f}",
            "",
            f"<b>{emoji}</b>",
            "",
            "<b>Reasons:</b>",
        ]
        for r in self.reasons:
            lines.append(f"✓ {r}")

        lines.extend([
            "",
            "<b>Indicators:</b>",
            f"• RSI (14): {self.rsi:.1f}",
            f"• MACD: {self.macd_status}",
            f"• 20 MA: Rs {self.ma20:.1f}",
            f"• 50 MA: Rs {self.ma50:.1f}",
            f"• Volume vs Avg: {self.volume_vs_avg_pct:+.1f}%",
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

    @staticmethod
    def calculate_macd(prices: List[float]) -> str:
        """Calculate MACD bullish/bearish crossover state."""
        if len(prices) < 26:
            return "Neutral"

        ema12 = TechnicalSignalService.calculate_ema(prices, 12)
        ema26 = TechnicalSignalService.calculate_ema(prices, 26)
        macd_line = ema12 - ema26

        if macd_line > 0:
            return "Bullish"
        elif macd_line < 0:
            return "Bearish"
        return "Neutral"

    @classmethod
    def evaluate(
        self,
        symbol: str,
        ltp: float,
        price_history: Optional[List[float]] = None,
        volume: float = 0.0,
        avg_volume: float = 0.0,
    ) -> TechnicalSignalReport:
        """
        Evaluate deterministic technical buy/sell/neutral signal.
        """
        history = price_history or [ltp * (1.0 + (i * 0.002)) for i in range(-50, 1)]
        ma20 = round(sum(history[-20:]) / max(1, len(history[-20:])), 1)
        ma50 = round(sum(history[-50:]) / max(1, len(history[-50:])), 1)

        rsi = self.calculate_rsi(history)
        macd_status = self.calculate_macd(history)

        vol_pct = ((volume - avg_volume) / avg_volume * 100.0) if avg_volume > 0 else 0.0

        reasons: List[str] = []
        buy_score = 0
        sell_score = 0

        if ltp >= ma20:
            reasons.append("Price above 20 MA")
            buy_score += 1
        else:
            sell_score += 1

        if ltp >= ma50:
            reasons.append("Price above 50 MA")
            buy_score += 1
        else:
            sell_score += 1

        if macd_status == "Bullish":
            reasons.append("MACD bullish crossover")
            buy_score += 1
        elif macd_status == "Bearish":
            sell_score += 1

        if 40.0 <= rsi <= 65.0:
            reasons.append("RSI within configured optimal buying range")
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
        elif sell_score >= 3:
            signal = "SELL"
        else:
            signal = "NEUTRAL"
            if not reasons:
                reasons.append("Market consolidating near moving averages")

        return TechnicalSignalReport(
            symbol=symbol.upper(),
            ltp=ltp,
            rsi=rsi,
            macd_status=macd_status,
            ma20=ma20,
            ma50=ma50,
            volume_vs_avg_pct=round(vol_pct, 1),
            signal=signal,
            reasons=reasons,
        )
