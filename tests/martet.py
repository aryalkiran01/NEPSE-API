# ============================================================
#  TMS 57  —  MARKET DATA DISCOVERY + DASHBOARD
#
#  Phase 1: introspect TmsClient and list every public method
#           (name + signature + short docstring).
#  Phase 2: auto-call every method whose name looks market-
#           related, render whatever it returns.
#  Phase 3: render the whole NEPSE market if a "live price"
#           style endpoint is found.
#
#  READ-ONLY. No orders are ever sent.
# ============================================================

from __future__ import annotations

import inspect
import os
import shutil
import sys
from datetime import datetime

from nepse_tms import TmsClient

# ------------------------------------------------------------
# CONFIG
# ------------------------------------------------------------

TMS_URL  = "https://tms57.nepsetms.com.np"
USERNAME = "test"
PASSWORD = "test"

FORCE_WIDTH    = None
MAX_COL_WIDTH  = 26
MAX_TABLE_ROWS = 100

# Names that suggest a whole-market feed (used only for Phase 2/3).
MARKET_HINTS = (
    "market", "status", "index", "nepse", "sub_index", "sector",
    "gainer", "loser", "turnover", "trade", "transaction",
    "supply", "demand", "price", "live", "quote", "tick",
    "security", "symbol", "scrip", "company", "top",
)

# ------------------------------------------------------------
# TERMINAL PRIMITIVES
# ------------------------------------------------------------

_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None

RESET  = "\033[0m"
BOLD   = "\033[1m"
DIM    = "\033[2m"
RED    = "\033[31m"
GREEN  = "\033[32m"
YELLOW = "\033[33m"
CYAN   = "\033[36m"
MAGENTA= "\033[35m"


def c(text, *styles):
    if not _COLOR or not styles:
        return str(text)
    return "".join(styles) + str(text) + RESET


def width() -> int:
    if FORCE_WIDTH:
        return FORCE_WIDTH
    cols = shutil.get_terminal_size((100, 24)).columns
    return max(60, min(cols, 130))


# ------------------------------------------------------------
# VALUE NORMALISATION
# ------------------------------------------------------------

def normalize(obj, depth: int = 0) -> dict:
    if obj is None or depth > 1:
        return {}
    if isinstance(obj, dict):
        return dict(obj)
    out = {}
    for name in dir(obj):
        if name.startswith("_"):
            continue
        try:
            value = getattr(obj, name)
        except Exception:
            continue
        if callable(value):
            continue
        out[name] = value
    return out


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def fmt(value, depth: int = 0) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "YES" if value else "NO"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.2f}"
    if isinstance(value, str):
        return value.strip() or "-"
    if depth >= 1:
        return str(value)
    if isinstance(value, (list, tuple, set)):
        return ", ".join(fmt(v, depth + 1) for v in value) or "-"
    if isinstance(value, dict):
        return "  ".join(f"{k}={fmt(v, depth + 1)}" for k, v in value.items()) or "-"
    nested = normalize(value)
    if nested:
        return "  ".join(f"{k}={fmt(v, depth + 1)}" for k, v in nested.items())
    return str(value)


# ------------------------------------------------------------
# WIDGETS
# ------------------------------------------------------------

def section(number: str, title: str) -> None:
    w = width()
    print()
    print(c("━" * w, DIM))
    print(c(f" {number}. {title} ", BOLD, CYAN))
    print(c("━" * w, DIM))


def ok(message: str) -> None:
    print("  " + c(" ✔ ", BOLD, GREEN) + message)


def fail(label: str, exc: Exception) -> None:
    print("  " + c(" ✖ ", BOLD, RED)
          + c(label, BOLD) + " failed → "
          + c(f"{type(exc).__name__}: {exc}", RED))


def hint(message: str) -> None:
    print("  " + c(message, DIM))


