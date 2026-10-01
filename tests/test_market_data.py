# ============================================================
#  NEPSE LIVE MARKET DASHBOARD  +  STOCK TECHNICAL ANALYSIS
#  Pure market data. No broker login. No orders.
#
#  Flow:
#    1. Prints market-wide dashboard (status, index, gainers…)
#    2. Drops into interactive  search>  prompt:
#         NABIL          → full technical analysis
#         help           → show commands
#         quit / Ctrl+C  → exit
# ============================================================

from __future__ import annotations

import os
import shutil
import statistics
import sys
from datetime import datetime

# ------------------------------------------------------------
# CONFIG
# ------------------------------------------------------------

NEPSE_TLS_VERIFY  = False
NEPSE_TOP_N       = 10
NEPSE_TABLE_LIMIT = 300
FORCE_WIDTH       = None
MAX_COL_WIDTH     = 26

# TA parameters
RSI_PERIOD   = 14
MACD_FAST    = 12
MACD_SLOW    = 26
MACD_SIGNAL  = 9
SMA_PERIODS  = (20, 50, 200)
BB_PERIOD    = 20
BB_MULT      = 2.0

# ------------------------------------------------------------
# WINDOWS ANSI
# ------------------------------------------------------------

if sys.platform == "win32":
    os.system("")

# ------------------------------------------------------------
# COLORS
# ------------------------------------------------------------

_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
RESET = "\033[0m"; BOLD = "\033[1m"; DIM = "\033[2m"
RED = "\033[31m"; GREEN = "\033[32m"; YELLOW = "\033[33m"
CYAN = "\033[36m"; MAGENTA = "\033[35m"


def c(text, *styles):
    if not _COLOR or not styles: return str(text)
    return "".join(styles) + str(text) + RESET


def term_width() -> int:
    if FORCE_WIDTH: return FORCE_WIDTH
    return max(80, min(shutil.get_terminal_size((100, 30)).columns, 140))


# ------------------------------------------------------------
# NORMALISE / FORMAT
# ------------------------------------------------------------

def normalize(obj, depth=0):
    if obj is None or depth > 1: return {}
    if isinstance(obj, dict): return dict(obj)
    out = {}
    for n in dir(obj):
        if n.startswith("_"): continue
        try: v = getattr(obj, n)
        except Exception: continue
        if callable(v): continue
        if hasattr(v, "__dict__") and not isinstance(
            v, (str, bytes, int, float, bool, list, tuple, dict, set)):
            v = normalize(v, depth + 1)
        out[n] = v
    return out


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def fmt(v, depth=0):
    if v is None: return "-"
    if isinstance(v, bool): return "YES" if v else "NO"
    if isinstance(v, int): return f"{v:,}"
    if isinstance(v, float): return f"{v:,.2f}"
    if isinstance(v, str): return v.strip() or "-"
    if depth >= 1: return str(v)
    if isinstance(v, (list, tuple, set)):
        return ", ".join(fmt(x, depth + 1) for x in v) or "-"
    if isinstance(v, dict):
        return "  ".join(f"{k}={fmt(x, depth + 1)}" for k, x in v.items()) or "-"
    n = normalize(v)
    if n: return "  ".join(f"{k}={fmt(x, depth + 1)}" for k, x in n.items())
    return str(v)


# ------------------------------------------------------------
# WIDGETS
# ------------------------------------------------------------

def section(title):
    w = term_width()
    print()
    print(c("━" * w, DIM))
    print(c(f" {title} ", BOLD, CYAN))
    print(c("━" * w, DIM))


def ok(m):   print("  " + c(" ✔ ", BOLD, GREEN) + m)
def warn(m): print("  " + c(" ! ", BOLD, YELLOW) + m)
def fail(m): print("  " + c(" ✖ ", BOLD, RED) + m)
def hint(m): print("  " + c(m, DIM))


