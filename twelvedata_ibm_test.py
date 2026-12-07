"""Read-only six-month IBM data comparison: Twelve Data vs the configured Alpaca feed.

This module is intentionally isolated from the live ODR scanner. It never places
orders and never changes the Alpaca data source used by production scans.
"""
import logging
import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests

log = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")
BASE_URL = "https://api.twelvedata.com/time_series"
INTERVAL_DAYS = 6
MAX_RECORDS_PER_REQUEST = 5000
REQUEST_SPACING_SECONDS = 7.6
MAX_REQUESTS = 40
COLUMNS = ["Open", "High", "Low", "Close", "Volume"]


def _valid_symbol(symbol):
    value = str(symbol or "").strip().upper()
    if value != "IBM":
        raise ValueError("This diagnostic is restricted to IBM only")
    return value


def _normalize_twelve_data(payload):
    if not isinstance(payload, dict):
        raise ValueError("Twelve Data returned an invalid response")
    if payload.get("status") == "error" or "values" not in payload:
        message = str(payload.get("message") or payload.get("code") or "unknown API error")
        raise RuntimeError("Twelve Data API error: " + message[:180])
    values = payload.get("values")
    if not isinstance(values, list):
        raise ValueError("Twelve Data response values are not a list")
    if not values:
        return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], tz="UTC"))

    meta = payload.get("meta") or {}
    timezone_name = str(meta.get("exchange_timezone") or "America/New_York")
    parsed = pd.to_datetime([row.get("datetime") for row in values], errors="coerce")
    idx = pd.DatetimeIndex(parsed)
    if idx.tz is None:
        idx = idx.tz_localize(ZoneInfo(timezone_name), ambiguous="NaT", nonexistent="NaT")
    idx = idx.tz_convert("UTC")

    frame = pd.DataFrame({
        "Open": [row.get("open") for row in values],
        "High": [row.get("high") for row in values],
        "Low": [row.get("low") for row in values],
        "Close": [row.get("close") for row in values],
        "Volume": [row.get("volume") for row in values],
    }, index=idx)
    for col in COLUMNS:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame[~frame.index.isna()].dropna(subset=COLUMNS)
    frame = frame[(frame.Open > 0) & (frame.High >= frame.Low)
                  & (frame.High >= frame.Open) & (frame.High >= frame.Close)
                  & (frame.Low <= frame.Open) & (frame.Low <= frame.Close)
                  & (frame.Volume >= 0)]
    return frame[~frame.index.duplicated(keep="last")].sort_index()


def fetch_twelvedata_ibm_history(start, end, request_get=None, sleep_fn=None,
                                 progress_callback=None):
    """Fetch six-month 1m IBM history in small bounded windows (<=5,000 rows)."""
    api_key = os.getenv("TWELVE_DATA_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("TWELVE_DATA_API_KEY is not configured")
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise ValueError("Timezone-aware start/end with start < end required")

    request_get = request_get or requests.get
    sleep_fn = sleep_fn or time.sleep
    chunks = []
    cursor = start.tz_convert(NY)
    finish = end.tz_convert(NY)
    windows = []
    while cursor < finish:
        chunk_end = min(cursor + pd.Timedelta(days=INTERVAL_DAYS), finish)
        windows.append((cursor, chunk_end))
        cursor = chunk_end
    if len(windows) > MAX_REQUESTS:
        raise RuntimeError("Twelve Data request safety limit exceeded")

    frames = []
    for index, (chunk_start, chunk_end) in enumerate(windows, start=1):
        if index > 1:
            sleep_fn(REQUEST_SPACING_SECONDS)
        params = {
            "symbol": "IBM",
            "interval": "1min",
            "start_date": chunk_start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_date": chunk_end.strftime("%Y-%m-%d %H:%M:%S"),
            "timezone": "America/New_York",
            "outputsize": MAX_RECORDS_PER_REQUEST,
            "order": "ASC",
            "prepost": "false",
            "format": "JSON",
        }
        response = request_get(
            BASE_URL, params=params,
            headers={"Authorization": "apikey " + api_key, "Accept": "application/json"},
            timeout=(10, 45),
        )
        response.raise_for_status()
        frame = _normalize_twelve_data(response.json())
        frame = frame[(frame.index >= chunk_start.tz_convert("UTC"))
                      & (frame.index < chunk_end.tz_convert("UTC"))]
        frames.append(frame)
        if progress_callback:
            progress_callback({
                "event": "twelvedata_chunk_complete",
                "completed": index,
                "total": len(windows),
                "bars_received": sum(len(item) for item in frames),
            })
        log.info("Twelve Data IBM history chunk %s/%s bars=%s",
                 index, len(windows), len(frame))

    nonempty = [frame for frame in frames if not frame.empty]
    if not nonempty:
        return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], tz="UTC")), {
            "provider": "Twelve Data", "requests": len(windows), "bars": 0,
            "first_bar": None, "last_bar": None,
        }
    result = pd.concat(nonempty).sort_index()
    result = result[~result.index.duplicated(keep="last")]
    # Regular Trading Hours only, expressed in New York time.
    ny = result.index.tz_convert(NY)
    minutes = ny.hour * 60 + ny.minute
    result = result.loc[(minutes >= 570) & (minutes < 960)]
    return result, {
        "provider": "Twelve Data", "requests": len(windows), "bars": len(result),
        "first_bar": result.index[0].isoformat() if len(result) else None,
        "last_bar": result.index[-1].isoformat() if len(result) else None,
    }


