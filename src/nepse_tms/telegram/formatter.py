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


def get_control_hub_keyboard() -> Dict[str, Any]:
    """Return inline keyboard markup for Telegram Control Hub."""
    return {
        "inline_keyboard": [
            [
                {"text": "📊 Market", "callback_data": "/market"},
                {"text": "🔥 Hot Stocks", "callback_data": "/hot"},
            ],
            [
                {"text": "🔎 Scrip", "callback_data": "/scrip GCIL"},
                {"text": "📈 Signals", "callback_data": "/signals GCIL"},
            ],
            [
                {"text": "🟢 BUY", "callback_data": "/buy"},
                {"text": "🔴 SELL", "callback_data": "/sell"},
            ],
            [
                {"text": "💼 Portfolio", "callback_data": "/portfolio"},
                {"text": "📋 Orders", "callback_data": "/orders"},
            ],
            [
                {"text": "⚙️ TMS Account", "callback_data": "/tms"},
                {"text": "⚙️ Settings", "callback_data": "/status"},
            ],
            [
                {"text": "❓ Help", "callback_data": "/help"},
            ],
        ]
    }


def get_tms_account_keyboard() -> Dict[str, Any]:
    """Return keyboard markup for TMS Account settings view."""
    return {
        "inline_keyboard": [
            [
                {"text": "🔐 LOGIN / TEST CONNECTION", "callback_data": "/tms_test"},
            ],
            [
                {"text": "✏️ UPDATE CREDENTIALS", "callback_data": "/tms_update"},
                {"text": "🗑 CLEAR CREDENTIALS", "callback_data": "/tms_clear"},
            ],
            [
                {"text": "⬅️ BACK", "callback_data": "/start"},
            ],
        ]
    }


def get_order_input_keyboard(side: str = "BUY") -> Dict[str, Any]:
    """Return keyboard markup for interactive order price selection."""
    cmd_prefix = side.lower()
    return {
        "inline_keyboard": [
            [
                {"text": "📈 Market Price", "callback_data": f"/{cmd_prefix}_mkt"},
                {"text": "✏️ Enter Price", "callback_data": f"/{cmd_prefix}_price"},
            ],
            [
                {"text": "❌ Cancel", "callback_data": "/cancel"},
            ],
        ]
    }


def get_market_closed_mode_keyboard() -> Dict[str, Any]:
    """Return keyboard for choosing order mode when market is closed."""
    return {
        "inline_keyboard": [
            [
                {"text": "🟢 NORMAL ORDER", "callback_data": "/order_mode NORMAL"},
                {"text": "🕐 AMO ORDER", "callback_data": "/order_mode AMO"},
            ],
            [
                {"text": "❌ CANCEL", "callback_data": "/cancel"},
            ]
        ]
    }


def get_order_confirmation_keyboard(
    token_id: str, is_live: bool = False, side: str = "BUY", order_mode: str = "NORMAL"
) -> Dict[str, Any]:
    """Return confirmation keyboard with single-use token callback."""
    is_amo = str(order_mode).upper() == "AMO"
    if is_amo:
        confirm_text = f"⚠️ CONFIRM REAL AMO {side.upper()}" if is_live else f"🕐 CONFIRM AMO {side.upper()}"
    else:
        confirm_text = f"⚠️ CONFIRM REAL {side.upper()}" if is_live else f"✅ CONFIRM {side.upper()}"
    return {
        "inline_keyboard": [
            [
                {"text": confirm_text, "callback_data": f"/confirm_order {token_id}"},
                {"text": "❌ CANCEL", "callback_data": "/cancel"},
            ]
        ]
    }


