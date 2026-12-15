"""Research-only signal quality study for Intraday Precision.
Compares predeclared, point-in-time filters on identical 1m signals and entries.
No production imports, orders, or writes to live services.
"""
from __future__ import annotations
import json, math, os, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import intraday_backtest as bt
from compare_intraday_targets import _confirmed_levels, _target, _simulate, _metrics

NY = ZoneInfo("America/New_York")
UTC = timezone.utc

FILTERS = {
    "BASELINE": lambda x: True,
    "RSI_52_65": lambda x: 52 <= x["rsi"] <= 65,
    "VOLUME_1_2": lambda x: x["volume_ratio"] >= 1.20,
    "NOT_EXTENDED_0_65_ATR": lambda x: 0 <= x["vwap_distance_atr"] <= 0.65,
    "STRONG_CANDLE_CLOSE": lambda x: x["candle_close_location"] >= 0.65 and x["close"] > x["open"],
    "RISING_EMA_TREND": lambda x: x["ema5_slope"] > 0 and x["ema15_slope"] > 0,
    "PREFERRED_TIME": lambda x: (585 <= x["minute"] < 720) or (810 <= x["minute"] < 930),
    "COMBINED_QUALITY": lambda x: (
        52 <= x["rsi"] <= 65 and x["volume_ratio"] >= 1.20
        and 0 <= x["vwap_distance_atr"] <= 0.65
        and x["candle_close_location"] >= 0.65 and x["close"] > x["open"]
        and x["ema5_slope"] > 0 and x["ema15_slope"] > 0
        and ((585 <= x["minute"] < 720) or (810 <= x["minute"] < 930))
    ),
}

def _slope_at(bars: pd.DataFrame, available_at: pd.Timestamp, minutes: int, lag: int) -> float:
    if bars.empty:
        return float("nan")
    close_times = bars.index + pd.Timedelta(minutes=minutes)
    pos = close_times.searchsorted(available_at, side="right") - 1
    if pos < lag or pos < 0:
        return float("nan")
    now = float(bars.iloc[pos]["EMA9"])
    then = float(bars.iloc[pos-lag]["EMA9"])
    return (now / then - 1.0) if then > 0 else float("nan")

def _safe(v):
    try:
        v=float(v)
        return v if math.isfinite(v) else float("nan")
    except (TypeError, ValueError):
        return float("nan")

def _metric_by_period(rows, period):
    selected = [r for r in rows if (r["entry_time"] >= period[0] and r["entry_time"] < period[1])]
    return _metrics(selected)

