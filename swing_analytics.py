"""
SWING ANALYTICS REPORT V1
Read-only report for historical maximum/minimum prices after Swing signals.

- Reads only public.recommendations from Neon.
- Opens the PostgreSQL connection in read-only mode.
- Fetches 5-minute OHLC bars from Yahoo Finance via yfinance.
- Does not update recommendation rows, bot_state, or trading logic.
- Prints JSON lines and a CSV-formatted summary to Render logs.
"""

import csv
import io
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone, time as dt_time
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
import psycopg
import exchange_calendars as xcals

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
LOG = logging.getLogger("swing_analytics")


def parse_created_at(value):
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.tz_convert(NY)


def _flatten_columns(frame):
    if isinstance(frame.columns, pd.MultiIndex):
        frame.columns = frame.columns.get_level_values(0)
    return frame


def summarize_bars(
    symbol, created_at, entry_price, target_price, status, bars, interval,
    stop_price=None,
):
    if bars is None or bars.empty:
        return {
            "symbol": symbol,
            "status": status,
            "data_status": "NO_MARKET_DATA",
            "interval": interval,
        }

    frame = _flatten_columns(bars.copy())
    required = {"High", "Low", "Close"}
    if not required.issubset(set(frame.columns)):
        return {
            "symbol": symbol,
            "status": status,
            "data_status": "INVALID_OHLC_COLUMNS",
            "interval": interval,
        }

    idx = pd.DatetimeIndex(pd.to_datetime(frame.index))
    if idx.tz is None:
        idx = idx.tz_localize(NY)
    else:
        idx = idx.tz_convert(NY)
    frame.index = idx

    cutoff = parse_created_at(created_at)
    if interval == "1d-fallback":
        # Yahoo daily bars are timestamped at midnight in the exchange timezone.
        # Include the signal-day candle for pre-market signals, but exclude it
        # for signals at/after the open because daily OHLC cannot isolate the
        # portion of the session after the signal.
        eligible_date = cutoff.date()
        if cutoff.time().replace(tzinfo=None) >= dt_time(9, 30):
            eligible_date += timedelta(days=1)
        frame = frame.loc[[bar_date >= eligible_date for bar_date in frame.index.date]]
    else:
        frame = frame.loc[frame.index >= cutoff]
    frame = frame.dropna(subset=["High", "Low", "Close"])

    if frame.empty:
        return {
            "symbol": symbol,
            "status": status,
            "data_status": "NO_BARS_AFTER_SIGNAL",
            "interval": interval,
        }

    high = pd.to_numeric(frame["High"], errors="coerce").dropna()
    low = pd.to_numeric(frame["Low"], errors="coerce").dropna()
    close = pd.to_numeric(frame["Close"], errors="coerce").dropna()

    if high.empty or low.empty or close.empty:
        return {
            "symbol": symbol,
            "status": status,
            "data_status": "NO_VALID_PRICES",
            "interval": interval,
        }

    max_high = float(high.max())
    min_low = float(low.min())
    last_close = float(close.iloc[-1])
    high_time = high.idxmax()
    low_time = low.idxmin()

    entry = float(entry_price)
    target = float(target_price)
    stop = float(stop_price) if stop_price is not None else None
    target_touched = max_high >= target
    stop_touched = min_low <= stop if stop is not None else None

    return {
        "symbol": symbol,
        "status": status,
        "data_status": "OK",
        "interval": interval,
        "entry": round(entry, 4),
        "target": round(target, 4),
        "stop_price": round(stop, 4) if stop is not None else None,
        "highest_price": round(max_high, 4),
        "highest_time_ny": high_time.isoformat(),
        "max_gain_pct": round((max_high / entry - 1) * 100, 2),
        "lowest_price": round(min_low, 4),
        "lowest_time_ny": low_time.isoformat(),
        "max_drawdown_pct": round((min_low / entry - 1) * 100, 2),
        "latest_bar_close": round(last_close, 4),
        "latest_bar_time_ny": close.index[-1].isoformat(),
        "latest_return_pct": round((last_close / entry - 1) * 100, 2),
        "target_touched_by_high": target_touched,
        "active_but_target_touched": status == "ACTIVE" and target_touched,
        "stop_touched_by_low": stop_touched,
        "active_but_stop_touched": status == "ACTIVE" and stop_touched is True,
    }



def calculate_validity(created_at, as_of=None):
    """
    Count XNYS trading sessions from the recommendation's first eligible
    session. Base validity is 6 sessions; extension may be reviewed through
    session 10 but is never applied automatically.
    """
    created_ny = parse_created_at(created_at)
    first_session_date = created_ny.date()
    if created_ny.time().replace(tzinfo=None) >= dt_time(16, 0):
        first_session_date += timedelta(days=1)

    if as_of is None:
        as_of = datetime.now(NY).date()
    as_of = pd.Timestamp(as_of).date()

    if as_of < first_session_date:
        elapsed = 0
    else:
        calendar = xcals.get_calendar("XNYS")
        sessions = calendar.sessions_in_range(
            pd.Timestamp(first_session_date),
            pd.Timestamp(as_of),
        )
        elapsed = len(sessions)

    base_remaining = max(6 - elapsed, 0)
    extension_remaining = max(10 - elapsed, 0) if elapsed >= 6 else 0

    if elapsed == 0:
        state = "NOT_STARTED"
    elif elapsed <= 6:
        state = "VALID"
    elif elapsed <= 10:
        state = "EXTENSION_REVIEW_REQUIRED"
    else:
        state = "EXPIRED"

    return {
        "trading_sessions_elapsed": elapsed,
        "trading_sessions_remaining": base_remaining,
        "extension_sessions_available": extension_remaining,
        "validity_state": state,
    }