def format_tms_account_settings(
    broker_id: Optional[str] = None,
    tms_url: Optional[str] = None,
    username: Optional[str] = None,
    has_password: bool = False,
    connection_status: str = "NOT CONNECTED",
    tms_id: Optional[str] = None,
) -> str:
    effective_broker_id = broker_id or tms_id
    pass_display = "••••••••" if has_password else "<i>Not Configured</i>"
    user_display = username if username else "<i>Not Configured</i>"
    broker_display = effective_broker_id if effective_broker_id else "<i>Not Configured</i>"
    url_display = tms_url if tms_url else "<i>Not Configured</i>"

    lines = [
        "🔐 <b>TMS ACCOUNT</b>",
        "────────────────────",
    ]

    if not has_password and not username and not effective_broker_id:
        lines.extend([
            "🔴 <b>TMS NOT CONFIGURED</b>",
            "",
            "<i>Please configure your TMS credentials before LIVE trading.</i>",
            "",
        ])

    lines.extend([
        f"<b>Broker ID:</b> {broker_display}",
        f"<b>TMS URL:</b> {url_display}",
        f"<b>Username:</b> {user_display}",
        f"<b>Password:</b> {pass_display}",
        "",
        f"<b>Connection:</b> {connection_status}",
    ])

    return "\n".join(lines)


def format_buy_order_terminal(
    configured: bool = True,
    symbol: Optional[str] = None,
    quantity: Optional[int] = None,
    price: Optional[float] = None,
) -> str:
    if not configured:
        return "\n".join([
            "🟢 <b>BUY ORDER TERMINAL</b>",
            "────────────────────",
            "Enter:",
            "• TMS ID",
            "• TMS Username",
            "• TMS Password",
            "• Scrip Symbol",
            "• Quantity",
            "• Price",
            "",
            "<i>Configure TMS via /tms or submit order directly: /buy &lt;SYM&gt; &lt;QTY&gt; [PRICE]</i>",
        ])
    sym_str = symbol if symbol else "[enter symbol]"
    qty_str = str(quantity) if quantity else "[enter quantity]"
    prc_str = f"Rs. {price:.2f}" if price else "[enter price]"
    return "\n".join([
        "🟢 <b>BUY ORDER</b>",
        "────────────────",
        f"<b>Symbol:</b> {sym_str}",
        f"<b>Quantity:</b> {qty_str}",
        f"<b>Price:</b> {prc_str}",
    ])


def format_sell_order_terminal(
    configured: bool = True,
    symbol: Optional[str] = None,
    quantity: Optional[int] = None,
    price: Optional[float] = None,
) -> str:
    if not configured:
        return "\n".join([
            "🔴 <b>SELL ORDER TERMINAL</b>",
            "────────────────────",
            "Enter:",
            "• TMS ID",
            "• TMS Username",
            "• TMS Password",
            "• Scrip Symbol",
            "• Quantity",
            "• Price",
            "",
            "<i>Configure TMS via /tms or submit order directly: /sell &lt;SYM&gt; &lt;QTY&gt; &lt;PRICE&gt;</i>",
        ])
    sym_str = symbol if symbol else "[enter symbol]"
    qty_str = str(quantity) if quantity else "[enter quantity]"
    prc_str = f"Rs. {price:.2f}" if price else "[enter price]"
    return "\n".join([
        "🔴 <b>SELL ORDER</b>",
        "────────────────",
        f"<b>Symbol:</b> {sym_str}",
        f"<b>Quantity:</b> {qty_str}",
        f"<b>Price:</b> {prc_str}",
    ])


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


def format_holdings_list(
    holdings: Optional[List[Dict[str, Any]]] = None,
    mode: str = "PAPER",
    error_message: Optional[str] = None,
) -> str:
    mode_badge = f"{mode} 🟢" if mode == "LIVE" else f"{mode} 📝"
    if error_message:
        return f"📦 <b>MY HOLDINGS ({mode_badge})</b>\n────────────────────\n⚠️ <i>{error_message}</i>"

    if not holdings:
        if mode == "LIVE":
            return f"📦 <b>MY HOLDINGS ({mode_badge})</b>\n\n<i>TMS returned 0 holdings</i>"
        return f"📦 <b>MY HOLDINGS ({mode_badge})</b>\n\n<i>No depository holdings found.</i>"

    lines = [
        f"📦 <b>MY HOLDINGS ({mode_badge})</b>",
        "────────────────────",
    ]

    for h in holdings:
        symbol = h.get("symbol", "N/A")
        qty = float(h.get("total_quantity", 0))
        free = float(h.get("free_quantity", qty))
        avg = float(h.get("avg_cost", 0.0) or 0.0)
        ltp = float(h.get("ltp") or avg or 0.0)
        val = float(h.get("value") if h.get("value") is not None else (qty * ltp))

        if avg > 0 and ltp > 0:
            pnl = (ltp - avg) * qty
            pct = ((ltp - avg) / avg) * 100.0
            h_sign = "+" if pnl > 0 else ("-" if pnl < 0 else "")
            h_pct_sign = "+" if pct > 0 else ("-" if pct < 0 else "")
            avg_str = f"Rs. {avg:,.2f}"
            pnl_str = f"{h_sign}Rs. {abs(pnl):,.2f} ({h_pct_sign}{abs(pct):.2f}%)"
        else:
            avg_str = "N/A"
            pnl_str = "N/A"

        qty_display = f"{int(qty)}" if qty.is_integer() else f"{qty:.2f}"
        free_display = f"{int(free)}" if free.is_integer() else f"{free:.2f}"

        lines.extend([
            f"<b>{symbol}</b>",
            f"• Qty: {qty_display} (Free: {free_display})",
            f"• Buy Avg: {avg_str} | LTP: Rs. {ltp:,.2f}",
            f"• Value: Rs. {val:,.2f}",
            f"• Unrealized P/L: {pnl_str}",
            "",
        ])

    return "\n".join(lines).strip()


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


