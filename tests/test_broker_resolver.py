"""
Unit and Integration Tests for NEPSE TMS Multi-Broker URL Resolution Engine.
"""

import os
from unittest.mock import AsyncMock, MagicMock

import pytest

from nepse_tms.broker import AsyncBroker
from nepse_tms.broker_resolver import (
    EXCEPTIONAL_BROKER_URLS,
    BrokerConfigurationError,
    normalize_broker_id,
    resolve_tms_base_url,
)
from nepse_tms.modes.enums import TradingMode
from nepse_tms.modes.environment import TradingEnvironmentFactory
from nepse_tms.service import TradingService
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message


# 1. Normalization Tests
def test_normalize_broker_id():
    assert normalize_broker_id(58) == "58"
    assert normalize_broker_id("58") == "58"
    assert normalize_broker_id(" 58 ") == "58"
    assert normalize_broker_id("broker 58") == "58"
    assert normalize_broker_id("Broker 57") == "57"
    assert normalize_broker_id("tms58") == "58"
    assert normalize_broker_id("TMS 35") == "35"
    assert normalize_broker_id("#58") == "58"
    assert normalize_broker_id("058") == "58"
    assert normalize_broker_id("60") == "60"
    assert normalize_broker_id("nsd") == "nsd"
    assert normalize_broker_id("NSD") == "nsd"
    assert normalize_broker_id(None) is None
    assert normalize_broker_id("") is None
    assert normalize_broker_id("   ") is None


# 2. Normal Broker URL Resolution Tests
def test_resolve_normal_broker_urls():
    assert resolve_tms_base_url(broker_id=57) == "https://tms57.nepsetms.com.np"
    assert resolve_tms_base_url(broker_id="58") == "https://tms58.nepsetms.com.np"
    assert resolve_tms_base_url(broker_id="broker 58") == "https://tms58.nepsetms.com.np"
    assert resolve_tms_base_url(broker_id="tms35") == "https://tms35.nepsetms.com.np"
    assert resolve_tms_base_url(broker_id=1) == "https://tms1.nepsetms.com.np"
    assert resolve_tms_base_url(broker_id=45) == "https://tms45.nepsetms.com.np"


# 3. Exceptional Broker URL Resolution Tests (NSD / Broker 60)
def test_resolve_exceptional_broker_urls():
    assert resolve_tms_base_url(broker_id=60) == "https://nsd.nepsetms.com.np"
    assert resolve_tms_base_url(broker_id="60") == "https://nsd.nepsetms.com.np"
    assert resolve_tms_base_url(broker_id="broker 60") == "https://nsd.nepsetms.com.np"
    assert resolve_tms_base_url(broker_id="nsd") == "https://nsd.nepsetms.com.np"
    assert resolve_tms_base_url(broker_id="NSD") == "https://nsd.nepsetms.com.np"


# 4. Explicit TMS_BASE_URL Override Tests
def test_resolve_explicit_url_override():
    # Explicit base_url overrides broker_id
    assert (
        resolve_tms_base_url(broker_id=58, base_url="https://custom.tms.org")
        == "https://custom.tms.org"
    )
    # Exceptional broker 60 overridden by explicit base_url
    assert (
        resolve_tms_base_url(broker_id=60, base_url="https://mock-nsd.local:9000")
        == "https://mock-nsd.local:9000"
    )
    # Automatically prepend https:// if missing
    assert (
        resolve_tms_base_url(base_url="custom.domain.com/")
        == "https://custom.domain.com"
    )
    assert (
        resolve_tms_base_url(base_url="http://insecure.test.com")
        == "http://insecure.test.com"
    )


# 5. Missing Broker Configuration Safety Gate Tests (Never Guess Default)
def test_resolve_missing_broker_raises_configuration_error(monkeypatch):
    monkeypatch.delenv("TMS_BASE_URL", raising=False)
    monkeypatch.delenv("TMS_BROKER_ID", raising=False)

    # Must NOT silently default to 58 — must raise BrokerConfigurationError
    with pytest.raises(BrokerConfigurationError) as exc_info:
        resolve_tms_base_url()
    assert "TMS Broker is not configured" in str(exc_info.value)
    assert "never guesses" in str(exc_info.value)

    # With empty strings passed
    with pytest.raises(BrokerConfigurationError):
        resolve_tms_base_url(broker_id="")

    with pytest.raises(BrokerConfigurationError):
        resolve_tms_base_url(broker_id=None, base_url="")