def panel(title: str, data, w: int | None = None) -> None:
    w = w or width()
    inner = w - 4

    if isinstance(data, dict):
        items = list(data.items())
    elif isinstance(data, (list, tuple)):
        items = list(data)
    else:
        items = list(normalize(data).items())

    print(c("┌" + f" {title} ".center(w - 2, "─") + "┐", DIM))

    if not items:
        print(c("│ ", DIM) + c("(no data)".ljust(inner), DIM) + c(" │", DIM))
    else:
        key_w = min(max(len(str(k)) for k, _ in items), 30)
        for key, value in items:
            key = str(key)
            if len(key) > key_w:
                key = key[: key_w - 1] + "…"
            key = key.ljust(key_w)

            room = inner - key_w - 3
            text = fmt(value)
            if len(text) > room:
                text = text[: max(0, room - 1)] + "…"

            plain = f"{key} : {text}"
            line  = c(key, BOLD) + " : " + c(text, CYAN)
            print(c("│ ", DIM) + line + " " * max(0, inner - len(plain)) + c(" │", DIM))

    print(c("└" + "─" * (w - 2) + "┘", DIM))


def table(headers, rows, w: int | None = None, max_col: int = MAX_COL_WIDTH,
          limit: int | None = None) -> None:
    w = w or width()
    n = len(headers)

    if n == 0 or not rows:
        print(c("  (no rows)", DIM))
        return

    total = len(rows)
    if limit and total > limit:
        rows = rows[:limit]

    numeric = []
    for i in range(n):
        vals = [r[i] for r in rows if i < len(r) and r[i] not in (None, "")]
        numeric.append(bool(vals) and all(_is_num(v) for v in vals))

    cells = []
    for row in rows:
        rendered = []
        for i in range(n):
            text = fmt(row[i] if i < len(row) else "")
            if len(text) > max_col:
                text = text[: max_col - 1] + "…"
            rendered.append(text)
        cells.append(rendered)

    widths = [len(str(h)) for h in headers]
    for row in cells:
        for i, text in enumerate(row):
            widths[i] = max(widths[i], len(text))

    available = w - 3 * n - 1
    while sum(widths) > available and max(widths) > 5:
        widths[widths.index(max(widths))] -= 1

    def border(left, mid, right):
        return c(left + mid.join("─" * (x + 2) for x in widths) + right, DIM)

    def render(row, is_header=False):
        parts = []
        for i, text in enumerate(row):
            if len(text) > widths[i]:
                text = text[: max(0, widths[i] - 1)] + "…"
            text = text.ljust(widths[i]) if (is_header or not numeric[i]) \
                   else text.rjust(widths[i])
            parts.append(c(text, BOLD) if is_header else text)
        joiner = " " + c("│", DIM) + " "
        return c("│ ", DIM) + joiner.join(parts) + c(" │", DIM)

    print(border("┌", "┬", "┐"))
    print(render([str(h) for h in headers], is_header=True))
    print(border("├", "┼", "┤"))
    for row in cells:
        print(render(row))
    print(border("└", "┴", "┘"))

    if limit and total > limit:
        hint(f"… {total - limit} more row(s) hidden (MAX_TABLE_ROWS={limit})")


# ------------------------------------------------------------
# DATA HELPERS
# ------------------------------------------------------------

def rows_from(objects):
    dicts = [o if isinstance(o, dict) else normalize(o) for o in objects]
    headers = []
    for d in dicts:
        for key in d:
            if key not in headers:
                headers.append(key)
    rows = [[d.get(h) for h in headers] for d in dicts]
    return headers, rows


def looks_like_records(value):
    return (
        isinstance(value, (list, tuple))
        and value
        and all(isinstance(v, dict) or hasattr(v, "__dict__") for v in value)
    )


def auto_render(title: str, data) -> None:
    if data is None:
        hint("(no data)")
        return
    if looks_like_records(data):
        headers, rows = rows_from(data)
        table(headers, rows, limit=MAX_TABLE_ROWS)
        return
    if isinstance(data, (list, tuple)) and not data:
        hint("(empty list)")
        return
    if isinstance(data, (list, tuple)):
        print("  " + c(fmt(data), CYAN))
        return
    panel(title, data)


# ------------------------------------------------------------
# PHASE 1  —  INTROSPECT TmsClient
# ------------------------------------------------------------