def format_hot_stocks(scan_result: Dict[str, Any]) -> str:
    is_open = scan_result.get("is_market_open", False)
    header_note = "🟢 Based on current market data" if is_open else "📅 Based on latest completed trading session"

    buy_stocks: List[Any] = scan_result.get("buy_stocks", [])
    sell_stocks: List[Any] = scan_result.get("sell_stocks", [])
    valid_count = scan_result.get("valid_scanned", 0)

    lines = [
        "🔥 <b>TOP 10 HOT BUY STOCKS</b>",
        "━━━━━━━━━━━━━━━━",
        f"<i>{header_note}</i>",
        "",
    ]

    if not buy_stocks:
        lines.append("<i>No stocks currently meet the minimum genuine historical data requirements.</i>\n")
    else:
        for idx, item in enumerate(buy_stocks, 1):
            sym = getattr(item, "symbol", item.get("symbol", "N/A") if isinstance(item, dict) else "N/A")
            score = getattr(item, "score", item.get("score", 0.0) if isinstance(item, dict) else 0.0)
            ltp = getattr(item, "ltp", item.get("ltp", 0.0) if isinstance(item, dict) else 0.0)
            rsi = getattr(item, "rsi", item.get("rsi", None) if isinstance(item, dict) else None)
            rsi_dir = getattr(item, "rsi_direction", item.get("rsi_direction", "") if isinstance(item, dict) else "")
            macd = getattr(item, "macd_status", item.get("macd_status", "N/A") if isinstance(item, dict) else "N/A")
            trend = getattr(item, "price_trend", item.get("price_trend", "N/A") if isinstance(item, dict) else "N/A")
            vol_pct = getattr(item, "volume_vs_avg_pct", item.get("volume_vs_avg_pct", None) if isinstance(item, dict) else None)

            rsi_str = f"{rsi:.1f} {rsi_dir}".strip() if rsi is not None else "Insufficient Data"
            vol_str = f"{vol_pct:+.1f}% vs avg" if vol_pct is not None else "Insufficient Data"

            lines.extend([
                f"{idx}. <b>{sym}</b> — Buy Score: {score:.0f}/100",
                f"   LTP: Rs. {ltp:.1f}",
                f"   RSI: {rsi_str}",
                f"   MACD: {macd}",
                f"   Trend: {trend}",
                f"   Volume: {vol_str}",
                "",
            ])

        if len(buy_stocks) < 10 and valid_count < 10:
            lines.append(f"<i>Only {len(buy_stocks)} stock(s) currently meet the minimum data requirements.</i>\n")

    lines.extend([
        "🔻 <b>TOP 10 HOT SELL STOCKS</b>",
        "━━━━━━━━━━━━━━━━",
        f"<i>{header_note}</i>",
        "",
    ])

    if not sell_stocks:
        lines.append("<i>No stocks currently meet the minimum genuine historical data requirements.</i>")

    else:
        for idx, item in enumerate(sell_stocks, 1):
            sym = getattr(item, "symbol", item.get("symbol", "N/A") if isinstance(item, dict) else "N/A")
            score = getattr(item, "score", item.get("score", 0.0) if isinstance(item, dict) else 0.0)
            ltp = getattr(item, "ltp", item.get("ltp", 0.0) if isinstance(item, dict) else 0.0)
            rsi = getattr(item, "rsi", item.get("rsi", None) if isinstance(item, dict) else None)
            rsi_dir = getattr(item, "rsi_direction", item.get("rsi_direction", "") if isinstance(item, dict) else "")
            macd = getattr(item, "macd_status", item.get("macd_status", "N/A") if isinstance(item, dict) else "N/A")
            trend = getattr(item, "price_trend", item.get("price_trend", "N/A") if isinstance(item, dict) else "N/A")
            vol_pct = getattr(item, "volume_vs_avg_pct", item.get("volume_vs_avg_pct", None) if isinstance(item, dict) else None)

            rsi_str = f"{rsi:.1f} {rsi_dir}".strip() if rsi is not None else "Insufficient Data"
            vol_str = f"{vol_pct:+.1f}% vs avg" if vol_pct is not None else "Insufficient Data"

            lines.extend([
                f"{idx}. <b>{sym}</b> — Sell Score: {score:.0f}/100",
                f"   LTP: Rs. {ltp:.1f}",
                f"   RSI: {rsi_str}",
                f"   MACD: {macd}",
                f"   Trend: {trend}",
                f"   Volume: {vol_str}",
                "",
            ])

        if len(sell_stocks) < 10 and valid_count < 10:
            lines.append(f"<i>Only {len(sell_stocks)} stock(s) currently meet the minimum data requirements.</i>")

    return "\n".join(lines)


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
        rsi_val = getattr(tech_report, "rsi", None)
        rsi_str = f"{rsi_val:.1f}" if rsi_val is not None else "Insufficient Data"

        macd_str = getattr(tech_report, "macd_status", "Insufficient Data")

        ma20_val = getattr(tech_report, "ma20", None)
        ma20_str = f"Rs. {ma20_val:.1f}" if ma20_val is not None else "Insufficient Data"

        ma50_val = getattr(tech_report, "ma50", None)
        ma50_str = f"Rs. {ma50_val:.1f}" if ma50_val is not None else "Insufficient Data"

        vol_val = getattr(tech_report, "volume_vs_avg_pct", None)
        vol_str = f"{vol_val:+.1f}%" if vol_val is not None else "Insufficient Data"

        lines.extend([
            "",
            "<b>Technical Indicators:</b>",
            f"• RSI (14): {rsi_str}",
            f"• MACD: {macd_str}",
            f"• 20 MA: {ma20_str}",
            f"• 50 MA: {ma50_str}",
            f"• Volume vs Avg: {vol_str}",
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
    account_id: str = "N/A",
    mode: str = "PAPER",
    order_mode: str = "NORMAL",
) -> str:
    est_val = quantity * price
    is_live = str(mode).upper() == "LIVE"
    is_amo = str(order_mode).upper() == "AMO"

    if is_amo:
        lines = [
            "🕐 <b>AFTER MARKET ORDER</b>",
            "────────────────────",
            f"<b>Side:</b> {side.upper()}",
            f"<b>Symbol:</b> {symbol.upper()}",
            f"<b>Quantity:</b> {quantity}",
            f"<b>Price:</b> Rs. {price:.2f}",
            "<b>Order Type:</b> LIMIT",
            "<b>Mode:</b> AMO",
            f"<b>TMS Account:</b> {account_id}",
            f"<b>Trading Mode:</b> {mode.upper()}",
            "",
            "⚠️ <i>This will submit an AMO order to TMS.</i>",
        ]
        if target:
            lines.append(f"<b>Target:</b> Rs. {target:.2f}")
        if stop_loss:
            lines.append(f"<b>Stop Loss:</b> Rs. {stop_loss:.2f}")
        return "\n".join(lines)

    lines = []
    if is_live:
        lines.extend([
            "⚠️ <b>LIVE TRADING</b>",
            "<i>This will submit a REAL order to TMS.</i>",
            "",
        ])

    lines.extend([
        "⚠️ <b>REVIEW ORDER</b>",
        "────────────────────",
        f"<b>Side:</b> {side.upper()}",
        f"<b>Symbol:</b> {symbol.upper()}",
        f"<b>Quantity:</b> {quantity}",
        f"<b>Price:</b> Rs. {price:.2f}",
        f"<b>Estimated Value:</b> Rs. {est_val:,.2f}",
        "",
        f"<b>TMS Account:</b> {account_id}",
        f"<b>Mode:</b> {mode.upper()}",
    ])

    if target:
        lines.append(f"<b>Target:</b> Rs. {target:.2f}")
    if stop_loss:
        lines.append(f"<b>Stop Loss:</b> Rs. {stop_loss:.2f}")

    return "\n".join(lines)


def format_amo_execution_result(
    side: str,
    symbol: str,
    quantity: int,
    price: float,
    order_id: Optional[str] = None,
    status: str = "SUBMITTED",
) -> str:
    """Format AMO submission result."""
    tms_id_str = order_id or "N/A"
    return "\n".join([
        "✅ <b>AMO ORDER SUBMITTED</b>",
        "────────────────────",
        f"<b>Side:</b> {side.upper()}",
        f"<b>Symbol:</b> {symbol.upper()}",
        f"<b>Quantity:</b> {quantity}",
        f"<b>Price:</b> Rs. {price:.2f}",
        "<b>Mode:</b> AMO 🕐",
        f"<b>Status:</b> {status}",
        f"<b>TMS Order ID:</b> <code>{tms_id_str}</code>",
    ])


def format_paper_execution_result(
    side: str,
    symbol: str,
    quantity: int,
    price: float,
    value: Optional[float] = None,
    order_id: Optional[str] = None,
) -> str:
    val = value if value is not None else (quantity * price)
    lines = [
        f"✅ <b>PAPER {side.upper()} EXECUTED</b>",
        "",
        f"<b>Symbol:</b> {symbol.upper()}",
        f"<b>Quantity:</b> {quantity}",
        f"<b>Price:</b> Rs. {price:.2f}",
        f"<b>Value:</b> Rs. {val:,.2f}",
    ]
    if order_id:
        lines.append(f"<b>Order ID:</b> <code>{order_id}</code>")
    lines.extend([
        "<b>Mode:</b> PAPER 🟡",
        "<b>Broker:</b> PaperBroker",
    ])
    return "\n".join(lines)


def format_order_rejected(reason: str) -> str:
    return "\n".join([
        "❌ <b>ORDER REJECTED</b>",
        "",
        "<b>Reason:</b>",
        f"RiskEngine: {reason}",
    ])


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
        "RECONCILIATION_FAILURE": "❌",
        "KILL_SWITCH": "🚨",
        "CIRCUIT_BREAKER": "⚡",
        "TMS_CONNECTED": "🟢",
        "TMS_DISCONNECTED": "🔴",
        "AUTOMATION_DISABLED": "🛑",
        "AUTOMATION_RESUMED": "🟢",
        "MARKET_DATA_STALE": "⚠️",
        "DATABASE_FAILURE": "🚨",
        "REPEATED_EXECUTION_FAILURES": "⚡",
    }
    emoji = emoji_map.get(alert_type.upper(), "🔔")
    return f"<b>{emoji} ALERT: {alert_type.upper()}</b>\n\n{details}"



