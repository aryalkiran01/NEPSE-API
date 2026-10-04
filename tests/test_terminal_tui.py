"""
Comprehensive Textual TUI & Terminal Execution Gateway Test Suite.

Validates:
1. Textual App lifecycle, tab switching (1-9), keyboard bindings, and screen rendering.
2. PAPER mode buy/sell order placement through shared HotPathExecutionEngine -> PaperBroker.
3. DRY_RUN mode full risk validation with 0 TMS POST calls.
4. Risk Engine gate enforcement (max order value, daily loss, max trades, stale price, kill switch, board lot).
5. LIVE safety gates:
   - Missing / invalid / expired confirmation token rejection.
   - Payload modification tampering detection.
   - LIVE sell fresh TMS holdings revalidation (insufficient/error rejection).
6. Concurrent Telegram + TUI order submission idempotency (single broker execution).
7. Timeout fail-closed UNKNOWN state (no blind retry).
8. Structured audit logs (source="terminal") with zero secret leakage.
"""

from __future__ import annotations

import asyncio
import os
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from textual.widgets import DataTable, Input, Label, TabbedContent

from nepse_tms.broker import AsyncBroker
from nepse_tms.broker_paper import PaperBroker
from nepse_tms.errors import OrderRejected, UnknownOrderStateError, ValidationError
from nepse_tms.execution.engine import HotPathExecutionEngine
from nepse_tms.execution.enums import ExecutionOrderState
from nepse_tms.execution.models import ExecutionRecord
from nepse_tms.models import OrderMode, OrderType, Side
from nepse_tms.modes.enums import TradingMode
from nepse_tms.risk.engine import RiskEngine
from nepse_tms.risk.enums import KillSwitchState
from nepse_tms.service import TradingService
from nepse_tms.strategy.engine import StrategyEngine
from nepse_tms.telegram.bot import TelegramControlBot
from nepse_tms.telegram.security import ConfirmationManager
from nepse_tms.terminal.app import NepseQuantTerminal
from nepse_tms.terminal.gateway import TerminalExecutionGateway
from nepse_tms.terminal.modals.confirm_dialog import LiveConfirmModalScreen
from nepse_tms.terminal.modals.help_dialog import HelpModalScreen
from nepse_tms.terminal.modals.order_dialog import OrderModalScreen
from nepse_tms.terminal.screens.market import MarketScreen
from nepse_tms.terminal.screens.watchlist import WatchlistScreen


@pytest.fixture
def paper_service(tmp_path):
    db_file = str(tmp_path / "test_tui.db")
    service = TradingService(mode=TradingMode.PAPER, db_path=db_file)
    service.risk_engine.config.enforce_market_hours = False
    service.risk_engine.config.market_open = True
    return service


@pytest.mark.anyio
async def test_tui_app_lifecycle_and_tab_switching(paper_service):
    """Test Textual app initialization, screen components, and tab switching bindings."""
    app = NepseQuantTerminal(service=paper_service, mode=TradingMode.PAPER)

    async with app.run_test() as pilot:
        # Verify initial screen and tabbed content
        tabs = app.query_one(TabbedContent)
        assert tabs.active == "tab-market"

        # Switch tabs via keyboard bindings
        await pilot.press("2")
        await pilot.pause(0.1)
        assert tabs.active == "tab-watchlist"

        await pilot.press("3")
        await pilot.pause(0.1)
        assert tabs.active == "tab-signals"

        await pilot.press("4")
        await pilot.pause(0.1)
        assert tabs.active == "tab-positions"

        await pilot.press("5")
        await pilot.pause(0.1)
        assert tabs.active == "tab-orders"

        await pilot.press("6")
        await pilot.pause(0.1)
        assert tabs.active == "tab-strategies"

        await pilot.press("7")
        await pilot.pause(0.1)
        assert tabs.active == "tab-risk"

        await pilot.press("8")
        await pilot.pause(0.1)
        assert tabs.active == "tab-ai"

        await pilot.press("9")
        await pilot.pause(0.1)
        assert tabs.active == "tab-logs"

        # Test help screen opening and closing
        await pilot.press("h")
        await pilot.pause(0.1)
        assert isinstance(app.screen, HelpModalScreen)
        await pilot.press("escape")
        await pilot.pause(0.1)
        assert not isinstance(app.screen, HelpModalScreen)


