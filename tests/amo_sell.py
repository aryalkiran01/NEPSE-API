import os
import time
from concurrent.futures import ThreadPoolExecutor

from nepse_tms import TmsClient


BASE_URL = "https://tms57.nepsetms.com.np"

SYMBOL = "PCIL"
QUANTITY = 10
PRICE = 640.0


def verify_security(client: TmsClient):
    start = time.perf_counter()

    security = client.security(SYMBOL)

    latency = (
        time.perf_counter() - start
    ) * 1000

    return security, latency


def verify_holdings(client: TmsClient):
    start = time.perf_counter()

    free_quantity = client.free_quantity(SYMBOL)

    latency = (
        time.perf_counter() - start
    ) * 1000

    return free_quantity, latency


def verify_and_place(client: TmsClient) -> None:

    print("\n" + "=" * 60)
    print("LOW-LATENCY ORDER VERIFICATION")
    print("=" * 60)

    # -----------------------------------------------------
    # PARALLEL LIVE VERIFICATION
    # -----------------------------------------------------
    #
    # Security and holdings are independent requests.
    # Run them concurrently so their network latency overlaps.
    #

    verification_start = time.perf_counter()

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        security_future = executor.submit(
            verify_security,
            client,
        )

        holdings_future = executor.submit(
            verify_holdings,
            client,
        )

        security, security_ms = (
            security_future.result()
        )

        free_quantity, holding_ms = (
            holdings_future.result()
        )

    verification_ms = (
        time.perf_counter() - verification_start
    ) * 1000

    # -----------------------------------------------------
    # SECURITY RESULT
    # -----------------------------------------------------

    print(
        f"Symbol:       {security.symbol}"
    )

    print(
        f"Security ID:  {security.id}"
    )

    print(
        f"Exchange ID:  "
        f"{security.exchange_security_id}"
    )

    print(
        f"Tick size:    {security.tick_size}"
    )

    print(
        f"Board lot:    {security.board_lot}"
    )

    print(
        f"Security API: {security_ms:.2f} ms"
    )

    # -----------------------------------------------------
    # HOLDINGS RESULT
    # -----------------------------------------------------

    print(
        f"Free {SYMBOL}: {free_quantity:.0f}"
    )

    print(
        f"Holdings API: {holding_ms:.2f} ms"
    )

    print(
        f"Verification: {verification_ms:.2f} ms"
    )

    # -----------------------------------------------------
    # QUANTITY VALIDATION
    # -----------------------------------------------------

    if QUANTITY <= 0:
        raise SystemExit(
            "ABORTED: quantity must be positive."
        )

    if security.board_lot:
        if QUANTITY % security.board_lot != 0:
            raise SystemExit(
                f"ABORTED: quantity {QUANTITY} "
                f"is not a multiple of board lot "
                f"{security.board_lot}."
            )

    if free_quantity < QUANTITY:
        raise SystemExit(
            f"ABORTED: only {free_quantity:.0f} "
            f"free {SYMBOL} shares available."
        )

    # -----------------------------------------------------
    # PRICE VALIDATION
    # -----------------------------------------------------

    if PRICE <= 0:
        raise SystemExit(
            "ABORTED: price must be positive."
        )

    if security.tick_size:

        ticks = round(
            PRICE / security.tick_size
        )

        normalized_price = round(
            ticks * security.tick_size,
            10,
        )

        if abs(
            normalized_price - PRICE
        ) > 1e-9:

            raise SystemExit(
                f"ABORTED: price {PRICE} "
                f"is not on the "
                f"{security.tick_size} tick."
            )

    # -----------------------------------------------------
    # FINAL PAYLOAD
    # -----------------------------------------------------

    payload = {
        "securityId": security.id,
        "clientId": client.client_id,
        "buyOrSell": 2,
        "instrumentTypeId": 1,
        "orderQuantity": QUANTITY,
        "orderPrice": PRICE,
    }

    print("\n" + "!" * 60)
    print("DIRECT REAL AMO")
    print("!" * 60)

    print(
        f"SELL {QUANTITY} {SYMBOL} "
        f"@ Rs. {PRICE:.2f}"
    )

    print("!" * 60)

    # -----------------------------------------------------
    # AMO POST
    # -----------------------------------------------------

    print("\nSending AMO...")

    order_start = time.perf_counter()

    response = client.request(
        "POST",
        "/tmsapi/orderApi/after-market-order",
        json=payload,
    )

    order_ms = (
        time.perf_counter() - order_start
    ) * 1000

    # -----------------------------------------------------
    # RESPONSE
    # -----------------------------------------------------

    try:
        body = response.json()

    except Exception:

        print(
            "\nInvalid JSON response"
        )

        print(
            response.text[:500]
        )

        return

    status = str(
        body.get("status")
    )

    message = body.get(
        "message"
    )

    # -----------------------------------------------------
    # RESULT
    # -----------------------------------------------------

    print("\n" + "=" * 60)
    print("AMO RESPONSE")
    print("=" * 60)

    print(
        f"HTTP status:      "
        f"{response.status_code}"
    )

    print(
        f"Verification:     "
        f"{verification_ms:.2f} ms"
    )

    print(
        f"AMO POST latency: "
        f"{order_ms:.2f} ms"
    )

    print(
        f"TMS status:       "
        f"{status}"
    )

    print(
        f"TMS message:      "
        f"{message}"
    )

    if (
        response.status_code == 200
        and status == "200"
    ):

        print(
            "\nAMO PLACEMENT SUCCESS"
        )

    else:

        print(
            "\nAMO PLACEMENT NOT CONFIRMED"
        )

    print("=" * 60)