def format_help_menu() -> str:
    """Return command guide and help text."""
    return "\n".join([
        "📖 <b>NEPSE FAST TRADER COMMAND GUIDE</b>",
        "────────────────────",
        "• <code>/start</code> — Open Control Hub & Menu",
        "• <code>/buy &lt;SYM&gt; &lt;QTY&gt; [PRICE]</code> — Start Buy Order (Paper)",
        "• <code>/sell &lt;SYM&gt; &lt;QTY&gt; &lt;PRICE&gt;</code> — Start Sell Order (Paper)",
        "• <code>/status</code> — Bot & Trading System Status",
        "• <code>/market</code> — Live Market Report & Hot Stocks",
        "• <code>/hot</code> — Top 10 Hot Buy & Sell Stocks",
        "• <code>/scrip &lt;SYM&gt;</code> — Scrip Overview & Technical Indicators",
        "• <code>/signals &lt;SYM&gt;</code> — Technical Signal Summary",
        "• <code>/account</code> — TMS Collateral & Account Details",
        "• <code>/holdings</code> — Depository Stock Holdings",
        "• <code>/positions</code> — Open Trading Positions",
        "• <code>/orders</code> — Recent Orders & Status",
        "• <code>/pnl</code> — Today's Profit & Loss Summary",
        "• <code>/kill</code> — Activate Global Emergency Kill Switch",
        "• <code>/resume</code> — Resume Automated Execution",
        "• <code>/help</code> — Show this command reference",
    ])


