"""
Telegram Alert Notifier.

CRITICAL SAFETY RULE:
Telegram failures must NEVER block execution.
All alert notifications are non-blocking and exception-isolated.
If Telegram is offline, trading logic continues according to safety rules.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

import httpx

from nepse_tms.telegram.formatter import format_alert

logger = logging.getLogger("nepse_tms.telegram.alerts")


class AlertNotifier:
    """
    Non-blocking, exception-isolated Telegram alert sender.
    """

    def __init__(
        self,
        bot_token: Optional[str] = None,
        chat_id: Optional[str] = None,
        client: Optional[httpx.AsyncClient] = None,
        timeout_sec: float = 3.0,
    ) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id
        self._external_client = client
        self._internal_client: Optional[httpx.AsyncClient] = None
        self.timeout_sec = timeout_sec

    def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._internal_client is None or self._internal_client.is_closed:
            self._internal_client = httpx.AsyncClient(timeout=self.timeout_sec)
        return self._internal_client

    async def close(self) -> None:
        """Close internal HTTP client if owned."""
        if self._internal_client is not None and not self._internal_client.is_closed:
            await self._internal_client.aclose()
            self._internal_client = None

    async def send_alert_async(self, alert_type: str, details: str) -> bool:
        """
        Send an alert message asynchronously to Telegram.
        Guaranteed to NEVER raise an exception.
        """
        if not self.bot_token or not self.chat_id:
            logger.debug("Telegram credentials not configured; alert '%s' skipped.", alert_type)
            return False

        message_text = format_alert(alert_type, details)
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": message_text,
            "parse_mode": "HTML",
        }

        try:
            client = self._get_client()
            resp = await client.post(url, json=payload, timeout=self.timeout_sec)
            if resp.status_code != 200:
                logger.warning(
                    "Telegram alert failed (%s status %d): %s",
                    alert_type,
                    resp.status_code,
                    resp.text,
                )
                return False
            return True
        except Exception as exc:
            logger.warning("Telegram alert delivery exception (%s): %s", alert_type, exc)
            return False

    def send_alert(self, alert_type: str, details: str) -> None:
        """
        Fire-and-forget alert invocation.
        Spawns a background task if an asyncio loop is running.
        """
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.send_alert_async(alert_type, details))
        except RuntimeError:
            # No running loop; fallback to silent ignore
            logger.debug("No active loop to dispatch Telegram alert '%s'", alert_type)

    # -----------------------------------------------------------------
    # Specialized Alert Handlers
    # -----------------------------------------------------------------

    async def on_strategy_armed(self, strategy_id: str, symbol: str, details: str) -> bool:
        return await self.send_alert_async(
            "STRATEGY_ARMED", f"Strategy <b>{strategy_id}</b> for <b>{symbol}</b> is ARMED.\n{details}"
        )

    async def on_trigger(self, strategy_id: str, symbol: str, trigger_price: float) -> bool:
        return await self.send_alert_async(
            "TRIGGER", f"Strategy <b>{strategy_id}</b> triggered for <b>{symbol}</b> @ Rs {trigger_price:.1f}!"
        )

    async def on_order_submitted(self, execution_id: str, symbol: str, side: str, qty: int, price: float) -> bool:
        return await self.send_alert_async(
            "ORDER_SUBMITTED",
            f"Order <code>{execution_id}</code>: {side} {qty} <b>{symbol}</b> @ Rs {price:.1f} submitted to broker.",
        )

    async def on_order_accepted(self, execution_id: str, tms_order_id: str) -> bool:
        return await self.send_alert_async(
            "ORDER_ACCEPTED", f"Order <code>{execution_id}</code> accepted by TMS (Order ID: <code>{tms_order_id}</code>)."
        )

    async def on_partial_fill(self, execution_id: str, filled_qty: int, total_qty: int, price: float) -> bool:
        return await self.send_alert_async(
            "PARTIAL_FILL",
            f"Order <code>{execution_id}</code> partially filled: {filled_qty}/{total_qty} shares @ Rs {price:.1f}.",
        )

    async def on_fill(self, execution_id: str, filled_qty: int, price: float) -> bool:
        return await self.send_alert_async(
            "FILL", f"Order <code>{execution_id}</code> FILLED! Total {filled_qty} shares @ Rs {price:.1f}."
        )

    async def on_rejection(self, execution_id: str, reason: str) -> bool:
        return await self.send_alert_async(
            "REJECTION", f"Order <code>{execution_id}</code> REJECTED!\nReason: {reason}"
        )

    async def on_unknown_order(self, execution_id: str, reason: str) -> bool:
        return await self.send_alert_async(
            "UNKNOWN_ORDER", f"Order <code>{execution_id}</code> marked UNKNOWN!\nReason: {reason}"
        )

    async def on_reconciliation(self, details: str) -> bool:
        return await self.send_alert_async("RECONCILIATION", f"Reconciliation state report:\n{details}")

    async def on_reconciliation_failure(self, reason: str) -> bool:
        return await self.send_alert_async("RECONCILIATION_FAILURE", f"Reconciliation FAILED!\nReason: {reason}")

    async def on_kill_switch(self, state_name: str, triggered_by: str = "User") -> bool:
        return await self.send_alert_async(
            "KILL_SWITCH", f"Global Kill Switch state changed to <b>{state_name}</b> by {triggered_by}."
        )

    async def on_circuit_breaker(self, failure_count: int, window_sec: float) -> bool:
        return await self.send_alert_async(
            "CIRCUIT_BREAKER",
            f"⚡ Circuit Breaker TRIPPED! Experienced {failure_count} failures in {window_sec}s. Automated trading halted!",
        )

    async def on_automation_disabled(self, reason: str) -> bool:
        return await self.send_alert_async("AUTOMATION_DISABLED", f"🛑 Automated trading DISABLED!\nReason: {reason}")

    async def on_automation_resumed(self, reason: str) -> bool:
        return await self.send_alert_async("AUTOMATION_RESUMED", f"🟢 Automated trading RESUMED.\nDetails: {reason}")

    async def on_tms_disconnected(self, reason: str) -> bool:
        return await self.send_alert_async("TMS_DISCONNECTED", f"🔴 TMS Disconnected!\nReason: {reason}")

    async def on_market_data_stale(self, reason: str) -> bool:
        return await self.send_alert_async("MARKET_DATA_STALE", f"⚠️ Market Data Stale / Unsafe!\nReason: {reason}")

    async def on_database_failure(self, reason: str) -> bool:
        return await self.send_alert_async("DATABASE_FAILURE", f"🚨 Database Failure Detected!\nReason: {reason}")

    async def on_repeated_execution_failures(self, count: int, reason: str) -> bool:
        return await self.send_alert_async(
            "REPEATED_EXECUTION_FAILURES",
            f"⚡ Repeated Execution Failures ({count} consecutive errors)!\nReason: {reason}",
        )

