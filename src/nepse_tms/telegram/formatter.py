"""
Telegram Rich UI Message and Keyboard Formatter.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def format_main_menu_text() -> str:
    return (
        "<b>NEPSE Fast Trader Control Hub</b> ⚡\n"
        "────────────────────\n"
        "Select an option from the menu below or tap a button to navigate:"
    )


def format_account_dashboard(
    connected: bool,
    account_id: str,
    collateral_total: float,
    collateral_avail: float,
    collateral_used: float,
    portfolio_val: float,
    todays_pnl: float,
) -> str:
    status_str = "🟢 Connected" if connected else "🔴 Disconnected"
    pnl_emoji = "📈" if todays_pnl >= 0 else "📉"
    pnl_sign = "+" if todays_pnl >= 0 else ""

    return "\n".join([
        "💼 <b>TMS ACCOUNT DASHBOARD</b>",
        "────────────────────",
        f"<b>Status:</b> {status_str}",
        f"<b>Account:</b> <code>{account_id}</code>",
        "",
        "💰 <b>Collateral</b>",
        f"• Total: Rs. {collateral_total:,.2f}",
        f"• Available: Rs. {collateral_avail:,.2f}",
        f"• Used: Rs. {collateral_used:,.2f}",
        "",
        f"📊 <b>Portfolio Value:</b> Rs. {portfolio_val:,.2f}",
        f"{pnl_emoji} <b>Today's P/L:</b> {pnl_sign}Rs. {todays_pnl:,.2f}",
    ])


def format_holdings_list(holdings: List[Dict[str, Any]]) -> str:
    if not holdings:
        return "📦 <b>MY HOLDINGS</b>\n\n<i>No depository holdings found.</i>"

    lines = [
        "📦 <b>MY HOLDINGS</b>",
        "────────────────────",
    ]

    for h in holdings:
        symbol = h.get("symbol", "N/A")
        qty = h.get("total_quantity", 0)
        free = h.get("free_quantity", 0)
        avg = h.get("avg_cost", 0.0) or 0.0
        ltp = h.get("ltp") or avg or 100.0
        val = qty * ltp
        pnl = (ltp - avg) * qty if avg > 0 else 0.0
        pnl_sign = "+" if pnl >= 0 else ""

        lines.extend([
            f"<b>{symbol}</b>",
            f"• Qty: {qty} (Free: {free})",
            f"• Avg: Rs. {avg:.1f} | LTP: Rs. {ltp:.1f}",
            f"• Value: Rs. {val:,.1f}",
            f"• P/L: {pnl_sign}Rs. {pnl:,.1f}",
            "",
        ])

    return "\n".join(lines)


def format_live_market(
    index_name: str = "NEPSE Index",
    index_value: float = 2745.2,
    change: float = 18.4,
    pct_change: float = 0.67,
    turnover: float = 4_520_000_000.0,
    volume: int = 12_450_000,
    advancers: int = 142,
    decliners: int = 89,
    unchanged: int = 12,
    market_status: str = "OPEN 🟢",
) -> str:
    change_sign = "+" if change >= 0 else ""
    emoji = "📈" if change >= 0 else "📉"

    return "\n".join([
        f"📊 <b>LIVE MARKET REPORT</b> {emoji}",
        "────────────────────",
        f"<b>Market Status:</b> {market_status}",
        f"<b>{index_name}:</b> {index_value:.2f} ({change_sign}{change:.2f} / {change_sign}{pct_change:.2f}%)",
        f"<b>Turnover:</b> Rs. {turnover / 1e7:.2f} Crore",
        f"<b>Volume:</b> {volume:,} shares",
        "",
        f"🟢 Advancers: {advancers} | 🔴 Decliners: {decliners} | 🟡 Unchanged: {unchanged}",
    ])


def format_top_turnover(items: List[Dict[str, Any]]) -> str:
    if not items:
        items = [
            {"symbol": "NABIL", "turnover": 482_000_000},
            {"symbol": "SHIVM", "turnover": 361_000_000},
            {"symbol": "API", "turnover": 298_000_000},
            {"symbol": "NHPC", "turnover": 274_000_000},
            {"symbol": "UPPER", "turnover": 251_000_000},
        ]

    lines = [
        "🔥 <b>TOP TURNOVER SECURITIES</b>",
        "────────────────────",
    ]

    for idx, item in enumerate(items[:5], 1):
        sym = item.get("symbol", "N/A")
        to = item.get("turnover", 0.0)
        lines.append(f"{idx}. <b>{sym}</b> — Rs. {to / 1e6:.1f}M")

    return "\n".join(lines)


def format_gainers_losers(title: str, items: List[Dict[str, Any]]) -> str:
    if not items:
        return f"<b>{title}</b>\n\n<i>No market data available.</i>"

    lines = [
        f"<b>{title}</b>",
        "────────────────────",
    ]

    for item in items[:5]:
        sym = item.get("symbol", "N/A")
        ltp = item.get("price") or item.get("ltp", 0.0)
        pct = item.get("pct_change", 0.0)
        pct_sign = "+" if pct >= 0 else ""
        lines.append(f"• <b>{sym}</b>: Rs. {ltp:.1f} ({pct_sign}{pct:.2f}%)")

    return "\n".join(lines)


def format_scrip_details(
    symbol: str,
    ltp: float,
    change_pct: float,
    volume: int,
    turnover: float,
    tech_report: Optional[Any] = None,
) -> str:
    change_sign = "+" if change_pct >= 0 else ""
    lines = [
        f"📊 <b>SCRIP OVERVIEW: {symbol}</b>",
        "────────────────────",
        f"<b>LTP:</b> Rs. {ltp:.1f} ({change_sign}{change_pct:.2f}%)",
        f"<b>Volume:</b> {volume:,}",
        f"<b>Turnover:</b> Rs. {turnover / 1e6:.1f}M",
    ]

    if tech_report:
        lines.extend([
            "",
            "<b>Technical Indicators:</b>",
            f"• RSI (14): {tech_report.rsi:.1f}",
            f"• MACD: {tech_report.macd_status}",
            f"• 20 MA: Rs. {tech_report.ma20:.1f}",
            f"• 50 MA: Rs. {tech_report.ma50:.1f}",
            f"• Volume vs Avg: {tech_report.volume_vs_avg_pct:+.1f}%",
        ])

    return "\n".join(lines)


def format_order_review(
    action: str,
    symbol: str,
    side: str,
    quantity: int,
    price: float,
    target: Optional[float] = None,
    stop_loss: Optional[float] = None,
) -> str:
    est_val = quantity * price
    lines = [
        f"⚠️ <b>REVIEW {action.upper()} ORDER</b>",
        "────────────────────",
        f"<b>Symbol:</b> {symbol}",
        f"<b>Side:</b> {side}",
        f"<b>Quantity:</b> {quantity}",
        f"<b>Price:</b> Rs. {price:.1f}",
        f"<b>Estimated Value:</b> Rs. {est_val:,.2f}",
    ]

    if target:
        lines.append(f"<b>Target:</b> Rs. {target:.1f}")
    if stop_loss:
        lines.append(f"<b>Stop Loss:</b> Rs. {stop_loss:.1f}")

    lines.append("\n<i>Tap confirm below to dispatch order to Risk Engine.</i>")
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
        "TMS_CONNECTED": "🟢",
        "TMS_DISCONNECTED": "🔴",
    }
    emoji = emoji_map.get(alert_type.upper(), "🔔")
    return f"<b>{emoji} ALERT: {alert_type.upper()}</b>\n\n{details}"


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


def format_active_strategies_ui(strategies: List[Dict[str, Any]]) -> str:
    if not strategies:
        return "⚡ <b>ACTIVE STRATEGIES</b>\n\n<i>No strategies active.</i>"

    lines = [
        "⚡ <b>ACTIVE STRATEGIES</b>",
        "────────────────────",
    ]

    for s in strategies:
        sid = s.get("strategy_id", "N/A")
        sym = s.get("symbol", "N/A")
        entry = s.get("entry_price", 0.0)
        status = s.get("status", "CREATED")
        lines.append(f"• <b>{sid}</b> ({sym}): Entry Rs. {entry:.1f} | Status: <i>{status}</i>")

    return "\n".join(lines)
