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
                {"text": "📊 MARKET", "callback_data": "/market"},
                {"text": "🔥 HOT STOCKS", "callback_data": "/hot"},
            ],
            [
                {"text": "💰 BUY", "callback_data": "/buy"},
                {"text": "📉 SELL", "callback_data": "/sell"},
            ],
            [
                {"text": "📋 PORTFOLIO", "callback_data": "/portfolio"},
                {"text": "📦 ORDERS", "callback_data": "/orders"},
            ],
            [
                {"text": "🎯 STRATEGIES", "callback_data": "STRATEGIES"},
                {"text": "➕ ADD STRATEGY", "callback_data": "ADD_STRATEGY"},
            ],
            [
                {"text": "📍 POSITIONS", "callback_data": "/positions"},
                {"text": "💵 P/L", "callback_data": "/pnl"},
            ],
            [
                {"text": "📜 HISTORY", "callback_data": "/history"},
                {"text": "📊 SLIPPAGE", "callback_data": "/slippage"},
            ],
            [
                {"text": "⏱ LATENCY", "callback_data": "/latency"},
                {"text": "⚙️ STATUS", "callback_data": "/status"},
            ],
            [
                {"text": "🛑 KILL", "callback_data": "/kill"},
                {"text": "▶️ RESUME", "callback_data": "/resume"},
            ],
            [
                {"text": "❓ HELP", "callback_data": "/help"},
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


def get_amo_menu_keyboard() -> Dict[str, Any]:
    """Return inline keyboard markup for After Market Order (AMO) menu."""
    return {
        "inline_keyboard": [
            [
                {"text": "🕐 BUY AMO", "callback_data": "/amobuy"},
                {"text": "🕐 SELL AMO", "callback_data": "/amosell"},
            ],
            [
                {"text": "📋 Order Book", "callback_data": "/orders"},
                {"text": "⬅️ Main Menu", "callback_data": "/start"},
            ],
        ]
    }


def format_amo_dashboard() -> str:
    """Format AMO Portal dashboard text."""
    return (
        "🕐 <b>AFTER MARKET ORDER (AMO) PORTAL</b>\n"
        "────────────────────\n"
        "After Market Orders allow you to place limit buy & sell orders when the market is closed.\n\n"
        "<b>Direct Telegram Commands:</b>\n"
        "• <code>/amobuy SYMBOL QTY PRICE</code>\n"
        "  <i>Example: /amobuy PCIL 10 640</i>\n\n"
        "• <code>/amosell SYMBOL QTY PRICE</code>\n"
        "  <i>Example: /amosell PCIL 10 650</i>\n\n"
        "• <code>/amo SYMBOL QTY PRICE</code>\n"
        "  <i>Example: /amo PCIL 10 640</i>\n\n"
        "<b>Rules & Safety:</b>\n"
        "• Enforces Daily Price Range (DPR) & tick size.\n"
        "• Bypasses closed-market 100.0 placeholder prices.\n"
        "• Submits directly to the TMS AMO endpoint.\n\n"
        "Select an action below or enter your command:"
    )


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

        qty_display = f"{int(qty)}" if qty.is_integer() else f"{qty:.2f}"
        free_display = f"{int(free)}" if free.is_integer() else f"{free:.2f}"

        if avg > 0 and ltp > 0:
            pnl = (ltp - avg) * qty
            pct = ((ltp - avg) / avg) * 100.0
            h_sign = "+" if pnl > 0 else ("-" if pnl < 0 else "")
            h_pct_sign = "+" if pct > 0 else ("-" if pct < 0 else "")
            pnl_str = f"{h_sign}Rs. {abs(pnl):,.2f} ({h_pct_sign}{abs(pct):.2f}%)"
            lines.extend([
                f"<b>{symbol}</b>",
                f"• Qty: {qty_display} (Free: {free_display})",
                f"• Buy Avg: Rs. {avg:,.2f} | LTP: Rs. {ltp:,.2f}",
                f"• Value: Rs. {val:,.2f}",
                f"• Unrealized P/L: {pnl_str}",
                "",
            ])
        else:
            lines.extend([
                f"<b>{symbol}</b>",
                f"• Qty: {qty_display} (Free: {free_display})",
                f"• LTP: Rs. {ltp:,.2f}",
                f"• Value: Rs. {val:,.2f}",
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
    last_updated_time: Optional[str] = None,
    is_stale: bool = False,
) -> str:
    change_sign = "+" if change >= 0 else ""
    emoji = "📈" if change >= 0 else "📉"

    lines = [
        f"📊 <b>LIVE MARKET REPORT</b> {emoji}",
        "────────────────────",
        f"<b>Market Status:</b> {market_status}",
        f"<b>{index_name}:</b> {index_value:.2f} ({change_sign}{change:.2f} / {change_sign}{pct_change:.2f}%)",
        f"<b>Turnover:</b> Rs. {turnover / 1e7:.2f} Crore",
        f"<b>Volume:</b> {volume:,} shares",
        "",
        f"🟢 Advancers: {advancers} | 🔴 Decliners: {decliners} | 🟡 Unchanged: {unchanged}",
    ]
    if last_updated_time:
        lines.append(f"<b>Last Live Update:</b> <code>{last_updated_time}</code>")
    if is_stale:
        lines.append("\n⚠️ <b>LIVE DATA: STALE</b>\n<i>Live market data feed is outdated. Automated actions paused.</i>")
    return "\n".join(lines)


def format_hot_stocks(scan_result: Dict[str, Any]) -> str:
    """Format hot buy and sell stock information for Telegram.

    Safely handles missing numeric values and avoids duplicate logic.
    Returns a newline‑separated formatted string.
    """
    is_open = scan_result.get("is_market_open", False)
    header_note = (
        "🟢 Based on current live market data" if is_open else "📅 Based on latest completed trading session"
    )
    buy_stocks: List[Any] = scan_result.get("buy_stocks", [])
    sell_stocks: List[Any] = scan_result.get("sell_stocks", [])
    valid_count = scan_result.get("valid_scanned", 0)
    lines: List[str] = []

    def _format_items(items: List[Any], kind: str) -> None:
        if not items:
            lines.append("<i>No stocks currently meet the minimum genuine historical data requirements.</i>\n")
            return
        for idx, item in enumerate(items, 1):
            sym = getattr(item, "symbol", item.get("symbol", "N/A") if isinstance(item, dict) else "N/A")
            score = getattr(item, "score", item.get("score", None) if isinstance(item, dict) else None)
            ltp = getattr(item, "ltp", item.get("ltp", None) if isinstance(item, dict) else None)
            rsi = getattr(item, "rsi", item.get("rsi", None) if isinstance(item, dict) else None)
            rsi_dir = getattr(item, "rsi_direction", item.get("rsi_direction", "") if isinstance(item, dict) else "")
            macd = getattr(item, "macd_status", item.get("macd_status", "N/A") if isinstance(item, dict) else "N/A")
            trend = getattr(item, "price_trend", item.get("price_trend", "N/A") if isinstance(item, dict) else "N/A")
            vol_pct = getattr(item, "volume_vs_avg_pct", item.get("volume_vs_avg_pct", None) if isinstance(item, dict) else None)
            rsi_str = f"{rsi:.1f} {rsi_dir}".strip() if rsi is not None else "Insufficient Data"
            vol_str = f"{vol_pct:+.1f}% vs avg" if vol_pct is not None else "Insufficient Data"
            score_str = f"{score:.0f}" if isinstance(score, (int, float)) else "N/A"
            ltp_str = f"{ltp:.1f}" if isinstance(ltp, (int, float)) else "N/A"
            lines.extend([
                f"{idx}. <b>{sym}</b> — {kind} Score: {score_str}/100",
                f"   LTP: Rs. {ltp_str}",
                f"   RSI: {rsi_str}",
                f"   MACD: {macd}",
                f"   Trend: {trend}",
                f"   Volume: {vol_str}",
                "",
            ])

    # BUY section
    lines.extend([
        "🔥 <b>TOP 10 HOT BUY STOCKS</b>",
        "━━━━━━━━━━━━━━━━",
        f"<i>{header_note}</i>",
        "",
    ])
    _format_items(buy_stocks, "Buy")
    if len(buy_stocks) < 10 and valid_count < 10:
        lines.append(f"<i>Only {len(buy_stocks)} stock(s) currently meet the minimum data requirements.</i>\n")
    # SELL section
    lines.extend([
        "🔻 <b>TOP 10 HOT SELL STOCKS</b>",
        "━━━━━━━━━━━━━━━━",
        f"<i>{header_note}</i>",
        "",
    ])
    _format_items(sell_stocks, "Sell")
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
    previous_close: Optional[float] = None,
    open_price: Optional[float] = None,
    high_price: Optional[float] = None,
    low_price: Optional[float] = None,
    observation_timestamp: Optional[str] = None,
    is_stale: bool = False,
    market_status: str = "OPEN 🟢",
    source: str = "RUMESS_NEPSE",
) -> str:
    change_sign = "+" if change_pct >= 0 else ""
    is_open = "OPEN" in str(market_status).upper()
    label = "[LIVE 🟢]" if (is_open and source != "NEPSE_HISTORICAL") else "[LAST SESSION 📅]"

    lines = [
        f"📊 <b>SCRIP OVERVIEW: {symbol}</b> {label}",
        "────────────────────",
        f"<b>LTP:</b> Rs. {ltp:.2f} ({change_sign}{change_pct:.2f}%)",
    ]

    if previous_close is not None and isinstance(previous_close, (int, float)) and previous_close > 0:
        lines.append(f"<b>Previous Close:</b> Rs. {previous_close:.2f} [HISTORICAL]")

    ohl_parts = []
    if open_price is not None and isinstance(open_price, (int, float)):
        ohl_parts.append(f"<b>Open:</b> Rs. {open_price:.2f}")
    if high_price is not None and isinstance(high_price, (int, float)):
        ohl_parts.append(f"<b>High:</b> Rs. {high_price:.2f}")
    if low_price is not None and isinstance(low_price, (int, float)):
        ohl_parts.append(f"<b>Low:</b> Rs. {low_price:.2f}")
    if ohl_parts:
        lines.append(" | ".join(ohl_parts))

    lines.extend([
        f"<b>Volume:</b> {volume:,} shares",
        f"<b>Turnover:</b> Rs. {turnover / 1e6:.2f}M",
    ])

    if observation_timestamp:
        lines.append(f"<b>Exchange Time:</b> <code>{observation_timestamp}</code>")

    if tech_report:
        rsi_val = getattr(tech_report, "rsi", None)
        rsi_str = f"{rsi_val:.1f}" if (rsi_val is not None and isinstance(rsi_val, (int, float))) else "Insufficient Data"

        macd_str = getattr(tech_report, "macd_status", "Insufficient Data")

        ma20_val = getattr(tech_report, "ma20", None)
        ma20_str = f"Rs. {ma20_val:.1f}" if (ma20_val is not None and isinstance(ma20_val, (int, float))) else "Insufficient Data"

        ma50_val = getattr(tech_report, "ma50", None)
        ma50_str = f"Rs. {ma50_val:.1f}" if (ma50_val is not None and isinstance(ma50_val, (int, float))) else "Insufficient Data"

        vol_val = getattr(tech_report, "volume_vs_avg_pct", None)
        vol_str = f"{vol_val:+.1f}%" if (vol_val is not None and isinstance(vol_val, (int, float))) else "Insufficient Data"

        lines.extend([
            "",
            "<b>Technical Indicators:</b>",
            f"• RSI (14): {rsi_str}",
            f"• MACD: {macd_str}",
            f"• 20 MA: {ma20_str}",
            f"• 50 MA: {ma50_str}",
            f"• Volume vs Avg: {vol_str}",
        ])

    if is_stale and is_open:
        lines.append("\n⚠️ <b>LIVE DATA: STALE</b>")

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
    previous_close: Optional[float] = None,
) -> str:
    est_val = quantity * price
    is_live = str(mode).upper() == "LIVE"
    is_amo = str(order_mode).upper() == "AMO"

    if is_amo:
        lines = [
            "🕐 <b>AFTER MARKET ORDER (AMO)</b>",
            "────────────────────",
            f"<b>Side:</b> {side.upper()}",
            f"<b>Symbol:</b> {symbol.upper()}",
            f"<b>Quantity:</b> {quantity}",
            f"<b>Price:</b> Rs. {price:.2f}",
        ]
        if previous_close is not None and isinstance(previous_close, (int, float)) and previous_close > 0:
            amo_low = round(previous_close * 0.85, 2)
            amo_high = round(previous_close * 1.15, 2)
            lines.append(f"<b>Previous Close:</b> Rs. {previous_close:.2f}")
            lines.append(f"<b>AMO Range:</b> Rs. {amo_low:.2f} - Rs. {amo_high:.2f}")
        lines.extend([
            "<b>Order Type:</b> AFTER MARKET ORDER (AMO)",
            f"<b>TMS Account:</b> {account_id}",
            f"<b>Trading Mode:</b> {mode.upper()}",
            "",
            "⚠️ <i>This will submit an After Market Order to TMS.</i>" if is_live else "ℹ️ <i>This will simulate an After Market Order in PAPER mode.</i>",
        ])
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
        "<b>Navigation & Menus:</b>",
        "• <code>/start</code> — Open Control Hub & Main Menu",
        "• <code>/status</code> — Bot & Trading System Health Status",
        "• <code>/help</code> — Show this command reference",
        "",
        "<b>Trading & Orders:</b>",
        "• <code>/buy &lt;SYM&gt; &lt;QTY&gt; [PRICE]</code> — Start Buy Order",
        "• <code>/sell &lt;SYM&gt; &lt;QTY&gt; [PRICE]</code> — Start Sell Order",
        "• <code>/cancel_exchange_order &lt;ORDER_ID&gt;</code> — Cancel Open Broker Order",
        "• <code>/orders</code> — Recent Orders & Broker Status",
        "",
        "<b>After Market Orders (AMO):</b>",
        "• <code>/amo [SYM] [QTY] [PRICE]</code> — Open AMO Portal",
        "• <code>/amobuy &lt;SYM&gt; &lt;QTY&gt; &lt;PRICE&gt;</code> — Place AMO Buy Order",
        "• <code>/amosell &lt;SYM&gt; &lt;QTY&gt; &lt;PRICE&gt;</code> — Place AMO Sell Order",
        "",
        "<b>Strategies & Automation:</b>",
        "• <code>/add &lt;SYM&gt; &lt;SIDE&gt; &lt;QTY&gt; [target1=X:Q target2=Y:Q...] [sl=Z] [trailing=W] [expires=M]</code>",
        "  <i>Example: /add SYM SELL 400 target1=568:100 target2=580:100 target3=595:200 sl=-4% expires=60</i>",
        "• <code>/confirm &lt;STRATEGY_ID&gt;</code> — Confirm & Arm Pending Strategy",
        "• <code>/remove &lt;STRATEGY_ID&gt;</code> — Cancel & Remove Strategy",
        "• <code>/strategies</code> — View Active Strategy Triggers & TTL",
        "• <code>/arm</code> / <code>/disarm</code> — Enable/Disable Strategy Automation",
        "",
        "<b>Market & Scrip Analytics:</b>",
        "• <code>/market</code> — Live Market Report & Indices",
        "• <code>/hot</code> — Top Hot Buy & Sell Momentum Stocks",
        "• <code>/scrip &lt;SYM&gt;</code> — Scrip Technical Overview & Indicators",
        "• <code>/signals &lt;SYM&gt;</code> — Technical Signal Summary",
        "",
        "<b>Portfolio & Execution Telemetry:</b>",
        "• <code>/portfolio</code> / <code>/account</code> — Portfolio Value & Cash",
        "• <code>/holdings</code> — Depository Stock Holdings",
        "• <code>/positions</code> — Open Trading Positions",
        "• <code>/pnl</code> — Realized & Unrealized P/L Summary",
        "• <code>/slippage [SYM] [LIMIT]</code> — Execution Slippage Analytics",
        "• <code>/latency</code> — T0–T8 Execution Latency Telemetry",
        "",
        "<b>Emergency Controls:</b>",
        "• <code>/kill</code> — Activate Global Emergency Kill Switch",
        "• <code>/resume</code> — Resume System Execution",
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
        symbol = pos.get("symbol") if isinstance(pos, dict) else getattr(pos, "symbol", "N/A")
        total = pos.get("total_quantity", 0) if isinstance(pos, dict) else getattr(pos, "total_quantity", 0)
        free = pos.get("free_quantity", 0) if isinstance(pos, dict) else getattr(pos, "free_quantity", 0)
        cost = pos.get("avg_cost") if isinstance(pos, dict) else getattr(pos, "avg_cost", None)
        if cost is None and isinstance(pos, dict) and "raw" in pos and isinstance(pos["raw"], dict):
            cost = pos["raw"].get("avg_cost") or pos["raw"].get("wacc")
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
        filled_qty = o.get("filled_quantity") if o.get("filled_quantity") is not None else o.get("traded_quantity", 0)
        price = o.get("price") or o.get("requested_price") or o.get("submitted_price", 0.0)
        state = o.get("status") or o.get("state", "UNKNOWN")
        ts = o.get("created_at") or o.get("timestamp") or "N/A"
        ord_mode = o.get("order_mode") or o.get("mode") or mode
        ts_str = str(ts)
        time_str = ts_str.split("T")[-1][:8] if "T" in ts_str else ts_str[:19]
        filled_str = int(filled_qty) if isinstance(filled_qty, (int, float)) and filled_qty == int(filled_qty) else filled_qty
        lines.append(
            f"• <code>{order_id}</code> | <b>{symbol}</b> {side} {qty} (Filled: {filled_str}) @ Rs {price:.1f} | <i>{state}</i> | {time_str} | <b>{ord_mode}</b>"
        )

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

            qty_display = f"{int(qty)}" if qty.is_integer() else f"{qty:.2f}"
            free_display = f"{int(free)}" if free.is_integer() else f"{free:.2f}"

            if avg > 0 and ltp > 0:
                pnl = (ltp - avg) * qty
                pct = ((ltp - avg) / avg) * 100.0
                h_sign = "+" if pnl > 0 else ("-" if pnl < 0 else "")
                h_pct_sign = "+" if pct > 0 else ("-" if pct < 0 else "")
                pnl_str = f"{h_sign}Rs. {abs(pnl):,.2f} ({h_pct_sign}{abs(pct):.2f}%)"
                lines.append(
                    f"• <b>{sym}</b>: {qty_display} shares (Free: {free_display})\n"
                    f"  Buy Avg: Rs. {avg:,.2f} | LTP: Rs. {ltp:,.2f}\n"
                    f"  Value: Rs. {mkt_val:,.2f} | Unrealized P/L: {pnl_str}"
                )
            else:
                lines.append(
                    f"• <b>{sym}</b>: {qty_display} shares (Free: {free_display})\n"
                    f"  LTP: Rs. {ltp:,.2f}\n"
                    f"  Value: Rs. {mkt_val:,.2f}"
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


def format_strategy_review(config: Any, is_confirmed: bool = False) -> str:
    """Format detailed multi-target strategy review and confirmation text."""
    import time
    lines = [
        f"🎯 <b>STRATEGY {'ARMED' if is_confirmed else 'REVIEW & CONFIRMATION'}</b>",
        "────────────────────",
        f"<b>Strategy ID:</b> <code>{config.strategy_id}</code>",
        f"<b>Symbol:</b> {config.symbol.upper()}",
        f"<b>Total Quantity:</b> {config.total_quantity}",
        f"<b>OCO Enabled:</b> {'Yes ✅' if config.oco_enabled else 'No ❌'}",
    ]
    if config.entry_price > 0:
        lines.append(f"<b>Reference Entry:</b> Rs. {config.entry_price:.2f}")

    if config.expires_at_ns:
        rem_sec = max(0, int((config.expires_at_ns - time.perf_counter_ns()) / 1_000_000_000))
        rem_min = rem_sec // 60
        lines.append(f"<b>Expiration TTL:</b> {rem_min}m remaining ({rem_sec}s)")

    lines.append("\n<b>Configured Legs:</b>")
    tp_idx = 1
    for leg in config.legs:
        t_type = leg.trigger_type.value if hasattr(leg.trigger_type, "value") else str(leg.trigger_type)
        s_side = leg.side.value if hasattr(leg.side, "value") else str(leg.side)
        if "TAKE_PROFIT" in t_type:
            val_display = f"{leg.target_value:+.1f}%" if hasattr(leg, "target_type") and str(leg.target_type).endswith("PERCENTAGE") else f"Rs. {leg.computed_trigger_price:.2f}"
            lines.append(f"• <b>Target #{tp_idx} (TP):</b> {val_display} | Qty: {leg.quantity} | Trigger: Rs. {leg.computed_trigger_price:.2f}")
            tp_idx += 1
        elif "TRAILING_STOP" in t_type:
            trail_str = f"{leg.trailing_distance:.1f}%" if getattr(leg, "is_trailing_pct", False) else f"Rs. {leg.trailing_distance:.2f}"
            lines.append(f"• <b>Trailing Stop:</b> Trail {trail_str} | Qty: {leg.quantity} | Floor: Rs. {leg.computed_trigger_price:.2f}")
        elif "STOP_LOSS" in t_type:
            val_display = f"{leg.target_value:+.1f}%" if hasattr(leg, "target_type") and str(leg.target_type).endswith("PERCENTAGE") else f"Rs. {leg.computed_trigger_price:.2f}"
            lines.append(f"• <b>Stop Loss (SL):</b> {val_display} | Qty: {leg.quantity} | Trigger: Rs. {leg.computed_trigger_price:.2f}")

    if not is_confirmed:
        lines.extend([
            "",
            "⚠️ <i>Confirmation required before live automation.</i>",
            f"Run: <code>/confirm {config.strategy_id}</code> to activate.",
        ])

    return "\n".join(lines)


def format_strategies_hub_view(strategies: List[Any]) -> str:
    """
    Format active strategies into the rich Control Hub STRATEGIES list view.
    """
    import time
    lines = [
        "🎯 <b>STRATEGIES</b>",
        "",
        "<b>ACTIVE STRATEGIES</b>",
        "────────────────────",
    ]

    if not strategies:
        lines.append("<i>No active strategies found.</i>")
    else:
        for idx, s in enumerate(strategies):
            if idx > 0:
                lines.append("────────────────────")

            sid = getattr(s, "strategy_id", None) or (s.get("strategy_id") if isinstance(s, dict) else "N/A")
            raw_sym = getattr(s, "symbol", None) or (s.get("symbol") if isinstance(s, dict) else "N/A")
            sym = str(raw_sym).upper()
            qty = getattr(s, "total_quantity", None) if getattr(s, "total_quantity", None) is not None else (s.get("total_quantity", 0) if isinstance(s, dict) else 0)

            # Side
            raw_side = getattr(s, "side", None) if hasattr(s, "side") else (s.get("side") if isinstance(s, dict) else None)
            if raw_side is None and hasattr(s, "legs") and s.legs:
                first_leg = s.legs[0]
                raw_side = getattr(first_leg, "order_side", None) or getattr(first_leg, "side", None)
            side_str = raw_side.name if hasattr(raw_side, "name") else (str(raw_side.value) if hasattr(raw_side, "value") else str(raw_side or "SELL")).upper()

            # Status
            raw_status = getattr(s, "status", None) if hasattr(s, "status") else (s.get("status") if isinstance(s, dict) else "WATCHING")
            status_str = raw_status.value if hasattr(raw_status, "value") else str(raw_status or "WATCHING").upper()

            # TTL
            exp_ns = getattr(s, "expires_at_ns", None) if hasattr(s, "expires_at_ns") else (s.get("expires_at_ns") if isinstance(s, dict) else None)
            if exp_ns:
                rem_sec = max(0, int((exp_ns - time.perf_counter_ns()) / 1_000_000_000))
                rem_min = rem_sec // 60
                ttl_str = f"{rem_min}m remaining ({rem_sec}s)"
            else:
                ttl_str = "None"

            # Legs: Targets and Stop Loss
            legs = getattr(s, "legs", None) if hasattr(s, "legs") else (s.get("legs", []) if isinstance(s, dict) else [])
            target_strs = []
            sl_strs = []
            tp_num = 1

            for leg in legs:
                l_type = getattr(leg, "trigger_type", None) or (leg.get("trigger_type") if isinstance(leg, dict) else "")
                l_type_str = l_type.value if hasattr(l_type, "value") else str(l_type)
                l_price = getattr(leg, "computed_trigger_price", None) or getattr(leg, "price", 0.0) or (leg.get("computed_trigger_price", 0.0) if isinstance(leg, dict) else 0.0)
                l_qty = getattr(leg, "quantity", 0) or (leg.get("quantity", 0) if isinstance(leg, dict) else 0)
                l_pct = getattr(leg, "target_pct", None) or getattr(leg, "target_value", None) or (leg.get("target_pct") if isinstance(leg, dict) else None)
                l_trail = getattr(leg, "trailing_distance", None) or (leg.get("trailing_distance") if isinstance(leg, dict) else None)

                if "TARGET" in l_type_str.upper() or "TAKE_PROFIT" in l_type_str.upper() or "TP" in l_type_str.upper():
                    if l_pct and isinstance(l_pct, (int, float)) and l_pct > 0:
                        pct_display = f"+{l_pct:.1f}%"
                        target_strs.append(f"Target #{tp_num}: Rs. {l_price:.2f} ({pct_display}) [{l_qty} shs]")
                    else:
                        target_strs.append(f"Target #{tp_num}: Rs. {l_price:.2f} [{l_qty} shs]")
                    tp_num += 1
                elif "TRAILING" in l_type_str.upper():
                    trail_display = f"Trail Rs. {l_trail:.2f}" if l_trail else "Trailing Stop"
                    sl_strs.append(f"{trail_display} (Floor: Rs. {l_price:.2f}) [{l_qty} shs]")
                elif "STOP" in l_type_str.upper() or "SL" in l_type_str.upper():
                    if l_pct and isinstance(l_pct, (int, float)):
                        pct_display = f"{l_pct:.1f}%"
                        sl_strs.append(f"Rs. {l_price:.2f} ({pct_display}) [{l_qty} shs]")
                    else:
                        sl_strs.append(f"Rs. {l_price:.2f} [{l_qty} shs]")

            target_display = ", ".join(target_strs) if target_strs else "None"
            sl_display = ", ".join(sl_strs) if sl_strs else "None"

            lines.extend([
                f"<b>ID:</b> <code>{sid}</code>",
                f"📌 <b>SYMBOL:</b> {sym}",
                f"↔️ <b>SIDE:</b> {side_str}",
                f"📦 <b>QTY:</b> {qty}",
                f"🎯 <b>TARGET:</b> {target_display}",
                f"🛑 <b>STOP LOSS:</b> {sl_display}",
                f"📈 <b>STATE:</b> {status_str}",
                f"⏳ <b>TTL:</b> {ttl_str}",
            ])

    lines.append("────────────────────")
    return "\n".join(lines)


def format_active_strategies_ui(strategies: List[Dict[str, Any]]) -> str:
    """Legacy helper that formats active strategies."""
    return format_strategies_hub_view(strategies)


def get_strategies_menu_keyboard(strategies: List[Any]) -> Dict[str, Any]:
    """Return inline keyboard markup for STRATEGIES hub view."""
    buttons: List[List[Dict[str, str]]] = []

    for s in strategies:
        sid = getattr(s, "strategy_id", None) or (s.get("strategy_id") if isinstance(s, dict) else "N/A")
        raw_status = getattr(s, "status", None) if hasattr(s, "status") else (s.get("status") if isinstance(s, dict) else "WATCHING")
        status_str = raw_status.value if hasattr(raw_status, "value") else str(raw_status or "WATCHING").upper()

        is_paused = "PAUSE" in status_str
        pause_label = "▶️ UNPAUSE" if is_paused else "⏸ PAUSE"
        pause_cb = f"ARM_STRATEGY:{sid}" if is_paused else f"PAUSE_STRATEGY:{sid}"

        buttons.append([
            {"text": f"👁 VIEW {sid}", "callback_data": f"VIEW_STRATEGY:{sid}"},
            {"text": pause_label, "callback_data": pause_cb},
        ])
        buttons.append([
            {"text": "🎯 ARM", "callback_data": f"ARM_STRATEGY:{sid}"},
            {"text": "🗑 REMOVE", "callback_data": f"REMOVE_STRATEGY:{sid}"},
        ])

    buttons.append([
        {"text": "➕ ADD STRATEGY", "callback_data": "ADD_STRATEGY"},
    ])
    buttons.append([
        {"text": "🔄 REFRESH", "callback_data": "REFRESH_STRATEGIES"},
        {"text": "⬅️ BACK", "callback_data": "BACK_TO_HUB"},
    ])

    return {"inline_keyboard": buttons}


def get_strategy_detail_keyboard(strategy_id: str, status: str = "WATCHING") -> Dict[str, Any]:
    """Return keyboard markup for viewing single strategy details."""
    is_paused = "PAUSE" in status.upper()
    pause_label = "▶️ UNPAUSE" if is_paused else "⏸ PAUSE"
    pause_cb = f"ARM_STRATEGY:{strategy_id}" if is_paused else f"PAUSE_STRATEGY:{strategy_id}"

    return {
        "inline_keyboard": [
            [
                {"text": pause_label, "callback_data": pause_cb},
                {"text": "🎯 ARM", "callback_data": f"ARM_STRATEGY:{strategy_id}"},
                {"text": "🗑 REMOVE", "callback_data": f"REMOVE_STRATEGY:{strategy_id}"},
            ],
            [
                {"text": "🔄 REFRESH", "callback_data": f"VIEW_STRATEGY:{strategy_id}"},
                {"text": "⬅️ STRATEGIES", "callback_data": "STRATEGIES"},
                {"text": "🏠 HUB", "callback_data": "BACK_TO_HUB"},
            ]
        ]
    }


def format_slippage_report(
    records: List[Dict[str, Any]],
    stats: Optional[Dict[str, Any]] = None,
    symbol_filter: Optional[str] = None,
) -> str:
    """
    Format execution slippage analytics summary and recent trade fills.
    """
    lines = [
        "⚡ <b>SLIPPAGE & EXECUTION ANALYTICS</b>",
        "────────────────────",
    ]

    if symbol_filter:
        lines.append(f"<b>Symbol Filter:</b> <code>{symbol_filter.upper()}</code>")

    if not records and (not stats or stats.get("total_fills", 0) == 0):
        lines.append("\n<i>No slippage records available yet.</i>")
        return "\n".join(lines)

    # Compute statistics if not precomputed
    total_fills = stats.get("total_fills", len(records)) if stats else len(records)
    avg_slip = stats.get("avg_slippage", 0.0) if stats else (sum(r.get("slippage", 0.0) for r in records) / len(records) if records else 0.0)
    fav_count = stats.get("favorable_count", sum(1 for r in records if r.get("slippage", 0.0) > 0)) if stats else sum(1 for r in records if r.get("slippage", 0.0) > 0)
    adv_count = stats.get("adverse_count", sum(1 for r in records if r.get("slippage", 0.0) < 0)) if stats else sum(1 for r in records if r.get("slippage", 0.0) < 0)
    zero_count = total_fills - (fav_count + adv_count)

    best_slip = stats.get("best_slippage", max((r.get("slippage", 0.0) for r in records), default=0.0)) if stats else max((r.get("slippage", 0.0) for r in records), default=0.0)
    worst_slip = stats.get("worst_slippage", min((r.get("slippage", 0.0) for r in records), default=0.0)) if stats else min((r.get("slippage", 0.0) for r in records), default=0.0)

    fav_records = [r for r in records if r.get("slippage", 0.0) > 0]
    adv_records = [r for r in records if r.get("slippage", 0.0) < 0]
    fav_avg = sum(r.get("slippage", 0.0) for r in fav_records) / len(fav_records) if fav_records else 0.0
    adv_avg = sum(r.get("slippage", 0.0) for r in adv_records) / len(adv_records) if adv_records else 0.0

    slip_sign = "+" if avg_slip > 0 else ("-" if avg_slip < 0 else "")
    best_sign = "+" if best_slip > 0 else ""
    worst_sign = "+" if worst_slip > 0 else ""

    lines.extend([
        f"<b>Measured Fills:</b> {total_fills:,}",
        f"<b>Average Slippage:</b> {slip_sign}Rs. {abs(avg_slip):.4f}",
        f"<b>Favorable Fills:</b> {fav_count} (Avg: +Rs. {fav_avg:.4f}) 🟢",
        f"<b>Adverse Fills:</b> {adv_count} (Avg: Rs. {adv_avg:.4f}) 🔴",
        f"<b>Exact Trigger Fills:</b> {zero_count}",
        f"<b>Best Slippage:</b> {best_sign}Rs. {best_slip:.4f}",
        f"<b>Worst Slippage:</b> {worst_sign}Rs. {worst_slip:.4f}",
        "",
        "<b>Recent Executions:</b>",
    ])

    for r in records[:10]:
        sym = r.get("symbol", "N/A")
        side = r.get("side", "N/A")
        qty = r.get("quantity") or r.get("fill_quantity", 0)
        trig = r.get("trigger_price", 0.0)
        fill = r.get("fill_price", 0.0)
        slip = r.get("slippage", 0.0)
        slip_pct = r.get("slippage_pct", 0.0)
        ts = r.get("timestamp") or r.get("created_at") or "N/A"
        ts_str = str(ts)
        time_str = ts_str.split("T")[-1][:8] if "T" in ts_str else ts_str[:19]
        s_sign = "+" if slip > 0 else ("-" if slip < 0 else "")
        s_emoji = "🟢" if slip > 0 else ("🔴" if slip < 0 else "⚪")

        lines.append(
            f"• [{time_str}] <b>{sym}</b> {side} {qty} | Trig: {trig:.1f} → Fill: {fill:.1f} | {s_emoji} {s_sign}Rs. {abs(slip):.2f} ({s_sign}{abs(slip_pct):.2f}%)"
        )

    lines.append("\n<i>Positive = Better price than trigger | Negative = Worse price than trigger.</i>")
    return "\n".join(lines)


def format_latency_report(summary: Dict[str, Dict[str, Any]], trading_mode: str = "LIVE") -> str:
    """
    Format execution latency analytics summary (T0-T8) into structured Telegram UI report.
    """
    total_stats = summary.get("total", {})
    count = int(total_stats.get("count", 0))

    lines = [
        f"⚡ <b>EXECUTION LATENCY (Mode: {trading_mode.upper()})</b>",
        "────────────────────",
        f"<b>Total Execution Samples:</b> {count:,}",
        "",
    ]

    if count == 0:
        lines.append("<i>No latency samples available yet.</i>")
        return "\n".join(lines)

    segments = [
        ("T0 → T1: Market Detection", summary.get("detection", {})),
        ("T1 → T2: Strategy Decision", summary.get("strategy", {})),
        ("T2 → T3: Risk Validation", summary.get("risk", {})),
        ("T3 → T4: Execution Prep", summary.get("exec_prep", {})),
        ("T4 → T6: TMS Request / Network", summary.get("tms_network", {})),
        ("T6 → T7: Order State Confirmation", summary.get("order_confirmation", {})),
        ("T7 → T8: Fill Observation", summary.get("fill", {})),
        ("T0 → T8: End-to-End Hot Path", summary.get("total", {})),
    ]

    for label, stats in segments:
        if not stats or stats.get("count", 0) == 0:
            lines.extend([
                f"<b>{label}</b>",
                "<i>No sample measurements</i>",
                "",
            ])
        else:
            p50 = stats.get("median", stats.get("p50", 0.0))
            p90 = stats.get("p90", p50)
            p95 = stats.get("p95", p90)
            p99 = stats.get("p99", p95)
            avg = stats.get("average", p50)
            n_samples = stats.get("count", count)

            lines.extend([
                f"<b>{label}</b> (N={n_samples})",
                f"  Avg: {avg:.2f} ms | P50: {p50:.2f} ms | P90: {p90:.2f} ms",
                f"  P95: {p95:.2f} ms | P99: {p99:.2f} ms",
                "",
            ])

    lines.append("⚠️ <i>Empirical measurements recorded via high-resolution timer. Out-of-band Telegram control plane does not affect hot-path latency.</i>")
    return "\n".join(lines)


def format_cancel_exchange_order_review(order_dict: Dict[str, Any], token_id: str) -> str:
    """Format review before destructive broker order cancellation."""
    ord_id = order_dict.get("exchange_order_id") or order_dict.get("tms_order_id") or order_dict.get("execution_id", "N/A")
    raw_symbol = order_dict.get("symbol", "N/A")
    symbol = str(raw_symbol.value if hasattr(raw_symbol, "value") else raw_symbol)
    raw_side = order_dict.get("side", "N/A")
    side = str(raw_side.value if hasattr(raw_side, "value") else raw_side)
    qty = order_dict.get("quantity", 0)
    price = order_dict.get("price") or order_dict.get("requested_price", 0.0)
    status = order_dict.get("status") or order_dict.get("state", "OPEN")

    return "\n".join([
        "⚠️ <b>CONFIRM ORDER CANCELLATION</b>",
        "────────────────────",
        f"<b>Broker Order ID:</b> <code>{ord_id}</code>",
        f"<b>Symbol:</b> {symbol.upper()}",
        f"<b>Side:</b> {side.upper()}",
        f"<b>Quantity:</b> {qty}",
        f"<b>Price:</b> Rs. {price:.2f}",
        f"<b>Current State:</b> {status}",
        "",
        "⚠️ <i>This action will request cancellation from the exchange broker.</i>\n",
        f"To confirm directly, run: <code>/confirm_cancel_exchange_order {token_id}</code>",
    ])


def get_cancel_order_confirmation_keyboard(token_id: str) -> Dict[str, Any]:
    """Inline keyboard for cancelling exchange order with single-use token."""
    return {
        "inline_keyboard": [
            [
                {"text": "⚠️ CONFIRM CANCELLATION", "callback_data": f"/confirm_cancel_exchange_order {token_id}"},
                {"text": "❌ ABORT", "callback_data": "/cancel"},
            ]
        ]
    }


def format_cancel_exchange_order_result(order_id: str, success: bool, reason: Optional[str] = None) -> str:
    """Format outcome of exchange order cancellation."""
    if success:
        return "\n".join([
            "✅ <b>EXCHANGE ORDER CANCELLED</b>",
            "────────────────────",
            f"<b>Order ID:</b> <code>{order_id}</code>",
            "<b>Status:</b> CANCELLED 🚫",
            "<b>Broker State:</b> Successfully cancelled on broker.",
        ])
    else:
        reason_str = reason or "Broker rejected cancellation or order already executed."
        return "\n".join([
            "❌ <b>CANCELLATION FAILED</b>",
            "────────────────────",
            f"<b>Order ID:</b> <code>{order_id}</code>",
            "<b>Status:</b> FAILED 🔴",
            f"<b>Reason:</b> {reason_str}",
        ])