def _coverage(frame):
    if frame.empty:
        return {"bars": 0, "sessions": 0, "span_days": 0}
    ny = frame.index.tz_convert(NY)
    bars = int(len(frame))
    sessions = int(pd.Index(ny.date).nunique())
    span_days = int((frame.index[-1] - frame.index[0]).total_seconds() // 86400)
    return {
        "bars": bars,
        "sessions": sessions,
        "span_days": span_days,
        "coverage_complete": sessions >= 100 and bars >= 30000 and span_days >= 150,
        "minimum_sessions_required": 100,
        "minimum_bars_required": 30000,
        "minimum_span_days_required": 150,
    }


def _session_vwap(frame):
    if frame.empty:
        return pd.Series(dtype=float)
    typical = (frame.High + frame.Low + frame.Close) / 3.0
    local_dates = frame.index.tz_convert(NY).date
    numerator = (typical * frame.Volume).groupby(local_dates).sum()
    denominator = frame.Volume.groupby(local_dates).sum().replace(0, float("nan"))
    return numerator / denominator


def compare_ibm_sources(alpaca, twelve):
    """Compare timestamp overlap, OHLCV deviations, and per-session VWAP."""
    if alpaca.empty or twelve.empty:
        overlap = pd.DataFrame()
    else:
        overlap = alpaca.add_prefix("alpaca_").join(
            twelve.add_prefix("twelve_"), how="inner"
        )
    metrics = {}
    for field in COLUMNS:
        left, right = "alpaca_" + field, "twelve_" + field
        if overlap.empty:
            metrics[field.lower()] = {
                "mean_abs_difference": None, "mean_abs_difference_pct": None,
                "exact_match_pct": None,
            }
            continue
        diff = (overlap[left] - overlap[right]).abs()
        base = overlap[left].abs().replace(0, float("nan"))
        metrics[field.lower()] = {
            "mean_abs_difference": round(float(diff.mean()), 6),
            "mean_abs_difference_pct": round(float((diff / base).mean() * 100), 4)
                if (base.notna().any()) else None,
            "exact_match_pct": round(float((diff <= (0.000001 if field != "Volume" else 0)).mean() * 100), 3),
        }

    avwap, tvwap = _session_vwap(alpaca), _session_vwap(twelve)
    vwap_overlap = pd.concat(
        [avwap.rename("alpaca"), tvwap.rename("twelve")], axis=1, join="inner"
    ).dropna()
    if vwap_overlap.empty:
        vwap = {"matched_sessions": 0, "mean_abs_difference": None,
                "mean_abs_difference_pct": None}
    else:
        vdiff = (vwap_overlap.alpaca - vwap_overlap.twelve).abs()
        vbase = vwap_overlap.alpaca.abs().replace(0, float("nan"))
        vwap = {
            "matched_sessions": int(len(vwap_overlap)),
            "mean_abs_difference": round(float(vdiff.mean()), 6),
            "mean_abs_difference_pct": round(float((vdiff / vbase).mean() * 100), 4),
        }

    return {
        "overlap_bars": int(len(overlap)),
        "alpaca_only_bars": int(len(alpaca.index.difference(twelve.index))),
        "twelve_data_only_bars": int(len(twelve.index.difference(alpaca.index))),
        "timestamp_overlap_pct_of_smaller_source": round(
            len(overlap) / max(1, min(len(alpaca), len(twelve))) * 100, 3
        ),
        "ohlcv": metrics,
        "vwap": vwap,
    }


def run_ibm_source_comparison(now=None, progress_callback=None, feed_override=None):
    """Run a read-only 183-day IBM comparison against the configured Alpaca feed."""
    from intraday_odr import FEED, fetch_alpaca_bars

    end = pd.Timestamp(now or datetime.now(NY))
    if end.tzinfo is None:
        raise ValueError("Timezone-aware now is required")
    end = end.tz_convert(NY)
    feed = str(feed_override or FEED or "iex").strip().lower()
    if feed not in {"iex", "sip"}:
        raise ValueError("feed_override must be either iex or sip")
    if feed == "sip":
        end -= pd.Timedelta(minutes=16)
    start = end - pd.Timedelta(days=183)

    if progress_callback:
        progress_callback({"event": "alpaca_started", "symbol": "IBM", "feed": feed})
    alpaca, alpaca_diag = fetch_alpaca_bars(
        "IBM", start, end, page_limit=10000, max_pages=20, feed=feed
    )
    if not alpaca.empty:
        local = alpaca.index.tz_convert(NY)
        mins = local.hour * 60 + local.minute
        alpaca = alpaca.loc[(mins >= 570) & (mins < 960)]

    if progress_callback:
        progress_callback({"event": "twelvedata_started", "symbol": "IBM"})
    twelve, twelve_diag = fetch_twelvedata_ibm_history(
        start, end, progress_callback=progress_callback
    )
    comparison = compare_ibm_sources(alpaca, twelve)
    alpaca_coverage, twelve_coverage = _coverage(alpaca), _coverage(twelve)
    return {
        "success": bool(
            alpaca_coverage.get("coverage_complete")
            and twelve_coverage.get("coverage_complete")
            and comparison["overlap_bars"]
        ),
        "symbol": "IBM",
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "feed": feed,
        "alpaca": {**alpaca_diag, **alpaca_coverage},
        "twelve_data": {**twelve_diag, **twelve_coverage},
        "comparison": comparison,
        "vwap_method": "Session VWAP = sum(((H+L+C)/3)*volume) / sum(volume)",
        "read_only": True,
        "orders_submitted": 0,
        "note": "Twelve Data is diagnostic only; production ODR remains on Alpaca.",
    }
