"""
Tests for Production Application Entry Point (nepse_tms.main).
"""

import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nepse_tms.main import main, run_app
from nepse_tms.modes.enums import TradingMode
from nepse_tms.service import TradingService


@pytest.mark.anyio
async def test_main_default_paper_mode_and_db_path(tmp_path, monkeypatch):
    """Verify default configuration defaults to PAPER mode and nepse_tms.db without TMS credentials."""
    db_file = str(tmp_path / "test_main.db")
    monkeypatch.setenv("NEPSE_DB_PATH", db_file)
    monkeypatch.delenv("TRADING_MODE", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TMS_USERNAME", raising=False)
    monkeypatch.delenv("TMS_PASSWORD", raising=False)

    stop_event = asyncio.Event()

    async def trigger_stop():
        await asyncio.sleep(0.1)
        stop_event.set()

    asyncio.create_task(trigger_stop())

    service = await run_app(stop_event=stop_event)

    assert service.mode == TradingMode.PAPER
    assert service.db_path == db_file
    assert service._running is False  # Stopped gracefully on exit
    assert service.telegram_token is None


@pytest.mark.anyio
async def test_main_telegram_bot_starts_when_token_configured(tmp_path, monkeypatch):
    """Verify Telegram control bot polling starts when TELEGRAM_BOT_TOKEN is set."""
    db_file = str(tmp_path / "test_telegram.db")
    monkeypatch.setenv("NEPSE_DB_PATH", db_file)
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:FAKE_TOKEN_FOR_TEST")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654321")

    stop_event = asyncio.Event()

    with patch("nepse_tms.telegram.bot.TelegramControlBot.start_polling", new_callable=AsyncMock) as mock_poll:
        async def trigger_stop():
            await asyncio.sleep(0.1)
            stop_event.set()

        asyncio.create_task(trigger_stop())

        service = await run_app(stop_event=stop_event)

        assert service.telegram_token == "123456:FAKE_TOKEN_FOR_TEST"
        assert service.telegram_chat_id == "987654321"
        mock_poll.assert_called_once()


@pytest.mark.anyio
async def test_main_paper_mode_no_real_tms_auth_attempt(tmp_path, monkeypatch):
    """Verify PAPER mode does not attempt real TMS authentication or order placement even if TMS credentials exist."""
    db_file = str(tmp_path / "test_paper_tms.db")
    monkeypatch.setenv("NEPSE_DB_PATH", db_file)
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("TMS_USERNAME", "dummy_user")
    monkeypatch.setenv("TMS_PASSWORD", "dummy_pass")

    stop_event = asyncio.Event()

    with patch("nepse_tms.broker.TmsAsyncBroker.authenticate", new_callable=AsyncMock) as mock_tms_auth:
        async def trigger_stop():
            await asyncio.sleep(0.1)
            stop_event.set()

        asyncio.create_task(trigger_stop())

        service = await run_app(stop_event=stop_event)

        # PAPER mode should use PaperBroker, not TmsAsyncBroker
        mock_tms_auth.assert_not_called()
        assert service.mode == TradingMode.PAPER


def test_main_cli_entrypoint(monkeypatch):
    """Verify main() function executes asyncio.run(run_app())."""
    with patch("nepse_tms.main.run_app", new_callable=AsyncMock) as mock_run_app:
        mock_run_app.return_value = MagicMock()
        main()
        mock_run_app.assert_called_once()
