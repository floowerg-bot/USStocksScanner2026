#!/usr/bin/env python3
"""Exact-price replay of archived Intraday recommendations using Alpaca 1m bars.

READ ONLY: market-data GET endpoints only. No account or order endpoints.
The replay uses the recommendation's recorded entry/target/stop levels; it does
not regenerate the signal model because archived signal_context is incomplete.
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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests

UTC = timezone.utc
LOG = logging.getLogger("intraday_recommendation_replay")
BASE = os.getenv("ALPACA_DATA_URL", "https://data.alpaca.markets").rstrip("/")
KEY = os.getenv("ALPACA_API_KEY")
SECRET = os.getenv("ALPACA_SECRET_KEY")


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"Timestamp must include timezone: {value}")
    return dt.astimezone(UTC)


def headers() -> dict[str, str]:
    if not KEY or not SECRET:
        raise RuntimeError("Missing ALPACA_API_KEY / ALPACA_SECRET_KEY")
    return {
        "APCA-API-KEY-ID": KEY,
        "APCA-API-SECRET-KEY": SECRET,
        "Accept": "application/json",
    }


def fetch_bars(symbol: str, start: datetime, end: datetime,
               feed: str, session: requests.Session) -> pd.DataFrame:
    url = f"{BASE}/v2/stocks/{symbol}/bars"
    params: dict[str, Any] = {
        "timeframe": "1Min",
        "start": start.isoformat().replace("+00:00", "Z"),
        "end": end.isoformat().replace("+00:00", "Z"),
        "limit": 10000,
        "feed": feed,
        "adjustment": "raw",
        "sort": "asc",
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
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"],
                            index=pd.DatetimeIndex([], tz="UTC"))
    df = pd.DataFrame(records).rename(columns={
        "t": "timestamp", "o": "open", "h": "high", "l": "low",
        "c": "close", "v": "volume",
    })
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["timestamp", "open", "high", "low", "close"])
    df = df.sort_values("timestamp").drop_duplicates("timestamp", keep="last")
    return df.set_index("timestamp")[["open", "high", "low", "close", "volume"]]


def wilson(wins: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    if not n:
        return None, None
    p = wins / n
    den = 1 + z*z/n
    center = (p + z*z/(2*n)) / den
    half = z * math.sqrt((p*(1-p)/n) + (z*z/(4*n*n))) / den
    return (center-half)*100, (center+half)*100


def replay_one(rec: dict, bars: pd.DataFrame, now: datetime,
               slippage_bps: float, commission_per_share: float) -> dict:
    signal_at = parse_dt(rec["signal_at"])
    updated_at = parse_dt(rec.get("updated_at"))
    target_at = parse_dt(rec.get("target_hit_at"))
    stop_at = parse_dt(rec.get("stop_hit_at"))
    status = str(rec.get("status", "")).upper()
    if status in ("TARGET_HIT", "STOP_HIT", "EXPIRED") and updated_at:
        cutoff = updated_at + timedelta(minutes=1)
    else:
        cutoff = now
    if cutoff <= signal_at:
        cutoff = signal_at + timedelta(minutes=1)

    start_bar = signal_at.replace(second=0, microsecond=0)
    window = bars.loc[(bars.index >= start_bar) & (bars.index < cutoff)].copy()
    entry = float(rec["entry_price"])
    target = float(rec["target_price"])
    stop = float(rec["stop_loss"])
    slip = slippage_bps / 10000.0

    base = {
        "id": rec["id"], "symbol": rec["symbol"], "signal": rec["signal"],
        "score": float(rec["score"]), "signal_at": rec["signal_at"],
        "db_status": status, "entry_price": entry, "target_price": target,
        "stop_loss": stop, "db_target_hit_at": rec.get("target_hit_at"),
        "db_stop_hit_at": rec.get("stop_hit_at"), "bars_checked": len(window),
    }
    if window.empty:
        return {**base, "replay_status": "NO_DATA", "replay_exit_at": None,
                "replay_exit_price": None, "gross_return_pct": None,
                "net_return_pct": None, "same_bar_both_touched": False,
                "status_match": False}

    event = None
    event_at = None
    raw_exit = None
    both = False
    for ts, bar in window.iterrows():
        op, hi, lo = float(bar.open), float(bar.high), float(bar.low)
        stop_touch = lo <= stop
        target_touch = hi >= target

        if op <= stop:
            event, event_at, raw_exit = "STOP_GAP", ts, op
            break
        if op >= target:
            event, event_at, raw_exit = "TARGET_GAP", ts, op
            break
        if stop_touch and target_touch:
            event, event_at, raw_exit, both = "STOP_AND_TARGET_SAME_BAR_STOP_FIRST", ts, stop, True
            break
        if stop_touch:
            event, event_at, raw_exit = "STOP_HIT", ts, stop
            break
        if target_touch:
            event, event_at, raw_exit = "TARGET_HIT", ts, target
            break

    if event is None:
        last = window.iloc[-1]
        raw_exit = float(last.close)
        event_at = window.index[-1]
        event = "UNRESOLVED_AT_CUTOFF" if status != "EXPIRED" else "EXPIRED_MARK_TO_MARKET"

    entry_fill = entry * (1 + slip)
    exit_fill = float(raw_exit) * (1 - slip)
    gross = (float(raw_exit) - entry) / entry * 100
    net_dollars_per_share = exit_fill - entry_fill - (2 * commission_per_share)
    net_pct = net_dollars_per_share / entry_fill * 100
    replay_class = "TARGET_HIT" if event.startswith("TARGET") else "STOP_HIT" if event.startswith("STOP") else event
    expected = {
        "TARGET_HIT": "TARGET_HIT",
        "STOP_HIT": "STOP_HIT",
        "EXPIRED": "EXPIRED_MARK_TO_MARKET",
        "ACTIVE": "UNRESOLVED_AT_CUTOFF",
    }.get(status)
    match = (replay_class == expected) if status in ("TARGET_HIT", "STOP_HIT") else (event == expected) if status in ("EXPIRED", "ACTIVE") else None
    if target_at and event in ("TARGET_HIT", "TARGET_GAP") and event_at:
        # Bar timestamps are minute starts; stored event time may be the next minute.
        time_delta_seconds = abs((event_at - target_at).total_seconds())
    elif stop_at and event.startswith("STOP") and event_at:
        time_delta_seconds = abs((event_at - stop_at).total_seconds())
    else:
        time_delta_seconds = None

    return {
        **base, "replay_status": event,
        "replay_exit_at": event_at.isoformat() if event_at else None,
        "replay_exit_price": round(float(raw_exit), 6),
        "entry_fill_after_slippage": round(entry_fill, 6),
        "exit_fill_after_slippage": round(exit_fill, 6),
        "gross_return_pct": round(gross, 6),
        "net_return_pct": round(net_pct, 6),
        "commission_per_share_each_side": commission_per_share,
        "slippage_bps_each_side": slippage_bps,
        "same_bar_both_touched": both,
        "status_match": bool(match),
        "event_time_difference_seconds": time_delta_seconds,
    }


def summarize(rows: list[dict]) -> dict:
    resolved = [r for r in rows if r.get("replay_status") in
                ("TARGET_HIT", "STOP_HIT", "STOP_GAP", "TARGET_GAP",
                 "STOP_AND_TARGET_SAME_BAR_STOP_FIRST")]
    wins = [r for r in resolved if r["replay_status"].startswith("TARGET")]
    losses = [r for r in resolved if r["replay_status"].startswith("STOP")]
    net = [float(r["net_return_pct"]) for r in resolved if r.get("net_return_pct") is not None]
    avg_win = sum(float(r["net_return_pct"]) for r in wins) / len(wins) if wins else None
    avg_loss = sum(float(r["net_return_pct"]) for r in losses) / len(losses) if losses else None
    gross_profit = sum(x for x in net if x > 0)
    gross_loss = abs(sum(x for x in net if x < 0))
    lo, hi = wilson(len(wins), len(resolved))
    return {
        "recommendations": len(rows),
        "with_market_bars": sum(r.get("replay_status") != "NO_DATA" for r in rows),
        "no_data": sum(r.get("replay_status") == "NO_DATA" for r in rows),
        "resolved_target_or_stop": len(resolved),
        "targets": len(wins), "stops": len(losses),
        "win_rate_pct": round(100*len(wins)/len(resolved), 3) if resolved else None,
        "win_rate_wilson_95_ci_pct": [round(lo, 3), round(hi, 3)] if lo is not None else None,
        "equal_weight_profit_factor": round(gross_profit/gross_loss, 4) if gross_loss else None,
        "average_win_net_pct": round(avg_win, 5) if avg_win is not None else None,
        "average_loss_net_pct": round(avg_loss, 5) if avg_loss is not None else None,
        "expectancy_net_pct": round(sum(net)/len(net), 5) if net else None,
        "same_bar_both_touched": sum(r.get("same_bar_both_touched", False) for r in rows),
        "db_status_matches_replay": sum(r.get("status_match") is True for r in rows),
        "db_status_mismatches": sum(r.get("status_match") is False for r in rows),
        "db_active_but_replay_found_exit": sum(r.get("db_status") == "ACTIVE" and str(r.get("replay_status", "")).startswith(("TARGET", "STOP")) for r in rows),
        "expired_mark_to_market": sum(r.get("replay_status") == "EXPIRED_MARK_TO_MARKET" for r in rows),
        "expired_average_net_return_pct": round(sum(float(r["net_return_pct"]) for r in rows if r.get("replay_status") == "EXPIRED_MARK_TO_MARKET" and r.get("net_return_pct") is not None) / max(1, sum(r.get("replay_status") == "EXPIRED_MARK_TO_MARKET" for r in rows)), 5),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="audit/data/intraday_recommendations_2026-12-15.json")
    ap.add_argument("--output", default="audit/reports/intraday_exact_replay")
    ap.add_argument("--feed", default="iex")
    ap.add_argument("--slippage-bps", type=float, default=5.0)
    ap.add_argument("--commission-per-share", type=float, default=0.005)
    args = ap.parse_args()

    records = json.loads(Path(args.input).read_text(encoding="utf-8"))
    now = datetime.now(UTC)
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_symbol[str(r["symbol"]).upper()].append(r)

    session = requests.Session()
    data: dict[str, pd.DataFrame] = {}
    coverage = []
    for symbol, recs in sorted(by_symbol.items()):
        starts = [parse_dt(r["signal_at"]) for r in recs]
        ends = []
        for r in recs:
            status = str(r.get("status", "")).upper()
            updated = parse_dt(r.get("updated_at"))
            if status in ("TARGET_HIT", "STOP_HIT", "EXPIRED") and updated:
                ends.append(updated + timedelta(minutes=2))
            else:
                ends.append(now)
        start, end = min(starts) - timedelta(minutes=1), max(ends)
        LOG.info("Downloading %s IEX 1m bars: %s -> %s", symbol, start, end)
        frame = fetch_bars(symbol, start, end, args.feed, session)
        data[symbol] = frame
        coverage.append({
            "symbol": symbol, "bars": len(frame),
            "first_bar": frame.index.min().isoformat() if not frame.empty else None,
            "last_bar": frame.index.max().isoformat() if not frame.empty else None,
        })

    results = []
    for r in records:
        results.append(replay_one(
            r, data[str(r["symbol"]).upper()], now,
            args.slippage_bps, args.commission_per_share,
        ))

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    summary = {
        "generated_at_utc": now.isoformat(), "feed": args.feed.upper(),
        "method": "Recorded recommendation levels replayed against Alpaca 1-minute OHLC bars",
        "entry_assumption": "Recorded entry_price; not an independently verified fill",
        "same_bar_policy": "STOP_FIRST",
        "cost_assumptions": {
            "slippage_bps_each_side": args.slippage_bps,
            "commission_per_share_each_side": args.commission_per_share,
            "note": "Commission is a configurable sensitivity assumption, not a broker fee quote; regulatory fees are not included.",
        },
        "summary": summarize(results),
        "by_signal": {},
        "by_score_band": {},
        "coverage": coverage,
        "results": results,
    }
    for key, selector in [
        ("by_signal", lambda r: r["signal"]),
        ("by_score_band", lambda r: "90-100" if r["score"] >= 90 else "80-89" if r["score"] >= 80 else "70-79" if r["score"] >= 70 else "<70"),
    ]:
        groups: dict[str, list[dict]] = defaultdict(list)
        for row in results:
            groups[str(selector(row))].append(row)
        summary[key] = {k: summarize(v) for k, v in sorted(groups.items())}

    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    with (output / "recommendation_replay.csv").open("w", newline="", encoding="utf-8") as f:
        fields = list(dict.fromkeys(k for row in results for k in row))
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)
    (output / "coverage.json").write_text(json.dumps(coverage, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(main())
