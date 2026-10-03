import os
import pytest
from nepse_tms import TmsClient


TMS_URL = os.environ.get("TMS_URL", "https://tms57.nepsetms.com.np")
USERNAME = os.environ.get("TMS_USERNAME", "")
PASSWORD = os.environ.get("TMS_PASSWORD", "")


ENABLE_REAL_TMS = os.environ.get("ENABLE_REAL_TMS_TESTS", "").lower() in ("1", "true", "yes")
VALID_CREDS = bool(
    USERNAME
    and PASSWORD
    and USERNAME not in ("your_tms_username", "")
    and PASSWORD not in ("your_tms_password", "")
)


@pytest.mark.integration
@pytest.mark.skipif(
    not (ENABLE_REAL_TMS and VALID_CREDS),
    reason="Real TMS integration tests are disabled by default. Set ENABLE_REAL_TMS_TESTS=1 and valid TMS_USERNAME/TMS_PASSWORD to run.",
)
def test_real_tms_login_manual():

    """Manual integration test for TMS login using environment credentials."""
    client = TmsClient(TMS_URL)
    account = client.login(USERNAME, PASSWORD)
    assert client.client_id is not None
    assert account is not None


def main():
    if not (USERNAME and PASSWORD):
        print("Please set TMS_USERNAME and TMS_PASSWORD environment variables.")
        return

    client = TmsClient(TMS_URL)

    print("Connecting to TMS...")

    account = client.login(USERNAME, PASSWORD)

    print("\n=== LOGIN ===")
    print("Client ID:", client.client_id)
    print("User ID:", client.user_id)
    print("Member Code:", client.member_code)
    print("Display Name:", account.display_name)

    print("\n=== COLLATERAL ===")
    print("Collateral:", account.collateral)
    print("Available:", account.available_collateral)

    print("\n=== HOLDINGS ===")
    holdings = client.holdings()

    if not holdings:
        print("No holdings found.")
    else:
        for h in holdings:
            print(
                f"{h.symbol}: "
                f"total={h.total_quantity}, "
                f"free={h.free_quantity}"
            )

    print("\n=== ORDER BOOK ===")
    orders = client.order_book()

    if not orders:
        print("No orders found.")
    else:
        for order in orders:
            print(
                f"{order.symbol} | "
                f"{order.side.name} | "
                f"qty={order.quantity} | "
                f"price={order.price} | "
                f"status={order.status}"
            )


if __name__ == "__main__":
    main()