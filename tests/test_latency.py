
import os
import time
import statistics

from nepse_tms import TmsClient


# ============================================================
# TMS 57 CONFIGURATION
# ============================================================

TMS_URL = os.environ.get("TMS_URL", "https://tms57.nepsetms.com.np")
USERNAME = os.environ.get("TMS_USERNAME", "")
PASSWORD = os.environ.get("TMS_PASSWORD", "")


SYMBOL = "NBF3"

# Number of measurements for lightweight read-only requests
RUNS = 10


# ============================================================
# TIMING HELPER
# ============================================================

def measure(name, function, runs=RUNS):
    times = []

    print("\n" + "-" * 70)
    print(name)
    print("-" * 70)

    for i in range(1, runs + 1):

        start = time.perf_counter()

        try:
            result = function()

            elapsed_ms = (time.perf_counter() - start) * 1000
            times.append(elapsed_ms)

            print(
                f"{i:02d}: "
                f"{elapsed_ms:8.2f} ms"
            )

        except Exception as e:
            elapsed_ms = (time.perf_counter() - start) * 1000

            print(
                f"{i:02d}: "
                f"FAILED after {elapsed_ms:8.2f} ms | "
                f"{type(e).__name__}: {e}"
            )

    if not times:
        print("\nNo successful measurements.")
        return None

    minimum = min(times)
    maximum = max(times)
    average = statistics.mean(times)
    median = statistics.median(times)

    print("\nResults:")
    print(f"  Min:     {minimum:.2f} ms")
    print(f"  Average: {average:.2f} ms")
    print(f"  Median:  {median:.2f} ms")
    print(f"  Max:     {maximum:.2f} ms")

    if len(times) >= 4:
        sorted_times = sorted(times)

        # Ignore the fastest and slowest result
        trimmed = sorted_times[1:-1]

        print(
            f"  Trimmed: {statistics.mean(trimmed):.2f} ms"
        )

    return times


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 70)
    print("TMS 57 - REAL API LATENCY TEST")
    print("=" * 70)

    print(f"\nTMS URL: {TMS_URL}")
    print(f"Symbol:  {SYMBOL}")
    print(f"Runs:    {RUNS}")

    client = TmsClient(TMS_URL)

    # ========================================================
    # LOGIN
    # ========================================================

    print("\n")
    print("=" * 70)
    print("LOGIN LATENCY")
    print("=" * 70)

    start = time.perf_counter()

    try:
        account = client.login(
            USERNAME,
            PASSWORD,
        )

        login_ms = (time.perf_counter() - start) * 1000

        print(f"\nLogin completed in: {login_ms:.2f} ms")

        print(f"Member Code: {account.member_code}")
        print(f"Client ID:   {account.client_id}")

    except Exception as e:

        login_ms = (time.perf_counter() - start) * 1000

        print("\nLOGIN FAILED")
        print(f"Time:       {login_ms:.2f} ms")
        print(f"Error Type: {type(e).__name__}")
        print(f"Error:      {e}")

        return

    # ========================================================
    # COLLATERAL
    # ========================================================

    measure(
        "COLLATERAL REQUEST",
        lambda: client.collateral(),
    )

    # ========================================================
    # HOLDINGS
    # ========================================================

    measure(
        "HOLDINGS REQUEST",
        lambda: client.holdings(),
    )

    # ========================================================
    # ORDER BOOK
    # ========================================================

    measure(
        "ORDER BOOK REQUEST",
        lambda: client.order_book(),
    )

    # ========================================================
    # SECURITY
    # ========================================================

    measure(
        f"SECURITY REQUEST ({SYMBOL})",
        lambda: client.security(SYMBOL),
    )

    # ========================================================
    # PRICE BAND
    # ========================================================

    print("\n")
    print("=" * 70)
    print(f"PRICE BAND REQUEST ({SYMBOL})")
    print("=" * 70)

    measure(
        f"PRICE BAND ({SYMBOL})",
        lambda: client.price_band(SYMBOL),
    )

    # ========================================================
    # SUMMARY
    # ========================================================

    print("\n")
    print("=" * 70)
    print("LATENCY TEST COMPLETE")
    print("=" * 70)

    print("\nIMPORTANT:")
    print("- These were READ-ONLY API requests.")
    print("- No BUY order was sent.")
    print("- No SELL order was sent.")
    print("- No order was modified.")
    print("- No order was cancelled.")
    print("- Results measure your PC -> TMS 57 -> PC round-trip time.")
    print("- They do NOT measure NEPSE exchange matching latency.")


if __name__ == "__main__":
    main()