# 6. Environment Variable Resolution Tests
def test_resolve_from_environment_variables(monkeypatch):
    monkeypatch.delenv("TMS_BASE_URL", raising=False)
    monkeypatch.delenv("TMS_BROKER_ID", raising=False)

    # With TMS_BROKER_ID=57
    monkeypatch.setenv("TMS_BROKER_ID", "57")
    assert resolve_tms_base_url() == "https://tms57.nepsetms.com.np"

    # With TMS_BROKER_ID=60 (exceptional)
    monkeypatch.setenv("TMS_BROKER_ID", "60")
    assert resolve_tms_base_url() == "https://nsd.nepsetms.com.np"

    # With TMS_BASE_URL override taking precedence over TMS_BROKER_ID
    monkeypatch.setenv("TMS_BASE_URL", "https://proxy.nepse.np")
    assert resolve_tms_base_url() == "https://proxy.nepse.np"


# 7. TradingService & Factory Multi-Broker Integration
def test_trading_service_and_factory_broker_resolution(monkeypatch):
    monkeypatch.delenv("TMS_BASE_URL", raising=False)
    monkeypatch.delenv("TMS_BROKER_ID", raising=False)

    # Standard broker 58
    service_58 = TradingService(mode=TradingMode.PAPER, tms_broker_id=58)
    assert service_58.tms_broker_id == 58
    assert service_58.tms_base_url == "https://tms58.nepsetms.com.np"

    # Exceptional broker 60
    service_60 = TradingService(mode=TradingMode.PAPER, tms_broker_id=60)
    assert service_60.tms_broker_id == 60
    assert service_60.tms_base_url == "https://nsd.nepsetms.com.np"

    # Explicit override
    service_custom = TradingService(
        mode=TradingMode.PAPER,
        tms_broker_id=58,
        tms_base_url="https://test-server.broker.com",
    )
    assert service_custom.tms_base_url == "https://test-server.broker.com"

    # Factory container creation with broker_id in PAPER mode
    container = TradingEnvironmentFactory.create_environment(
        mode=TradingMode.PAPER,
        tms_broker_id=57,
    )
    assert container.mode == TradingMode.PAPER

    # LIVE mode without broker config must fail fast
    with pytest.raises(BrokerConfigurationError):
        TradingService(mode=TradingMode.LIVE)


# 8. Telegram /tms Multi-Broker Configuration & Display
@pytest.mark.anyio
async def test_telegram_multi_broker_flow():
    mock_broker = AsyncMock(spec=AsyncBroker)
    mock_broker.is_authenticated = True

    bot = TelegramControlBot(broker=mock_broker, mode=TradingMode.PAPER)

    # 1. Unconfigured account display
    cmd_tms = parse_telegram_message("/tms", "100", "user_1")
    resp_init = await bot.process_command(cmd_tms)
    assert "TMS ACCOUNT" in resp_init
    assert "Broker ID:</b> <i>Not Configured</i>" in resp_init
    assert "TMS URL:</b> <i>Not Configured</i>" in resp_init

    # 2. Interactive Update Flow: Ask for Broker ID -> Ask Username -> Ask Password
    cmd_upd = parse_telegram_message("/tms_update", "100", "user_1")
    resp_upd = await bot.process_command(cmd_upd)
    assert "Please enter your <b>Broker ID</b>" in resp_upd

    # Enter Broker ID 60 (exceptional)
    cmd_broker_id = parse_telegram_message("60", "100", "user_1")
    resp_b60, _ = await bot.process_command_with_markup(cmd_broker_id)
    assert "Broker Selected: <b>60</b>" in resp_b60
    assert "https://nsd.nepsetms.com.np" in resp_b60
    assert "Please enter your <b>TMS Username</b>" in resp_b60

    # Enter Username
    cmd_user = parse_telegram_message("dealer_trader", "100", "user_1")
    resp_user, _ = await bot.process_command_with_markup(cmd_user)
    assert "Please enter your <b>TMS Password</b>" in resp_user

    # Enter Password
    cmd_pass = parse_telegram_message("SuperSecretDealerPass123", "100", "user_1")
    resp_pass, _ = await bot.process_command_with_markup(cmd_pass)
    assert "Credentials Saved!" in resp_pass
    assert "Broker ID:</b> 60" in resp_pass
    assert "TMS URL:</b> https://nsd.nepsetms.com.np" in resp_pass
    assert "SuperSecretDealerPass123" not in resp_pass
    assert "dealer_trader" not in resp_pass or "de****er" in resp_pass  # Masked

    # 3. Direct /tms 58 username password command
    cmd_direct = parse_telegram_message(
        "/tms 58 kiran_trader MyPassword999", "100", "user_1"
    )
    resp_direct = await bot.process_command(cmd_direct)
    assert "Broker ID:</b> 58" in resp_direct
    assert "TMS URL:</b> https://tms58.nepsetms.com.np" in resp_direct
    assert "MyPassword999" not in resp_direct
