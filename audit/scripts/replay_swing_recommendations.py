#!/usr/bin/env python3
"""Replay archived Swing recommendation levels against Alpaca daily OHLC bars.

READ ONLY: only market-data GET endpoints. This does not regenerate the
historical signal model or validate point-in-time AAOIFI/Mizan screening.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import os
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests

UTC = timezone.utc
NY = "America/New_York"
LOG = logging.getLogger("swing_recommendation_replay")
BASE = os.getenv("ALPACA_DATA_URL", "https://data.alpaca.markets").rstrip("/")
KEY = os.getenv("ALPACA_API_KEY")
SECRET = os.getenv("ALPACA_SECRET_KEY")


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def ny_date(value: str) -> date:
    dt = parse_dt(value)
    return dt.astimezone(pd.Timestamp.now(tz=NY).tz).date()


def headers() -> dict[str, str]:
    if not KEY or not SECRET:
        raise RuntimeError("Missing ALPACA_API_KEY / ALPACA_SECRET_KEY")
    return {"APCA-API-KEY-ID": KEY, "APCA-API-SECRET-KEY": SECRET, "Accept": "application/json"}


def fetch_daily(symbol: str, start: date, end: date, feed: str,
                session: requests.Session) -> pd.DataFrame:
    url = f"{BASE}/v2/stocks/{symbol}/bars"
    params: dict[str, Any] = {
        "timeframe": "1Day",
        "start": datetime.combine(start, datetime.min.time(), UTC).isoformat().replace("+00:00", "Z"),
        "end": datetime.combine(end + timedelta(days=1), datetime.min.time(), UTC).isoformat().replace("+00:00", "Z"),
        "limit": 10000, "feed": feed, "adjustment": "raw", "sort": "asc",
    }
    records: list[dict] = []
    token = None
    retries = 0
    while True:
        p = dict(params)
        if token:
            p["page_token"] = token
        response = session.get(url, headers=headers(), params=p, timeout=30)
        if response.status_code == 429:
            retries += 1
            if retries > 8:
                response.raise_for_status()
            time.sleep(min(2 ** retries, 30))
            continue
        response.raise_for_status()
        body = response.json()
        records.extend(body.get("bars") or [])
        token = body.get("next_page_token")
        if not token:
            break
    if not records:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(records).rename(columns={
        "t": "timestamp", "o": "open", "h": "high", "l": "low",
        "c": "close", "v": "volume",
    })
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["timestamp", "open", "high", "low", "close"])
    df["session_date"] = df["timestamp"].dt.date
    return df.sort_values("session_date").drop_duplicates("session_date", keep="last").set_index("session_date")


def replay_one(row: dict, bars: pd.DataFrame, now_date: date,
               slippage_bps: float, commission_per_share: float) -> dict:
    rec = row["record_data"]
    symbol = str(row["symbol"]).upper()
    status = str(row["status"] or rec.get("status", "ACTIVE")).upper()
    entry_day = rec.get("entry_session")
    if not entry_day:
        entry_day = ny_date(rec["created_at"]).isoformat()
    entry_day_date = date.fromisoformat(str(entry_day)[:10])

    cutoff_value = rec.get("result_date") if status in ("TARGET_HIT", "STOP_HIT", "EXPIRED", "AMBIGUOUS") else None
    cutoff_date = date.fromisoformat(str(cutoff_value)[:10]) if cutoff_value else now_date
    window = bars.loc[(bars.index > entry_day_date) & (bars.index <= cutoff_date)].copy()

    entry = float(rec.get("entry_price", rec.get("entry", 0)) or 0)
    target = float(rec.get("target_price", rec.get("target", 0)) or 0)
    stop = float(rec.get("stop_price", rec.get("stop", 0)) or 0)
    validity = int(rec.get("valid_trading_days", rec.get("validity_days", 6)) or 6)
    event = None
    event_day = None
    raw_exit = None
    ambiguous = False

    for day, bar in window.iterrows():
        high, low = float(bar.high), float(bar.low)
        hit_target, hit_stop = high >= target, low <= stop
        if hit_target and hit_stop:
            event, event_day, raw_exit, ambiguous = "AMBIGUOUS", day, float(bar.close), True
            break
        if hit_target:
            event, event_day, raw_exit = "TARGET_HIT", day, target
            break
        if hit_stop:
            event, event_day, raw_exit = "STOP_HIT", day, stop
            break

    if event is None:
        if status == "EXPIRED":
            event = "EXPIRED_MARK_TO_MARKET"
            if not window.empty:
                event_day = window.index[-1]
                raw_exit = float(window.iloc[-1].close)
            else:
                raw_exit = float(rec.get("result_price", rec.get("current_price", entry)) or entry)
        elif status == "AMBIGUOUS":
            event = "AMBIGUOUS_NOT_REPRODUCED"
        else:
            event = "UNRESOLVED_AT_CUTOFF"
            if not window.empty:
                event_day = window.index[-1]
                raw_exit = float(window.iloc[-1].close)
            else:
                raw_exit = float(rec.get("current_price", entry) or entry)

    slip = slippage_bps / 10000.0
    entry_fill = entry * (1 + slip) if entry > 0 else None
    exit_fill = float(raw_exit) * (1 - slip) if raw_exit is not None else None
    gross_pct = (float(raw_exit) - entry) / entry * 100 if entry > 0 and raw_exit is not None else None
    net_pct = ((exit_fill - entry_fill - 2*commission_per_share) / entry_fill * 100
               if entry_fill and exit_fill is not None else None)

    expected = {
        "TARGET_HIT": "TARGET_HIT", "STOP_HIT": "STOP_HIT",
        "EXPIRED": "EXPIRED_MARK_TO_MARKET", "AMBIGUOUS": "AMBIGUOUS",
        "ACTIVE": "UNRESOLVED_AT_CUTOFF",
    }.get(status)
    match = event == expected

    return {
        "id": row["id"], "symbol": symbol, "signal": rec.get("signal"),
        "score": rec.get("score"), "recommendation_type": rec.get("recommendation_type", "STANDARD"),
        "sharia_recorded": rec.get("sharia"), "db_status": status,
        "entry_session": entry_day, "cutoff_date": cutoff_date.isoformat(),
        "entry_price": entry, "target_price": target, "stop_price": stop,
        "validity_days": validity, "bars_checked": len(window),
        "replay_status": event, "replay_exit_date": event_day.isoformat() if event_day else None,
        "replay_exit_price": round(float(raw_exit), 6) if raw_exit is not None else None,
        "gross_return_pct": round(gross_pct, 6) if gross_pct is not None else None,
        "net_return_pct": round(net_pct, 6) if net_pct is not None else None,
        "same_day_both_touched": ambiguous,
        "status_match": bool(match),
        "stored_analysis_snapshot": rec.get("analysis_snapshot"),
        "point_in_time_sharia_verified": False,
    }


def wilson(wins: int, n: int, z: float = 1.96):
    if not n:
        return None, None
    p = wins/n
    den = 1 + z*z/n
    center = (p + z*z/(2*n))/den
    half = z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))/den
    return (center-half)*100, (center+half)*100


def summarize(rows: list[dict]) -> dict:
    resolved = [r for r in rows if r["replay_status"] in ("TARGET_HIT", "STOP_HIT")]
    wins = [r for r in resolved if r["replay_status"] == "TARGET_HIT"]
    losses = [r for r in resolved if r["replay_status"] == "STOP_HIT"]
    net = [float(r["net_return_pct"]) for r in resolved if r["net_return_pct"] is not None]
    gp = sum(x for x in net if x > 0)
    gl = abs(sum(x for x in net if x < 0))
    lo, hi = wilson(len(wins), len(resolved))
    expired = [r for r in rows if r["replay_status"] == "EXPIRED_MARK_TO_MARKET" and r["net_return_pct"] is not None]
    return {
        "recommendations": len(rows), "with_bars": sum(r["bars_checked"] > 0 for r in rows),
        "no_bars": sum(r["bars_checked"] == 0 for r in rows),
        "target_or_stop": len(resolved), "targets": len(wins), "stops": len(losses),
        "ambiguous": sum(r["replay_status"] == "AMBIGUOUS" for r in rows),
        "expired_mark_to_market": len(expired),
        "active_unresolved": sum(r["replay_status"] == "UNRESOLVED_AT_CUTOFF" for r in rows),
        "win_rate_pct": round(100*len(wins)/len(resolved), 3) if resolved else None,
        "win_rate_wilson_95_ci_pct": [round(lo,3), round(hi,3)] if lo is not None else None,
        "equal_weight_profit_factor": round(gp/gl,4) if gl else None,
        "net_expectancy_pct_per_resolved": round(sum(net)/len(net),5) if net else None,
        "expired_avg_net_mark_pct": round(sum(float(r["net_return_pct"]) for r in expired)/len(expired),5) if expired else None,
        "db_status_matches_replay": sum(r["status_match"] for r in rows),
        "db_status_mismatches": sum(not r["status_match"] for r in rows),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="audit/data/swing_recommendations_2026-12-15.json")
    ap.add_argument("--output", default="audit/reports/swing_exact_replay")
    ap.add_argument("--feed", default="iex")
    ap.add_argument("--slippage-bps", type=float, default=5.0)
    ap.add_argument("--commission-per-share", type=float, default=0.005)
    args = ap.parse_args()

    rows = json.loads(Path(args.input).read_text(encoding="utf-8"))
    now_date = datetime.now(UTC).date()
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_symbol[str(row["symbol"]).upper()].append(row)

    session = requests.Session()
    data: dict[str, pd.DataFrame] = {}
    coverage = []
    for symbol, symbol_rows in sorted(by_symbol.items()):
        entries = []
        ends = []
        for row in symbol_rows:
            rec = row["record_data"]
            entry_day = rec.get("entry_session") or ny_date(rec["created_at"]).isoformat()
            entries.append(date.fromisoformat(str(entry_day)[:10]))
            result_date = rec.get("result_date") if row["status"] in ("TARGET_HIT","STOP_HIT","EXPIRED","AMBIGUOUS") else None
            ends.append(date.fromisoformat(str(result_date)[:10]) if result_date else now_date)
        start, end = min(entries) + timedelta(days=1), max(ends)
        LOG.info("Downloading %s IEX daily bars: %s -> %s", symbol, start, end)
        frame = fetch_daily(symbol, start, end, args.feed, session)
        data[symbol] = frame
        coverage.append({"symbol":symbol,"bars":len(frame),
                         "first_session":frame.index.min().isoformat() if not frame.empty else None,
                         "last_session":frame.index.max().isoformat() if not frame.empty else None})

    results = [replay_one(row, data[str(row["symbol"]).upper()], now_date,
                          args.slippage_bps, args.commission_per_share) for row in rows]
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "feed": args.feed.upper(),
        "method": "Replay recorded Swing entry/target/stop against daily IEX OHLC; entry session excluded exactly as production update loop does",
        "same_day_both_touched_policy": "AMBIGUOUS (matches production code)",
        "cost_assumptions": {
            "slippage_bps_each_side": args.slippage_bps,
            "commission_per_share_each_side": args.commission_per_share,
            "note": "Sensitivity assumption only; not a broker fee quote; regulatory fees excluded.",
        },
        "limitations": [
            "Daily OHLC cannot establish intraday ordering when target and stop both touch; such days are marked AMBIGUOUS.",
            "Recorded entry is not independently verified as a fill.",
            "The stored sharia label is historical record content only; point-in-time AAOIFI/Mizan screen is not independently revalidated.",
            "Historical analysis snapshots are incomplete for some rows; this is price-outcome replay, not a strategy signal reconstruction.",
        ],
        "summary": summarize(results), "coverage": coverage, "results": results,
    }
    for key, selector in [
        ("by_signal", lambda r: str(r.get("signal"))),
        ("by_score_band", lambda r: "90-100" if float(r.get("score") or 0)>=90 else "80-89" if float(r.get("score") or 0)>=80 else "70-79" if float(r.get("score") or 0)>=70 else "<70"),
    ]:
        groups: dict[str,list[dict]] = defaultdict(list)
        for r in results: groups[str(selector(r))].append(r)
        report[key] = {k:summarize(v) for k,v in sorted(groups.items())}

    (output/"summary.json").write_text(json.dumps(report,indent=2,default=str),encoding="utf-8")
    with (output/"recommendation_replay.csv").open("w",newline="",encoding="utf-8") as f:
        fields=list(dict.fromkeys(k for row in results for k in row))
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(results)
    (output/"coverage.json").write_text(json.dumps(coverage,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k not in ("results","coverage")},indent=2))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(main())
