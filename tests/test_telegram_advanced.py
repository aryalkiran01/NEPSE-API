"""
Advanced Tests for Telegram Market & Trading Interface, Security, Signals, and User Isolation.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from nepse_tms.analysis.signals import TechnicalSignalService
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.models import Holding, Side
from nepse_tms.risk import RiskEngine
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message
from nepse_tms.telegram.security import (
    ConfirmationManager,
    UserSessionManager,
    decrypt_credential,
    encrypt_credential,
)


# ---------------------------------------------------------------------
# Security & Credential Encryption Tests
# ---------------------------------------------------------------------

def test_credential_encryption_and_decryption() -> None:
    secret_pass = "MySuperSecretTMSPass123!"

    encrypted = encrypt_credential(secret_pass)
    assert encrypted != secret_pass
    assert secret_pass not in encrypted

    decrypted = decrypt_credential(encrypted)
    assert decrypted == secret_pass


def test_password_never_exposed_in_masked_account() -> None:
    mgr = UserSessionManager()
    masked = mgr.mask_account_id("KIRAN123")
    assert masked == "KI****23"
    assert "KIRAN123" not in masked


# ---------------------------------------------------------------------
# Confirmation Manager & User Isolation Tests
# ---------------------------------------------------------------------

def test_confirmation_token_user_isolation_and_replay_protection() -> None:
    cm = ConfirmationManager()

    tok = cm.create_token(
        user_id="user_A",
        action="BUY",
        symbol="NTC",
        side="BUY",
        quantity=100,
        price=850.0,
        ttl_sec=1.0,  # 1 second TTL
    )

    # User B attempts to consume User A's token -> MUST FAIL
    stolen_tok = cm.consume_token(tok.token_id, user_id="user_B")
    assert stolen_tok is None

    # User A consumes valid token -> SUCCESS
    valid_tok = cm.consume_token(tok.token_id, user_id="user_A")
    assert valid_tok is not None
    assert valid_tok.symbol == "NTC"

    # Replay attack: User A attempts to consume SAME token AGAIN -> MUST FAIL
    replayed_tok = cm.consume_token(tok.token_id, user_id="user_A")
    assert replayed_tok is None


def test_confirmation_token_expiration() -> None:
    cm = ConfirmationManager()
    tok = cm.create_token(
        user_id="user_A",
        action="SELL",
        symbol="ABC",
        side="SELL",
        quantity=50,
        price=500.0,
        ttl_sec=0.05,  # 50 ms TTL
    )

    time.sleep(0.1)  # Wait for token to expire

    expired_tok = cm.consume_token(tok.token_id, user_id="user_A")
    assert expired_tok is None


# ---------------------------------------------------------------------
# Technical Signals Engine Tests
# ---------------------------------------------------------------------

def test_technical_signal_service_deterministic() -> None:
    # 50 prices in upward trend
    history = [100.0 + i for i in range(50)]

    report = TechnicalSignalService.evaluate(
        symbol="NABIL",
        ltp=150.0,
        price_history=history,
        volume=100000,
        avg_volume=50000,
    )

    assert report.symbol == "NABIL"
    assert report.signal == "BUY"
    assert "Price above 20 MA" in report.reasons
    assert "Price above 50 MA" in report.reasons
    assert report.rsi > 0.0


# ---------------------------------------------------------------------
# Telegram Bot Interactive Commands & Flow Tests
# ---------------------------------------------------------------------

@pytest.mark.anyio
async def test_telegram_connect_and_disconnect() -> None:
    broker = PaperBroker()
    bot = TelegramControlBot(broker=broker)

    # 1. Plaintext password command must be rejected
    cmd_conn = parse_telegram_message("/tms 58 MY_USER SECRET_PASS", chat_id="100", user_id="user_1")
    resp_conn = await bot.process_command(cmd_conn)
    assert "SECURITY REJECTION" in resp_conn or "SECURITY NOTICE" in resp_conn
    assert "SECRET_PASS" not in resp_conn

    # 2. Connect session securely through session manager
    sess = bot.session_manager.get_session("user_1")
    sess.set_tms_credentials("58", "MY_USER", "SECURE_PASS")
    sess.is_authenticated = True
    assert sess.is_authenticated is True
    assert sess.encrypted_pass is not None

    # 3. Test /disconnect
    cmd_disc = parse_telegram_message("/disconnect", chat_id="100", user_id="user_1")
    resp_disc = await bot.process_command(cmd_disc)
    assert "DISCONNECTED" in resp_disc
    assert sess.is_authenticated is False
    assert sess.encrypted_pass is None


@pytest.mark.anyio
async def test_telegram_market_top_turnover_signals_scrip() -> None:
    bot = TelegramControlBot()

    cmd_mkt = parse_telegram_message("/market", chat_id="100")
    resp_mkt = await bot.process_command(cmd_mkt)
    assert "LIVE MARKET REPORT" in resp_mkt

    cmd_to = parse_telegram_message("/turnover", chat_id="100")
    resp_to = await bot.process_command(cmd_to)
    assert "TOP TURNOVER SECURITIES" in resp_to

    cmd_scrip = parse_telegram_message("/scrip PCIL", chat_id="100")
    resp_scrip = await bot.process_command(cmd_scrip)
    assert "SCRIP OVERVIEW: PCIL" in resp_scrip

    cmd_sig = parse_telegram_message("/signals PCIL", chat_id="100")
    resp_sig = await bot.process_command(cmd_sig)
    assert "TECHNICAL SIGNAL: PCIL" in resp_sig


@pytest.mark.anyio
async def test_telegram_buy_sell_flow_with_review_and_confirmation() -> None:
    broker = PaperBroker()
    broker._holdings["PCIL"] = Holding(symbol="PCIL", total_quantity=200.0, free_quantity=200.0)
    risk_engine = RiskEngine()

    bot = TelegramControlBot(broker=broker, risk_engine=risk_engine)

    # 1. Initiate Buy Review
    cmd_buy = parse_telegram_message("/buy PCIL 100 568 target=610 sl=545", chat_id="100", user_id="user_1")
    resp_buy = await bot.process_command(cmd_buy)
    assert "REVIEW ORDER" in resp_buy
    assert "BUY" in resp_buy
    assert "Rs. 56,800.00" in resp_buy
    assert "/confirm_order CONF-" in resp_buy

    # Extract Token ID
    token_id = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    # 2. Confirm Order execution
    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", chat_id="100", user_id="user_1")
    resp_confirm = await bot.process_command(cmd_confirm)
    assert "PAPER BUY EXECUTED" in resp_confirm or "ORDER SUBMITTED" in resp_confirm


@pytest.mark.anyio
async def test_telegram_order_blocked_when_tms_unhealthy() -> None:
    risk_engine = RiskEngine()
    risk_engine.tms_connection_healthy = False  # Mark TMS connection unhealthy

    bot = TelegramControlBot(risk_engine=risk_engine)

    # Initiate Buy Review
    cmd_buy = parse_telegram_message("/buy PCIL 100 568", chat_id="100", user_id="user_1")
    resp_buy = await bot.process_command(cmd_buy)
    token_id = resp_buy.split("<code>/confirm_order ")[1].split("</code>")[0]

    # Confirm order -> MUST BE BLOCKED gracefully
    cmd_confirm = parse_telegram_message(f"/confirm_order {token_id}", chat_id="100", user_id="user_1")
    resp_confirm = await bot.process_command(cmd_confirm)
    assert "ORDER REJECTED" in resp_confirm or "ORDER BLOCKED BY RISK ENGINE" in resp_confirm
    assert "TMS_CONNECTION_UNHEALTHY" in resp_confirm or "unhealthy" in resp_confirm.lower()
