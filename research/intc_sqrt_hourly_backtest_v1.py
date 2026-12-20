from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import pandas_market_calendars as mcal

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
SYMBOL = "INTC"
FEED = os.getenv("ALPACA_DATA_FEED", "iex").lower()
BASE = os.getenv("ALPACA_DATA_URL", "https://data.alpaca.markets").rstrip("/")
ROOT = Path("research_output/INTC")
DATA = ROOT / "data"
REPORTS = ROOT / "reports"


def headers():
    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise RuntimeError("Missing Alpaca read-only data credentials.")
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def fetch_1m(start: datetime, end: datetime) -> pd.DataFrame:
    url = f"{BASE}/v2/stocks/{SYMBOL}/bars"
    params = {
        "timeframe": "1Min", "start": start.astimezone(UTC).isoformat(),
        "end": end.astimezone(UTC).isoformat(), "limit": 10000,
        "feed": FEED, "adjustment": "raw", "sort": "asc",
    }
    rows, token, session = [], None, requests.Session()
    while True:
        q = dict(params)
        if token:
            q["page_token"] = token
        response = session.get(url, headers=headers(), params=q, timeout=45)
        if response.status_code == 429:
            time.sleep(min(float(response.headers.get("Retry-After", "3")), 30))
            continue
        response.raise_for_status()
        body = response.json()
        rows.extend(body.get("bars") or [])
        token = body.get("next_page_token")
        if not token:
            break
    if not rows:
        raise RuntimeError("Alpaca returned no INTC 1m bars.")
    f = pd.DataFrame(rows).rename(columns={"t":"Timestamp","o":"Open","h":"High","l":"Low","c":"Close","v":"Volume","n":"Trades Count"})
    if "Trades Count" not in f:
        f["Trades Count"] = pd.NA
    f["Timestamp"] = pd.to_datetime(f["Timestamp"], utc=True, errors="coerce")
    for c in ["Open","High","Low","Close","Volume","Trades Count"]:
        f[c] = pd.to_numeric(f[c], errors="coerce")
    f = f.dropna(subset=["Timestamp","Open","High","Low","Close","Volume"])
    f = f[(f.Open > 0) & (f.Low > 0) & (f.High >= f[["Open","Close","Low"]].max(axis=1)) & (f.Low <= f[["Open","Close","High"]].min(axis=1))]
    f = f.sort_values("Timestamp").drop_duplicates("Timestamp", keep="last").set_index("Timestamp")
    return regular_session(f)


def regular_session(frame: pd.DataFrame) -> pd.DataFrame:
    local = frame.copy()
    if local.empty:
        return local
    nyidx = local.index.tz_convert(NY)
    cal = mcal.get_calendar("NYSE")
    sched = cal.schedule(start_date=nyidx.min().date(), end_date=nyidx.max().date())
    keep = pd.Series(False, index=local.index)
    for day, s in sched.iterrows():
        op, cl = pd.Timestamp(s.market_open).tz_convert(UTC), pd.Timestamp(s.market_close).tz_convert(UTC)
        keep |= (pd.Series(nyidx.date, index=local.index) == day.date()) & (local.index >= op) & (local.index < cl)
    return local.loc[keep.to_numpy()].sort_index()


