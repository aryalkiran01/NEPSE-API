# NEPSE TMS API & Fast Trader Terminal

[![PyPI](https://img.shields.io/pypi/v/nepse-tms-api.svg)](https://pypi.org/project/nepse-tms-api/)
[![Python](https://img.shields.io/pypi/pyversions/nepse-tms-api.svg)](https://pypi.org/project/nepse-tms-api/)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A high-performance Python client, low-latency execution adapter, and Telegram control terminal for **NEPSE TMS** broker portals (`tms{NN}.nepsetms.com.np`).

Direct REST API integration with local captcha resolution, risk engine validation, and automated After Market Order (AMO) support — **no browser, no Selenium, no web scraping.**

---

## 🚀 Quick Execution Cheatsheet

### 1. Run the NEPSE Quant Terminal (Textual TUI Workstation)
Launch the modern, keyboard-driven terminal workstation with 9 dedicated screens:

```bash
# Launch in PAPER Trading Mode (Default & Recommended)
uv run python -m nepse_tms.terminal

# Launch in DRY-RUN Mode (Full risk validation without sending orders to TMS)
uv run python -m nepse_tms.terminal --mode DRY_RUN

# Launch in SIMULATION Mode
uv run python -m nepse_tms.terminal --mode SIMULATION

# Custom broker or database path
uv run python -m nepse_tms.terminal --mode PAPER --broker-id 57 --db-path nepse_tms.db
```

#### ⌨️ Terminal Keyboard Shortcuts & Navigation
| Shortcut | Action | Description |
| :--- | :--- | :--- |
| **`B`** | **Buy Dialog** | Open interactive Buy Order entry modal |
| **`S`** | **Sell Dialog** | Open interactive Sell Order entry modal |
| **`R`** | **Refresh All** | Immediately re-query market prices, positions, and orders |
| **`W`** | **Watchlist** | Navigate directly to the Watchlist screen |
| **`P`** | **Positions** | Navigate directly to Portfolio & Depository Holdings |
| **`H`** / **`?`** | **Help** | Display keyboard shortcuts and modal guide |
| **`Q`** | **Quit** | Cleanly disconnect sessions and exit the workstation |

#### 🖥️ Workstation Screens (9 Dedicated Tabs)
1. **Market**: Live indices, sector turnover, top gainers/losers, and market summary.
2. **Watchlist**: Real-time monitored scrip table with instant Buy/Sell triggers.
3. **Signals**: Real-time technical strategy signals and indicators (RSI, EMA, Breakouts).
4. **Positions**: Depository holdings, WACC average price, and real-time unrealized P&L.
5. **Orders**: Active order book, order status tracking, and cancel triggers.
6. **Strategies**: Active automated trading strategies with arm/disarm controls.
7. **Risk**: Circuit breakers, daily loss meters, margin limits, and market-hours guard status.
8. **AI Assistant**: Natural language market analysis and command assistance.
9. **Logs**: Real-time structured system audit trail with automated secret redaction.

---

### 2. Run the Telegram Bot Control Service
```bash
# Run Telegram Bot in PAPER Mode (Default)
uv run python -m nepse_tms

# Run Telegram Bot in LIVE Mode
# (Requires valid TMS credentials and TELEGRAM_BOT_TOKEN in .env)
TRADING_MODE=LIVE uv run python -m nepse_tms
```

---

### 3. Run the Test Suite
```bash
# Run all 540+ unit and adversarial hardening tests
uv run pytest tests/ -q

# Run the Terminal TUI test suite
uv run pytest tests/test_terminal_tui.py -v

# Run the Adversarial Hardening test suite
uv run pytest tests/test_adversarial_final_hardening.py -v
```

---

## ⚙️ Environment Configuration (`.env`)

Copy `.env.example` to `.env` in the project root:

```ini
# ==========================================
# NEPSE Fast Trader - Environment Variables
# ==========================================

# 1. Execution Mode: PAPER (default), SIMULATION, DRY_RUN, LIVE
TRADING_MODE=PAPER

# 2. NEPSE TMS Broker Configuration
# TMS_BROKER_ID automatically resolves hostnames (e.g. 57 -> https://tms57.nepsetms.com.np)
TMS_BROKER_ID=57
TMS_USERNAME=your_tms_username
TMS_PASSWORD=your_tms_password

# 3. Telegram Bot Control & Notifications
TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrsTUVwxyZ
TELEGRAM_CHAT_ID=123456789

# 4. Security & Encryption
NEPSE_SESSION_SECRET=your_random_secret_key_here

# 5. Database Configuration
NEPSE_DB_PATH=nepse_tms.db
```

---

## 📱 Telegram Control Terminal & Commands

When `uv run python -m nepse_tms` is running, control the engine directly via Telegram:

### 🟢 Order Entry Commands
- `/buy SYMBOL QTY [PRICE] [NORMAL|AMO] [tp=PRICE] [sl=PRICE]`
  - Example: `/buy PCIL 10 640`
  - Example: `/buy GCIL 25 401.30 tp=450 sl=380`
- `/sell SYMBOL QTY [PRICE] [NORMAL|AMO]`
  - Example: `/sell PCIL 10 650`
- `/confirm_order TOKEN_ID` (or click inline `[Confirm Order]` button)
- `/cancel_order ORDER_ID`

### 🌙 After Market Orders (AMO)
- NEPSE trading hours: **11:00 AM – 3:00 PM (Sun–Thu)**.
- Orders placed outside trading hours (when market is **CLOSED**) automatically route through the After Market Order (AMO) pipeline.
- AMO limit prices are validated against the Daily Price Range (DPR) and tick size, completely bypassing closed-market placeholder prices (`100.0`).
- To place an explicit AMO order: `/buy PCIL 10 640 AMO`.

### 📊 Market & Analytics Commands
- `/hot` — Inspect top 10 technical BUY/SELL hot stock candidates calculated from genuine historical session data (RSI, MACD, MA20/MA50).
- `/gainers` — View top NEPSE market gainers.
- `/losers` — View top NEPSE market losers.
- `/scrip SYMBOL` — Inspect scrip details, Daily Price Range (DPR), and board lot limits.

### 💼 Portfolio & Account Commands
- `/portfolio` — View current holdings, free quantity, and real cost-basis profit & loss.
- `/orders` — List active, pending, and past executed orders.
- `/summary` — Account snapshot and available collateral.

---

## 🧪 Testing & Quality Assurance

The project contains a comprehensive test suite covering all risk checks, scrip validations, database persistence, and execution modes.

### Run Tests:
```bash
# Run quiet test suite (Recommended)
uv run --extra dev pytest tests/ -q

# Run verbose with line trace
uv run --extra dev pytest tests/ -v

# Run test coverage report
uv run --extra dev pytest --cov=src/nepse_tms tests/
```

### Key Test Categories:
- `test_phase16_scrip_portfolio_amo_audit.py`: Valid/invalid NEPSE scrip validation, genuine P/L calculation, and real TMS AMO payload contract.
- `test_tms_trading_terminal.py`: Telegram command parsing, order review tokens, and multi-step interactive flows.
- `test_phase5_risk_telegram.py` & `test_phase6_execution_telegram.py`: RiskEngine bounds checks (collateral, DPR, tick size, max value) and ExecutionEngine state machine.

---

## 🐍 Python Client Library Usage

You can also use `nepse-tms-api` directly as a Python library in your own scripts:

```python
from nepse_tms import TmsClient

# Connect to broker portal (e.g. Broker 57)
with TmsClient("https://tms57.nepsetms.com.np") as client:
    # Solves captcha locally and authenticates
    client.login("YOUR_CLIENT_CODE", "YOUR_PASSWORD")

    # Read free sellable holdings
    for holding in client.holdings():
        print(f"{holding.symbol}: Total = {holding.total_quantity}, Free = {holding.free_quantity}")

    # Fetch live price band immediately before ordering
    band = client.price_band("PCIL")
    print(f"PCIL LTP: {band.ltp}, Range: {band.low}-{band.high}")

    # Place a limit order safely
    result = client.place_order("BUY", "PCIL", 10, 640.0)
    print("Submitted:", result.submitted, result.message)
```

---

## 🛡️ Risk & Safety Features

- **Isolated Hot Path**: Fast execution pipeline (Market Data -> Trigger -> Risk -> Execution -> TMS) isolated from UI latency.
- **Circuit Breaker & Kill Switch**: Emergency disarm triggers if consecutive order errors occur.
- **Invalid Scrip Rejection**: Inputs are validated against the authoritative NEPSE security master prior to order creation.
- **Collateral & Free Quantity Protection**: Buy orders check available collateral; sell orders enforce free depository holding bounds.

---

## 📄 License & Disclaimer

- **License**: MIT
- **Disclaimer**: Unofficial library. Not affiliated with or endorsed by NEPSE or any broker. Users are responsible for their own trading activity and credentials.