def panel(title, data):
    w = term_width(); inner = w - 4
    if isinstance(data, dict): items = list(data.items())
    elif isinstance(data, (list, tuple)): items = list(data)
    else: items = list(normalize(data).items())

    print(c("┌" + f" {title} ".center(w - 2, "─") + "┐", DIM))
    if not items:
        print(c("│ ", DIM) + c("(no data)".ljust(inner), DIM) + c(" │", DIM))
    else:
        kw = min(max(len(str(k)) for k, _ in items), 30)
        for k, v in items:
            k = str(k)
            if len(k) > kw: k = k[:kw - 1] + "…"
            k = k.ljust(kw)
            room = inner - kw - 3
            t = fmt(v)
            if len(t) > room: t = t[:max(0, room - 1)] + "…"
            plain = f"{k} : {t}"
            line = c(k, BOLD) + " : " + c(t, CYAN)
            print(c("│ ", DIM) + line + " " * max(0, inner - len(plain)) + c(" │", DIM))
    print(c("└" + "─" * (w - 2) + "┘", DIM))


def table(headers, rows, limit=None, max_col=MAX_COL_WIDTH):
    w = term_width(); n = len(headers)
    if n == 0 or not rows:
        print(c("  (no rows)", DIM)); return
    total = len(rows)
    if limit and total > limit: rows = rows[:limit]

    numeric = []
    for i in range(n):
        vals = [r[i] for r in rows if i < len(r) and r[i] not in (None, "")]
        numeric.append(bool(vals) and all(_num(v) for v in vals))

    cells = []
    for r in rows:
        rr = []
        for i in range(n):
            t = fmt(r[i] if i < len(r) else "")
            if len(t) > max_col: t = t[:max_col - 1] + "…"
            rr.append(t)
        cells.append(rr)

    widths = [len(str(h)) for h in headers]
    for r in cells:
        for i, t in enumerate(r): widths[i] = max(widths[i], len(t))

    avail = w - 3 * n - 1
    while sum(widths) > avail and max(widths) > 5:
        widths[widths.index(max(widths))] -= 1

    def bord(l, m, r):
        return c(l + m.join("─" * (x + 2) for x in widths) + r, DIM)

    def row(r, head=False):
        parts = []
        for i, t in enumerate(r):
            if len(t) > widths[i]: t = t[:max(0, widths[i] - 1)] + "…"
            t = t.ljust(widths[i]) if (head or not numeric[i]) else t.rjust(widths[i])
            parts.append(c(t, BOLD) if head else t)
        j = " " + c("│", DIM) + " "
        return c("│ ", DIM) + j.join(parts) + c(" │", DIM)

    print(bord("┌", "┬", "┐"))
    print(row([str(h) for h in headers], head=True))
    print(bord("├", "┼", "┤"))
    for r in cells: print(row(r))
    print(bord("└", "┴", "┘"))
    if limit and total > limit:
        hint(f"… {total - limit} more row(s) hidden")


# ------------------------------------------------------------
# NEPSE HELPERS
# ------------------------------------------------------------

def nepse_safe(fn, *args, **kwargs):
    try:
        return True, fn(*args, **kwargs)
    except Exception as e:
        return False, e


def nepse_records_to_table(data, limit=NEPSE_TABLE_LIMIT):
    if not data or not isinstance(data, (list, tuple)):
        hint("(no rows)")
        return
    records = [d for d in data if isinstance(d, dict)]
    if not records:
        for item in data[:limit]:
            print("  " + c(fmt(item), CYAN))
        return
    headers = []
    for d in records:
        for k in d:
            if k not in headers:
                headers.append(k)
    rows = [[d.get(h) for h in headers] for d in records]
    table(headers, rows, limit=limit)


# ============================================================
# TECHNICAL ANALYSIS
# ============================================================

def _pick(d, *keys, default=None):
    low = {str(k).lower(): v for k, v in d.items()}
    for k in keys:
        if k.lower() in low:
            return low[k.lower()]
    return default


def find_history(mkt, symbol):
    """Try every plausible historical-price method name."""
    candidates = [
        ("getCompanyPriceVolumeHistory", (symbol,)),
        ("getPriceVolumeHistory",        (symbol,)),
        ("getCompanyPriceHistory",       (symbol,)),
        ("getSecurityPriceHistory",      (symbol,)),
        ("getPriceHistory",              (symbol,)),
        ("getDailyPrice",                (symbol,)),
        ("getCompanyHistory",            (symbol,)),
    ]
    for name, args in candidates:
        fn = getattr(mkt, name, None)
        if not callable(fn):
            continue
        try:
            data = fn(*args)
        except Exception:
            continue
        if data:
            return name, data
    return None, None


