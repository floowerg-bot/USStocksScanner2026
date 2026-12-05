# Swing Scanner — Engineering Architecture
**Version:** 1.0  
**Updated:** 2026-12-05  
**Project:** US Stocks Scanner V10

## 1. Scope and safety
Swing is a standalone US-equities swing scanner. It must remain independent of Intraday and ODR code, databases, Telegram bot identity, deployments, and performance reporting. The inspected source states that there is no live trading execution; recommendations and positions are tracked virtually.

## 2. Verified source inventory

| File | Responsibility verified from source |
|---|---|
| `bot.py` | Flask Telegram webhook, command/menu routing, scan orchestration, scheduler, status/report handlers, Neon startup |
| `recommendations.py` | Persistent recommendation lifecycle, market-session validity, price updates, target/stop/expiry states, performance summaries |
| `test_recommendations.py` | Mocked database and market-data tests for recommendation creation, updates, validity, target/stop behavior |
| `requirements.txt` | Python runtime dependencies including Flask, requests, gunicorn, yfinance, pandas, psycopg binary and APScheduler |
| `recommendations.json` | Legacy import source if present; not assumed to be the active persistence store |

The bot source identifies itself as V10. The repository may contain additional files not included in this focused inventory; check the current tree before refactoring.

## 3. Dependency map

```mermaid
flowchart TD
  TG[Telegram] --> WEB[bot.py Flask webhook]
  WEB --> ROUTE[Command and callback handlers]
  ROUTE --> SCAN[Market scan / individual analysis]
  SCAN --> DATA[yfinance market data]
  SCAN --> SHARIA[Mizan AAOIFI screening]
  SCAN --> REC[recommendations.py]
  REC --> DB[(Neon PostgreSQL recommendations)]
  SCHED[bot.py scheduler] --> UPDATE[Update virtual recommendation prices]
  UPDATE --> DATA
  UPDATE --> REC
  REC --> REPORT[Recommendation history and performance]
  REPORT --> TGOUT[Telegram messages]
```

## 4. Main application responsibilities
- Reads credentials and service configuration from environment variables.
- Uses a Flask webhook endpoint and validates Telegram's secret-token header when configured.
- Initializes Neon at startup and restores virtual positions before starting the scheduler.
- Routes bilingual Telegram commands, callbacks, watchlist actions, stock analysis, recommendation history, performance and status.
- Uses a scan lock to prevent overlapping market scans.
- Scheduler performs daily recommendation-price updates, watchlist alerts, and daily performance reporting on the configured US trading day/time.
- The inspected source does not submit broker orders.

## 5. Recommendation module contract
`recommendations.py` is the persistence/lifecycle boundary. Its documented constants include:
- target +10%;
- stop -5%;
- default validity 6 US market sessions;
- maximum validity 10 sessions;
- one conditional extension;
- closed states: TARGET_HIT, STOP_HIT, EXPIRED, AMBIGUOUS.

It connects to Neon through `DATABASE_URL`, creates/uses a `recommendations` table with JSONB recommendation records, and provides creation/loading/update/extension/summary operations. The test suite uses mocked database and market-data calls; it does not prove live Neon availability or broker execution.

## 6. Main data flow
1. Telegram sends an update to the Flask webhook.
2. `bot.py` validates the webhook secret if configured and routes the update.
3. A market scan obtains the current universe and market data, calculates technical signals, and applies AAOIFI screening through the configured Mizan integration.
4. Only eligible recommendations are stored according to the recommendation module contract.
5. `recommendations.py` updates virtual recommendation status from market prices and trading-session progression.
6. Telegram receives recommendations, watchlist alerts, history and performance summaries.

Exact helper names and full scan scoring details must be re-read from the active production commit before modifying them; this document intentionally focuses on module boundaries.

## 7. Persistence and configuration
- Neon PostgreSQL is the primary persistent store for recommendation records in the inspected source.
- `DATABASE_URL` is required at startup.
- Telegram token, webhook secret, Render external URL and any Mizan configuration must be supplied via environment settings.
- JSON files named in the application are local compatibility/state inputs; do not assume ephemeral Render filesystem writes are durable across deploys unless an attached persistent disk is verified.
- Never place credential values in this document or commit them.

## 8. Failure modes and required safeguards

| Failure | Required safeguard |
|---|---|
| Neon unavailable at startup | Startup should fail rather than claim persistence is ready |
| Price data missing or malformed | Do not advance a recommendation using fabricated prices |
| Market holiday/session calculation error | Validate market-day handling and timezone conversion with tests |
| Duplicate recommendation | Preserve duplicate protection / active-record semantics |
| Target and stop both appear touched in one data interval | Preserve explicit ambiguity policy; test it before changes |
| Local JSON state lost on deploy | Treat Neon as durable source; validate migration/import and avoid relying on ephemeral files |
| Telegram webhook spoofing | Keep secret-token validation enabled and test rejection |
| Concurrent scans | Preserve scan lock and scheduler protections |

## 9. Test strategy
Before changing recommendation lifecycle, run `python -m unittest test_recommendations.py` and add tests for:
- timezone-aware market sessions and holidays;
- six-session default validity and conditional extension cap;
- target, stop, expiry and ambiguous outcomes;
- idempotent/duplicate behavior;
- missing/invalid market data;
- database read/write failure behavior.

For `bot.py`, add isolated tests for webhook authentication, routing, scheduler idempotency, and scan-lock behavior. No tests were run during this documentation-only task.

## 10. Change-impact checklist
- For Telegram or Flask changes: inspect webhook route, update handler, callback handler and secret validation.
- For scan changes: trace the universe/data/signal/Sharia filtering path and recommendation creation boundary.
- For lifecycle changes: inspect `recommendations.py`, Neon schema, and its tests.
- For scheduler changes: verify timezone, market calendar, idempotency and duplicate-run protection.
- For dependency changes: update `requirements.txt` and verify clean installation.
- Before deploy: inspect active tasks, run tests, review diff and confirm no Intraday/ODR files are included.

## 11. Version history
- 1.0 — 2026-12-05: Initial architecture map based on `bot.py`, `recommendations.py`, `test_recommendations.py`, and `requirements.txt` read from the repository.