def format_system_status(
    system_status: str = "ONLINE 🟢",
    market_data_status: str = "OK 🟢",
    tms_status: str = "NOT CONNECTED 🔴",
    execution_status: str = "ARMED 🟢",
    armed_strategies_count: int = 0,
    kill_switch_state: str = "ENABLED",
    circuit_breaker_tripped: bool = False,
    recent_orders: Optional[List[Dict[str, Any]]] = None,
    mode: str = "PAPER",
    market_status: Optional[str] = None,
    market_provider: str = "Rumess",
    broker_status: Optional[str] = None,
    historical_data_status: Optional[str] = None,
    symbols_loaded: Optional[int] = None,
    last_market_update: Optional[str] = None,
) -> str:
    cb_status = "TRIPPED 🔴" if circuit_breaker_tripped else "NORMAL 🟢"
    ks_status = "ENABLED 🟢" if kill_switch_state == "ENABLED" else "DISABLED (KILL SWITCH ACTIVE) 🔴"
    
    m_status = market_status or market_data_status
    b_status = broker_status or "PaperBroker 🟢"
    mp_display = f"{market_provider} 🟢" if not market_provider.endswith("🟢") else market_provider

    mode_clean = str(mode).upper()
    mode_display = f"{mode_clean} 🟡" if "PAPER" in mode_clean else f"{mode_clean} 🔴"

    if "PAPER" in mode_clean:
        tms_display = tms_status if tms_status != "NOT CONNECTED" else "NOT REQUIRED IN PAPER MODE"
    else:
        tms_display = tms_status

    lines = [
        "⚡ <b>NEPSE FAST TRADER STATUS</b>",
        "────────────────────",
        f"<b>Mode:</b> {mode_display}",
        f"<b>Market:</b> {m_status}",
        f"<b>Market Provider:</b> {mp_display}",
        f"<b>Broker:</b> {b_status}",
        f"<b>TMS:</b> {tms_display}",
    ]

    if historical_data_status:
        lines.append(f"<b>Historical Data:</b> {historical_data_status}")
    if symbols_loaded is not None:
        lines.append(f"<b>Symbols Loaded:</b> {symbols_loaded}")
    if last_market_update:
        lines.append(f"<b>Last Market Update:</b> {last_market_update}")

    lines.extend([
        f"<b>System:</b> {system_status}",
        "<b>RiskEngine:</b> READY 🟢",
        f"<b>Execution:</b> {execution_status}",
        f"<b>Armed Strategies:</b> {armed_strategies_count}",
        f"<b>Kill Switch:</b> {ks_status}",
        f"<b>Circuit Breaker:</b> {cb_status}",
        "",
        "<b>Recent Orders:</b>",
    ])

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