def rounded_delta(p0: float) -> float:
    whole = int(Decimal(str(p0)))  # count digits in the integer part, not rounded price
    digits = len(str(abs(whole)))
    if digits == 2:
        divisor = 4
    elif digits == 3:
        divisor = 3
    elif digits >= 4:
        divisor = 4
    else:
        raise ValueError(f"Price integer part has {digits} digits; specification does not define it.")
    return float((Decimal(str(p0)).sqrt() / Decimal(divisor)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def save_bars(frame: pd.DataFrame, timeframe: str, path: Path):
    out = frame.copy()
    # Requested column order: Close, Open, High, Low, Trades Count, Volume
    cols = ["Close","Open","High","Low","Trades Count","Volume"]
    out = out.reindex(columns=cols)
    out.to_csv(path, index_label="Timestamp")


def resample_sessions(one: pd.DataFrame, minutes: int | None) -> pd.DataFrame:
    if one.empty:
        return one.copy()
    pieces = []
    local = one.copy()
    local.index = local.index.tz_convert(NY)
    for day in pd.Index(local.index.date).unique():
        d = local.loc[local.index.date == day]
        if minutes is None:
            rule = "1D"
            g = d.resample(rule).agg({"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"})
        else:
            rule = f"{minutes}min"
            g = d.resample(rule, origin="start_day", offset="9h30min", label="left", closed="left").agg(
                {"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"})
            counts = d["Close"].resample(rule, origin="start_day", offset="9h30min", label="left", closed="left").count()
            g = g.loc[counts[counts == minutes].index]  # retain completed full buckets only
        if d["Trades Count"].notna().any():
            trade_counts = d["Trades Count"].resample(rule, origin="start_day", offset="9h30min", label="left", closed="left").sum(min_count=1)
            g["Trades Count"] = trade_counts.reindex(g.index)
        else:
            g["Trades Count"] = pd.NA
        g = g.dropna(subset=["Open","High","Low","Close"])
        if not g.empty:
            g.index = g.index.tz_convert(UTC)
            pieces.append(g)
    return pd.concat(pieces).sort_index() if pieces else one.iloc[:0].copy()


def analyze(one: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows, daily = [], []
    local = one.copy()
    local["session"] = local.index.tz_convert(NY).date
    for day, d in local.groupby("session", sort=True):
        d = d.drop(columns="session").sort_index()
        if len(d) < 60:
            daily.append({"Date":str(day),"status":"INSUFFICIENT_SESSION_DATA","P0":None})
            continue
        p0 = float(d.iloc[0].Open)
        delta = rounded_delta(p0)
        release, target = p0 + delta, p0 + 2 * delta
        h = resample_one_day_hourly(d)
        qualifying = h[(h.Open > release) & (h.Close > release)]
        if qualifying.empty:
            daily.append({"Date":str(day),"P0":p0,"Delta":delta,"Release":release,"Target1":target,"confirmation":"NO","entry_triggered":"NO","target_hit":"NO","status":"NO_CONFIRMATION"})
            continue
        conf = qualifying.iloc[0]
        conf_ts = qualifying.index[0]
        after = d.loc[d.index >= conf_ts + pd.Timedelta(hours=1)]
        triggered = after[after.High > float(conf.High)]
        if triggered.empty:
            daily.append({"Date":str(day),"P0":p0,"Delta":delta,"Release":release,"Target1":target,"confirmation":"YES","confirmation_time":conf_ts.isoformat(),"confirmation_open":float(conf.Open),"confirmation_high":float(conf.High),"confirmation_low":float(conf.Low),"confirmation_close":float(conf.Close),"entry_triggered":"NO","target_hit":"NO","status":"CONFIRMED_NO_TRIGGER"})
            continue
        bar = triggered.iloc[0]
        entry_ts = triggered.index[0]
        trigger = float(conf.High)
        entry = float(bar.Open) if float(bar.Open) > trigger else trigger + 0.01
        # If the first target is already below the executable entry, it cannot be counted as a post-entry target.
        if entry >= target:
            rec = {"Date":str(day),"P0":p0,"Delta":delta,"Release":release,"Target1":target,"confirmation":"YES","confirmation_time":conf_ts.isoformat(),"confirmation_open":float(conf.Open),"confirmation_high":float(conf.High),"confirmation_low":float(conf.Low),"confirmation_close":float(conf.Close),"entry_triggered":"YES","entry_time":entry_ts.isoformat(),"entry_price":entry,"target_hit":"NO","target_time":None,"mae_low_before_target":None,"mae_dollars":None,"touch_P0_before_target":None,"touch_P0_minus_Delta_before_target":None,"touch_P0_minus_2Delta_before_target":None,"target_minute_low":None,"intrabar_order_ambiguous":False,"status":"TARGET_ALREADY_BEHIND_ENTRY"}
            daily.append(rec)
            rows.append(rec)
            continue
        # Include the trigger minute for target detection; its intraminute low/high order is unknown.
        future = d.loc[d.index >= entry_ts]
        target_hits = future[future.High >= target]
        hit = not target_hits.empty
        target_ts = target_hits.index[0] if hit else None
        before = future.loc[future.index < target_ts] if hit else future.loc[future.index > entry_ts]
        pre_lows = before.Low.astype(float)
        mae_low = min([entry] + pre_lows.tolist())
        touch_p0 = bool((pre_lows <= p0).any()) if len(pre_lows) else False
        touch_1 = bool((pre_lows <= p0 - delta).any()) if len(pre_lows) else False
        touch_2 = bool((pre_lows <= p0 - 2*delta).any()) if len(pre_lows) else False
        target_bar_low = float(future.loc[target_ts].Low) if hit else None
        trigger_minute_low = float(bar.Low)
        trigger_minute_ambiguous = bool(trigger_minute_low <= p0)
        ambiguous = bool(hit and target_bar_low is not None and target_bar_low <= p0)
        rec = {"Date":str(day),"P0":p0,"Delta":delta,"Release":release,"Target1":target,"confirmation":"YES","confirmation_time":conf_ts.isoformat(),"confirmation_open":float(conf.Open),"confirmation_high":float(conf.High),"confirmation_low":float(conf.Low),"confirmation_close":float(conf.Close),"entry_triggered":"YES","entry_time":entry_ts.isoformat(),"entry_price":entry,"target_hit":"YES" if hit else "NO","target_time":target_ts.isoformat() if hit else None,"minutes_to_target":int((target_ts-entry_ts).total_seconds()/60) if hit else None,"mae_low_before_target":mae_low,"mae_dollars":entry-mae_low,"touch_P0_before_target":touch_p0,"touch_P0_minus_Delta_before_target":touch_1,"touch_P0_minus_2Delta_before_target":touch_2,"trigger_minute_low":trigger_minute_low,"trigger_minute_order_ambiguous":trigger_minute_ambiguous,"target_minute_low":target_bar_low,"intrabar_order_ambiguous":ambiguous,"status":"TARGET_HIT" if hit else "NO_TARGET_BY_CLOSE"}
        daily.append(rec)
        rows.append(rec)
    return pd.DataFrame(daily), pd.DataFrame(rows)


def resample_one_day_hourly(d: pd.DataFrame) -> pd.DataFrame:
    local = d.copy()
    local.index = local.index.tz_convert(NY)
    g = local.resample("60min", origin="start_day", offset="9h30min", label="left", closed="left").agg({"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"})
    counts = local.Close.resample("60min", origin="start_day", offset="9h30min", label="left", closed="left").count()
    g = g.loc[counts[counts == 60].index].dropna()
    g.index = g.index.tz_convert(UTC)
    return g


def main():
    end = datetime.now(UTC)
    start = end - timedelta(days=183)
    DATA.mkdir(parents=True, exist_ok=True)
    REPORTS.mkdir(parents=True, exist_ok=True)
    one = fetch_1m(start, end)
    if one.empty:
        raise RuntimeError("No regular-session INTC bars after validation.")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    files = {}
    for label, mins in [("1m",1),("5m",5),("15m",15),("1h",60),("4h",240),("1d",None)]:
        bars = one if mins == 1 else resample_sessions(one, mins)
        p = DATA / f"INTC_{label}_{stamp}.csv"
        save_bars(bars, label, p)
        files[label] = {"path":str(p),"rows":len(bars)}
    daily, signals = analyze(one)
    daily_path = REPORTS / f"INTC_daily_results_{stamp}.csv"
    signals_path = REPORTS / f"INTC_triggered_trades_{stamp}.csv"
    daily.to_csv(daily_path, index=False)
    signals.to_csv(signals_path, index=False)
    entries = daily[daily.get("entry_triggered", pd.Series(index=daily.index,dtype=object)) == "YES"] if not daily.empty else pd.DataFrame()
    hits = int((entries.get("target_hit", pd.Series(dtype=object)) == "YES").sum()) if not entries.empty else 0
    summary = {"symbol":SYMBOL,"feed":FEED.upper(),"period_start_utc":start.isoformat(),"period_end_utc":end.isoformat(),"sessions":int(len(daily)),"confirmed_sessions":int((daily.get("confirmation",pd.Series(dtype=object))=="YES").sum()),"activated_entries":int(len(entries)),"target_hits":hits,"target_hit_rate_pct":round(100*hits/len(entries),2) if len(entries) else None,"files":files,"daily_results":str(daily_path),"triggered_trades":str(signals_path),"notes":["Long-only; maximum one entry per session.","Delta rounded half-up to two decimals before levels.","No stop loss or invalidation is applied.","IEX is a partial-market feed.","Target-minute adverse ordering is ambiguous with 1m OHLC."]}
    (REPORTS / f"INTC_summary_{stamp}.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    (ROOT / "README.md").write_text("# INTC Square-Root Hourly Research\n\nGenerated six-month historical OHLCV archive and long-only daily results. IEX is partial-market data; no stop is applied. See protocol in repository research/INTC_SQRT_HOURLY_PROTOCOL_V1.md.\n",encoding="utf-8")
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
