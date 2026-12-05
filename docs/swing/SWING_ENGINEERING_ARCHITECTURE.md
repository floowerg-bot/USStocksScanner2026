# Swing Scanner — Engineering Architecture
**Version:** 1.3  
**Updated:** 2026-12-05  
**Project:** US Stocks Scanner V10  
**Inspected production branch:** `swing-production`  
**Production source snapshot:** `262a3ce688d18fa6b6c0472e15511169595472cc` (PR #18 merge; scheduler fix from PR #17 included; Render deployment verified Live)

## 1. Scope and safety

Swing is a standalone US-equities swing scanner. It remains independent of Intraday and ODR code, databases, Telegram bot identity, deployments, and performance reporting. It records recommendations and positions virtually; the inspected application does not submit broker orders.

This document describes the verified production code snapshot. It does not authorize strategy changes, broker execution, production environment changes, or deployment.

## 2. Verified source inventory

| File | Actual responsibility in inspected production branch |
|---|---|
| `bot.py` | **Production entrypoint and main application.** Flask Telegram webhook, authentication, command/callback routing, market scan and individual analysis, AAOIFI screening, recommendation creation/loading/updating/extension, virtual positions, watchlist, Neon persistence, scheduler, daily reporting and startup. |
| `market_data.py` | Shared Yahoo Finance history provider with bounded retries, a process-local cache, request throttling and defensive DataFrame copies. Imported by `bot.py` as `download_history`. |
| `requirements.txt` | Production dependencies: Flask, requests, Gunicorn, yfinance, pandas, lxml, psycopg binary 3.2.12, APScheduler 3.11.0, Pillow. The inspected `bot.py` uses a custom daemon-thread scheduler; it does not import APScheduler. |
| `test_bot_production.py` | Tests the active `bot.py` production paths: analysis data provider, recommendation persistence/eligibility, duplicate prevention, target/stop/ambiguous lifecycle, extension rules, history output, watchlist persistence feedback, incomplete-scan protection, roles, report image and webhook security. |
| `test_market_data.py` | Tests the shared market-data cache, empty-result caching and retry behavior. |
| `recommendations.py` | Separate recommendation-management implementation. **It is not imported by the inspected production `bot.py`**; its code is not the active production lifecycle boundary. Treat it as a parallel/legacy module until an explicit migration decision is made. |
| `test_recommendations.py` | Tests the separate `recommendations.py` module, not the active production recommendation lifecycle in `bot.py`. Passing this suite alone does not verify production recommendation behavior. |
| `.github/workflows/swing-security-maintenance-checks.yml` | Installs `requirements.txt`, compiles `bot.py`, `recommendations.py`, `market_data.py`, and `test_bot_production.py`; runs `test_recommendations.py`, `test_market_data.py`, and `test_bot_production.py`. |

## 3. Actual production dependency map

```mermaid
flowchart TD
  TG[Telegram] --> WEB[bot.py Flask /webhook]
  WEB --> AUTH[Secret-token validation]
  AUTH --> ROUTE[Command and callback handlers]
  ROUTE --> SCAN[Market scan / individual analysis]
  SCAN --> MD[market_data.py]
  MD --> YF[Yahoo Finance]
  SCAN --> SHARIA[Mizan AAOIFI API + Neon cache]
  SCAN --> REC[bot.py recommendation functions]
  REC --> DB[(Neon recommendations table)]
  ROUTE --> STATE[bot.py JSON-state adapters]
  STATE --> BOTDB[(Neon bot_state table)]
  SCHED[bot.py daemon scheduler thread] --> UPDATE[Recommendation lifecycle updater]
  SCHED --> WATCH[Watchlist alert scan]
  SCHED --> REPORT[Daily performance report]
  UPDATE --> MD
  UPDATE --> REC
  REC --> HISTORY[History / performance output]
  HISTORY --> TGOUT[Telegram]
```

The production `bot.py` source does not import `recommendations.py`. Do not change the latter as a substitute for changing production behavior.

## 4. Main production responsibilities and data flow

1. On module import, `bot.py` creates the Flask app, reads environment variables, defines database/state functions and loads the process-local state objects.
2. Unless `DISABLE_STARTUP_FOR_TESTS=1`, module import calls `startup()`.
3. Startup requires `TELEGRAM_BOT_TOKEN` and `RENDER_EXTERNAL_URL`, initializes the Neon recommendations table, restores virtual positions, configures the authenticated Telegram webhook, and starts the daemon scheduler.
4. The webhook rejects requests with HTTP 503 when `TELEGRAM_WEBHOOK_SECRET` is absent and HTTP 403 when the header `X-Telegram-Bot-Api-Secret-Token` does not match. Valid JSON updates are routed to `handle_update`.
5. A scan obtains the Nasdaq-100 and Dow Jones universe, analyzes symbols through `market_data.download_history`, and requires at least 80% successful symbol coverage before issuing new recommendations.
6. AAOIFI screening is performed for STRONG BUY and MEDIUM candidates. Only HALAL STRONG BUY items with `entry_allowed=True` reach `create_recommendation`; that function independently rejects non-STRONG-BUY and non-HALAL input.
7. Recommendation records and virtual lifecycle state are stored in Neon table `recommendations`. Watchlist and other bot state are stored in Neon table `bot_state`, keyed by legacy JSON filename.
8. Watchlist alerts require HALAL status, STRONG BUY or MEDIUM signal, and `entry_allowed=True`. They are alerts only; they do not create broker orders.
9. Recommendation lifecycle updates evaluate completed daily OHLC bars, target/stop/ambiguous outcomes, trading-session expiry, and conditional extension.
10. Telegram receives scan results, recommendation history, watchlist alerts and performance reports.

## 5. Persistence contracts and boundaries

### 5.1 Recommendations
- `initialize_database()` creates the `recommendations` table and indexes.
- `load_recommendations()`, `save_recommendation()`, and `create_recommendation()` in `bot.py` are the active production persistence boundary.
- New recommendation creation requires a non-empty symbol, signal exactly `STRONG BUY`, Sharia status exactly `HALAL`, and positive price.
- Creation uses a transaction-scoped PostgreSQL advisory lock per symbol and checks for an existing ACTIVE record before inserting.
- The default validity is 6 trading sessions, maximum 10, with one conditional extension.
- The configured virtual target is +10% and stop is -5%; verify the active code before changing either.

### 5.2 General bot state
- `load_json()` loads Neon `bot_state` into a process-local `STATE_CACHE` and lazily migrates legacy local JSON state when no Neon row exists.
- `save_json()` writes to Neon and only updates the process cache after the database transaction succeeds.
- On a Neon read/load exception, `load_json()` may fall back to a local JSON file or the supplied default. This fallback must not be mistaken for durable Neon persistence.
- `watchlists`, alert state, schedule, language, chat IDs and other state are module-level process objects. The cache and Python locks are process-local, not distributed coordination primitives.

### 5.3 Market data
- `market_data.py` serializes downloads under a process-local re-entrant lock, applies a minimum request interval, retries transient throttling up to three attempts, caches non-empty data for 15 minutes and empty results for 60 seconds.
- Returned DataFrames are defensive copies. The cache is process-local and is not shared between Render processes.

## 6. Scheduler — corrected behavior in merged production branch

- `bot.py` uses a daemon thread that wakes every 60 seconds and checks the New York time.
- The daily due time is 16:15 America/New_York on NYSE trading days.
- Recommendation updates, watchlist scans, and daily reports now have independent persisted completion markers. The legacy `last_run_date` is written only after all three tasks complete.
- Failed/raised recommendation updates, watchlist scans returning `False`, failed Telegram watchlist-alert delivery, failed watchlist-state persistence, and failed daily-report delivery remain eligible for retry on the next scheduler cycle.
- Daily performance report delivery is tracked by recipient and date. A recipient already recorded as sent is skipped on retry; the report task completes only after all configured recipients have a successful delivery marker.
- Scheduler markers are persisted to Neon through `save_json`. A failed state write rolls back the in-memory completion marker rather than recording a false success.
- PR #17 was merged to `swing-production` at `3883471c9a1c0bf0be08a82ebde2c5762f0fc518`. CI run `47555501028` passed 57 tests; follow-up PR #18 added fail-closed AAOIFI tests and CI run `47555627937` passed 58 tests.
- Regression tests cover false/busy scan retry, task exception retry, state-save failure, per-chat report retry behavior, failed alert delivery, and partial recommendation-update failure.
- **Operational verification (2026-12-05):** user confirmed Render workspace My Workspace. Deployment `dep-dca5o3463mjs73a92omg` for commit `262a3ce688d18fa6b6c0472e15511169595472cc` reached `live`. Startup logs confirm Neon initialization (17 recommendations), 16 positions synchronized, webhook already configured, scheduler started, Gunicorn listening on port 10000, and health HTTP 200. Actual scheduled Telegram delivery remains unverified.
- The scheduler thread and Python locks remain process-local. Confirm Gunicorn worker count and single-scheduler ownership before scaling beyond the current deployment configuration.

## 7. Verified safeguards

- Webhook secret validation is fail-closed when the secret is missing or incorrect.
- Recommendation creation rejects non-STRONG-BUY and non-HALAL records.
- Market scans with less than 80% successful universe coverage do not issue new recommendations.
- Duplicate ACTIVE recommendations are guarded with a PostgreSQL advisory transaction lock.
- Watchlist addition rolls back its in-memory change if Neon persistence fails, and the Telegram command only confirms success after persistence.
- Target and stop touched in the same daily bar are recorded as AMBIGUOUS rather than guessing which occurred first.
- A technical SELL warning does not close the virtual position; target/stop/expiry lifecycle handling is separate.
- No broker order submission is implemented in the inspected production path.

## 8. Test strategy and verified CI

The production workflow on the PR #15 baseline ran:
- GitHub Actions run `47550972388`, job `tests`, conclusion `success`.
- Dependency installation, production module compilation and automated tests all completed successfully.

The current workflow test command is:
```bash
python -m unittest -v test_recommendations.py test_market_data.py test_bot_production.py
```

Interpret test evidence carefully:
- `test_bot_production.py` covers active production behavior in `bot.py`.
- `test_market_data.py` covers the data-provider utility.
- `test_recommendations.py` covers a separate module not imported by production `bot.py`; it must not be used as evidence that production lifecycle logic is covered.
- Add regression tests for scheduler failure/busy-lock semantics before changing scheduler completion behavior.
- Add focused tests for AAOIFI fail-closed filtering and the 80% coverage boundary if those paths change.
- PR #17 scheduler regression CI run `47555501028` passed 57 tests; PR #18 AAOIFI fail-closed CI run `47555627937` passed 58 tests. The latest Render deploy is Live. No new test was run in this architecture-document update.

## 9. Open risks and safe correction order

1. Correct the scheduler so a failed/skipped watchlist scan is not recorded as a successful daily run; define retry/idempotency behavior for each daily task and test it.
2. Confirm the actual Gunicorn worker count and ensure the scheduler cannot run once per worker if scaling changes.
3. Verify scheduled watchlist alert delivery in Telegram after the scheduler fix; scheduler startup is confirmed but real scheduled delivery remains pending.
4. Verify the recommendation-history Telegram display and AAOIFI filtering using controlled, read-only or test data.
5. Decide whether `recommendations.py` and `test_recommendations.py` should be retained as isolated legacy assets, retired, or explicitly migrated. Do not silently merge the two lifecycle implementations.
6. Review the current `get_completed_data()` boundary: during market hours it drops the current daily candle only when `len(df) > 60`; confirm whether a 60-row frame can include an incomplete current-day candle and add a regression test if needed.

No strategy threshold, live trading, database schema, credential, Render configuration, or deployment change is implied by these findings.

## 10. Change-impact checklist

- Telegram or Flask changes: inspect webhook route, update handler, callback handler and secret validation.
- Scan changes: trace universe/data/signal/Sharia filtering and the recommendation creation boundary in `bot.py`.
- Lifecycle changes: modify the production functions in `bot.py`, not the disconnected `recommendations.py`, unless a deliberate migration is approved.
- Scheduler changes: verify timezone, NYSE calendar, busy-lock handling, per-task success/failure, idempotency and single-worker ownership.
- Persistence changes: test Neon write failures and confirm caches update only after commit.
- Dependency changes: update `requirements.txt` and verify clean installation.
- Before deployment: inspect active tasks, run CI, review diff and confirm no Intraday/ODR files are included.

## 11. Version history
- 1.0 — 2026-12-05: Initial architecture map based on the source snapshot.
- 1.1 — 2026-12-05: Corrected production boundaries after re-reading `swing-production`: recommendation lifecycle is in `bot.py`, `recommendations.py` is not imported by production, mapped `market_data.py` and active tests, and recorded the scheduler completion-state defect and regression-test gap.
- 1.2 — 2026-12-05: Updated scheduler design to match merged PR #17: independent completion markers, retry semantics, per-chat report delivery markers, and post-deploy verification gate.
- 1.3 — 2026-12-05: Recorded Render deployment `dep-dca5o3463mjs73a92omg` Live on commit `262a3ce`; startup, Neon synchronization, webhook configuration, scheduler start, Gunicorn listener and HTTP 200 health checks verified. Real scheduled Telegram delivery remains open.