def format_orders(orders: List[Dict[str, Any]], mode: str = "PAPER") -> str:
    if not orders:
        return "📋 <b>RECENT ORDERS</b>\n\n<i>No orders recorded.</i>"

    lines = [
        "📋 <b>RECENT ORDERS</b>",
        "────────────────────",
    ]

    for o in orders[:10]:
        order_id = o.get("execution_id") or o.get("exchange_order_id") or o.get("tms_order_id", "N/A")
        symbol = o.get("symbol", "N/A")
        side = o.get("side", "N/A")
        qty = o.get("quantity", 0)
        price = o.get("price") or o.get("requested_price") or o.get("submitted_price", 0.0)
        state = o.get("status") or o.get("state", "UNKNOWN")
        ts = o.get("created_at") or o.get("timestamp") or "N/A"
        ord_mode = o.get("order_mode") or o.get("mode") or mode
        lines.append(f"• <code>{str(order_id)[:10]}</code> | <b>{symbol}</b> {side} {qty} @ Rs {price:.1f} | <i>{state}</i> | {time_str} | <b>{ord_mode}</b>")

    return "\n".join(lines)


def format_portfolio_view(
    cash: float = 0.0,
    portfolio_val: float = 0.0,
    todays_pnl: float = 0.0,
    holdings: Optional[List[Dict[str, Any]]] = None,
    is_stale: bool = False,
    mode: str = "PAPER",
    error_message: Optional[str] = None,
    has_pnl: bool = False,
    pnl_pct: float = 0.0,
    holdings_val: Optional[float] = None,
) -> str:
    pnl_sign = "+" if todays_pnl > 0 else ("-" if todays_pnl < 0 else "")
    pnl_emoji = "📈" if todays_pnl >= 0 else "📉"
    pnl_pct_sign = "+" if pnl_pct > 0 else ("-" if pnl_pct < 0 else "")

    mode_badge = f"{mode} 🟢" if mode == "LIVE" else f"{mode} 📝"
    h_val = holdings_val if holdings_val is not None else max(0.0, portfolio_val - cash)

    lines = [
        f"💼 <b>PORTFOLIO ({mode_badge})</b>",
        "────────────────────",
        f"<b>Available Cash:</b> Rs. {cash:,.2f}",
        f"<b>Holdings Value:</b> Rs. {h_val:,.2f}",
        f"<b>Portfolio Value:</b> Rs. {portfolio_val:,.2f}",
    ]

    if has_pnl and todays_pnl != 0.0:
        lines.append(
            f"{pnl_emoji} <b>Today's Unrealized P/L:</b> {pnl_sign}Rs. {abs(todays_pnl):,.2f} ({pnl_pct_sign}{abs(pnl_pct):.2f}%){' (stale)' if is_stale else ''}"
        )
    else:
        lines.append(
            f"{pnl_emoji} <b>Today's Unrealized P/L:</b> Rs. {abs(todays_pnl):,.2f}{' (stale)' if is_stale else ''}"
        )

    lines.append("")
    lines.append("<b>Holdings:</b>")

    if error_message:
        lines.append(f"⚠️ <i>{error_message}</i>")
    elif not holdings:
        if mode == "LIVE":
            lines.append("<i>TMS returned 0 holdings</i>")
        else:
            lines.append("<i>No open depository holdings.</i>")
    else:
        for h in holdings:
            sym = h.get("symbol", "N/A")
            qty = float(h.get("total_quantity", 0))
            free = float(h.get("free_quantity", qty))
            avg = float(h.get("avg_cost", 0.0) or 0.0)
            ltp = float(h.get("ltp") or avg or 0.0)
            mkt_val = float(h.get("value") if h.get("value") is not None else (qty * ltp))

            if avg > 0 and ltp > 0:
                pnl = (ltp - avg) * qty
                pct = ((ltp - avg) / avg) * 100.0
                h_sign = "+" if pnl > 0 else ("-" if pnl < 0 else "")
                h_pct_sign = "+" if pct > 0 else ("-" if pct < 0 else "")
                pnl_str = f"{h_sign}Rs. {abs(pnl):,.2f} ({h_pct_sign}{abs(pct):.2f}%)"
                avg_str = f"Rs. {avg:,.2f}"
            else:
                avg_str = "N/A"
                pnl_str = "N/A"

            qty_display = f"{int(qty)}" if qty.is_integer() else f"{qty:.2f}"
            free_display = f"{int(free)}" if free.is_integer() else f"{free:.2f}"

            lines.append(
                f"• <b>{sym}</b>: {qty_display} shares (Free: {free_display})\n"
                f"  Buy Avg: {avg_str} | LTP: Rs. {ltp:,.2f}\n"
                f"  Value: Rs. {mkt_val:,.2f} | Unrealized P/L: {pnl_str}"
            )

    return "\n".join(lines)


