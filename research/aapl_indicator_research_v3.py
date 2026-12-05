#!/usr/bin/env python3
"""Exploratory, read-only AAPL indicator research V3. No production integration."""
from __future__ import annotations
import os
from collections import deque
from pathlib import Path
import numpy as np
import pandas as pd
import psycopg

OUT = Path("research-output")
OUT.mkdir(exist_ok=True)
COSTS_BPS = (4.0, 10.0)
HORIZONS = (5, 15, 30)
SYMBOL = "AAPL"

def rsi(s: pd.Series, n: int) -> pd.Series:
    d=s.diff(); up=d.clip(lower=0); dn=-d.clip(upper=0)
    au=up.ewm(alpha=1/n, adjust=False, min_periods=n).mean()
    ad=dn.ewm(alpha=1/n, adjust=False, min_periods=n).mean()
    return 100 - 100/(1+au/ad.replace(0,np.nan))

def indicators(g: pd.DataFrame) -> pd.DataFrame:
    x=g.copy()
    c,h,l,v=(x[k].astype(float) for k in ("close","high","low","volume"))
    x["ema20"]=c.ewm(span=20,adjust=False,min_periods=20).mean()
    # Kaufman Adaptive Moving Average, efficiency ratio and recursive smoothing.
    change=c.diff(10).abs()
    volatility=c.diff().abs().rolling(10,min_periods=10).sum()
    er=(change/volatility.replace(0,np.nan)).clip(0,1)
    sc=(er*(2/(2+1)-2/(30+1))+2/(30+1))**2
    kama=np.full(len(x),np.nan); vals=c.to_numpy(); scc=sc.to_numpy()
    for i in range(len(x)):
        if i==0: kama[i]=vals[i]
        elif np.isnan(scc[i]) or np.isnan(kama[i-1]): kama[i]=kama[i-1]
        else: kama[i]=kama[i-1]+scc[i]*(vals[i]-kama[i-1])
    x["kama"]=kama
    # McGinley Dynamic, recursive form.
    md=np.full(len(x),np.nan)
    for i,p in enumerate(vals):
        if i==0: md[i]=p
        elif md[i-1] and md[i-1]>0: md[i]=md[i-1]+(p-md[i-1])/(10*(p/md[i-1])**4)
        else: md[i]=p
    x["mcginley"]=md
    x["rsi3"]=rsi(c,3); x["rsi2"]=rsi(c,2)
    streak=np.zeros(len(x),dtype=float)
    days=x["session_date"].to_numpy()
    for i in range(1,len(x)):
        if days[i]!=days[i-1]:
            streak[i]=0  # do not count the overnight gap as a consecutive intraday bar
        elif vals[i]>vals[i-1]: streak[i]=max(0,streak[i-1])+1
        elif vals[i]<vals[i-1]: streak[i]=min(0,streak[i-1])-1
    x["streak_rsi2"]=rsi(pd.Series(streak,index=x.index),2)
    roc=c.pct_change(1)
    # Percent-rank of current return versus the PREVIOUS 100 valid RTH returns (no self-inclusion).
    ranks=np.full(len(x),np.nan); prior=deque(maxlen=100)
    days=x["session_date"].to_numpy()
    for i,val in enumerate(roc.to_numpy()):
        if i>0 and days[i]!=days[i-1]:
            val=np.nan  # exclude overnight gap from the intraday return rank
        if np.isfinite(val) and len(prior)==100:
            ranks[i]=100.0*sum(old<val for old in prior)/100.0
        if np.isfinite(val): prior.append(float(val))
    x["roc_rank"]=ranks
    x["connors_rsi"]=(x["rsi3"]+x["streak_rsi2"]+x["roc_rank"])/3
    prev=c.shift(1)
    tr=pd.concat([(h-l),(h-prev).abs(),(l-prev).abs()],axis=1).max(axis=1)
    atr=tr.ewm(alpha=1/14,adjust=False,min_periods=14).mean()
    x["atr14"]=atr
    trsum=tr.rolling(14,min_periods=14).sum()
    span=h.rolling(14,min_periods=14).max()-l.rolling(14,min_periods=14).min()
    x["chop14"]=100*np.log10(trsum/span.replace(0,np.nan))/np.log10(14)
    mid=c.rolling(20,min_periods=20).mean(); sd=c.rolling(20,min_periods=20).std(ddof=0)
    x["bb_width"]=(4*sd/mid.replace(0,np.nan))*100
    x["bb_width_change"]=x["bb_width"].diff(3)
    x["rvol20"]=v/v.rolling(20,min_periods=20).mean().shift(1)
    typical=(h+l+c)/3
    cum_pv=(typical*v).groupby(x["session_date"]).cumsum()
    cum_v=v.groupby(x["session_date"]).cumsum()
    x["vwap"]=cum_pv/cum_v.replace(0,np.nan)
    x["vwap_dev_pct"]=(c/x["vwap"]-1)*100
    # Candle-derived signed-volume proxy only; not true exchange/order-book CVD.
    clv=((c-l)-(h-c))/(h-l).replace(0,np.nan)
    x["signed_volume_proxy"]=(clv.fillna(0)*v).groupby(x["session_date"]).cumsum()
    x["signed_proxy_slope"]=x["signed_volume_proxy"].diff(5)
    x["kama_up"]=x["kama"]>x["kama"].shift(3)
    x["mcginley_up"]=x["mcginley"]>x["mcginley"].shift(3)
    x["signals"] = False
    x["sig_kama"]= (c>x["kama"]) & x["kama_up"]
    x["sig_mcginley"]= (c>x["mcginley"]) & x["mcginley_up"]
    x["sig_connors_rebound"]= (x["connors_rsi"].shift(1)<20)&(x["connors_rsi"]>=20)
    x["sig_chop_trend"]= (x["chop14"]<38.2)&(c>x["ema20"])
    x["sig_bb_expansion"]= (x["bb_width_change"]>0)&(x["bb_width"]>x["bb_width"].rolling(50,min_periods=30).median())
    x["sig_rvol_vwap"]= (x["rvol20"]>=1.2)&(x["vwap_dev_pct"].between(0,0.5))
    x["sig_proxy_confirm"]= x["sig_rvol_vwap"]&(x["signed_proxy_slope"]>0)
    x["sig_kama_chop_rvol"]=x["sig_kama"]&x["sig_chop_trend"]&(x["rvol20"]>=1.2)
    return x

