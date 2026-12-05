# Intraday Intelligence — Engineering Architecture
**Version:** 1.0  
**Updated:** 2026-12-05  
**Evidence basis:** Files read from the repository default ref during this documentation pass. Recheck `intraday-production` before implementation work.

## 1. Scope and non-negotiable boundaries
Intraday is the live intraday scanner. It is independent of Swing. The inspected code documents read-only market-data access and no order submission. Strategy constraints: BUY / STRONG BUY only, no short entries; no automatic orders. A technical repair must not alter signal thresholds, risk limits, or exit policy unless separately approved.

## 2. Verified module inventory

| File | Responsibility verified from source |
|---|---|
| `intraday_app.py` | Flask application, Telegram webhook/menu, scheduler lifecycle, scan orchestration, state/recommendation initialization |
| `intraday_engine.py` | Market-data access and scan orchestration; coordinates signals, risk, and state |
| `intraday_signals.py` | Validates/normalizes OHLCV bars, regular-session filtering, indicators, multi-timeframe signal logic |
| `intraday_risk.py` | Position sizing, trade-level validation, risk guards and market-close checks; calculation only, no order submission |
| `intraday_state.py` | Neon-backed session baseline and equity snapshots; account-scope isolation |
| `intraday_recommendations.py` | Separate Neon recommendation table for BUY / STRONG BUY, entry/target/stop and risk-approval metadata |
| `test_intraday_state.py` | Mock-database tests for state validation, baseline behavior, P/L and database failure handling |
| `test_intraday_recommendations.py` | Mock-database tests for recommendation validation and persistence |
| `test_intraday_engine.py` | Not present at inspected default-ref path; locate on active production branch before assuming coverage |
| `test_intraday_risk.py` | Not present at inspected default-ref path; locate on active production branch before assuming coverage |

The inventory is a verified snapshot, not a guarantee that every listed file is deployed in the currently running Render instance.

## 3. Dependency map

```mermaid
flowchart TD
  APP[intraday_app.py<br/>Flask / Telegram / Scheduler] --> ENG[intraday_engine.py<br/>scan orchestration]
  APP --> STATE[intraday_state.py<br/>Neon session state]
  APP --> REC[intraday_recommendations.py<br/>Neon recommendations]
  ENG --> SIG[intraday_signals.py<br/>BUY-only analysis]
  ENG --> RISK[intraday_risk.py<br/>risk calculations]
  ENG --> STATE
  REC --> STATE
  T1[test_intraday_state.py] -.tests.-> STATE
  T2[test_intraday_recommendations.py] -.tests.-> REC
```

## 4. Data flow and contracts
1. The Flask app receives Telegram updates through its protected webhook and exposes health/application routes.
2. The scheduler invokes the scan workflow on the configured session cadence. The inspected app uses a scan lock to prevent overlapping scans.
3. The engine requests market bars from Alpaca market-data endpoints. The inspected default feed is IEX unless overridden by `ALPACA_DATA_FEED`; never silently change the production feed.
4. The signal module validates timestamp-aware OHLCV data, rejects malformed/impossible candles, filters regular US market hours, and calculates trend/momentum/volume/volatility features. Its declared timeframe roles are 15m trend, 5m signal confirmation, and 1m entry timing.
5. The engine calls risk helpers to calculate analytical levels and check risk approval. A missing/invalid session baseline must not authorize risk.
6. Eligible BUY / STRONG BUY recommendations are saved separately in `intraday_recommendations`; the recommendation record and risk approval are distinct fields.
7. Session baselines and equity snapshots are stored in Neon tables `intraday_sessions` and `intraday_equity_snapshots`.
8. Telegram reports present information and controls; they do not submit orders.

## 5. Database ownership
- `intraday_state.py` creates/uses `intraday_sessions` and `intraday_equity_snapshots`.
- `intraday_recommendations.py` creates/uses `intraday_recommendations`.
- State is scoped by `INTRADAY_ACCOUNT_SCOPE`; do not merge accounts or use Swing tables.
- Daily P/L is informational when cash flows are not independently verified. Do not enable cash-flow verification without a genuine independent source.

## 6. Important configuration names
Names only; values must remain in Render secrets/environment settings:
- `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`
- `ALPACA_BASE_URL`, `ALPACA_DATA_URL`, `ALPACA_DATA_FEED`
- `DATABASE_URL`, `INTRADAY_ACCOUNT_SCOPE`
- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_WEBHOOK_SECRET`, `INTRADAY_SHARED_SECRET`
- `ENABLE_INTRADAY_SCHEDULER`, `PORT`

Never print, commit, or paste secret values into GitHub issues, logs, or documentation.

## 7. Failure modes and safeguards
| Failure | Required behavior / verification |
|---|---|
| Invalid, stale, timezone-naive, or malformed candles | Reject the data; do not manufacture a signal |
| Missing session baseline | Block risk approval |
| Neon unavailable | Preserve the documented distinction between analysis and persistence; never claim a saved recommendation if persistence failed |
| Unverified cash flows | P/L is informational only and cannot authorize risk |
| Concurrent scan request | Scan lock prevents overlapping work |
| Telegram webhook secret mismatch | Reject the request |
| Scheduler disabled or startup failure | Verify environment and logs; do not assume scans are running |
| API feed mismatch | Record actual feed in reports; IEX and SIP results are not interchangeable |

## 8. Change-impact checklist
Before changing a signal or data contract, inspect callers in `intraday_engine.py`, consumers in `intraday_app.py`, and recommendation validation in `intraday_recommendations.py`. Before changing risk behavior, inspect every call to the affected function and preserve the no-order boundary. Before changing a database field, inspect initialization, reads, writes, indexes/constraints, and mock tests.

Required checks:
- unit tests for the changed module;
- regression test for the reported failure;
- tests for invalid input and Neon/API failure;
- compile/import check where safe;
- diff review;
- post-deploy health/log verification only after protected-job check.

## 9. Known gaps requiring a fresh source audit
- The inspected default-ref fetch did not contain `intraday_odr.py`, `test_intraday_engine.py`, or `test_intraday_risk.py`. This does not prove they are absent from the production branch; check the actual branch before editing.
- The precise full call graph inside the 52 KB engine and all route-to-handler mappings should be re-audited at the active branch before a nontrivial refactor.
- Runtime deployment version and current task status must be checked in Render/Neon when work resumes.

## 10. Version history
- 1.0 — 2026-12-05: Initial architecture map from source files successfully read; missing files and branch-verification limits explicitly recorded.