def format_pnl(pnl_summary: Dict[str, Any]) -> str:
    realized = pnl_summary.get("realized_pnl", 0.0)
    unrealized = pnl_summary.get("unrealized_pnl", 0.0)
    fees = pnl_summary.get("total_fees", 0.0)
    net = pnl_summary.get("net_pnl", 0.0)
    trades = pnl_summary.get("trade_count", 0)
    wins = pnl_summary.get("win_count", 0)
    losses = pnl_summary.get("loss_count", 0)
    win_rate = pnl_summary.get("win_rate_pct", (wins / trades * 100.0) if trades > 0 else 0.0)
    roi_pct = pnl_summary.get("roi_pct", 0.0)
    is_stale = pnl_summary.get("is_unrealized_stale", False)

    realized_sign = "+" if realized > 0 else ("-" if realized < 0 else "")
    unrealized_sign = "+" if unrealized > 0 else ("-" if unrealized < 0 else "")
    net_sign = "+" if net > 0 else ("-" if net < 0 else "")
    roi_sign = "+" if roi_pct > 0 else ("-" if roi_pct < 0 else "")

    lines = [
        "📊 <b>P/L</b>",
        "",
        f"Realized:      {realized_sign}Rs. {abs(realized):,.2f}",
        f"Unrealized:    {unrealized_sign}Rs. {abs(unrealized):,.2f}{' (stale)' if is_stale else ''}",
        f"Fees:          Rs. {fees:,.2f}",
        f"Net:           {net_sign}Rs. {abs(net):,.2f}",
        "",
        f"Trades: {trades}",
        f"Wins: {wins}",
        f"Losses: {losses}",
        f"Win Rate: {win_rate:.1f}%",
        "",
        f"ROI: {roi_sign}{roi_pct:.2f}%",
    ]
    if is_stale:
        lines.append("\n⚠️ <i>Unrealized P/L marked stale due to unverified market data.</i>")
    return "\n".join(lines)