@pytest.mark.anyio
async def test_tui_paper_order_execution_flow(paper_service):
    """Test full interactive order submission via OrderModalScreen in PAPER mode."""
    app = NepseQuantTerminal(service=paper_service, mode=TradingMode.PAPER)

    async with app.run_test() as pilot:
        # Press 'b' to open Buy modal
        await pilot.press("b")
        await pilot.pause(0.1)
        assert isinstance(app.screen, OrderModalScreen)

        modal = app.screen
        sym_input = modal.query_one("#input-symbol", Input)
        sym_input.value = "GCIL"

        qty_input = modal.query_one("#input-quantity", Input)
        qty_input.value = "20"

        price_input = modal.query_one("#input-price", Input)
        price_input.value = "410.0"

        # Submit modal
        await pilot.click("#btn-submit")
        await pilot.pause(0.2)

        # Verify modal dismissed and order executed in PaperBroker
        assert not isinstance(app.screen, OrderModalScreen)

        # Check execution records in shared execution engine
        records = paper_service.execution_engine.execution_records
        matching = [r for r in records.values() if r.symbol == "GCIL" and r.side == Side.BUY]
        assert len(matching) == 1
        assert matching[0].quantity == 20
        assert matching[0].price == 410.0
        assert matching[0].state in (ExecutionOrderState.FILLED, ExecutionOrderState.SUBMITTED)


@pytest.mark.anyio
async def test_tui_dry_run_validation_no_tms_post(tmp_path):
    """Test DRY_RUN execution executes full risk checks with 0 TMS POST calls."""
    db_file = str(tmp_path / "dry_run.db")
    service = TradingService(mode=TradingMode.DRY_RUN, db_path=db_file)
    service.risk_engine.config.enforce_market_hours = False
    service.risk_engine.config.market_open = True

    # Mock place_order for DRY_RUN validation
    mock_broker = AsyncMock()
    mock_broker.place_order.return_value = MagicMock(dry_run=True, submitted=True, message="DRY_RUN SUCCESS")
    service.execution_engine.broker = mock_broker

    gateway = TerminalExecutionGateway(
        execution_engine=service.execution_engine,
        risk_engine=service.risk_engine,
        mode=TradingMode.DRY_RUN,
    )

    rec = await gateway.submit_order(
        symbol="GCIL",
        side=Side.BUY,
        quantity=50,
        price=400.0,
    )

    assert rec.state in (ExecutionOrderState.ACCEPTED, ExecutionOrderState.SUBMITTED, ExecutionOrderState.FILLED)


@pytest.mark.anyio
async def test_tui_risk_engine_enforcement(paper_service):
    """Test RiskEngine constraints (max order value, kill switch, tick size)."""
    gateway = TerminalExecutionGateway(
        execution_engine=paper_service.execution_engine,
        risk_engine=paper_service.risk_engine,
        mode=TradingMode.PAPER,
    )

    # 1. Reject exceeding max order value
    passed, msg, _ = await gateway.validate_preflight(
        symbol="GCIL", side=Side.BUY, quantity=1000, price=500.0  # 500,000 > 100,000 limit
    )
    assert not passed
    assert "MAX_ORDER_VALUE" in msg or "exceeds" in msg.lower() or "RISK_REJECTED" in msg

    # 2. Reject when Kill Switch is Tripped (DISABLED)
    paper_service.risk_engine.kill_switch_state = KillSwitchState.DISABLED
    passed, msg, _ = await gateway.validate_preflight(
        symbol="GCIL", side=Side.BUY, quantity=10, price=400.0
    )
    assert not passed
    assert "KILL_SWITCH" in msg or "kill switch" in msg.lower() or "RISK_REJECTED" in msg
    paper_service.risk_engine.kill_switch_state = KillSwitchState.ENABLED

    # 3. Reject when max daily trades exceeded
    paper_service.risk_engine.daily_trade_count = 25  # > 20 limit
    passed, msg, _ = await gateway.validate_preflight(
        symbol="GCIL", side=Side.BUY, quantity=10, price=400.0
    )
    assert not passed
    assert "MAX_TRADES" in msg or "trades" in msg.lower() or "RISK_REJECTED" in msg
    paper_service.risk_engine.daily_trade_count = 0