def normalize_ohlc(records):
    """Return list of dicts: date, open, high, low, close, volume."""
    out = []
    for r in records:
        d = r if isinstance(r, dict) else normalize(r)
        date = _pick(d, "businessDate", "business_date", "date",
                     "tradingDate", "trading_date", "dateStr")
        o    = _pick(d, "openPrice", "open_price", "open")
        h    = _pick(d, "highPrice", "high_price", "high")
        l    = _pick(d, "lowPrice", "low_price", "low")
        cl   = _pick(d, "closePrice", "close_price", "close",
                     "lastTradedPrice", "last_traded_price", "ltp")
        v    = _pick(d, "totalTradedQuantity", "total_traded_quantity",
                     "volume", "quantity", "tradedQuantity")

        # coerce numbers
        def _f(x):
            try: return float(x)
            except (TypeError, ValueError): return None

        o, h, l, cl = _f(o), _f(h), _f(l), _f(cl)
        v = _f(v)

        if cl is None:
            continue
        out.append({"date": date, "open": o, "high": h, "low": l,
                    "close": cl, "volume": v})

    # sort ascending by date string (ISO-like dates sort correctly)
    try:
        out.sort(key=lambda x: str(x["date"] or ""))
    except Exception:
        pass
    return out


# ---------- indicators ----------

def sma(values, period):
    if len(values) < period: return None
    return sum(values[-period:]) / period