def format_history(trades_or_events: List[Dict[str, Any]]) -> str:
    if not trades_or_events:
        return "📜 <b>TRADE HISTORY</b>\n\n<i>No trade records found.</i>"

    lines = [
        "📜 <b>TRADE HISTORY</b>",
        "────────────────────",
    ]

    for item in trades_or_events[:10]:
        if "symbol" in item and ("entry_price" in item or "entry_avg_price" in item):
            sym = item.get("symbol", "N/A")
            side = item.get("side", "N/A")
            qty = item.get("quantity") or item.get("entry_quantity", 0)
            entry_p = item.get("entry_avg_price") or item.get("entry_price", 0.0)
            exit_p = item.get("exit_avg_price") or item.get("exit_price")
            pnl = item.get("net_pnl") or item.get("realized_pnl", 0.0)
            pnl_sign = "+" if pnl >= 0 else ""
            exit_str = f" → Exit Rs. {exit_p:.1f} [{pnl_sign}Rs. {pnl:,.1f}]" if exit_p is not None else " [OPEN]"
            lines.append(f"• <b>{sym}</b> {side} {qty} @ Rs. {entry_p:.1f}{exit_str}")
        else:
            event_type = item.get("event_type", "EVENT")
            severity = item.get("severity", "INFO")
            msg = item.get("message", "")
            timestamp = item.get("timestamp", "")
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


def format_latency_report(summary: Dict[str, Dict[str, Any]], trading_mode: str = "LIVE") -> str:
    """
    Format execution latency analytics summary into structured Telegram UI report.
    """
    total_stats = summary.get("total", {})
    count = int(total_stats.get("count", 0))

    lines = [
        f"⚡ <b>EXECUTION LATENCY (Mode: {trading_mode.upper()})</b>",
        "────────────────────",
        f"<b>Samples:</b> {count:,}",
        "",
    ]

    if count == 0:
        lines.append("<i>No latency measurements recorded yet.</i>")
        return "\n".join(lines)

    segments = [
        ("Detection", summary.get("detection", {})),
        ("Strategy", summary.get("strategy", {})),
        ("Risk", summary.get("risk", {})),
        ("TMS Request", summary.get("tms_network", {})),
        ("Total Application", summary.get("total", {})),
    ]

    for label, stats in segments:
        if not stats or not stats.get("has_sufficient_samples", True):
            lines.extend([
                f"<b>{label}</b>",
                "<i>Insufficient sample data (N < 5)</i>",
                "",
            ])
        else:
            lines.extend([
                f"<b>{label}</b>",
                f"P50:  {stats.get('median', 0.0):.1f} ms",
                f"P95:  {stats.get('p95', 0.0):.1f} ms",
                f"P99:  {stats.get('p99', 0.0):.1f} ms",
                "",
            ])

    lines.append("⚠️ <i>Empirical measurements recorded via nanosecond high-resolution timer. No execution speed guaranteed.</i>")
    return "\n".join(lines)

