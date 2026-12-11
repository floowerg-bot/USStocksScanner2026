# Intraday Alpaca IEX Candle Archive (isolated)

This is an opt-in research utility. It is not imported by `intraday_app.py`,
is not scheduled, is not deployed by this change, and does not alter the
production scan path or production database.

## Scope

- Alpaca market-data feed is hard-pinned to `iex`.
- Downloads 5-minute and 15-minute bars for the Intraday 30-symbol universe.
- Uses Alpaca pagination tokens and requests up to 10,000 bars per page; no
  200-bar truncation.
- Reads the Alpaca trading calendar (including early closes) to audit expected
  regular-session bar timestamps.
- Upserts OHLCV, trade count, VWAP and raw payload into the isolated
  `research_archive` schema.
- Stores per-symbol/timeframe/session missing-slot diagnostics and run status.
- Idempotent primary key: feed + symbol + timeframe + bar timestamp.
- GET-only Alpaca access. No orders, no trading endpoints except GET calendar.

## Required isolation

Use a dedicated Neon branch named `intraday-candle-archive-test`, not the
production branch. Set `ARCHIVE_DATABASE_URL` to that branch's connection
string and `ARCHIVE_ENV=intraday-candle-archive-test`. The script refuses to
run without `--confirm-isolated-archive` and the exact environment label.

## Install

Existing repository dependencies include `requests` and `psycopg[binary]`.

## Run

```bash
export ALPACA_API_KEY='...'
export ALPACA_SECRET_KEY='...'
export ARCHIVE_DATABASE_URL='postgresql://...'
export ARCHIVE_ENV='intraday-candle-archive-test'

python scripts/archive_alpaca_iex_bars.py \
  --start 2026-06-01 --end 2026-12-10 \
  --confirm-isolated-archive
```

Dates are New York calendar dates; `--end` is inclusive. Optionally pass
`--symbols AAPL,MSFT` for a small controlled run.

## Gap interpretation

Missing expected timestamps are recorded as coverage flags. IEX is a
single-exchange feed and may legitimately have no trade in an interval;
therefore a missing slot is not automatically proof of a vendor outage.
Compare coverage across symbols/sessions and investigate contiguous gaps.

## Explicit non-goals

- No historical backtest.
- No market-regime classification.
- No changes to production code, environment variables, scheduler, or services.
- No Swing V10 integration.