def main():
    feed=os.getenv("ALPACA_DATA_FEED","iex").lower()
    bt.DATA_FEED=feed
    months=int(os.getenv("BACKTEST_MONTHS","6"))
    end=datetime.now(UTC)
    start=end-timedelta(days=round(30.4375*months))
    holdout_start=end-timedelta(days=round(30.4375*2))
    cfg=bt.BacktestConfig(months=months,slippage_bps=5.0,commission_per_share=0.0)
    candidates=[]
    coverage=[]
    for symbol in bt.DEFAULT_SYMBOLS:
        try:
            raw=bt.load_symbol_data(symbol,start,end,cfg)
            if raw.empty:
                coverage.append({"symbol":symbol,"status":"NO_DATA"}); continue
            frame=bt._regular_session_only(raw)
            signals=bt._build_signal_frame(frame,cfg)
            if signals.empty:
                coverage.append({"symbol":symbol,"status":"NO_SIGNALS"}); continue
            five=bt._resample_session(frame,5)
            fifteen=bt._resample_session(frame,15)
            five["EMA9"]=bt._ema(five["Close"],9)
            fifteen["EMA9"]=bt._ema(fifteen["Close"],9)
            sig_rows=signals.loc[signals["SIGNAL"].ne("")]
            n=0
            for signal_ts,row in sig_rows.iterrows():
                ix=frame.index.searchsorted(signal_ts,side="right")
                if ix>=len(frame): continue
                entry_ts=frame.index[ix]
                if entry_ts.tz_convert(NY).date()!=signal_ts.tz_convert(NY).date(): continue
                bar=frame.iloc[ix]
                raw_entry=float(bar.Open)
                atr=_safe(row.get("SIGNAL_ATR"))
                if not math.isfinite(atr) or atr<=0: continue
                entry=raw_entry*(1+5/10000)
                stop=round(entry-atr*1.5,4)
                risk=round(entry,4)-stop
                if risk<=0: continue
                candle_range=max(float(row.High)-float(row.Low),1e-9)
                close_loc=(float(row.Close)-float(row.Low))/candle_range
                vwap=_safe(row.get("VWAP"))
                rsi=_safe(row.get("5M_RSI"))
                vol=_safe(row.get("5M_VOLUME_RATIO"))
                dist=(float(row.Close)-vwap)/atr if math.isfinite(vwap) else float("nan")
                available=signal_ts+pd.Timedelta(minutes=1)
                e5=_slope_at(five,available,5,2)
                e15=_slope_at(fifteen,available,15,1)
                local=signal_ts.tz_convert(NY)
                minute=local.hour*60+local.minute
                features={"rsi":rsi,"volume_ratio":vol,"vwap_distance_atr":dist,
                          "candle_close_location":close_loc,"ema5_slope":e5,
                          "ema15_slope":e15,"minute":minute,
                          "close":float(row.Close),"open":float(row.Open)}
                levels=_confirmed_levels(five,fifteen,frame,available,entry,atr)
                dyn_target,method,level=_target(entry,stop,atr,levels)
                legacy_target=math.ceil((round(entry,4)+risk*2)*10000-1e-9)/10000
                legacy=_simulate(frame,ix,raw_entry,stop,legacy_target,5.0)
                dynamic=None
                if dyn_target is not None:
                    dynamic=_simulate(frame,ix,raw_entry,stop,dyn_target,5.0)
                candidates.append({
                    "symbol":symbol,"signal_time":signal_ts.isoformat(),
                    "entry_time":entry_ts.isoformat(),"entry":round(entry,4),
                    "setup":str(row.get("SETUP","")),"signal":str(row.get("SIGNAL","")),
                    **features,"legacy":legacy,"dynamic":dynamic,
                    "dynamic_method":method,"dynamic_target":dyn_target,
                    "nearest_resistance":level["price"] if level else None,
                    "accepted_dynamic":dyn_target is not None,
                })
                n+=1
            coverage.append({"symbol":symbol,"status":"OK","bars":len(frame),"signals":n})
        except Exception as exc:
            coverage.append({"symbol":symbol,"status":"ERROR","error":str(exc)})

    periods={"FULL_6M":(start.isoformat(),end.isoformat()),
             "HOLDOUT_LAST_2M":(holdout_start.isoformat(),end.isoformat()),
             "EARLIER_4M":(start.isoformat(),holdout_start.isoformat())}
    results={}
    for name,predicate in FILTERS.items():
        chosen=[c for c in candidates if predicate(c)]
        legacy=[{"win":c["legacy"]["win"],"net_per_share":c["legacy"]["net_per_share"],
                 "r_multiple":c["legacy"]["r_multiple"],"exit_reason":c["legacy"]["exit_reason"],
                 "entry_time":c["entry_time"]} for c in chosen]
        dyn=[{"win":c["dynamic"]["win"],"net_per_share":c["dynamic"]["net_per_share"],
              "r_multiple":c["dynamic"]["r_multiple"],"exit_reason":c["dynamic"]["exit_reason"],
              "entry_time":c["entry_time"]} for c in chosen if c["dynamic"]]
        results[name]={"candidate_count":len(chosen),"dynamic_eligible_count":len(dyn),
                       "fixed_2R":_metrics(legacy),"structural_target":_metrics(dyn),
                       "periods":{k:{"fixed_2R":_metric_by_period(legacy,v),
                                    "structural_target":_metric_by_period(dyn,v)} for k,v in periods.items()}}
    report={"study":"predeclared_signal_quality_filters_same_signals_same_entries",
            "feed":feed.upper(),"period_start_utc":start.isoformat(),"period_end_utc":end.isoformat(),
            "holdout_start_utc":holdout_start.isoformat(),"symbols_requested":len(bt.DEFAULT_SYMBOLS),
            "symbols_with_data":sum(x["status"]=="OK" for x in coverage),
            "slippage_bps_each_side":5.0,"commission_per_share":0.0,
            "stop":"1.5 x 5m ATR","fixed_target":"2R","structural_policy":"nearest confirmed overhead resistance; minimum 2R; no synthetic fallback",
            "filters":results,"coverage":coverage,
            "candidate_details":[{k:v for k,v in c.items() if k not in ("legacy","dynamic")} for c in candidates]}
    Path("signal_quality_report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k not in ("coverage","candidate_details")},indent=2))
    print("Coverage:",json.dumps(coverage))
    if report["symbols_with_data"]!=len(bt.DEFAULT_SYMBOLS):
        raise SystemExit("Incomplete symbol coverage; study is not accepted.")
if __name__=="__main__":
    main()