def evaluate(x: pd.DataFrame, signal: str, horizon: int) -> dict:
    # Signal known only after bar close; entry at next bar open, exit at close horizon bars later.
    entry=x["open"].shift(-1)
    exit_=x["close"].shift(-horizon)
    same=x["session_date"].eq(x["session_date"].shift(-horizon))
    ret=(exit_/entry-1)*10000
    valid=x[signal].fillna(False)&same&entry.notna()&exit_.notna()&ret.notna()
    chosen=[]; last_by_day={}
    for i in np.flatnonzero(valid.to_numpy()):
        day=x["session_date"].iloc[i]
        if i-last_by_day.get(day,-10**9)>=horizon:
            chosen.append(i); last_by_day[day]=i
    a=ret.iloc[chosen].dropna()
    if len(a)==0:
        return {"signal":signal,"horizon_min":horizon,"trades":0,"active_days":0,"mean_gross_bps":None,"median_gross_bps":None,"win_rate_pct":None,"profit_factor":None,"mean_after_4bps":None,"mean_after_10bps":None}
    gains=a[a>0].sum(); losses=-a[a<0].sum()
    return {"signal":signal,"horizon_min":horizon,"trades":int(len(a)),"active_days":int(x.iloc[chosen]["session_date"].nunique()),"mean_gross_bps":round(float(a.mean()),4),"median_gross_bps":round(float(a.median()),4),"win_rate_pct":round(float((a>0).mean()*100),2),"profit_factor":round(float(gains/losses),3) if losses else None,"mean_after_4bps":round(float(a.mean()-4),4),"mean_after_10bps":round(float(a.mean()-10),4)}

