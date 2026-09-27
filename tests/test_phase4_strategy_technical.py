import pytest
import time
from nepse_tms.analysis.signals import TechnicalSignalService, TechnicalSignalReport
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.rumess_provider import RumessMarketDataProvider
from nepse_tms.models import Side
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg
from nepse_tms.strategy.enums import TargetType, TriggerType, StrategyState
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message

def test_rsi_calculation_deterministic():
    # Constant prices -> RSI 50.0 or neutral
    prices_flat = [100.0] * 20
    rsi_flat = TechnicalSignalService.calculate_rsi(prices_flat)
    assert rsi_flat == 50.0 or rsi_flat == 100.0

    # Strictly rising prices -> RSI 100.0
    prices_up = [100.0 + i for i in range(20)]
    assert TechnicalSignalService.calculate_rsi(prices_up) == 100.0

    # Strictly falling prices -> RSI 0.0
    prices_down = [100.0 - i for i in range(20)]
    assert TechnicalSignalService.calculate_rsi(prices_down) == 0.0

    # Insufficient data (< 15 prices)
    assert TechnicalSignalService.calculate_rsi([100.0, 101.0, 102.0]) == 50.0


def test_macd_calculation_full():
    prices = [100.0 + (i * 0.5) for i in range(40)]
    macd_line, signal_line, histogram, status = TechnicalSignalService.calculate_macd_full(prices)
    assert isinstance(macd_line, float)
    assert isinstance(signal_line, float)
    assert isinstance(histogram, float)
    assert status in ("Bullish", "Bearish", "Neutral")

    # Insufficient prices (< 26)
    m_line, s_line, hist, status_short = TechnicalSignalService.calculate_macd_full([100.0] * 10)
    assert status_short == "Neutral"


def test_moving_averages_and_trend():
    prices = [100.0 + i for i in range(60)] # Strongly uptrending
    report = TechnicalSignalService.evaluate(
        symbol="NABL",
        ltp=160.0,
        price_history=prices,
        volume=1000.0,
        avg_volume=500.0,
    )
    assert report.ma20 < report.ltp
    assert report.ma50 < report.ma20
    assert report.price_trend == "BULLISH"
    assert report.volume_vs_avg_pct == 100.0
    assert report.signal == "BUY"


def test_signals_buy_sell_neutral_insufficient_stale():
    # Insufficient history
    report_insufficient = TechnicalSignalService.evaluate(
        symbol="NABL",
        ltp=100.0,
        price_history=[100.0, 101.0],
    )
    assert report_insufficient.signal == "INSUFFICIENT_DATA"

    # Stale data
    report_stale = TechnicalSignalService.evaluate(
        symbol="NABL",
        ltp=100.0,
        price_history=[100.0] * 30,
        is_stale=True,
        data_freshness_ms=6000.0,
    )
    assert report_stale.signal == "MARKET_DATA_STALE"
    assert report_stale.is_stale is True

    # Deterministic calculation reproducibility
    history = [100.0 + (i % 5) for i in range(50)]
    report1 = TechnicalSignalService.evaluate("NABL", 104.0, price_history=history)
    report2 = TechnicalSignalService.evaluate("NABL", 104.0, price_history=history)
    assert report1.signal == report2.signal
    assert report1.rsi == report2.rsi
    assert report1.confidence_pct == report2.confidence_pct


def test_strategy_technical_condition_integration():
    engine = StrategyEngine()
    
    # Strategy that requires "BUY" technical signal in addition to price target
    leg = TriggerLeg(
        trigger_type=TriggerType.TAKE_PROFIT,
        target_type=TargetType.EXACT_PRICE,
        side=Side.SELL,
        quantity=100,
        target_value=500.0,
        requires_technical_signal="BUY",
    )
    config = StrategyConfig(
        symbol="NABL",
        entry_price=450.0,
        total_quantity=100,
        legs=[leg],
    )
    engine.register_strategy(config)

    evt = PriceEvent(symbol="NABL", price=510.0, timestamp_ns=time.perf_counter_ns())

    # Case 1: Technical signal is NEUTRAL -> trigger fails despite price > 500
    intents = engine.on_price_event(evt, technical_signal="NEUTRAL")
    assert len(intents) == 0

    # Case 2: Technical signal is BUY -> trigger succeeds
    intents_buy = engine.on_price_event(evt, technical_signal="BUY")
    assert len(intents_buy) == 1
    assert intents_buy[0].symbol == "NABL"
    assert intents_buy[0].side == Side.SELL


@pytest.mark.anyio
async def test_telegram_signal_retrieval():
    provider = RumessMarketDataProvider()
    bot = TelegramControlBot(market_provider=provider)

    t0 = time.time_ns()
    # Add 20 ticks for AHPC to populate cache history
    for i in range(20):
        provider.cache.update(PriceEvent(
            symbol="AHPC", price=300.0 + i, volume=1000.0, timestamp_ns=t0 + i * 1_000_000
        ))

    cmd = parse_telegram_message("/signals AHPC", "123", "user_1")
    assert cmd is not None

    response = await bot.process_command(cmd)
    assert "TECHNICAL SIGNAL: AHPC" in response
    assert "AHPC" in response
    assert "RSI" in response
    assert "MACD" in response
