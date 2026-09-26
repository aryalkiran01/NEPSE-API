
from __future__ import annotations

from nepse_tms import TmsClient

# ============================================================
# TMS 57 CONFIGURATION
# ============================================================


TMS_URL = "https://tms57.nepsetms.com.np"
USERNAME = "20220525238"
PASSWORD = "Dilip@12345"


# Symbols you currently want to inspect
SYMBOLS = [
    "NBF3",
    "PCIL",
]


# ============================================================
# MAIN
# ============================================================

def main() -> None:
    print("=" * 70)
    print("TMS 57 REAL ACCOUNT DIAGNOSTIC")
    print("=" * 70)

    print("\nConnecting to TMS 57...")
    print(f"URL: {TMS_URL}")

    client = TmsClient(TMS_URL)

    # --------------------------------------------------------
    # LOGIN
    # --------------------------------------------------------

    try:
        account = client.login(
            USERNAME,
            PASSWORD,
        )

        print("\nLOGIN SUCCESS")
        print("-" * 70)

        print(f"Client ID:     {account.client_id}")
        print(f"User ID:       {account.user_id}")
        print(f"Member Code:   {account.member_code}")
        print(f"Display Name:  {account.display_name}")

    except Exception as e:
        print("\nLOGIN FAILED")
        print("-" * 70)
        print(f"Error Type:    {type(e).__name__}")
        print(f"Error:         {e}")
        return

    # --------------------------------------------------------
    # COLLATERAL
    # --------------------------------------------------------

    print("\n" + "=" * 70)
    print("COLLATERAL")
    print("=" * 70)

    try:
        collateral = client.collateral()

        print(f"Collateral:           {collateral.collateral}")
        print(f"Available Collateral: {collateral.available}")

    except Exception as e:
        print("Could not read collateral.")
        print(f"Error Type: {type(e).__name__}")
        print(f"Error:      {e}")

    # --------------------------------------------------------
    # HOLDINGS
    # --------------------------------------------------------

    print("\n" + "=" * 70)
    print("HOLDINGS")
    print("=" * 70)

    try:
        holdings = client.holdings()

        if not holdings:
            print("No holdings found.")

        else:
            for holding in holdings:
                print(
                    f"{holding.symbol}: "
                    f"total={holding.total_quantity}, "
                    f"free={holding.free_quantity}"
                )

    except Exception as e:
        print("Could not read holdings.")
        print(f"Error Type: {type(e).__name__}")
        print(f"Error:      {e}")

    # --------------------------------------------------------
    # ORDER BOOK
    # --------------------------------------------------------

    print("\n" + "=" * 70)
    print("ORDER BOOK")
    print("=" * 70)

    try:
        orders = client.order_book()

        if not orders:
            print("No orders found.")

        else:
            for order in orders:
                print(order)

    except Exception as e:
        print("Could not read order book.")
        print(f"Error Type: {type(e).__name__}")
        print(f"Error:      {e}")

    # --------------------------------------------------------
    # SECURITY + PRICE BAND
    # --------------------------------------------------------

    print("\n" + "=" * 70)
    print("SECURITY INFORMATION")
    print("=" * 70)

    for symbol in SYMBOLS:

        print("\n" + "-" * 70)
        print(f"SYMBOL: {symbol}")
        print("-" * 70)

        # ----------------------------------------------------
        # SECURITY
        # ----------------------------------------------------

        try:
            security = client.security(symbol)

            print("\nSecurity:")

            print(f"  ID:                    {security.id}")
            print(f"  Symbol:                {security.symbol}")
            print(f"  Security Name:         {security.security_name}")
            print(f"  ISIN:                  {security.isin}")
            print(f"  Tick Size:             {security.tick_size}")
            print(f"  Board Lot Quantity:    {security.board_lot_quantity}")
            print(f"  Max Allowed Quantity:  {security.max_allowed_quantity}")

        except Exception as e:
            print("\nSecurity lookup failed.")
            print(f"Error Type: {type(e).__name__}")
            print(f"Error:      {e}")

        # ----------------------------------------------------
        # PRICE BAND
        # ----------------------------------------------------

        try:
            price_band = client.price_band(symbol)

            print("\nPrice Band:")

            print(f"  LTP:        {price_band.ltp}")
            print(f"  Low:        {price_band.low}")
            print(f"  High:       {price_band.high}")
            print(f"  Percent:    {price_band.percent}")
            print(f"  Tick Size:  {price_band.tick_size}")
            print(f"  Valid:      {price_band.valid}")

        except Exception as e:
            print("\nPrice-band lookup failed.")
            print(f"Error Type: {type(e).__name__}")
            print(f"Error:      {e}")

    # --------------------------------------------------------
    # FINAL SAFETY MESSAGE
    # --------------------------------------------------------

    print("\n" + "=" * 70)
    print("DIAGNOSTIC COMPLETE")
    print("=" * 70)

    print("\nNO ORDER WAS PLACED.")
    print("NO BUY REQUEST WAS SENT.")
    print("NO SELL REQUEST WAS SENT.")
    print("NO CANCELLATION REQUEST WAS SENT.")

    print("\nTMS connection and READ-ONLY endpoints were tested only.")


if __name__ == "__main__":
    main()