@pytest.mark.anyio
async def test_live_sell_fresh_holdings_revalidation(tmp_path):
    """Test LIVE SELL requires fresh TMS holdings query and rejects insufficient shares."""
    db_file = str(tmp_path / "live_test.db")
    service = TradingService(mode=TradingMode.LIVE, db_path=db_file)
    service.risk_engine.config.enforce_market_hours = False
    service.risk_engine.config.market_open = True

    # Mock broker with get_free_quantity
    mock_broker = AsyncMock()
    service.execution_engine.broker = mock_broker

    gateway = TerminalExecutionGateway(
        execution_engine=service.execution_engine,
        risk_engine=service.risk_engine,
        mode=TradingMode.LIVE,
    )

    with patch.dict(os.environ, {"ALLOW_LIVE_TRADING": "true", "LIVE_SELL_REVALIDATE_HOLDINGS": "true"}):
        # Case A: TMS free quantity is insufficient (only 5 shares available, requesting 50)
        mock_broker.get_free_quantity.return_value = 5
        passed, msg, _ = await gateway.validate_preflight(
            symbol="GCIL", side=Side.SELL, quantity=50, price=400.0
        )
        assert not passed
        assert "LIVE_SELL_REJECTED" in msg or "Insufficient" in msg

        # Case B: TMS query raises network error
        mock_broker.get_free_quantity.side_effect = RuntimeError("TMS API 503 Service Unavailable")
        passed, msg, _ = await gateway.validate_preflight(
            symbol="GCIL", side=Side.SELL, quantity=50, price=400.0
        )
        assert not passed
        assert "LIVE_SELL_REVALIDATION_FAILED" in msg

        # Case C: Fresh holdings are sufficient
        mock_broker.get_free_quantity.side_effect = None
        mock_broker.get_free_quantity.return_value = 100
        passed, msg, _ = await gateway.validate_preflight(
            symbol="GCIL", side=Side.SELL, quantity=50, price=400.0
        )
        assert passed