def ema_series(values, period):
    if len(values) < period: return []
    k = 2.0 / (period + 1)
    out = [sum(values[:period]) / period]
    for v in values[period:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def rsi_wilder(closes, period=14):
    if len(closes) < period + 1: return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def macd_calc(closes, fast=12, slow=26, signal=9):
    if len(closes) < slow + signal:
        return None, None, None
    ema_fast = ema_series(closes, fast)
    ema_slow = ema_series(closes, slow)
    n = min(len(ema_fast), len(ema_slow))
    if n < signal:
        return None, None, None
    ema_fast = ema_fast[-n:]
    ema_slow = ema_slow[-n:]
    macd_line = [f - s for f, s in zip(ema_fast, ema_slow)]
    sig_line = ema_series(macd_line, signal)
    if not sig_line:
        return None, None, None
    return macd_line[-1], sig_line[-1], macd_line[-1] - sig_line[-1]


def bollinger(closes, period=20, mult=2.0):
    if len(closes) < period: return None, None, None
    recent = closes[-period:]
    mid = sum(recent) / period
    try:
        sd = statistics.pstdev(recent)
    except Exception:
        return None, None, None
    return mid - mult * sd, mid, mid + mult * sd


# ---------- signals ----------

def verdict_for(price, rsi_v, macd_l, macd_s, macd_h,
                sma20, sma50, sma200, bb_low, bb_mid, bb_high):
    signals = []

    # RSI
    if rsi_v is not None:
        if rsi_v < 30:
            signals.append(("BUY",  f"RSI {rsi_v:.1f} — oversold",      rsi_v))
        elif rsi_v > 70:
            signals.append(("SELL", f"RSI {rsi_v:.1f} — overbought",    rsi_v))
        else:
            signals.append(("HOLD", f"RSI {rsi_v:.1f} — neutral",       rsi_v))

    # MACD
    if macd_l is not None:
        if macd_l > macd_s and macd_h > 0:
            signals.append(("BUY",  f"MACD {macd_l:+.3f} above signal",  macd_l))
        elif macd_l < macd_s and macd_h < 0:
            signals.append(("SELL", f"MACD {macd_l:+.3f} below signal",  macd_l))
        else:
            signals.append(("HOLD", "MACD crossover pending",            macd_h))

    # Trend via SMA stack
    if sma20 and sma50:
        if price > sma20 > sma50:
            signals.append(("BUY",  "Uptrend (P > SMA20 > SMA50)",       price))
        elif price < sma20 < sma50:
            signals.append(("SELL", "Downtrend (P < SMA20 < SMA50)",     price))
        else:
            signals.append(("HOLD", "Mixed trend",                        price))

    # Long-term filter
    if sma200:
        if price > sma200:
            signals.append(("BUY",  "Above SMA200 (long bull)",          price))
        else:
            signals.append(("SELL", "Below SMA200 (long bear)",          price))

    # Bollinger Bands
    if bb_low and bb_high:
        if price <= bb_low:
            signals.append(("BUY",  "Below lower Bollinger Band",        price))
        elif price >= bb_high:
            signals.append(("SELL", "Above upper Bollinger Band",        price))
        else:
            signals.append(("HOLD", "Inside Bollinger Bands",             price))

    buys  = sum(1 for s in signals if s[0] == "BUY")
    sells = sum(1 for s in signals if s[0] == "SELL")

    if buys - sells >= 3:     overall = ("STRONG BUY",  GREEN)
    elif buys - sells >= 1:   overall = ("BUY",         GREEN)
    elif sells - buys >= 3:   overall = ("STRONG SELL", RED)
    elif sells - buys >= 1:   overall = ("SELL",        RED)
    else:                     overall = ("NEUTRAL",     YELLOW)

    return overall, buys, sells, signals


# ============================================================
# SEARCH + ANALYSE
# ============================================================

def search_stock(mkt, symbol: str):
    symbol = symbol.strip().upper()
    print()
    print(c("┌" + f" ANALYSING {symbol} ".center(term_width() - 2, "─") + "┐",
            BOLD, MAGENTA))

    # ---- current snapshot ----
    price = None
    sec_info = {}
    for method_name in ("getSecurity", "getCompanyDetails", "getSecurityDetails"):
        fn = getattr(mkt, method_name, None)
        if not callable(fn): continue
        try:
            data = fn(symbol)
            if data:
                sec_info = data if isinstance(data, dict) else normalize(data)
                break
        except Exception:
            continue

    # try a live-market lookup for the current LTP
    ok_, live = nepse_safe(mkt.getLiveMarket)
    if ok_ and isinstance(live, list):
        for row in live:
            if not isinstance(row, dict): continue
            sym = (_pick(row, "symbol", "symbolName", "symbol_name") or "").upper()
            if sym == symbol:
                sec_info.setdefault("live", row)
                price = _pick(row, "ltp", "lastTradedPrice", "last_traded_price",
                              "closePrice", "close", "lastPrice")
                break

    if price is None:
        price = _pick(sec_info, "ltp", "lastTradedPrice", "last_traded_price",
                      "closePrice", "close", "lastPrice", "last_price")

    # ---- historical ----
    hist_method, hist_raw = find_history(mkt, symbol)
    hist = normalize_ohlc(hist_raw) if hist_raw else []

    # ---- display snapshot ----
    snap = {
        "Symbol":      symbol,
        "Name":        _pick(sec_info, "securityName", "security_name", "name",
                             "companyName", "company_name") or "-",
        "Current":     price,
        "Open":        _pick(sec_info, "openPrice", "open_price", "open"),
        "High":        _pick(sec_info, "highPrice", "high_price", "high",
                             "dayHigh"),
        "Low":         _pick(sec_info, "lowPrice", "low_price", "low",
                             "dayLow"),
        "Prev Close":  _pick(sec_info, "previousClosing", "previous_closing",
                             "prevClose", "prev_close"),
        "Volume":      _pick(sec_info, "totalTradedQuantity",
                             "total_traded_quantity", "volume", "quantity"),
        "Turnover":    _pick(sec_info, "totalTradedValue", "total_traded_value",
                             "turnover"),
        "Trades":      _pick(sec_info, "totalTrades", "total_trades",
                             "noOfTransactions", "no_of_transactions"),
        "History":     f"{len(hist)} bar(s) via {hist_method or '—'}",
    }
    panel(f"SNAPSHOT · {symbol}", snap)

    if not hist:
        warn("No historical data available — cannot compute RSI / MACD / SMA.")
        warn("The nepse-client build may not expose a history endpoint.")
        print()
        return

    # ---- indicators ----
    closes  = [r["close"] for r in hist if r["close"] is not None]
    highs   = [r["high"]  for r in hist if r["high"]  is not None]
    lows    = [r["low"]   for r in hist if r["low"]   is not None]

    cur_price = price if _num(price) else closes[-1]
    cur_price = float(cur_price)

    rsi_v  = rsi_wilder(closes, RSI_PERIOD)
    macd_l, macd_s, macd_h = macd_calc(closes, MACD_FAST, MACD_SLOW, MACD_SIGNAL)

    sma20  = sma(closes, 20)
    sma50  = sma(closes, 50)
    sma200 = sma(closes, 200)

    bb_low, bb_mid, bb_high = bollinger(closes, BB_PERIOD, BB_MULT)

    # today's high/low from the snapshot, falling back to the last bar
    today_high = _pick(sec_info, "highPrice", "high_price", "high", "dayHigh")
    today_low  = _pick(sec_info, "lowPrice", "low_price", "low", "dayLow")
    if not _num(today_high): today_high = highs[-1] if highs else None
    if not _num(today_low):  today_low  = lows[-1]  if lows  else None

    # ---- indicator panel ----
    ind_items = [
        ("Current price",    cur_price),
        ("Today high",       today_high),
        ("Today low",        today_low),
        (f"RSI({RSI_PERIOD})",       rsi_v),
        (f"MACD({MACD_FAST},{MACD_SLOW})",  macd_l),
        ("MACD signal",      macd_s),
        ("MACD histogram",   macd_h),
        ("SMA(20)",          sma20),
        ("SMA(50)",          sma50),
        ("SMA(200)",         sma200),
        ("BB lower",         bb_low),
        ("BB middle",        bb_mid),
        ("BB upper",         bb_high),
    ]
    panel(f"INDICATORS · {symbol}", ind_items)

    # ---- signal summary ----
    overall, buys, sells, sig_list = verdict_for(
        cur_price, rsi_v, macd_l, macd_s, macd_h,
        sma20, sma50, sma200, bb_low, bb_mid, bb_high,
    )

    label, colour = overall
    print()
    print("  " + c("OVERALL: ", BOLD) + c(label, BOLD, colour)
          + c(f"   ({buys} buy · {sells} sell · {len(sig_list) - buys - sells} hold)",
              DIM))

    # per-signal table
    print()
    table(
        ["signal", "reason", "value"],
        [[s[0], s[1], s[2]] for s in sig_list],
    )

    # ---- recent bars (last 10) ----
    recent = hist[-10:]
    if recent:
        print()
        print("  " + c("RECENT PRICE ACTION (last 10 bars)", BOLD))
        table(
            ["date", "open", "high", "low", "close", "volume"],
            [[r["date"], r["open"], r["high"], r["low"], r["close"], r["volume"]]
             for r in recent],
        )

    print()
    print(c("  " + "─" * (term_width() - 4), DIM))


# ============================================================
# MAIN
# ============================================================

def main():
    w = term_width()

    # ---------- banner ----------
    print()
    print(c("╔" + "═" * (w - 2) + "╗", CYAN))
    print(c("║", CYAN)
          + c("NEPSE  •  LIVE MARKET DASHBOARD".center(w - 2), BOLD)
          + c("║", CYAN))
    print(c("║", CYAN)
          + c("Real-time market data  •  no broker login".center(w - 2), DIM)
          + c("║", CYAN))
    print(c("║", CYAN)
          + c(datetime.now().strftime("%A, %d %B %Y  •  %H:%M:%S").center(w - 2), DIM)
          + c("║", CYAN))
    print(c("╚" + "═" * (w - 2) + "╝", CYAN))

    # ---------- client ----------
    try:
        from nepse_client import NepseClient

        mkt = NepseClient()
        if not NEPSE_TLS_VERIFY:
            mkt.setTLSVerification(False)
    except Exception as e:
        fail(f"NEPSE client init failed: {type(e).__name__}: {e}")
        return

    # ---------- market dashboard ----------
    section("1. MARKET STATUS")
    ok_, status = nepse_safe(mkt.getMarketStatus)
    if ok_:
        is_open = status.get("isOpen") if isinstance(status, dict) else None
        if is_open is True:   ok("Market is OPEN")
        elif is_open is False: warn("Market is CLOSED")
        panel("MARKET STATUS", status)
    else:
        fail(f"getMarketStatus: {type(status).__name__}: {status}")

    section("2. MARKET SUMMARY")
    ok_, summary = nepse_safe(mkt.getSummary)
    if ok_: panel("SUMMARY", summary)
    else:   fail(f"getSummary: {type(summary).__name__}: {summary}")

    section("3. NEPSE INDEX")
    ok_, index = nepse_safe(mkt.getNepseIndex)
    if ok_:
        if isinstance(index, list):
            table(
                list(index[0].keys()) if index and isinstance(index[0], dict)
                else ["value"],
                [[r.get(k) for k in index[0].keys()] if isinstance(r, dict)
                 else [r] for r in index],
            )
        else:
            panel("NEPSE INDEX", index)
    else:
        fail(f"getNepseIndex: {type(index).__name__}: {index}")

    section("4. SUB-INDICES  (sector indices)")
    ok_, subs = nepse_safe(mkt.getNepseSubIndices)
    if ok_: nepse_records_to_table(subs)
    else:   fail(f"getNepseSubIndices: {type(subs).__name__}: {subs}")

    section("5. TOP GAINERS")
    ok_, gainers = nepse_safe(mkt.getTopGainers)
    if ok_: nepse_records_to_table(gainers, limit=NEPSE_TOP_N)
    else:   fail(f"getTopGainers: {type(gainers).__name__}: {gainers}")

    section("6. TOP LOSERS")
    ok_, losers = nepse_safe(mkt.getTopLosers)
    if ok_: nepse_records_to_table(losers, limit=NEPSE_TOP_N)
    else:   fail(f"getTopLosers: {type(losers).__name__}: {losers}")

    section("7. LIVE MARKET  •  ALL SECURITIES")
    ok_, live = nepse_safe(mkt.getLiveMarket)
    if ok_:
        if isinstance(live, list) and live:
            ok(f"{len(live)} securit(ies) returned")
            nepse_records_to_table(live, limit=NEPSE_TABLE_LIMIT)
        else:
            hint("(empty live-market payload)")
    else:
        fail(f"getLiveMarket: {type(live).__name__}: {live}")

    section("8. SUPPLY & DEMAND")
    ok_, sd = nepse_safe(mkt.getSupplyDemand)
    if ok_:
        if isinstance(sd, list): nepse_records_to_table(sd, limit=NEPSE_TOP_N)
        else:                    panel("SUPPLY & DEMAND", sd)
    else:
        fail(f"getSupplyDemand: {type(sd).__name__}: {sd}")

    section("9. PRICE / VOLUME")
    ok_, pv = nepse_safe(mkt.getPriceVolume)
    if ok_:
        if isinstance(pv, list): nepse_records_to_table(pv, limit=NEPSE_TOP_N)
        else:                    panel("PRICE / VOLUME", pv)
    else:
        fail(f"getPriceVolume: {type(pv).__name__}: {pv}")

    # ========================================================
    # INTERACTIVE STOCK ANALYSIS
    # ========================================================

    section("10. STOCK TECHNICAL ANALYSIS")

    print("  " + c("Commands:", BOLD))
    print("    " + c("<SYMBOL>", CYAN) + c("        analyse a stock (e.g. NABIL)", DIM))
    print("    " + c("help", BOLD)     + c("            show this help", DIM))
    print("    " + c("quit", BOLD)     + c("            exit", DIM))
    print("    " + c("Ctrl+C", BOLD)   + c("          exit anytime", DIM))
    print()

    while True:
        try:
            raw = input(c("  search> ", BOLD, CYAN)).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not raw:
            continue

        low = raw.lower()

        if low in ("quit", "exit", "q"):
            break

        if low == "help":
            print("    " + c("<SYMBOL>", CYAN) + c("        analyse a stock", DIM))
            print("    " + c("help", BOLD)     + c("            this help", DIM))
            print("    " + c("quit", BOLD)     + c("            exit", DIM))
            continue

        # treat as symbol
        symbol = raw.upper()
        try:
            search_stock(mkt, symbol)
        except Exception as e:
            fail(f"Analysis failed for {symbol}: {type(e).__name__}: {e}")

    # ---------- done ----------
    print()
    print(c("  Exited. Goodbye.", DIM))
    print()


if __name__ == "__main__":
    main()