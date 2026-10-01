"""
Developer-safe Live Market Data Diagnostic Utility.
Usage: python -m nepse_tms.market.live_diagnostic
"""

from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime
from pathlib import Path

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from nepse_tms.market.price_cache import PriceCache
from nepse_tms.market.rumess_provider import RumessMarketDataProvider


async def run_live_diagnostic() -> None:
    print("==================================================")
    print("      NEPSE LIVE MARKET DATA DIAGNOSTIC           ")
    print("==================================================")

    cache = PriceCache()
    provider = RumessMarketDataProvider(cache=cache)

    start_ns = time.perf_counter_ns()
    try:
        await provider.poll_once()
    except Exception as exc:
        print(f"Error polling live market: {exc}")
        return

    latency_ms = (time.perf_counter_ns() - start_ns) / 1e6
    summary = await provider.get_market_summary()
    prices = cache.all_prices()
    symbols = cache.get_all_symbols()

    now_iso = datetime.now().isoformat()
    market_status = summary.get("market_status", "UNKNOWN")
    idx_name = summary.get("index_name", "NEPSE Index")
    idx_val = summary.get("index_value", 0.0)
    idx_chg = summary.get("change", 0.0)
    idx_pct = summary.get("pct_change", 0.0)
    turnover = summary.get("turnover", 0.0)
    volume = summary.get("volume", 0)
    last_obs_time = summary.get("last_updated_time") or "N/A"

    print(f"Current Local Timestamp: {now_iso}")
    print(f"Live Provider:           {provider.__class__.__name__}")
    print(f"Market Status:           {market_status}")
    print(f"Provider Query Latency:  {latency_ms:.2f} ms")
    print(f"Total Live Symbols:      {len(prices)}")
    print(f"Index:                   {idx_name} {idx_val:.2f} ({idx_chg:+.2f} / {idx_pct:+.2f}%)")
    print(f"Total Market Turnover:   Rs. {turnover:,.2f} (Rs. {turnover / 1e7:.2f} Crore)")
    print(f"Total Market Volume:     {volume:,} shares")
    print(f"Latest Exchange Time:    {last_obs_time}")
    print("--------------------------------------------------")

    obs_timestamps = [
        str(e.observation_timestamp) for e in prices.values() if e.observation_timestamp
    ]
    if obs_timestamps:
        sorted_obs = sorted(obs_timestamps)
        print(f"Oldest Live Observation: {sorted_obs[0]}")
        print(f"Newest Live Observation: {sorted_obs[-1]}")
    else:
        print("Oldest Live Observation: N/A")
        print("Newest Live Observation: N/A")

    stale_count = sum(1 for e in prices.values() if e.is_stale(cache.default_max_age_ms))
    print(f"Stale Symbol Count:      {stale_count} / {len(prices)}")
    print("--------------------------------------------------")

    # Sample 5 representative symbols
    sample_syms = ["PCIL", "NABIL", "GCIL", "AHPC", "HDL"]
    existing_samples = [s for s in sample_syms if s in prices]
    if len(existing_samples) < 5:
        existing_samples += [s for s in symbols if s not in existing_samples][: 5 - len(existing_samples)]

    print("Sample Securities:")
    for sym in existing_samples:
        evt = prices.get(sym)
        if evt:
            prev = cache.get_previous_close(sym)
            prev_str = f"Rs. {prev:.2f}" if prev else "N/A"
            chg_sign = "+" if (evt.pct_change or 0) >= 0 else ""
            print(
                f"  * {sym:6s} | LTP: Rs. {evt.price:7.2f} ({chg_sign}{evt.pct_change:5.2f}%) | "
                f"PrevClose: {prev_str:10s} | Vol: {int(evt.volume or 0):7d} | Time: {evt.observation_timestamp or 'N/A'}"
            )

    print("--------------------------------------------------")
    # Specific PCIL verification
    pcil_evt = prices.get("PCIL")
    if pcil_evt:
        prev_pcil = cache.get_previous_close("PCIL")
        print(f"PCIL Live LTP:        Rs. {pcil_evt.price:.2f}")
        print(f"PCIL Previous Close:  Rs. {prev_pcil:.2f}" if prev_pcil else "PCIL Previous Close:  N/A")
        print(f"PCIL Open / High / Low: Rs. {pcil_evt.open_price} / {pcil_evt.high_price} / {pcil_evt.low_price}")
        print(f"PCIL Volume / Turnover: {int(pcil_evt.volume or 0):,} / Rs. {pcil_evt.turnover:,.2f}")
    else:
        print("PCIL not present in current live snapshot.")

    print("==================================================")


def main() -> None:
    asyncio.run(run_live_diagnostic())


if __name__ == "__main__":
    main()
