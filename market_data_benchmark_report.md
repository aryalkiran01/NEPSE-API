# NEPSE Market Data Benchmark & Selection Report

## 1. Executive Result

- **Selected Source**: `Candidate B — @rumess/nepse-api`
- **Status**: `VERIFIED-BUT-MARKET-CLOSED`
- **Reason**: Selected 'Candidate B — @rumess/nepse-api' with 100.0% success rate, P50 latency of 254.43ms, and 356 symbol coverage.
- **Live Verified**: `VERIFIED-BUT-MARKET-CLOSED` (Benchmark executed outside NEPSE trading hours)

---

## 2. Candidate Performance Comparison

| Candidate | Status | P50 Latency | P95 Latency | P99 Latency | Success Rate | Freshness | Symbols | Valid LTP |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Candidate A — NepseMarketDataProvider | `FAILED` | 0.00 ms | 0.00 ms | 0.00 ms | 0.0% | UNKNOWN | 0 | NO |
| Candidate B — @rumess/nepse-api | `VERIFIED-BUT-MARKET-CLOSED` | 254.43 ms | 294.39 ms | 294.39 ms | 100.0% | TIMESTAMP_PROVIDED | 356 | YES |
| Candidate C — nepse-api-unofficial | `FAILED` | 0.00 ms | 0.00 ms | 0.00 ms | 0.0% | UNKNOWN | 0 | NO |
| Candidate D — TMS Broker LTP / WebSocket | `AVAILABLE-BUT-UNUSED` | 0.00 ms | 0.00 ms | 0.00 ms | 0.0% | UNKNOWN | 0 | NO |

---

## 3. Data Field Availability Matrix

| Field | nepse_public | rumess | unofficial | tms_ltp |
| :--- | :--- | :--- | :--- | :--- |
| symbol | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| LTP | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| open | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| high | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| low | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| previous close | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| change | UNAVAILABLE | UNAVAILABLE | UNAVAILABLE | UNAVAILABLE |
| pct_change | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| volume | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| turnover | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |
| timestamp | UNAVAILABLE | AVAILABLE | UNAVAILABLE | UNAVAILABLE |

---

## 4. Candidate Failure & Authentication Analysis

1. **Candidate A (`nepse_public`)**:
   - **Auth**: Public REST (Unauthenticated)
   - **Status**: `FAILED`
   - **Reason**: NEPSE server returns `HTTP 401 Unauthorized` / `HTTP 404 Not Found` when requested without dynamic WebAssembly token authorization header.

2. **Candidate B (`@rumess/nepse-api`)**:
   - **Auth**: Dynamic WASM Token (`Salter`) generated via embedded `css.wasm` module.
   - **Status**: `VERIFIED-BUT-MARKET-CLOSED`
   - **Performance**: 100% success rate, P50 latency: 254.43ms, P95: 294.39ms.
   - **Coverage**: 356 securities returned with complete LTP, OHLC, volume, turnover, and timestamp fields.

3. **Candidate C (`nepse-api-unofficial`)**:
   - **Auth**: Unknown
   - **Status**: `FAILED`
   - **Reason**: Node package missing valid exports main definition in package configuration.

4. **Candidate D (`tms_ltp`)**:
   - **Auth**: Requires active TMS client broker credentials.
   - **Status**: `AVAILABLE-BUT-UNUSED`
   - **Reason**: Reserved for scrip-level validation during order placement; not suitable for 350+ scrip market-wide ticker streaming without active login.

---

## 5. Configuration Instruction

To activate the benchmark-selected provider in production or local trading:

```env
MARKET_DATA_PROVIDER=rumess
```