def main():
    url=os.environ.get("DATABASE_URL")
    if not url: raise SystemExit("DATABASE_URL secret missing")
    # Force transaction-level read-only; this script has no write statements.
    with psycopg.connect(url,connect_timeout=15,options="-c default_transaction_read_only=on") as conn:
        df=pd.read_sql("""
          SELECT ts,open,high,low,close,volume
          FROM research.odr_market_bars_rth
          WHERE symbol=%s AND feed='sip' AND timeframe='1Min'
          ORDER BY ts
        """,conn,params=(SYMBOL,))
    if df.empty: raise SystemExit("No AAPL SIP RTH rows found")
    df["ts"]=pd.to_datetime(df["ts"],utc=True)
    df["session_date"]=df["ts"].dt.tz_convert("America/New_York").dt.date
    # Reject duplicate timestamps, malformed OHLCV and non-monotonic source.
    if df.ts.duplicated().any() or not df.ts.is_monotonic_increasing: raise SystemExit("Duplicate/non-monotonic timestamps")
    bad=(df.low>df.high)|(df.low>df.open)|(df.low>df.close)|(df.high<df.open)|(df.high<df.close)|(df.volume<0)
    if bad.any(): raise SystemExit(f"Invalid OHLCV rows: {int(bad.sum())}")
    x=indicators(df.reset_index(drop=True))
    signals=[c for c in x.columns if c.startswith("sig_")]
    # Session-local rolling/recursive indicators are deliberately recomputed per session for no overnight carry.
    results=[evaluate(x,s,h) for s in signals for h in HORIZONS]
    results_df=pd.DataFrame(results).sort_values(["horizon_min","mean_after_4bps"],ascending=[True,False],na_position="last")
    results_df.to_csv(OUT/"aapl_v3_results.csv",index=False)
    meta={"symbol":SYMBOL,"rows":len(df),"sessions":int(df.session_date.nunique()),"first_bar":str(df.ts.min()),"last_bar":str(df.ts.max()),"unique_timestamps":int(df.ts.nunique()),"invalid_ohlcv":int(bad.sum())}
    lines=["# AAPL Indicator Research V3 — exploratory event study","","> Research-only. No production signal approval. Candle-only OHLCV; no order-book/depth data.","","## Data validation",""]
    lines += [f"- **{k}:** {v}" for k,v in meta.items()]
    lines += ["","## Method","- Signal evaluated after signal-bar close; hypothetical entry at next bar open and exit at close after 5/15/30 minutes.","- Events crossing session boundaries are excluded; per-signal cooldown equals holding horizon.","- Costs deducted from mean return at 4 and 10 bps round-trip; this is a sensitivity assumption, not a measured spread/fee schedule.","- Trend and volatility indicators carry their recursive/rolling state across RTH sessions; session VWAP and signed-volume proxy reset daily. Overnight gaps are excluded from the Connors streak and return-rank calculations.","- No model tuning or parameter search on the old V2 TEST segment. These are exploratory diagnostics only.","","## Results","",results_df.to_markdown(index=False),"","## Indicator definitions and limitations","- KAMA: Kaufman efficiency-ratio adaptive moving average (10-bar ER; fast 2, slow 30).","- McGinley Dynamic: recursive adaptive average (period constant 10).","- Intraday-adapted Connors RSI: arithmetic mean of RSI(3), RSI(2) of signed close streak, and percentile rank of the current 1-bar RTH return versus the prior 100 valid RTH returns (current return excluded; overnight gap excluded). This is an intraday adaptation, not the canonical daily-bar parameterization.","- Choppiness Index: 14-bar true-range sum divided by 14-bar high-low range.","- Bollinger bandwidth: 20-bar SMA, 2 standard deviations each side; expansion measured over 3 bars.","- Relative volume: current volume divided by prior 20 bars' mean volume (shifted to exclude current bar).","- VWAP: session cumulative typical-price x volume / cumulative volume.","- Signed-volume proxy: candle close-location value multiplied by volume. This is not true CVD, bid/ask delta, or hidden liquidity.
- MAMA/FAMA and TAMA are not implemented in this pass: MAMA requires a separately validated Hilbert-transform/dominant-cycle implementation; TAMA exact published definition must be pinned before coding. They remain candidates for separately tested implementation, not improvised approximations.","","## Decision","- Do not promote any signal based on this report alone. The data window overlaps previously observed AAPL research periods; this is not an untouched holdout.","- A confirmatory test requires newly accumulated future sessions after this study design is frozen, plus realistic spread/slippage/fees and portfolio-level execution simulation.","- Report only descriptive results; no threshold optimization on the observed holdout."]
    (OUT/"AAPL_INDICATOR_RESEARCH_V3.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print("DATA",meta)
    print(results_df.to_string(index=False))
if __name__=="__main__": main()
