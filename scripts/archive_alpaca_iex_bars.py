#!/usr/bin/env python3
"""
Isolated Alpaca IEX 5m/15m candle archiver.

This tool is intentionally standalone. It does not import the production
Intraday engine, start a scheduler, call trading/order endpoints, or write to
the production Neon branch. It only performs GET requests to Alpaca market
data/calendar endpoints and inserts bars/audit rows into ARCHIVE_DATABASE_URL.

Required environment:
  ALPACA_API_KEY
  ALPACA_SECRET_KEY
  ARCHIVE_DATABASE_URL  # isolated Neon archive branch only
  ARCHIVE_ENV=intraday-candle-archive-test

Example:
  ARCHIVE_ENV=intraday-candle-archive-test \
  python scripts/archive_alpaca_iex_bars.py \
    --start 2026-06-01 --end 2026-12-10 --confirm-isolated-archive

The end date is inclusive in New York calendar dates.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, time as dt_time, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
import requests
from psycopg.types.json import Jsonb

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
DEFAULT_SYMBOLS = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA",
    "COST", "NFLX", "AMD", "ADBE", "PEP", "CSCO", "QCOM", "INTC",
    "AMGN", "TXN", "INTU", "HON", "AMAT", "BKNG", "SBUX", "GILD",
    "ISRG", "MU", "LRCX", "ADI", "PANW", "VRTX",
]
TIMEFRAMES = {"5Min": 5, "15Min": 15}
DATA_URL = os.getenv("ALPACA_DATA_URL", "https://data.alpaca.markets").rstrip("/")
TRADING_URL = os.getenv("ALPACA_TRADING_URL", "https://paper-api.alpaca.markets").rstrip("/")
FEED = "iex"
SCHEMA = "research_archive"


def require_environment(confirm: bool) -> tuple[str, dict[str, str]]:
    if not confirm:
        raise RuntimeError("Refusing to run without --confirm-isolated-archive")
    if os.getenv("ARCHIVE_ENV") != "intraday-candle-archive-test":
        raise RuntimeError("ARCHIVE_ENV must equal intraday-candle-archive-test")
    dsn = os.getenv("ARCHIVE_DATABASE_URL", "").strip()
    key = os.getenv("ALPACA_API_KEY", "").strip()
    secret = os.getenv("ALPACA_SECRET_KEY", "").strip()
    if not dsn or not key or not secret:
        raise RuntimeError("Missing ARCHIVE_DATABASE_URL or Alpaca credentials")
    if "production" in dsn.lower() or "intraday-engine" in dsn.lower():
        raise RuntimeError("Production-looking database URL rejected")
    return dsn, {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def iso_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def ny_day_bounds(start_day: date, end_day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(start_day, dt_time.min, NY)
    end = datetime.combine(end_day + timedelta(days=1), dt_time.min, NY)
    return start.astimezone(UTC), end.astimezone(UTC)


def get_json(session: requests.Session, url: str, params: dict | None = None) -> dict | list:
    for attempt in range(7):
        response = session.get(url, params=params, timeout=(10, 60))
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 6:
                response.raise_for_status()
            retry_after = response.headers.get("Retry-After")
            delay = float(retry_after) if retry_after else min(2 ** attempt, 30)
            time.sleep(delay)
            continue
        response.raise_for_status()
        return response.json()
    raise RuntimeError("Alpaca request retries exhausted")


def fetch_calendar(session: requests.Session, start_day: date, end_day: date) -> list[dict]:
    payload = get_json(session, f"{TRADING_URL}/v2/calendar", {
        "start": start_day.isoformat(), "end": end_day.isoformat(),
    })
    if not isinstance(payload, list):
        raise RuntimeError("Unexpected Alpaca calendar response")
    return payload


def fetch_symbol_bars(
    session: requests.Session, symbol: str, timeframe: str,
    start_utc: datetime, end_utc: datetime,
) -> list[dict]:
    url = f"{DATA_URL}/v2/stocks/{symbol}/bars"
    params = {
        "timeframe": timeframe,
        "start": iso_utc(start_utc),
        "end": iso_utc(end_utc),
        "limit": 10000,
        "adjustment": "raw",
        "feed": FEED,
        "sort": "asc",
    }
    all_bars: list[dict] = []
    seen_tokens: set[str] = set()
    while True:
        payload = get_json(session, url, params)
        if not isinstance(payload, dict) or not isinstance(payload.get("bars", []), list):
            raise RuntimeError(f"Unexpected bars payload for {symbol}/{timeframe}")
        page = payload.get("bars") or []
        all_bars.extend(page)
        token = payload.get("next_page_token")
        if not token:
            break
        if token in seen_tokens:
            raise RuntimeError(f"Repeated Alpaca page token for {symbol}/{timeframe}")
        seen_tokens.add(token)
        params["page_token"] = token
    return all_bars


def ensure_schema(conn: psycopg.Connection) -> None:
    conn.execute("""
        CREATE SCHEMA IF NOT EXISTS research_archive;
        CREATE TABLE IF NOT EXISTS research_archive.archive_runs (
            run_id BIGSERIAL PRIMARY KEY,
            started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ,
            feed TEXT NOT NULL CHECK (feed = 'iex'),
            start_date DATE NOT NULL,
            end_date DATE NOT NULL,
            symbols TEXT[] NOT NULL,
            timeframes TEXT[] NOT NULL,
            status TEXT NOT NULL DEFAULT 'running',
            bars_inserted BIGINT NOT NULL DEFAULT 0,
            gap_slots BIGINT NOT NULL DEFAULT 0,
            error TEXT
        );
        CREATE TABLE IF NOT EXISTS research_archive.alpaca_iex_bars (
            feed TEXT NOT NULL CHECK (feed = 'iex'),
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL CHECK (timeframe IN ('5Min','15Min')),
            bar_timestamp TIMESTAMPTZ NOT NULL,
            open NUMERIC(18,6) NOT NULL,
            high NUMERIC(18,6) NOT NULL,
            low NUMERIC(18,6) NOT NULL,
            close NUMERIC(18,6) NOT NULL,
            volume BIGINT NOT NULL,
            trade_count BIGINT,
            vwap NUMERIC(18,8),
            raw_payload JSONB NOT NULL,
            archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (feed, symbol, timeframe, bar_timestamp)
        );
        CREATE INDEX IF NOT EXISTS ix_iex_bars_time
          ON research_archive.alpaca_iex_bars (timeframe, bar_timestamp);
        CREATE INDEX IF NOT EXISTS ix_iex_bars_symbol_time
          ON research_archive.alpaca_iex_bars (symbol, timeframe, bar_timestamp);
        CREATE TABLE IF NOT EXISTS research_archive.alpaca_iex_gaps (
            feed TEXT NOT NULL CHECK (feed = 'iex'),
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL CHECK (timeframe IN ('5Min','15Min')),
            session_date DATE NOT NULL,
            expected_slots INTEGER NOT NULL,
            observed_slots INTEGER NOT NULL,
            missing_slots INTEGER NOT NULL,
            missing_timestamps JSONB NOT NULL,
            checked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (feed, symbol, timeframe, session_date)
        );
    """)
    conn.commit()


def expected_session_timestamps(calendar_row: dict, minutes: int) -> list[datetime]:
    session_date = date.fromisoformat(calendar_row["date"])
    opened = datetime.combine(session_date, dt_time.fromisoformat(calendar_row["open"]), NY)
    closed = datetime.combine(session_date, dt_time.fromisoformat(calendar_row["close"]), NY)
    stamps = []
    cursor = opened
    while cursor < closed:
        stamps.append(cursor.astimezone(UTC))
        cursor += timedelta(minutes=minutes)
    return stamps


def normalize_bar(bar: dict) -> tuple:
    ts = datetime.fromisoformat(bar["t"].replace("Z", "+00:00")).astimezone(UTC)
    o, h, low, c = (float(bar[k]) for k in ("o", "h", "l", "c"))
    volume = int(bar.get("v", 0))
    if min(o, h, low, c) <= 0 or h < max(o, low, c) or low > min(o, c) or volume < 0:
        raise ValueError(f"Invalid OHLCV bar at {bar.get('t')}")
    return (
        FEED, str(bar.get("_symbol", "")).upper(), str(bar["_timeframe"]), ts,
        o, h, low, c, volume,
        int(bar["n"]) if bar.get("n") is not None else None,
        float(bar["vw"]) if bar.get("vw") is not None else None,
        Jsonb(bar),
    )


def insert_bars(conn: psycopg.Connection, symbol: str, timeframe: str, bars: list[dict]) -> int:
    rows = []
    for item in bars:
        item = dict(item)
        item["_symbol"] = symbol
        item["_timeframe"] = timeframe
        rows.append(normalize_bar(item))
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany("""
            INSERT INTO research_archive.alpaca_iex_bars
              (feed,symbol,timeframe,bar_timestamp,open,high,low,close,volume,trade_count,vwap,raw_payload)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (feed,symbol,timeframe,bar_timestamp) DO UPDATE SET
              open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low,
              close=EXCLUDED.close, volume=EXCLUDED.volume,
              trade_count=EXCLUDED.trade_count, vwap=EXCLUDED.vwap,
              raw_payload=EXCLUDED.raw_payload, archived_at=now()
        """, rows)
    conn.commit()
    return len(rows)


def audit_gaps(conn: psycopg.Connection, symbol: str, timeframe: str,
               calendar_rows: list[dict], bars: list[dict]) -> int:
    minutes = TIMEFRAMES[timeframe]
    observed_by_day: dict[date, set[datetime]] = {}
    for bar in bars:
        ts = datetime.fromisoformat(bar["t"].replace("Z", "+00:00")).astimezone(UTC)
        observed_by_day.setdefault(ts.astimezone(NY).date(), set()).add(ts)
    total_missing = 0
    with conn.cursor() as cur:
        for day in calendar_rows:
            expected = expected_session_timestamps(day, minutes)
            d = date.fromisoformat(day["date"])
            observed = observed_by_day.get(d, set())
            missing = [stamp for stamp in expected if stamp not in observed]
            total_missing += len(missing)
            cur.execute("""
                INSERT INTO research_archive.alpaca_iex_gaps
                  (feed,symbol,timeframe,session_date,expected_slots,observed_slots,missing_slots,missing_timestamps)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (feed,symbol,timeframe,session_date) DO UPDATE SET
                  expected_slots=EXCLUDED.expected_slots,
                  observed_slots=EXCLUDED.observed_slots,
                  missing_slots=EXCLUDED.missing_slots,
                  missing_timestamps=EXCLUDED.missing_timestamps,
                  checked_at=now()
            """, (FEED, symbol, timeframe, d, len(expected),
                  len(expected) - len(missing), len(missing),
                  Jsonb([iso_utc(x) for x in missing])))
    conn.commit()
    return total_missing


def run(args: argparse.Namespace) -> int:
    dsn, headers = require_environment(args.confirm_isolated_archive)
    start_day, end_day = date.fromisoformat(args.start), date.fromisoformat(args.end)
    if end_day < start_day:
        raise ValueError("--end must be on or after --start")
    symbols = [s.strip().upper() for s in (args.symbols.split(",") if args.symbols else DEFAULT_SYMBOLS)]
    if not symbols or len(symbols) > 30 or any(not s.isalnum() and not all(c.isalnum() or c in ".-" for c in s) for s in symbols):
        raise ValueError("Provide 1-30 valid symbols")
    start_utc, end_utc = ny_day_bounds(start_day, end_day)
    session = requests.Session()
    session.headers.update(headers)
    calendar = fetch_calendar(session, start_day, end_day)
    if not calendar:
        raise RuntimeError("Alpaca calendar returned no sessions for requested range")

    with psycopg.connect(dsn) as conn:
        ensure_schema(conn)
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO research_archive.archive_runs
                  (feed,start_date,end_date,symbols,timeframes,status)
                VALUES ('iex',%s,%s,%s,%s,'running') RETURNING run_id
            """, (start_day, end_day, symbols, list(TIMEFRAMES)))
            run_id = cur.fetchone()[0]
        conn.commit()

        inserted = 0
        gaps = 0
        try:
            for symbol in symbols:
                for timeframe in TIMEFRAMES:
                    bars = fetch_symbol_bars(session, symbol, timeframe, start_utc, end_utc)
                    inserted += insert_bars(conn, symbol, timeframe, bars)
                    gaps += audit_gaps(conn, symbol, timeframe, calendar, bars)
                    print(f"{symbol} {timeframe}: received={len(bars)} gap_slots={gaps}")
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE research_archive.archive_runs
                    SET finished_at=now(), status='completed',
                        bars_inserted=%s, gap_slots=%s
                    WHERE run_id=%s
                """, (inserted, gaps, run_id))
            conn.commit()
        except Exception as exc:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE research_archive.archive_runs
                    SET finished_at=now(), status='failed', bars_inserted=%s,
                        gap_slots=%s, error=%s
                    WHERE run_id=%s
                """, (inserted, gaps, str(exc)[:2000], run_id))
            conn.commit()
            raise
    print(json.dumps({
        "run_id": run_id, "feed": FEED, "symbols": len(symbols),
        "timeframes": list(TIMEFRAMES), "sessions": len(calendar),
        "bars_upserted": inserted, "missing_bar_slots": gaps,
        "note": "IEX missing slots can reflect no IEX trade in an interval; they are coverage flags, not proof of vendor data loss."
    }, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Archive Alpaca IEX 5m/15m bars to isolated Neon tables")
    parser.add_argument("--start", required=True, help="Start date YYYY-MM-DD, New York")
    parser.add_argument("--end", required=True, help="Inclusive end date YYYY-MM-DD, New York")
    parser.add_argument("--symbols", help="Comma-separated symbols; defaults to the Intraday 30-symbol universe")
    parser.add_argument("--confirm-isolated-archive", action="store_true")
    args = parser.parse_args()
    try:
        return run(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