def fetch_history(symbol, start_date, end_date):
    # Yahoo Finance 5-minute history is suitable for the recent signal window.
    frame = yf.download(
        symbol,
        start=start_date,
        end=end_date,
        interval="5m",
        auto_adjust=False,
        prepost=False,
        progress=False,
        threads=False,
    )
    if frame is not None and not frame.empty:
        return frame, "5m"

    # Daily fallback preserves a usable maximum and its date if intraday bars
    # are temporarily unavailable. All current records were created pre-market.
    frame = yf.download(
        symbol,
        start=start_date,
        end=end_date,
        interval="1d",
        auto_adjust=False,
        prepost=False,
        progress=False,
        threads=False,
    )
    if frame is not None and not frame.empty:
        return frame, "1d-fallback"

    return pd.DataFrame(), "none"


def load_recommendations():
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured for the analytics job.")

    # Enforce read-only at connection and transaction level.
    with psycopg.connect(
        database_url,
        connect_timeout=20,
        options="-c default_transaction_read_only=on",
    ) as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("""
                SELECT
                    symbol,
                    status,
                    created_at,
                    record_data->>'entry_price' AS entry_price,
                    record_data->>'target_price' AS target_price,
                    record_data->>'stop_price' AS stop_price,
                    record_data->>'current_price' AS saved_current_price
                FROM public.recommendations
                ORDER BY created_at ASC
            """)
            rows = cur.fetchall()

    records = []
    for symbol, status, created_at, entry, target, stop, saved_current in rows:
        if not entry or not target or not stop:
            LOG.warning(
                "Skipping %s: missing entry/target/stop in Neon record.", symbol
            )
            continue
        records.append({
            "symbol": str(symbol).upper(),
            "status": str(status).upper(),
            "created_at": created_at,
            "entry": float(entry),
            "target": float(target),
            "stop": float(stop),
            "saved_current_price": float(saved_current) if saved_current else None,
        })
    return records


def run_report():
    records = load_recommendations()
    if not records:
        raise RuntimeError("No complete Swing recommendations were found in Neon.")

    now_ny = datetime.now(NY)
    end_date = (now_ny.date() + timedelta(days=1)).isoformat()
    output = []

    for record in records:
        created_ny = parse_created_at(record["created_at"])
        start_date = created_ny.date().isoformat()

        try:
            bars, interval = fetch_history(
                record["symbol"], start_date, end_date
            )
            result = summarize_bars(
                record["symbol"],
                record["created_at"],
                record["entry"],
                record["target"],
                record["status"],
                bars,
                interval,
                stop_price=record["stop"],
            )
            validity = calculate_validity(record["created_at"])
            if record["status"] != "ACTIVE":
                validity["trading_sessions_remaining"] = 0
                validity["extension_sessions_available"] = 0
                validity["validity_state"] = "CLOSED"
            result.update(validity)
            result["saved_current_price"] = record["saved_current_price"]
            output.append(result)
            LOG.info("SWING_ANALYTICS_ROW %s", json.dumps(result, ensure_ascii=False))
        except Exception as exc:
            error = {
                "symbol": record["symbol"],
                "status": record["status"],
                "data_status": "FETCH_ERROR",
                "error": str(exc)[:300],
            }
            output.append(error)
            LOG.exception("Analytics failed for %s", record["symbol"])

    ok = [row for row in output if row.get("data_status") == "OK"]
    print("\nSWING_ANALYTICS_SUMMARY")
    print(json.dumps({
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "records_in_neon": len(records),
        "symbols_with_market_data": len(ok),
        "symbols_without_market_data": len(records) - len(ok),
        "target_touched": sum(bool(row.get("target_touched_by_high")) for row in ok),
        "stop_touched": sum(bool(row.get("stop_touched_by_low")) for row in ok),
        "active_but_target_touched": [
            row["symbol"] for row in ok if row.get("active_but_target_touched")
        ],
        "active_but_stop_touched": [
            row["symbol"] for row in ok if row.get("active_but_stop_touched")
        ],
    }, ensure_ascii=False))

    if ok:
        fields = [
            "symbol", "status", "data_status", "interval", "entry", "target",
            "stop_price", "highest_price", "highest_time_ny", "max_gain_pct",
            "lowest_price", "lowest_time_ny", "max_drawdown_pct",
            "latest_bar_close", "latest_bar_time_ny", "latest_return_pct",
            "target_touched_by_high", "active_but_target_touched",
            "stop_touched_by_low", "active_but_stop_touched",
            "trading_sessions_elapsed", "trading_sessions_remaining",
            "extension_sessions_available", "validity_state",
            "saved_current_price",
        ]
        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(ok)
        csv_text = stream.getvalue()
        print("\nSWING_ANALYTICS_CSV_BEGIN")
        print(csv_text.rstrip())
        print("SWING_ANALYTICS_CSV_END")

        # Persist a timestamped report for GitHub Actions artifact upload.
        os.makedirs("reports", exist_ok=True)
        report_stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        report_path = os.path.join("reports", f"swing-analytics-{report_stamp}.csv")
        with open(report_path, "w", newline="", encoding="utf-8") as report_file:
            report_file.write(csv_text)
        LOG.info("SWING_ANALYTICS_CSV_SAVED %s", report_path)

    # A partial data failure must be visible as a failed job, not a false success.
    if len(ok) != len(records):
        raise RuntimeError(
            f"Market data incomplete: {len(ok)}/{len(records)} symbols processed."
        )

    return output


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    run_report()
