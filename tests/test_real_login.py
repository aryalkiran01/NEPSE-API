from nepse_tms import TmsClient


TMS_URL = "https://tms57.nepsetms.com.np"
USERNAME = "20220525238"
PASSWORD = "Dilip@12345"



def main():
    client = TmsClient(TMS_URL)

    print("Connecting to TMS 57...")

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