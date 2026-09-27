"""
Tests for Telegram Control Hub keyboard, reply_markup attachment,
and callback_query button handlers.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock
import pytest

from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.commands import parse_telegram_message
from nepse_tms.telegram.formatter import get_control_hub_keyboard
from nepse_tms.modes.enums import TradingMode


def test_control_hub_keyboard_structure():
    keyboard = get_control_hub_keyboard()
    assert "inline_keyboard" in keyboard
    buttons = keyboard["inline_keyboard"]
    
    # Flatten buttons to check labels and callback_data
    flat = [btn for row in buttons for btn in row]
    labels = [btn["text"] for btn in flat]
    callbacks = [btn["callback_data"] for btn in flat]
    
    assert "📊 Market" in labels
    assert "🔥 Hot Stocks" in labels
    assert "🔎 Scrip" in labels
    assert "📈 Signals" in labels
    assert "🟢 BUY" in labels
    assert "🔴 SELL" in labels
    assert "💼 Portfolio" in labels
    assert "📋 Orders" in labels
    assert "⚙️ TMS Account" in labels
    assert "⚙️ Settings" in labels
    assert "❓ Help" in labels
    
    assert "/market" in callbacks
    assert "/hot" in callbacks
    assert "/buy" in callbacks
    assert "/sell" in callbacks
    assert "/portfolio" in callbacks
    assert "/orders" in callbacks
    assert "/tms" in callbacks
    assert "/status" in callbacks
    assert "/help" in callbacks


@pytest.mark.anyio
async def test_process_command_with_markup_returns_keyboard_for_start():
    bot = TelegramControlBot(mode=TradingMode.PAPER)
    cmd = parse_telegram_message("/start", "123", "456")
    text, markup = await bot.process_command_with_markup(cmd)
    
    assert "NEPSE Fast Trader Control Hub" in text
    assert markup is not None
    assert "inline_keyboard" in markup


@pytest.mark.anyio
async def test_send_message_includes_reply_markup():
    bot = TelegramControlBot(bot_token="TEST_TOKEN", chat_id="12345")
    mock_client = AsyncMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_client.post.return_value = mock_response
    bot._external_client = mock_client

    keyboard = get_control_hub_keyboard()
    success = await bot.send_message("Test Menu", target_chat_id="12345", reply_markup=keyboard)

    assert success is True
    mock_client.post.assert_called_once()
    call_args = mock_client.post.call_args
    posted_json = call_args[1]["json"]
    assert posted_json["reply_markup"] == keyboard


@pytest.mark.anyio
async def test_answer_callback_query_acknowledges_button():
    bot = TelegramControlBot(bot_token="TEST_TOKEN", chat_id="12345")
    mock_client = AsyncMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_client.post.return_value = mock_response
    bot._external_client = mock_client

    success = await bot.answer_callback_query("cb_12345")
    assert success is True
    call_args = mock_client.post.call_args
    posted_json = call_args[1]["json"]
    assert posted_json["callback_query_id"] == "cb_12345"


@pytest.mark.anyio
async def test_all_control_hub_buttons_call_existing_handlers():
    bot = TelegramControlBot(mode=TradingMode.PAPER)
    keyboard = get_control_hub_keyboard()
    flat = [btn for row in keyboard["inline_keyboard"] for btn in row]

    for btn in flat:
        cmd_str = btn["callback_data"]
        parsed = parse_telegram_message(cmd_str, "123", "456")
        assert parsed is not None
        res = await bot.process_command(parsed)
        assert isinstance(res, str)
        assert len(res) > 0
        assert "Unknown command" not in res


@pytest.mark.anyio
async def test_bot_commands_registration():
    from nepse_tms.telegram.bot import BOT_COMMANDS
    
    cmd_names = [c["command"] for c in BOT_COMMANDS]
    assert "start" in cmd_names
    assert "buy" in cmd_names
    assert "status" in cmd_names
    assert "market" in cmd_names
    assert "hot" in cmd_names
    assert "scrip" in cmd_names
    assert "help" in cmd_names

    bot = TelegramControlBot(bot_token="TEST_BOT_TOKEN")
    mock_client = AsyncMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"ok": True, "result": True}
    mock_client.post.return_value = mock_resp
    bot._external_client = mock_client

    registered = await bot.register_commands()
    assert registered is True
    mock_client.post.assert_called_once()
    call_args = mock_client.post.call_args
    assert "setMyCommands" in call_args[0][0]
    assert call_args[1]["json"]["commands"] == BOT_COMMANDS


@pytest.mark.anyio
async def test_handle_status_detailed_report():
    bot = TelegramControlBot(mode=TradingMode.PAPER)
    cmd = parse_telegram_message("/status", "123", "456")
    status_text = await bot.process_command(cmd)

    assert "NEPSE FAST TRADER STATUS" in status_text
    assert "Mode:</b> PAPER" in status_text
    assert "Market:</b>" in status_text
    assert "Market Provider:</b> Rumess" in status_text
    assert "Broker:</b>" in status_text
    assert "System:</b> ONLINE 🟢" in status_text


@pytest.mark.anyio
async def test_handle_help_command():
    bot = TelegramControlBot(mode=TradingMode.PAPER)
    cmd = parse_telegram_message("/help", "123", "456")
    help_text = await bot.process_command(cmd)

    assert "NEPSE FAST TRADER COMMAND GUIDE" in help_text
    assert "/start" in help_text
    assert "/buy" in help_text
    assert "/status" in help_text
    assert "/market" in help_text
    assert "/hot" in help_text
    assert "/scrip" in help_text
    assert "/help" in help_text


@pytest.mark.anyio
async def test_handle_buy_usage_and_paper_execution():
    from nepse_tms.market.price_cache import PriceCache
    from nepse_tms.market.events import PriceEvent

    cache = PriceCache()
    cache.update(PriceEvent(symbol="GCIL", price=401.3, volume=50000, timestamp_ns=1000, observation_timestamp=1727000000))
    mock_market = MagicMock()
    mock_market.cache = cache
    mock_market.latest_price = AsyncMock(return_value=PriceEvent(symbol="GCIL", price=401.3, volume=50000, timestamp_ns=1000, observation_timestamp=1727000000))

    bot = TelegramControlBot(mode=TradingMode.PAPER, market_provider=mock_market)

    # 1. No args -> Interactive Terminal Start
    cmd1 = parse_telegram_message("/buy", "123", "456")
    res1 = await bot.process_command(cmd1)
    assert "BUY ORDER TERMINAL" in res1 or "BUY ORDER" in res1
    assert "Scrip Symbol" in res1

    # 2. 1 arg -> prompt quantity
    cmd2 = parse_telegram_message("/buy GCIL", "123", "456")
    res2 = await bot.process_command(cmd2)
    assert "GCIL" in res2
    assert "Quantity" in res2

    # 3. 2 args (/buy GCIL 10) -> uses market price 401.3 and generates confirmation token
    cmd3 = parse_telegram_message("/buy GCIL 10", "123", "456")
    res3 = await bot.process_command(cmd3)
    assert "REVIEW ORDER" in res3
    assert "GCIL" in res3
    assert "401.3" in res3
    assert "/confirm_order" in res3

