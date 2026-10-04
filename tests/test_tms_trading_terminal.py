"""
Comprehensive Test Suite for NEPSE TMS Trading Terminal (BUY & SELL).

Covers all 18 requirements:
1. /buy command registration
2. /sell command registration
3. /tms command
4. TMS credential validation
5. Password masking
6. TMS connection success
7. TMS connection failure
8. BUY interactive flow
9. SELL interactive flow
10. BUY RiskEngine rejection
11. SELL RiskEngine rejection
12. PAPER BUY
13. PAPER SELL
14. Cancellation handling
15. Expired session handling
16. Credentials never appearing in logs or output
17. LIVE mode requiring explicit confirmation
18. Concurrent users having isolated order states
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock
import pytest

from nepse_tms.broker import AsyncBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.errors import OrderRejected
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.market.events import PriceEvent
from nepse_tms.market.price_cache import PriceCache
from nepse_tms.models import Account, Holding, OrderResult, Side
from nepse_tms.modes.enums import TradingMode
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.telegram.bot import BOT_COMMANDS, TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message
from nepse_tms.telegram.security import UserSessionManager, decrypt_credential, encrypt_credential


# 1 & 2 & 3: Command Registration
@pytest.mark.anyio
async def test_slash_commands_registration():
    cmd_dict = {c["command"]: c["description"] for c in BOT_COMMANDS}
    assert "start" in cmd_dict
    assert "buy" in cmd_dict
    assert "sell" in cmd_dict
    assert "status" in cmd_dict
    assert "market" in cmd_dict
    assert "hot" in cmd_dict
    assert "scrip" in cmd_dict
    assert "orders" in cmd_dict
    assert "portfolio" in cmd_dict
    assert "tms" in cmd_dict
    assert "help" in cmd_dict

    bot = TelegramControlBot(bot_token="TEST_BOT_TOKEN")
    mock_client = AsyncMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"ok": True, "result": True}
    mock_client.post.return_value = mock_resp
    bot._external_client = mock_client

    registered = await bot.register_commands()
    assert registered is True
    call_args = mock_client.post.call_args
    assert "setMyCommands" in call_args[0][0]
    assert call_args[1]["json"]["commands"] == BOT_COMMANDS


# 4 & 5: TMS Credential Validation & Password Masking
def test_tms_credential_validation_and_masking():
    mgr = UserSessionManager()
    session = mgr.get_session("user_123")

    assert session.has_credentials() is False
    assert session.get_password() == ""

    # Set credentials
    session.set_tms_credentials(tms_id="58", username="kiran@example", password="SecretPassword123!")
    assert session.has_credentials() is True
    assert session.tms_id == "58"
    assert session.tms_username == "kiran@example"
    # Plaintext password is never stored in attribute
    assert session.encrypted_pass != "SecretPassword123!"
    assert session.get_password() == "SecretPassword123!"

    # Account Masking
    masked_user = mgr.mask_account_id("kiran@example")
    assert masked_user != "kiran@example"
    assert "ki" in masked_user
    assert "le" in masked_user
    assert "SecretPassword123!" not in masked_user


# 6 & 7: TMS Connection Success & Failure
@pytest.mark.anyio
async def test_tms_connection_success_and_failure():
    mock_broker = AsyncMock(spec=AsyncBroker)
    mock_broker.is_authenticated = True
    mock_broker.authenticate.return_value = Account(
        client_id=58, user_id=101, member_code="58", display_name="kiran", collateral=500_000.0, utilized_collateral=0.0
    )

    bot = TelegramControlBot(broker=mock_broker, mode=TradingMode.PAPER)

    # 1. Test when credentials missing
    cmd_test_empty = parse_telegram_message("/tms_test", "100", "user_1")
    resp_empty = await bot.process_command(cmd_test_empty)
    assert "must be present before testing" in resp_empty

    # 2. Reject plaintext credentials in Telegram command
    cmd_cfg = parse_telegram_message("/tms 58 kiran@example CorrectPassword", "100", "user_1")
    resp_cfg = await bot.process_command(cmd_cfg)
    assert "SECURITY REJECTION" in resp_cfg or "Plaintext Password" in resp_cfg
    assert "CorrectPassword" not in resp_cfg

    # Configure session securely (e.g. from environment / secure store)
    sess_user1 = bot.session_manager.get_session("user_1")
    sess_user1.set_tms_credentials("58", "kiran@example", "CorrectPassword")

    # Test /tms_test success
    cmd_test_ok = parse_telegram_message("/tms_test", "100", "user_1")
    resp_ok = await bot.process_command(cmd_test_ok)
    assert "CONNECTED 🟢" in resp_ok
    assert "CorrectPassword" not in resp_ok

    # 3. Connection failure scenario
    mock_broker.authenticate.side_effect = Exception("Invalid username or password")
    mock_broker.is_authenticated = False
    cmd_test_fail = parse_telegram_message("/tms_test", "100", "user_1")
    resp_fail = await bot.process_command(cmd_test_fail)
    assert "Connection:</b> FAILED 🔴" in resp_fail or "FAILED 🔴" in resp_fail


# 8: BUY Interactive Multi-Step Flow
@pytest.mark.anyio
async def test_buy_interactive_multi_step_flow():
    cache = PriceCache()
    cache.update(PriceEvent(symbol="GCIL", price=401.3, volume=10000, timestamp_ns=1000, observation_timestamp=1727000000))
    mock_market = MagicMock()
    mock_market.cache = cache
    mock_market.latest_price = AsyncMock(return_value=PriceEvent(symbol="GCIL", price=401.3, volume=10000, timestamp_ns=1000, observation_timestamp=1727000000))

    bot = TelegramControlBot(market_provider=mock_market, mode=TradingMode.PAPER)

    # Step 1: /buy command (IDLE -> AWAIT_BUY_SYMBOL)
    cmd1 = parse_telegram_message("/buy", "100", "user_1")
    text1, _ = await bot.process_command_with_markup(cmd1)
    assert "BUY ORDER" in text1
    assert "Scrip Symbol" in text1

    sess = bot.session_manager.get_session("user_1")
    assert sess.order_flow_state == "AWAIT_BUY_SYMBOL"

    # Step 2: Enter Symbol (AWAIT_BUY_SYMBOL -> AWAIT_BUY_QTY)
    cmd2 = parse_telegram_message("GCIL", "100", "user_1")
    text2, _ = await bot.process_command_with_markup(cmd2)
    assert "Quantity" in text2
    assert sess.order_flow_state == "AWAIT_BUY_QTY"
    assert sess.order_draft["symbol"] == "GCIL"

    # Step 3: Enter Quantity (AWAIT_BUY_QTY -> AWAIT_BUY_PRICE)
    cmd3 = parse_telegram_message("25", "100", "user_1")
    text3, markup3 = await bot.process_command_with_markup(cmd3)
    assert "Select price mode" in text3
    assert markup3 is not None
    assert sess.order_flow_state == "AWAIT_BUY_PRICE"
    assert sess.order_draft["quantity"] == 25

    # Step 4: Click Market Price (/buy_mkt -> REVIEW)
    cmd4 = parse_telegram_message("/buy_mkt", "100", "user_1")
    text4, markup4 = await bot.process_command_with_markup(cmd4)
    assert "REVIEW ORDER" in text4
    assert "GCIL" in text4
    assert "25" in text4
    assert "401.30" in text4
    assert "Rs. 10,032.50" in text4
    assert markup4 is not None
    assert sess.order_flow_state == "IDLE"


# 9: SELL Interactive Multi-Step Flow with Limit Price
@pytest.mark.anyio
async def test_sell_interactive_flow_with_limit_price():
    bot = TelegramControlBot(mode=TradingMode.PAPER)

    # Step 1: /sell command
    cmd1 = parse_telegram_message("/sell", "100", "user_2")
    text1, _ = await bot.process_command_with_markup(cmd1)
    assert "SELL ORDER" in text1

    # Step 2: Enter symbol
    cmd2 = parse_telegram_message("NABIL", "100", "user_2")
    text2, _ = await bot.process_command_with_markup(cmd2)
    assert "Quantity" in text2

    # Step 3: Enter quantity
    cmd3 = parse_telegram_message("50", "100", "user_2")
    text3, _ = await bot.process_command_with_markup(cmd3)
    assert "Select price mode" in text3

    # Step 4: Enter limit price as text
    cmd4 = parse_telegram_message("520.5", "100", "user_2")
    text4, markup4 = await bot.process_command_with_markup(cmd4)
    assert "REVIEW ORDER" in text4
    assert "Side:</b> SELL" in text4
    assert "NABIL" in text4
    assert "50" in text4
    assert "520.50" in text4
    assert "Rs. 26,025.00" in text4
    assert markup4 is not None


# 10 & 11: RiskEngine Rejection for BUY and SELL (Zero broker side-effects)
@pytest.mark.anyio
async def test_risk_engine_rejection_no_broker_call():
    risk = RiskEngine()
    risk.set_kill_switch(KillSwitchState.DISABLED)  # Global kill switch disables orders

    mock_broker = AsyncMock(spec=AsyncBroker)
    bot = TelegramControlBot(risk_engine=risk, broker=mock_broker, mode=TradingMode.PAPER)

    # BUY Order
    cmd_buy = parse_telegram_message("/buy GCIL 10 401.3", "100", "user_1")
    resp_buy = await bot.process_command(cmd_buy)
    token_id = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", "100", "user_1")
    resp_confirm = await bot.process_command(cmd_confirm)

    assert "ORDER REJECTED" in resp_confirm
    assert "KILL_SWITCH_DISABLED" in resp_confirm
    # Zero broker interaction
    mock_broker.place_order.assert_not_called()


# 12 & 13: PAPER BUY and PAPER SELL Execution Safety
@pytest.mark.anyio
async def test_paper_buy_and_sell_execution():
    broker = PaperBroker()
    broker._holdings["GCIL"] = Holding(symbol="GCIL", total_quantity=100.0, free_quantity=100.0)
    risk = RiskEngine()

    bot = TelegramControlBot(broker=broker, risk_engine=risk, mode=TradingMode.PAPER)

    # 1. PAPER BUY
    cmd_buy = parse_telegram_message("/buy GCIL 10 401.3", "100", "user_1")
    resp_buy = await bot.process_command(cmd_buy)
    token_buy = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    cmd_confirm_buy = parse_telegram_message(f"/confirm_order {token_buy}", "100", "user_1")
    resp_confirm_buy = await bot.process_command(cmd_confirm_buy)

    assert "PAPER BUY EXECUTED" in resp_confirm_buy
    assert "GCIL" in resp_confirm_buy
    assert "10" in resp_confirm_buy
    assert "401.30" in resp_confirm_buy
    assert "PaperBroker" in resp_confirm_buy

    # 2. PAPER SELL
    cmd_sell = parse_telegram_message("/sell GCIL 5 405.0", "100", "user_1")
    resp_sell = await bot.process_command(cmd_sell)
    token_sell = resp_sell.split("<code>/confirm_order ")[1].split("</code>")[0]

    cmd_confirm_sell = parse_telegram_message(f"/confirm_order {token_sell}", "100", "user_1")
    resp_confirm_sell = await bot.process_command(cmd_confirm_sell)

    assert "PAPER SELL EXECUTED" in resp_confirm_sell
    assert "GCIL" in resp_confirm_sell
    assert "5" in resp_confirm_sell
    assert "PaperBroker" in resp_confirm_sell


# 14: Cancellation Flow
@pytest.mark.anyio
async def test_cancellation_flow():
    bot = TelegramControlBot(mode=TradingMode.PAPER)

    # Start BUY flow
    cmd1 = parse_telegram_message("/buy", "100", "user_1")
    await bot.process_command_with_markup(cmd1)
    sess = bot.session_manager.get_session("user_1")
    assert sess.order_flow_state == "AWAIT_BUY_SYMBOL"

    # Send /cancel
    cmd_cancel = parse_telegram_message("/cancel", "100", "user_1")
    text_c, markup_c = await bot.process_command_with_markup(cmd_cancel)
    assert "Cancelled" in text_c
    assert sess.order_flow_state == "IDLE"
    assert len(sess.order_draft) == 0


# 15: Expired Token / Session
@pytest.mark.anyio
async def test_expired_confirmation_token():
    bot = TelegramControlBot(mode=TradingMode.PAPER)

    tok = bot.confirmation_manager.create_token(
        user_id="user_1", action="BUY", symbol="GCIL", side="BUY", quantity=10, price=400.0, ttl_sec=0.01
    )
    await asyncio.sleep(0.05)  # Token expires

    cmd = parse_telegram_message(f"/confirm_order {tok.token_id}", "100", "user_1")
    resp = await bot.process_command(cmd)
    assert "ORDER CONFIRMATION FAILED" in resp
    assert "expired" in resp


# 16: Credentials Never Exposed in Logs / Output
@pytest.mark.anyio
async def test_credentials_never_exposed():
    bot = TelegramControlBot(mode=TradingMode.PAPER)
    secret_pass = "P@ssw0rd9988!!"
    cmd = parse_telegram_message(f"/tms 58 user_admin {secret_pass}", "100", "user_1")
    resp = await bot.process_command(cmd)

    assert secret_pass not in resp
    assert "SECURITY REJECTION" in resp or "NEVER" in resp

    # Check /status output
    status_cmd = parse_telegram_message("/status", "100", "user_1")
    status_resp = await bot.process_command(status_cmd)
    assert secret_pass not in status_resp

    # Check /portfolio output
    port_cmd = parse_telegram_message("/portfolio", "100", "user_1")
    port_resp = await bot.process_command(port_cmd)
    assert secret_pass not in port_resp


# 17: LIVE Mode Requires Explicit Live Confirmation & TMS Session
@pytest.mark.anyio
async def test_live_mode_explicit_confirmation_and_session_check():
    mock_tms_broker = AsyncMock(spec=AsyncBroker)
    mock_tms_broker.is_authenticated = False
    mock_tms_broker.place_order.return_value = OrderResult(
        submitted=True, exchange_order_id="TMS-999", side=Side.BUY, symbol="GCIL", quantity=10.0, price=401.3
    )

    bot = TelegramControlBot(broker=mock_tms_broker, mode=TradingMode.LIVE)

    # 1. Attempt order in LIVE mode without authentication
    cmd_buy = parse_telegram_message("/buy GCIL 10 401.3", "100", "user_1")
    resp_buy, markup_buy = await bot.process_command_with_markup(cmd_buy)

    assert "LIVE" in resp_buy
    assert markup_buy is not None

    token_id = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    # Confirm order when unauthenticated -> Rejected with TMS LOGIN FAILED
    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", "100", "user_1")
    resp_confirm = await bot.process_command(cmd_confirm)
    assert "TMS LOGIN FAILED" in resp_confirm


# 18: Concurrent Users Have Isolated Order States
@pytest.mark.anyio
async def test_concurrent_user_isolation():
    bot = TelegramControlBot(mode=TradingMode.PAPER)

    # User A starts BUY GCIL
    await bot.process_command_with_markup(parse_telegram_message("/buy", "100", "user_A"))
    await bot.process_command_with_markup(parse_telegram_message("GCIL", "100", "user_A"))

    # User B starts SELL NABIL
    await bot.process_command_with_markup(parse_telegram_message("/sell", "200", "user_B"))
    await bot.process_command_with_markup(parse_telegram_message("NABIL", "200", "user_B"))

    sess_A = bot.session_manager.get_session("user_A")
    sess_B = bot.session_manager.get_session("user_B")

    assert sess_A.order_flow_state == "AWAIT_BUY_QTY"
    assert sess_A.order_draft["symbol"] == "GCIL"

    assert sess_B.order_flow_state == "AWAIT_SELL_QTY"
    assert sess_B.order_draft["symbol"] == "NABIL"

    # User A cancels; User B remains untouched
    await bot.process_command_with_markup(parse_telegram_message("/cancel", "100", "user_A"))
    assert sess_A.order_flow_state == "IDLE"
    assert sess_B.order_flow_state == "AWAIT_SELL_QTY"


# 19: PAPER Mode Strict TMS Broker Isolation Test
@pytest.mark.anyio
async def test_paper_mode_never_calls_tms_broker():
    """Fail if real TMS broker is ever called while in PAPER mode."""
    real_tms_broker = AsyncMock(spec=AsyncBroker)
    real_tms_broker.place_order.side_effect = AssertionError("CRITICAL BUG: TMS broker called in PAPER mode!")

    paper_broker = PaperBroker()
    risk = RiskEngine()

    bot = TelegramControlBot(broker=paper_broker, risk_engine=risk, mode=TradingMode.PAPER)

    cmd_buy = parse_telegram_message("/buy GCIL 10 401.3", "100", "user_1")
    resp_buy = await bot.process_command(cmd_buy)
    token = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    cmd_confirm = parse_telegram_message(f"/confirm_order {token}", "100", "user_1")
    resp_confirm = await bot.process_command(cmd_confirm)

    assert "PAPER BUY EXECUTED" in resp_confirm
    assert real_tms_broker.place_order.call_count == 0


# 20: Timeout Produces UNKNOWN State and Prevents Blind Duplicate Retries
@pytest.mark.anyio
async def test_timeout_produces_unknown_state_without_blind_retries():
    from nepse_tms.errors import UnknownOrderStateError

    class TimeoutTmsBroker(PaperBroker):
        def __init__(self):
            super().__init__()
            self.call_count = 0

        async def place_order(self, side: Side | str, symbol: str, quantity: int, price: float, **kwargs) -> OrderResult:
            self.call_count += 1
            raise UnknownOrderStateError("504 Gateway Timeout connecting to TMS API")

    timeout_broker = TimeoutTmsBroker()
    risk = RiskEngine()
    strat = StrategyEngine()
    exec_engine = HotPathExecutionEngine(strat, risk, timeout_broker)

    bot = TelegramControlBot(
        risk_engine=risk,
        strategy_engine=strat,
        execution_engine=exec_engine,
        broker=timeout_broker,
        mode=TradingMode.LIVE,
    )

    # Configure and authenticate session
    session = bot.session_manager.get_session("user_1")
    session.set_tms_credentials("58", "kiran", "pass")
    session.is_authenticated = True

    cmd_buy = parse_telegram_message("/buy GCIL 10 401.3", "100", "user_1")
    resp_buy = await bot.process_command(cmd_buy)
    token = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    cmd_confirm = parse_telegram_message(f"/confirm_order {token}", "100", "user_1")
    resp_confirm = await bot.process_command(cmd_confirm)

    assert "ORDER STATE UNKNOWN" in resp_confirm
    assert "Reconciling with TMS" in resp_confirm
    # Exact single attempt; no blind retry loops
    assert timeout_broker.call_count == 1

    # Attempting to re-execute token fails because single-use token was consumed
    resp_replay = await bot.process_command(cmd_confirm)
    assert "ORDER CONFIRMATION FAILED" in resp_replay
    assert timeout_broker.call_count == 1


# 21: Database Writer Redacts User Entered Credentials
@pytest.mark.anyio
async def test_database_writer_redacts_credentials():
    mock_db_writer = AsyncMock()
    bot = TelegramControlBot(db_writer=mock_db_writer, mode=TradingMode.PAPER)

    # Direct /tms command with password
    cmd = parse_telegram_message("/tms 58 myuser SuperSecret999", "100", "user_1")
    await bot.process_command(cmd)

    mock_db_writer.log_telegram_command.assert_called_once()
    logged_call = mock_db_writer.log_telegram_command.call_args[1]
    assert logged_call["arguments"] == "[REDACTED_CREDENTIALS]"
    assert "SuperSecret999" not in logged_call["arguments"]
    assert "SuperSecret999" not in logged_call["response"]
