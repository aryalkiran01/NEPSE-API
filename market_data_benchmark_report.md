# NEPSE Market Data Benchmark & Selection Report

## 1. Executive Result

- **Selected Source**: `Candidate 1 — @rumess/nepse-api`
- **Status**: `VERIFIED-BUT-MARKET-CLOSED`
- **Reason**: Selected 'Candidate 1 — @rumess/nepse-api' with 100.0% success rate, P50 latency of 253.99ms, and 356 symbol coverage.
- **Live Verified**: `VERIFIED-BUT-MARKET-CLOSED` (Benchmark executed outside NEPSE trading hours)

---

## 2. Candidate Performance Comparison

| Candidate | Status | P50 Latency | P95 Latency | P99 Latency | Success Rate | Freshness | Symbols | Valid LTP |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Candidate 1 — @rumess/nepse-api | `VERIFIED-BUT-MARKET-CLOSED` | 253.99 ms | 299.71 ms | 299.71 ms | 100.0% | TIMESTAMP_PROVIDED | 356 | YES |
| Candidate 2 — nepse-api-unofficial | `FAILED` | 0.00 ms | 0.00 ms | 0.00 ms | 0.0% | UNKNOWN | 0 | NO |
| Candidate 3 — TMS Broker LTP / WebSocket | `AVAILABLE-BUT-UNUSED` | 0.00 ms | 0.00 ms | 0.00 ms | 0.0% | UNKNOWN | 0 | NO |

---

## 3. Data Field Availability Matrix

| Field | rumess | unofficial | tms_ltp |
| :--- | :--- | :--- | :--- |
| symbol | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| LTP | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| open | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| high | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| low | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| previous close | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| pct_change | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| volume | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| turnover | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| timestamp | AVAILABLE | UNAVAILABLE | UNAVAILABLE |

---

## 4. Candidate Failure & Authentication Analysis

1. **Candidate 1 (`@rumess/nepse-api`)**:
   - **Auth**: Dynamic WASM Token (`Salter`) generated via embedded `css.wasm` module.
   - **Status**: `VERIFIED-BUT-MARKET-CLOSED`
   - **Performance**: 100% success rate, P50 latency: 253.99ms.
   - **Coverage**: 356 securities returned with complete LTP, OHLC, volume, turnover, and timestamp fields.

2. **Candidate 2 (`nepse-api-unofficial`)**:
   - **Auth**: Unknown
   - **Status**: `FAILED`
   - **Reason**: Node package missing valid exports main definition in package configuration.

3. **Candidate 3 (`tms_ltp`)**:
   - **Auth**: Requires active TMS client broker credentials.
   - **Status**: `AVAILABLE-BUT-UNUSED`
   - **Reason**: Reserved for scrip-level validation during order placement.

---

## 5. Configuration Instruction

To activate the benchmark-selected provider in production or local trading:

```env
MARKET_DATA_PROVIDER=rumess
```
