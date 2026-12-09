#!/usr/bin/env python3
"""Read-only, same-window Alpaca IEX vs SIP comparison for the ODR universe."""
import os, sys, json, time, gzip, csv
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import requests
import pandas as pd

SYMBOLS = [
    "AAPL","MSFT","NVDA","AMZN","GOOGL","META","AVGO","TSLA","COST","NFLX",
    "AMD","ADBE","PEP","CSCO","QCOM","INTC","AMGN","TXN","INTU","HON",
    "AMAT","BKNG","SBUX","GILD","ISRG","MU","LRCX","ADI","PANW","VRTX",
]
NY = ZoneInfo("America/New_York")
DATA_URL = os.getenv("ALPACA_DATA_URL", "https://data.alpaca.markets").rstrip("/")
KEY = os.getenv("ALPACA_API_KEY")
SECRET = os.getenv("ALPACA_SECRET_KEY")
OUT = Path("comparison-output")
OUT.mkdir(exist_ok=True)

if not KEY or not SECRET:
    raise SystemExit("MISSING_GITHUB_SECRETS: ALPACA_API_KEY and/or ALPACA_SECRET_KEY are not configured.")

HEADERS = {"APCA-API-KEY-ID": KEY, "APCA-API-SECRET-KEY": SECRET, "Accept": "application/json"}
# One common cutoff for both feeds. 16 minutes protects Alpaca Basic's SIP historical limit.
END = pd.Timestamp(datetime.now(timezone.utc)).floor("min") - pd.Timedelta(minutes=16)
START = END - pd.Timedelta(days=183)

def fetch(symbol, feed):
    params = {
        "timeframe": "1Min",
        "start": START.isoformat().replace("+00:00", "Z"),
        "end": END.isoformat().replace("+00:00", "Z"),
        "limit": 10000,
        "feed": feed,
        "adjustment": "raw",
        "sort": "asc",
    }
    url = f"{DATA_URL}/v2/stocks/{symbol}/bars"
    rows, tokens, pages, calls = [], set(), 0, 0
    while True:
        response = None
        for attempt in range(6):
            calls += 1
            response = requests.get(url, headers=HEADERS, params=params, timeout=(10, 40))
            if response.status_code == 429 or response.status_code >= 500:
                if attempt == 5:
                    response.raise_for_status()
                time.sleep(min(2 ** attempt, 20))
                continue
            response.raise_for_status()
            break
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("bars", []), list):
            raise RuntimeError(f"{symbol}/{feed}: invalid API payload")
        rows.extend(payload.get("bars") or [])
        pages += 1
        token = payload.get("next_page_token")
        if not token:
            break
        if token in tokens or pages >= 20:
            raise RuntimeError(f"{symbol}/{feed}: pagination safety stop")
        tokens.add(token)
        params["page_token"] = token
        time.sleep(0.12)
    if not rows:
        return pd.DataFrame(columns=["open","high","low","close","volume"]), {"pages": pages, "requests": calls, "raw_rows": 0, "rth_rows": 0}
    df = pd.DataFrame(rows).rename(columns={"t":"timestamp","o":"open","h":"high","l":"low","c":"close","v":"volume"})
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    for c in ["open","high","low","close","volume"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["timestamp","open","high","low","close","volume"])
    df = df.drop_duplicates("timestamp", keep="last").set_index("timestamp").sort_index()
    ny = df.index.tz_convert(NY)
    minute = ny.hour * 60 + ny.minute
    df = df.loc[(minute >= 570) & (minute < 960)]
    return df, {"pages": pages, "requests": calls, "raw_rows": len(rows), "rth_rows": len(df)}

def vwap(df):
    if df.empty or df.volume.sum() <= 0:
        return None
    return float((((df.high + df.low + df.close) / 3) * df.volume).sum() / df.volume.sum())

def gap_stats(df):
    gaps, max_gap = 0, 0.0
    if df.empty:
        return gaps, max_gap
    local = df.index.tz_convert(NY)
    for day in sorted(set(local.date)):
        part = df.loc[[d.date() == day for d in local]]
        if len(part) < 2:
            continue
        diffs = part.index.to_series().diff().dropna().dt.total_seconds() / 60
        long = diffs[diffs > 5]
        gaps += int(len(long))
        if len(long):
            max_gap = max(max_gap, float(long.max()))
    return gaps, max_gap