def main() -> None:

    username = os.environ.get(
        "TMS_USERNAME"
    )

    password = os.environ.get(
        "TMS_PASSWORD"
    )

    if not username or not password:
        raise SystemExit(
            "Missing TMS_USERNAME / "
            "TMS_PASSWORD environment variables."
        )

    print("=" * 60)
    print(
        "NEPSE TMS 57 - "
        "LOW LATENCY PERSISTENT AMO"
    )
    print("=" * 60)

    # -----------------------------------------------------
    # CREATE ONE CLIENT
    # -----------------------------------------------------

    client = TmsClient(
        BASE_URL,
        timeout=40.0,
    )

    try:

        # -------------------------------------------------
        # LOGIN ONCE
        # -------------------------------------------------

        print(
            "\nLogging into TMS 57..."
        )

        login_start = time.perf_counter()

        account = client.login(
            username,
            password,
        )

        login_ms = (
            time.perf_counter()
            - login_start
        ) * 1000

        print(
            f"Login successful: "
            f"{account.display_name}"
        )

        print(
            f"Login latency: "
            f"{login_ms:.2f} ms"
        )

        print(
            "\nTMS session established."
        )

        print(
            "Login will NOT be repeated "
            "for subsequent orders."
        )

        # -------------------------------------------------
        # CONTINUOUS SESSION
        # -------------------------------------------------

        while True:

            print("\n" + "-" * 60)
            print("READY FOR AMO")
            print("-" * 60)

            print(
                f"Symbol:   {SYMBOL}"
            )

            print(
                f"Quantity: {QUANTITY}"
            )

            print(
                f"Price:    Rs. {PRICE:.2f}"
            )

            command = input(
                "\nPress ENTER to submit "
                "or type q to quit: "
            ).strip().lower()

            if command == "q":

                print(
                    "\nClosing TMS session."
                )

                break

            try:

                verify_and_place(
                    client
                )

            except Exception as exc:

                print(
                    "\nORDER ERROR:"
                )

                print(
                    f"{type(exc).__name__}: "
                    f"{exc}"
                )

    finally:

        client.close()


if __name__ == "__main__":
    main()