def introspect_client() -> list[tuple[str, str, str]]:
    """Return [(name, signature, docstring_first_line), …] for public methods."""
    rows = []
    for name in sorted(dir(TmsClient)):
        if name.startswith("_"):
            continue
        attr = getattr(TmsClient, name, None)
        if not callable(attr):
            continue

        try:
            sig = str(inspect.signature(attr))
        except (TypeError, ValueError):
            sig = "(?)"

        doc = (inspect.getdoc(attr) or "").strip().splitlines()
        doc = doc[0] if doc else ""

        rows.append((name, sig, doc))
    return rows


def print_method_list(rows) -> None:
    if not rows:
        hint("No public methods found.")
        return

    name_w = max(len(r[0]) for r in rows)
    name_w = min(name_w, 32)

    for name, sig, doc in rows:
        # short signature: drop the leading (self, ...) noise
        short_sig = sig.replace("(self, ", "(").replace("(self)", "()")
        if len(short_sig) > 60:
            short_sig = short_sig[:59] + "…"

        line = (
            c("  • ", DIM)
            + c(name.ljust(name_w), BOLD, CYAN)
            + c("  " + short_sig, DIM)
        )
        print(line)
        if doc:
            print("    " + c(doc[: width() - 6], DIM, MAGENTA))


# ------------------------------------------------------------
# PHASE 2  —  AUTO-CALL MARKET-LIKE METHODS
# ------------------------------------------------------------

def classify_market_methods(method_rows) -> list[tuple[str, str]]:
    """Return [(name, sig), …] for methods whose name hints market data."""
    picked = []
    for name, sig, _doc in method_rows:
        low = name.lower()
        if any(h in low for h in MARKET_HINTS):
            picked.append((name, sig))
    return picked


def call_zero_arg(client, name, sig):
    """
    Call a client method if it takes no required args beyond self.
    Returns (status, payload) where status is 'ok' | 'skip' | 'error'.
    """
    try:
        bound_sig = inspect.signature(getattr(client, name))
    except (TypeError, ValueError):
        bound_sig = None

    if bound_sig is not None:
        required = [
            p for p in bound_sig.parameters.values()
            if p.default is inspect.Parameter.empty
            and p.kind in (p.POSITIONAL_ONLY,
                           p.POSITIONAL_OR_KEYWORD,
                           p.KEYWORD_ONLY)
        ]
        if required:
            return "skip", None

    try:
        return "ok", getattr(client, name)()
    except Exception as e:
        return "error", e


# ------------------------------------------------------------
# PHASE 3  —  WHOLE-MARKET PRICE TABLE
# ------------------------------------------------------------

PRICE_FIELD_ALIASES = {
    "symbol": ("symbol", "symbolName", "symbol_name", "securitySymbol",
               "security_symbol", "scrip", "ticker", "code"),
    "ltp":    ("lastTradedPrice", "last_traded_price", "ltp", "ltP",
               "lastPrice", "last_price", "closePrice", "close"),
    "open":   ("openPrice", "open_price", "open"),
    "high":   ("highPrice", "high_price", "high"),
    "low":    ("lowPrice", "low_price", "low"),
    "prev":   ("previousClosingPrice", "previous_closing_price",
               "prevClose", "prev_close", "previousClose"),
    "change": ("change", "priceChange", "price_change", "netChange",
               "net_change", "difference"),
    "pct":    ("percentageChange", "percentage_change", "pctChange",
               "pct_change", "changePercent", "change_percent", "percentChange"),
    "volume": ("totalTradedQuantity", "total_traded_quantity", "volume",
               "quantity", "tradedQuantity", "traded_quantity"),
    "turnover": ("totalTradedValue", "total_traded_value", "turnover",
                 "value", "amount"),
    "trades": ("totalTrades", "total_trades", "noOfTransactions",
               "no_of_transactions", "trades", "transactions"),
}


def pick(d, aliases):
    for a in aliases:
        if a in d:
            return d[a]
    # case-insensitive fallback
    low = {str(k).lower(): v for k, v in d.items()}
    for a in aliases:
        if a.lower() in low:
            return low[a.lower()]
    return None


def build_price_table(records):
    headers = ["symbol", "ltp", "change", "pct", "open", "high",
               "low", "prev", "volume", "turnover", "trades"]
    rows = []
    for r in records:
        d = r if isinstance(r, dict) else normalize(r)
        row = []
        for key in headers:
            aliases = PRICE_FIELD_ALIASES.get(key, (key,))
            row.append(pick(d, aliases))
        rows.append(row)
    return headers, rows