all_summary, aligned_frames, failures = [], [], []
totals = {"symbols": len(SYMBOLS), "requests": 0, "pages": 0}
for n, symbol in enumerate(SYMBOLS, 1):
    print(f"[{n}/{len(SYMBOLS)}] {symbol}: fetching IEX and SIP", flush=True)
    try:
        iex, im = fetch(symbol, "iex")
        sip, sm = fetch(symbol, "sip")
        totals["requests"] += im["requests"] + sm["requests"]
        totals["pages"] += im["pages"] + sm["pages"]
        union = iex[["open","high","low","close","volume"]].add_prefix("iex_").join(
            sip[["open","high","low","close","volume"]].add_prefix("sip_"), how="outer"
        )
        union.insert(0, "symbol", symbol)
        union = union.reset_index(names="timestamp")
        aligned_frames.append(union)

        paired = iex[["close","volume"]].join(sip[["close","volume"]], how="inner", lsuffix="_iex", rsuffix="_sip")
        paired["close_abs_pct"] = ((paired.close_iex - paired.close_sip).abs() / paired.close_iex.abs().replace(0, pd.NA)) * 100
        paired["volume_abs_pct_sym"] = ((paired.volume_iex - paired.volume_sip).abs() /
             ((paired.volume_iex.abs() + paired.volume_sip.abs()) / 2).replace(0, pd.NA)) * 100
        ig, imax = gap_stats(iex)
        sg, smax = gap_stats(sip)
        all_summary.append({
            "symbol": symbol, "status": "completed",
            "iex_rth_bars": len(iex), "sip_rth_bars": len(sip),
            "iex_sessions": len(set(iex.index.tz_convert(NY).date)),
            "sip_sessions": len(set(sip.index.tz_convert(NY).date)),
            "overlap_timestamps": len(paired),
            "iex_only_timestamps": len(iex.index.difference(sip.index)),
            "sip_only_timestamps": len(sip.index.difference(iex.index)),
            "timestamp_overlap_pct_of_union": round(100*len(paired)/max(1,len(iex.index.union(sip.index))), 5),
            "mean_abs_close_diff_pct": round(float(paired.close_abs_pct.mean()), 6) if len(paired) else None,
            "max_abs_close_diff_pct": round(float(paired.close_abs_pct.max()), 6) if len(paired) else None,
            "mean_symmetric_abs_volume_diff_pct": round(float(paired.volume_abs_pct_sym.mean()), 4) if len(paired) else None,
            "iex_total_volume": int(iex.volume.sum()), "sip_total_volume": int(sip.volume.sum()),
            "iex_vwap": vwap(iex), "sip_vwap": vwap(sip),
            "vwap_abs_diff_pct": round(abs(vwap(iex)-vwap(sip))/vwap(iex)*100, 6) if vwap(iex) and vwap(sip) else None,
            "iex_gaps_gt_5m": ig, "iex_max_gap_minutes": imax,
            "sip_gaps_gt_5m": sg, "sip_max_gap_minutes": smax,
            "iex_pages": im["pages"], "sip_pages": sm["pages"],
            "iex_http_requests": im["requests"], "sip_http_requests": sm["requests"],
            "iex_first_bar": iex.index.min().isoformat() if len(iex) else None,
            "sip_first_bar": sip.index.min().isoformat() if len(sip) else None,
            "iex_last_bar": iex.index.max().isoformat() if len(iex) else None,
            "sip_last_bar": sip.index.max().isoformat() if len(sip) else None,
        })
        print(f"  OK IEX={len(iex):,} SIP={len(sip):,} overlap={len(paired):,}", flush=True)
    except Exception as exc:
        failures.append({"symbol": symbol, "error": repr(exc)})
        all_summary.append({"symbol": symbol, "status": "error", "error": repr(exc)})
        print(f"  ERROR {symbol}: {exc}", flush=True)

summary = pd.DataFrame(all_summary)
summary.to_csv(OUT / "comparison_summary.csv", index=False)
if aligned_frames:
    pd.concat(aligned_frames, ignore_index=True).to_csv(OUT / "minute_ohlcv_iex_sip_outer.csv.gz", index=False, compression="gzip")
metadata = {
    "window_start_utc": START.isoformat(), "common_end_utc": END.isoformat(),
    "calendar_days": 183, "timeframe": "1Min", "adjustment": "raw",
    "session_filter": "America/New_York 09:30 inclusive to 16:00 exclusive",
    "symbols_requested": SYMBOLS, "symbols_completed": sum(x.get("status")=="completed" for x in all_summary),
    "symbols_failed": failures, "totals": totals,
    "notes": [
        "Read-only Alpaca market-data GET requests only; no orders, Neon writes, Render deploys, or Telegram messages.",
        "IEX and SIP share the exact same UTC start/end window.",
        "Minute OHLCV file is an outer join; absent feed values remain blank.",
        "Gaps >5 minutes are measured within each NY calendar session and do not by themselves prove missing feed data.",
        "VWAP uses typical price (H+L+C)/3 weighted by reported minute volume."
    ]
}
(OUT / "run_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
print(json.dumps({"summary": str(OUT/"comparison_summary.csv"), "metadata": metadata}, indent=2), flush=True)
if failures:
    raise SystemExit(f"{len(failures)} symbols failed; inspect failure list in metadata.")