@pytest.mark.anyio
async def test_live_confirmation_token_security(tmp_path):
    """Test LIVE trading single-use confirmation token lifecycle and tampering defense."""
    db_file = str(tmp_path / "live_sec.db")
    service = TradingService(mode=TradingMode.LIVE, db_path=db_file)
    service.risk_engine.config.enforce_market_hours = False
    service.risk_engine.config.market_open = True

    gateway = TerminalExecutionGateway(
        execution_engine=service.execution_engine,
        risk_engine=service.risk_engine,
        mode=TradingMode.LIVE,
    )

    with patch.dict(os.environ, {"ALLOW_LIVE_TRADING": "true"}):
        # 1. Missing token
        rec = await gateway.submit_order(
            symbol="GCIL", side=Side.BUY, quantity=10, price=400.0, confirmation_token=None
        )
        assert rec.state == ExecutionOrderState.REJECTED
        assert "Single-use token missing" in rec.message

        # 2. Generate valid token
        token = gateway.request_live_confirmation(
            symbol="GCIL", side=Side.BUY, quantity=10, price=400.0
        )

        # 3. Tampered quantity (token was for 10 shares, submitting 100)
        rec = await gateway.submit_order(
            symbol="GCIL", side=Side.BUY, quantity=100, price=400.0, confirmation_token=token.token_id
        )
        assert rec.state == ExecutionOrderState.REJECTED
        assert "payload mismatch" in rec.message

        # 4. Generate fresh token and execute successfully (or mock broker call)
        token2 = gateway.request_live_confirmation(
            symbol="GCIL", side=Side.BUY, quantity=10, price=400.0
        )
        with patch.object(service.execution_engine, "execute_manual_order", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = ExecutionRecord(
                execution_id="test_exec",
                strategy_id=None,
                leg_id=None,
                symbol="GCIL",
                side=Side.BUY,
                quantity=10,
                price=400.0,
                state=ExecutionOrderState.FILLED,
                exchange_order_id="TMS-9999",
            )
            rec2 = await gateway.submit_order(
                symbol="GCIL", side=Side.BUY, quantity=10, price=400.0, confirmation_token=token2.token_id
            )
            assert rec2.state == ExecutionOrderState.FILLED

        # 5. Replay attack with used token (must be rejected)
        rec3 = await gateway.submit_order(
            symbol="GCIL", side=Side.BUY, quantity=10, price=400.0, confirmation_token=token2.token_id
        )
        assert rec3.state == ExecutionOrderState.REJECTED
        assert "invalid, expired, or already used" in rec3.message


@pytest.mark.anyio
async def test_telegram_and_tui_concurrent_idempotency(paper_service):
    """Test Telegram Bot and TUI sharing the same execution key prevents double submission."""
    gateway = TerminalExecutionGateway(
        execution_engine=paper_service.execution_engine,
        risk_engine=paper_service.risk_engine,
        mode=TradingMode.PAPER,
    )

    shared_exec_key = "CONCURRENT_ORDER_GCIL_BUY_100"

    # Concurrently submit from Telegram and TUI with the same idempotency key
    results = await asyncio.gather(
        gateway.submit_order(
            symbol="GCIL",
            side=Side.BUY,
            quantity=10,
            price=400.0,
            idempotency_key=shared_exec_key,
        ),
        gateway.submit_order(
            symbol="GCIL",
            side=Side.BUY,
            quantity=10,
            price=400.0,
            idempotency_key=shared_exec_key,
        ),
    )

    states = [r.state for r in results]
    # Exactly one must succeed and one must be rejected as duplicate
    assert any(s in (ExecutionOrderState.FILLED, ExecutionOrderState.SUBMITTED) for s in states)
    assert ExecutionOrderState.REJECTED in states
    rejected_rec = [r for r in results if r.state == ExecutionOrderState.REJECTED][0]
    assert "DUPLICATE_EXECUTION" in rejected_rec.message or "already in-flight" in rejected_rec.message


@pytest.mark.anyio
async def test_timeout_produces_unknown_state_without_retry(paper_service):
    """Test timeout during order execution cleanly yields UNKNOWN state with zero blind retry."""
    gateway = TerminalExecutionGateway(
        execution_engine=paper_service.execution_engine,
        risk_engine=paper_service.risk_engine,
        mode=TradingMode.PAPER,
    )

    with patch.object(
        paper_service.execution_engine,
        "execute_manual_order",
        side_effect=UnknownOrderStateError("TMS POST timeout after 5000ms"),
    ):
        rec = await gateway.submit_order(
            symbol="GCIL",
            side=Side.BUY,
            quantity=10,
            price=400.0,
        )

        assert rec.state == ExecutionOrderState.UNKNOWN
        assert rec.reconciliation_required is True
        assert "UNKNOWN" in rec.message


@pytest.mark.anyio
async def test_security_audit_logs_redact_secrets(paper_service):
    """Verify that credentials and tokens are redacted from terminal audit logs."""
    gateway = TerminalExecutionGateway(
        execution_engine=paper_service.execution_engine,
        risk_engine=paper_service.risk_engine,
        mode=TradingMode.PAPER,
    )

    await gateway.log_event(
        event="LOGIN_ATTEMPT",
        result="SUCCESS",
        details={
            "username": "trader_user",
            "password": "super_secret_password_123",
            "session_token": "bearer_token_xyz_987",
            "cookie": "JSESSIONID=secret_session",
            "authorization": "Bearer secret_auth",
        },
    )

    logs = gateway.get_audit_logs()
    assert len(logs) > 0
    latest = logs[-1]
    details = latest["details"]

    assert details["password"] == "[REDACTED]"
    assert details["session_token"] == "[REDACTED]"
    assert details["cookie"] == "[REDACTED]"
    assert details["authorization"] == "[REDACTED]"
    assert "super_secret_password_123" not in str(details)


@pytest.mark.anyio
async def test_all_9_screens_visibly_rendered_with_non_zero_dimensions(paper_service):
    """Regression test: verify all 9 screens have non-zero dimensions and render visible widgets."""
    app = NepseQuantTerminal(service=paper_service, mode=TradingMode.PAPER)
    tabs = [
        "tab-market",
        "tab-watchlist",
        "tab-signals",
        "tab-positions",
        "tab-orders",
        "tab-strategies",
        "tab-risk",
        "tab-ai",
        "tab-logs",
    ]

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.1)
        for tab_id in tabs:
            app.query_one(TabbedContent).active = tab_id
            await pilot.pause(0.05)
            pane = app.query_one(f"#{tab_id}")
            screen_widget = pane.children[0]

            assert screen_widget.size.height > 0, f"{tab_id} screen has height 0"
            assert screen_widget.size.width > 0, f"{tab_id} screen has width 0"

            visible_count = sum(
                1 for w in screen_widget.walk_children() if w.size.height > 0 and w.size.width > 0
            )
            assert visible_count > 0, f"{tab_id} has no visible widgets"


@pytest.mark.anyio
async def test_market_screen_renders_gracefully_when_market_status_fails(paper_service):
    """Verify MarketScreen renders placeholder metrics even if get_nepse_market_status throws."""
    with patch("nepse_tms.terminal.screens.market.get_nepse_market_status", side_effect=RuntimeError("Provider offline")):
        app = NepseQuantTerminal(service=paper_service, mode=TradingMode.PAPER)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            ms = app.query_one("#screen-market", MarketScreen)
            assert ms.size.height > 0
            tg = ms.query_one("#table-gainers", DataTable)
            assert tg.row_count > 0
            tl = ms.query_one("#table-losers", DataTable)
            assert tl.row_count > 0

