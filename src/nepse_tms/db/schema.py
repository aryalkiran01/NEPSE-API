"""
Schema definitions for persistent SQLite database.

All 16 required tables + schema_version + risk_state:
- users, accounts, securities
- strategies, strategy_events
- orders, order_events, executions
- fills, positions, trades, fees
- pnl_snapshots, latency_events, system_events, telegram_commands
- risk_events, risk_state, reconciliation_events
"""

SCHEMA_VERSION = 2

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

-- ===================================================================
-- 1. Users
-- ===================================================================
CREATE TABLE IF NOT EXISTS users (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    username            TEXT    NOT NULL UNIQUE,
    display_name        TEXT,
    member_code         TEXT,
    created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- ===================================================================
-- 2. Accounts
-- ===================================================================
CREATE TABLE IF NOT EXISTS accounts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id             INTEGER NOT NULL REFERENCES users(id),
    client_id           INTEGER NOT NULL,
    broker_user_id      INTEGER NOT NULL,
    member_code         TEXT    NOT NULL,
    display_name        TEXT,
    collateral          REAL,
    utilized_collateral REAL,
    raw_json            TEXT,
    created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- ===================================================================
-- 3. Securities
-- ===================================================================
CREATE TABLE IF NOT EXISTS securities (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol                TEXT    NOT NULL UNIQUE,
    security_id           INTEGER NOT NULL,
    exchange_security_id  INTEGER NOT NULL,
    isin                  TEXT,
    tick_size             REAL    NOT NULL DEFAULT 0.1,
    board_lot             INTEGER NOT NULL DEFAULT 1,
    max_quantity          INTEGER NOT NULL DEFAULT 100000,
    dpr_low               REAL    NOT NULL DEFAULT 0.0,
    dpr_high              REAL    NOT NULL DEFAULT 0.0,
    security_name         TEXT,
    raw_json              TEXT,
    created_at            TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at            TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- ===================================================================
-- 4. Strategies
-- ===================================================================
CREATE TABLE IF NOT EXISTS strategies (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id         TEXT    NOT NULL UNIQUE,
    user_id             TEXT,
    symbol              TEXT    NOT NULL,
    side                TEXT    NOT NULL,
    total_quantity      INTEGER NOT NULL,
    filled_quantity     INTEGER NOT NULL DEFAULT 0,
    remaining_quantity  INTEGER NOT NULL DEFAULT 0,
    reserved_quantity   INTEGER NOT NULL DEFAULT 0,
    entry_price         REAL    NOT NULL,
    target_price        REAL,
    stop_loss_price     REAL,
    trailing_config_json TEXT,
    oco_enabled         INTEGER NOT NULL DEFAULT 1,
    state               TEXT    NOT NULL DEFAULT 'CREATED',
    trigger_state       TEXT,
    execution_trigger_ids_json TEXT,
    legs_json           TEXT,
    created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    closed_at           TEXT
);

CREATE INDEX IF NOT EXISTS idx_strategies_symbol ON strategies(symbol);
CREATE INDEX IF NOT EXISTS idx_strategies_state ON strategies(state);
CREATE INDEX IF NOT EXISTS idx_strategies_user ON strategies(user_id);

-- ===================================================================
-- 5. Strategy Events (state transitions audit log)
-- ===================================================================
CREATE TABLE IF NOT EXISTS strategy_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id         TEXT    NOT NULL,
    from_state          TEXT    NOT NULL,
    to_state            TEXT    NOT NULL,
    reason              TEXT,
    timestamp           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_strategy_events_strategy_id ON strategy_events(strategy_id);

-- ===================================================================
-- 6. Orders
-- ===================================================================
CREATE TABLE IF NOT EXISTS orders (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id        TEXT    NOT NULL UNIQUE,
    strategy_id         TEXT,
    user_id             TEXT,
    leg_id              TEXT,
    tms_order_id        TEXT,
    symbol              TEXT    NOT NULL,
    side                TEXT    NOT NULL,
    order_type          TEXT    NOT NULL DEFAULT 'LIMIT',
    quantity            INTEGER NOT NULL,
    filled_quantity     INTEGER NOT NULL DEFAULT 0,
    remaining_quantity  INTEGER NOT NULL DEFAULT 0,
    requested_price     REAL    NOT NULL,
    submitted_price     REAL,
    avg_fill_price      REAL,
    state               TEXT    NOT NULL DEFAULT 'SUBMITTING',
    reconciliation_req  INTEGER NOT NULL DEFAULT 0,
    error_message       TEXT,
    created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_orders_strategy_id ON orders(strategy_id);
CREATE INDEX IF NOT EXISTS idx_orders_symbol ON orders(symbol);
CREATE INDEX IF NOT EXISTS idx_orders_state ON orders(state);
CREATE INDEX IF NOT EXISTS idx_orders_tms_order_id ON orders(tms_order_id);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);

-- ===================================================================
-- 7. Order Events (state transitions audit log)
-- ===================================================================
CREATE TABLE IF NOT EXISTS order_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id        TEXT    NOT NULL,
    from_state          TEXT    NOT NULL,
    to_state            TEXT    NOT NULL,
    reason              TEXT,
    timestamp           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_order_events_execution_id ON order_events(execution_id);

-- ===================================================================
-- 8. Executions
-- ===================================================================
CREATE TABLE IF NOT EXISTS executions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id        TEXT    NOT NULL UNIQUE,
    strategy_id         TEXT,
    trigger_id          TEXT,
    user_id             TEXT,
    symbol              TEXT    NOT NULL,
    side                TEXT    NOT NULL,
    quantity            INTEGER NOT NULL,
    limit_price         REAL    NOT NULL,
    trigger_price       REAL,
    status              TEXT    NOT NULL DEFAULT 'PENDING',
    raw_payload_json    TEXT,
    timestamp_ns        INTEGER,
    created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_executions_execution_id ON executions(execution_id);
CREATE INDEX IF NOT EXISTS idx_executions_strategy_id ON executions(strategy_id);
CREATE INDEX IF NOT EXISTS idx_executions_user ON executions(user_id);

-- ===================================================================
-- 9. Fills
-- ===================================================================
CREATE TABLE IF NOT EXISTS fills (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    fill_id             TEXT,
    execution_id        TEXT    NOT NULL,
    tms_order_id        TEXT,
    symbol              TEXT    NOT NULL,
    side                TEXT    NOT NULL,
    fill_quantity       INTEGER NOT NULL,
    fill_price          REAL    NOT NULL,
    fee                 REAL    NOT NULL DEFAULT 0.0,
    timestamp           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_fills_execution_id ON fills(execution_id);
CREATE INDEX IF NOT EXISTS idx_fills_symbol ON fills(symbol);
CREATE UNIQUE INDEX IF NOT EXISTS idx_fills_unique ON fills(execution_id, tms_order_id, fill_quantity, fill_price, timestamp);

-- ===================================================================
-- 10. Positions (current depository snapshot)
-- ===================================================================
CREATE TABLE IF NOT EXISTS positions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id             TEXT,
    account_id          TEXT,
    symbol              TEXT    NOT NULL,
    total_quantity      REAL    NOT NULL DEFAULT 0.0,
    free_quantity       REAL    NOT NULL DEFAULT 0.0,
    reserved_quantity   REAL    NOT NULL DEFAULT 0.0,
    avg_cost            REAL,
    security_name       TEXT,
    updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    snapshot_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_positions_symbol ON positions(symbol);
CREATE INDEX IF NOT EXISTS idx_positions_user ON positions(user_id);

-- ===================================================================
-- 11. Trades (completed trade lifecycle records)
-- ===================================================================
CREATE TABLE IF NOT EXISTS trades (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id            TEXT,
    user_id             TEXT,
    account_id          TEXT,
    strategy_id         TEXT,
    execution_id        TEXT,
    entry_order_id      TEXT,
    exit_order_id       TEXT,
    trigger_id          TEXT,
    symbol              TEXT    NOT NULL,
    side                TEXT    NOT NULL,
    quantity            INTEGER NOT NULL,
    entry_quantity      INTEGER,
    exit_quantity       INTEGER,
    entry_price         REAL    NOT NULL,
    entry_avg_price     REAL,
    exit_price          REAL,
    exit_avg_price      REAL,
    gross_pnl           REAL    NOT NULL DEFAULT 0.0,
    realized_pnl       REAL    NOT NULL DEFAULT 0.0,
    net_pnl             REAL    NOT NULL DEFAULT 0.0,
    roi_pct             REAL    NOT NULL DEFAULT 0.0,
    slippage            REAL    NOT NULL DEFAULT 0.0,
    fees                REAL    NOT NULL DEFAULT 0.0,
    holding_duration_s  REAL,
    opened_at           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    closed_at           TEXT
);

CREATE INDEX IF NOT EXISTS idx_trades_strategy_id ON trades(strategy_id);
CREATE INDEX IF NOT EXISTS idx_trades_symbol ON trades(symbol);
CREATE INDEX IF NOT EXISTS idx_trades_user ON trades(user_id);


-- ===================================================================
-- 12. Fees
-- ===================================================================
CREATE TABLE IF NOT EXISTS fees (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id        TEXT,
    fill_id             TEXT,
    tms_order_id        TEXT,
    symbol              TEXT,
    fee_type            TEXT    NOT NULL DEFAULT 'BROKERAGE',
    amount              REAL    NOT NULL DEFAULT 0.0,
    currency            TEXT    NOT NULL DEFAULT 'NPR',
    timestamp           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_fees_execution_id ON fees(execution_id);

-- ===================================================================
-- 13. P&L Snapshots (periodic/daily summaries)
-- ===================================================================
CREATE TABLE IF NOT EXISTS pnl_snapshots (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_date       TEXT    NOT NULL,
    realized_pnl       REAL    NOT NULL DEFAULT 0.0,
    unrealized_pnl     REAL    NOT NULL DEFAULT 0.0,
    total_fees          REAL    NOT NULL DEFAULT 0.0,
    trade_count         INTEGER NOT NULL DEFAULT 0,
    win_count           INTEGER NOT NULL DEFAULT 0,
    loss_count          INTEGER NOT NULL DEFAULT 0,
    portfolio_value     REAL,
    created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_pnl_snapshots_date ON pnl_snapshots(snapshot_date);

-- ===================================================================
-- 14. Latency Events (nanosecond instrumentation records)
-- ===================================================================
CREATE TABLE IF NOT EXISTS latency_events (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id            TEXT    NOT NULL,
    trigger_timestamp_ns    INTEGER,
    risk_completion_ns      INTEGER,
    request_timestamp_ns    INTEGER,
    response_timestamp_ns   INTEGER,
    total_hot_path_ns       INTEGER,
    total_hot_path_ms       REAL,
    prep_latency_ns         INTEGER,
    network_latency_ns      INTEGER,
    timestamp               TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_latency_events_execution_id ON latency_events(execution_id);

-- ===================================================================
-- 15. System Events (health, kill switch, circuit breaker, errors)
-- ===================================================================
CREATE TABLE IF NOT EXISTS system_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type          TEXT    NOT NULL,
    severity            TEXT    NOT NULL DEFAULT 'INFO',
    message             TEXT    NOT NULL,
    details_json        TEXT,
    timestamp           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_system_events_type ON system_events(event_type);
CREATE INDEX IF NOT EXISTS idx_system_events_severity ON system_events(severity);

-- ===================================================================
-- 16. Telegram Commands (command audit log)
-- ===================================================================
CREATE TABLE IF NOT EXISTS telegram_commands (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id             TEXT    NOT NULL,
    user_id             TEXT,
    command             TEXT    NOT NULL,
    arguments           TEXT,
    response            TEXT,
    success             INTEGER NOT NULL DEFAULT 1,
    timestamp           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_telegram_commands_chat_id ON telegram_commands(chat_id);

-- ===================================================================
-- 17. Risk Events
-- ===================================================================
CREATE TABLE IF NOT EXISTS risk_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id             TEXT,
    event_type          TEXT    NOT NULL,
    symbol              TEXT,
    passed              INTEGER NOT NULL DEFAULT 1,
    reason              TEXT,
    kill_switch_active  INTEGER NOT NULL DEFAULT 0,
    circuit_breaker_active INTEGER NOT NULL DEFAULT 0,
    daily_loss          REAL    NOT NULL DEFAULT 0.0,
    daily_trade_count   INTEGER NOT NULL DEFAULT 0,
    details_json        TEXT,
    timestamp           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_risk_events_event_type ON risk_events(event_type);

-- ===================================================================
-- 18. Risk State (Persistent Engine Safety State)
-- ===================================================================
CREATE TABLE IF NOT EXISTS risk_state (
    id                          INTEGER PRIMARY KEY CHECK (id = 1),
    kill_switch_state           TEXT    NOT NULL DEFAULT 'ENABLED',
    circuit_breaker_state       TEXT    NOT NULL DEFAULT 'NORMAL',
    daily_trade_count           INTEGER NOT NULL DEFAULT 0,
    daily_loss                  REAL    NOT NULL DEFAULT 0.0,
    reserved_quantities_json    TEXT,
    reconciliation_failures     INTEGER NOT NULL DEFAULT 0,
    automation_disabled_reason  TEXT,
    updated_at                  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- ===================================================================
-- 19. Reconciliation Events
-- ===================================================================
CREATE TABLE IF NOT EXISTS reconciliation_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type          TEXT    NOT NULL,
    orders_reconciled   INTEGER NOT NULL DEFAULT 0,
    positions_reconciled INTEGER NOT NULL DEFAULT 0,
    discrepancies_found INTEGER NOT NULL DEFAULT 0,
    action_taken        TEXT,
    details_json        TEXT,
    timestamp           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_reconciliation_events_type ON reconciliation_events(event_type);

-- ===================================================================
-- Schema Version Tracking
-- ===================================================================
CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

INSERT OR IGNORE INTO schema_version (version) VALUES (2);
"""

