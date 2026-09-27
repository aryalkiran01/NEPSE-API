"""
Telegram Message Formatter.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def format_system_status(
    system_status: str,
    market_data_status: str,
    tms_status: str,
    execution_status: str,
    armed_strategies_count: int,
    kill_switch_state: str,
    circuit_breaker_tripped: bool,
    recent_orders: List[Dict[str, Any]],
) -> str:
    """Format full system status report for Telegram /status command."""
    cb_status = "TRIPPED 🔴" if circuit_breaker_tripped else "NORMAL 🟢"
    ks_status = "ENABLED 🟢" if kill_switch_state == "ENABLED" else "DISABLED (KILL SWITCH ACTIVE) 🔴"

    lines = [
        "<b>SYSTEM STATUS REPORT</b> 📊",
        "────────────────────",
        f"<b>System:</b> {system_status}",
        f"<b>Market Data:</b> {market_data_status}",
        f"<b>TMS Connection:</b> {tms_status}",
        f"<b>Execution Engine:</b> {execution_status}",
        f"<b>Armed Strategies:</b> {armed_strategies_count}",
        f"<b>Kill Switch:</b> {ks_status}",
        f"<b>Circuit Breaker:</b> {cb_status}",
        "",
        "<b>Recent Orders:</b>",
    ]

    if not recent_orders:
        lines.append("<i>No recent orders recorded.</i>")
    else:
        for ord_info in recent_orders[:5]:
            order_id = ord_info.get("execution_id") or ord_info.get("exchange_order_id") or ord_info.get("tms_order_id", "N/A")
            symbol = ord_info.get("symbol", "N/A")
            side = ord_info.get("side", "N/A")
            qty = ord_info.get("quantity", 0)
            price = ord_info.get("price") or ord_info.get("requested_price") or ord_info.get("submitted_price", 0.0)
            state = ord_info.get("status") or ord_info.get("state", "UNKNOWN")
            lines.append(f"• <code>{str(order_id)[:8]}</code> {side} {qty} {symbol} @ Rs {price:.1f} [{state}]")

    return "\n".join(lines)


def format_positions(positions: List[Dict[str, Any]]) -> str:
    """Format holdings / positions for Telegram /positions command."""
    if not positions:
        return "<b>POSITIONS / HOLDINGS</b> 📁\n\n<i>No positions found.</i>"

    lines = [
        "<b>POSITIONS / HOLDINGS</b> 📁",
        "────────────────────",
    ]

    for pos in positions:
        symbol = pos.get("symbol", "N/A")
        total = pos.get("total_quantity", 0)
        free = pos.get("free_quantity", 0)
        cost = pos.get("avg_cost")
        cost_str = f" @ Rs {cost:.1f}" if cost is not None else ""
        lines.append(f"• <b>{symbol}</b>: Total={total} | Free={free}{cost_str}")

    return "\n".join(lines)


def format_orders(orders: List[Dict[str, Any]]) -> str:
    """Format recent orders for Telegram /orders command."""
    if not orders:
        return "<b>RECENT ORDERS</b> 📑\n\n<i>No orders recorded.</i>"

    lines = [
        "<b>RECENT ORDERS</b> 📑",
        "────────────────────",
    ]

    for o in orders[:10]:
        order_id = o.get("execution_id") or o.get("exchange_order_id") or o.get("tms_order_id", "N/A")
        symbol = o.get("symbol", "N/A")
        side = o.get("side", "N/A")
        qty = o.get("quantity", 0)
        price = o.get("price") or o.get("requested_price") or o.get("submitted_price", 0.0)
        state = o.get("status") or o.get("state", "UNKNOWN")
        lines.append(f"• <code>{str(order_id)[:10]}</code> | <b>{symbol}</b> {side} {qty} @ Rs {price:.1f} | <i>{state}</i>")

    return "\n".join(lines)


def format_pnl(pnl_summary: Dict[str, Any]) -> str:
    """Format PnL summary for Telegram /pnl command."""
    realized = pnl_summary.get("realized_pnl", 0.0)
    unrealized = pnl_summary.get("unrealized_pnl", 0.0)
    total_fees = pnl_summary.get("total_fees", 0.0)
    trades = pnl_summary.get("trade_count", 0)
    wins = pnl_summary.get("win_count", 0)
    losses = pnl_summary.get("loss_count", 0)
    win_rate = (wins / trades * 100.0) if trades > 0 else 0.0

    pnl_emoji = "📈🟢" if realized >= 0 else "📉🔴"

    return "\n".join([
        f"<b>P&L LEDGER SUMMARY</b> {pnl_emoji}",
        "────────────────────",
        f"<b>Realized P&L:</b> Rs {realized:,.2f}",
        f"<b>Unrealized P&L:</b> Rs {unrealized:,.2f}",
        f"<b>Total Fees:</b> Rs {total_fees:,.2f}",
        f"<b>Total Trades:</b> {trades}",
        f"<b>Wins / Losses:</b> {wins} / {losses} ({win_rate:.1f}% win rate)",
    ])


def format_history(events: List[Dict[str, Any]]) -> str:
    """Format system / trade history for Telegram /history command."""
    if not events:
        return "<b>SYSTEM HISTORY</b> 📜\n\n<i>No history records found.</i>"

    lines = [
        "<b>RECENT SYSTEM HISTORY</b> 📜",
        "────────────────────",
    ]

    for ev in events[:10]:
        event_type = ev.get("event_type", "EVENT")
        severity = ev.get("severity", "INFO")
        msg = ev.get("message", "")
        timestamp = ev.get("timestamp", "")
        time_str = timestamp.split("T")[-1][:8] if "T" in timestamp else timestamp
        lines.append(f"• [{time_str}] [{severity}] <b>{event_type}</b>: {msg}")

    return "\n".join(lines)


def format_alert(alert_type: str, details: str) -> str:
    """Format alert notification for Telegram."""
    emoji_map = {
        "STRATEGY_ARMED": "🎯",
        "TRIGGER": "🚀",
        "ORDER_SUBMITTED": "📤",
        "ORDER_ACCEPTED": "✅",
        "PARTIAL_FILL": "🌗",
        "FILL": "💰",
        "REJECTION": "❌",
        "UNKNOWN_ORDER": "⚠️",
        "RECONCILIATION": "🔄",
        "KILL_SWITCH": "🚨",
        "CIRCUIT_BREAKER": "⚡",
    }
    emoji = emoji_map.get(alert_type.upper(), "🔔")
    return f"<b>{emoji} ALERT: {alert_type.upper()}</b>\n\n{details}"