# ------------------------------------------------------------
# MAIN
# ------------------------------------------------------------

def main() -> None:
    w = width()

    print()
    print(c("╔" + "═" * (w - 2) + "╗", CYAN))
    print(c("║", CYAN)
          + c("TMS 57  •  MARKET DATA DISCOVERY".center(w - 2), BOLD)
          + c("║", CYAN))
    print(c("║", CYAN)
          + c(datetime.now().strftime("%A, %d %B %Y  •  %H:%M:%S").center(w - 2), DIM)
          + c("║", CYAN))
    print(c("╚" + "═" * (w - 2) + "╝", CYAN))

    client = TmsClient(TMS_URL)

    # ---------- login ----------
    section("1", "SESSION")
    try:
        account = client.login(USERNAME, PASSWORD)
    except Exception as e:
        fail("Login", e)
        return
    ok("Connected and authenticated")
    panel("ACCOUNT", account)

    # ---------- phase 1: introspect ----------
    section("2", "AVAILABLE CLIENT METHODS")
    methods = introspect_client()
    ok(f"{len(methods)} public method(s) found")
    print()
    print_method_list(methods)

    # ---------- phase 2: auto-call market methods ----------
    section("3", "MARKET-LIKE METHODS  (auto-called)")

    candidates = classify_market_methods(methods)
    if not candidates:
        hint("No market-like method names matched. See the full list above.")
    else:
        hint(f"Testing {len(candidates)} candidate(s): "
             + ", ".join(n for n, _ in candidates))

    probed = []  # keep non-empty payloads for phase 3
    for name, _sig in candidates:
        print()
        print(c(f"  ▶  client.{name}()", BOLD, YELLOW))

        status, payload = call_zero_arg(client, name, _sig)

        if status == "skip":
            hint("skipped (requires arguments)")
            continue
        if status == "error":
            fail(name, payload)
            continue

        try:
            auto_render(name, payload)
            ok("loaded")
            if payload not in (None, [], {}):
                probed.append((name, payload))
        except Exception as e:
            fail(f"Render {name}", e)

    # ---------- phase 3: whole-market price table ----------
    section("4", "WHOLE-MARKET PRICE TABLE")

    # Prefer a payload that looks like a big list of symbol records.
    price_source = None
    price_source_name = None
    for name, payload in probed:
        if looks_like_records(payload) and len(payload) >= 5:
            price_source = payload
            price_source_name = name
            break

    if price_source is None:
        # Fallback: query a known symbol list if the client exposes one.
        for fallback in ("symbols", "all_symbols", "security_list",
                         "scrips", "companies"):
            fn = getattr(client, fallback, None)
            if callable(fn):
                try:
                    payload = fn()
                    if looks_like_records(payload):
                        price_source = payload
                        price_source_name = fallback
                        break
                except Exception:
                    pass

    if price_source is None:
        hint("No whole-market price feed found in this client build.")
        hint("Check the method list in section 2 for the actual method name,")
        hint("then add it to MARKET_HINTS or call it directly.")
    else:
        headers, rows = build_price_table(price_source)
        # drop fully-empty columns
        keep = [i for i in range(len(headers))
                if any(r[i] not in (None, "", "-") for r in rows)]
        headers = [headers[i] for i in keep]
        rows    = [[r[i] for i in keep] for r in rows]

        ok(f"{len(rows)} symbol(s) via client.{price_source_name}()")
        table(headers, rows, limit=MAX_TABLE_ROWS)

    # ---------- summary ----------
    section("•", "SUMMARY")
    panel("RUN SUMMARY", [
        ("Public methods",   len(methods)),
        ("Market methods",   len(candidates)),
        ("Payloads probed",  len(probed)),
        ("Price feed",       price_source_name or "none"),
        ("Finished",         datetime.now().strftime("%H:%M:%S")),
        ("Mode",             "READ-ONLY"),
    ])

    print()
    print(c("  No BUY sent. No SELL sent. No order modified. No order cancelled.", DIM))
    print()


if __name__ == "__main__":
    main()