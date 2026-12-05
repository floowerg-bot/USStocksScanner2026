#!/usr/bin/env python3
"""AAPL V4 research-only indicator expansion. Read-only database access only."""
from __future__ import annotations
import os
from pathlib import Path
import numpy as np
import pandas as pd

OUT = Path("research-output")
OUT.mkdir(exist_ok=True)
BOOTSTRAP_REPS = 2000
SEED = 42

def wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1/n, adjust=False, min_periods=n).mean()

def add_indicators(g: pd.DataFrame) -> pd.DataFrame:
    x = g.copy().reset_index(drop=True)
    c,h,l,v = (x[k].astype(float) for k in ("close","high","low","volume"))
    prev = c.shift(1)
    tr = pd.concat([(h-l),(h-prev).abs(),(l-prev).abs()],axis=1).max(axis=1)
    atr = wilder(tr,14)
    x["atr14"] = atr
    x["natr14"] = 100*atr/c.replace(0,np.nan)
    x["ema20"] = c.ewm(span=20,adjust=False,min_periods=20).mean()
    x["ema50"] = c.ewm(span=50,adjust=False,min_periods=50).mean()
    x["ema20_slope5"] = x["ema20"]-x["ema20"].shift(5)
    up,down = h.diff(),-l.diff()
    plus_dm = up.where((up>down)&(up>0),0.0)
    minus_dm = down.where((down>up)&(down>0),0.0)
    atr_w = wilder(tr,14)
    plus_di = 100*wilder(plus_dm,14)/atr_w.replace(0,np.nan)
    minus_di = 100*wilder(minus_dm,14)/atr_w.replace(0,np.nan)
    dx = 100*(plus_di-minus_di).abs()/(plus_di+minus_di).replace(0,np.nan)
    x["plus_di"],x["minus_di"],x["adx14"] = plus_di,minus_di,wilder(dx,14)
    n=25
    x["aroon_up"] = h.rolling(n,min_periods=n).apply(lambda z:100*(np.argmax(z)+1)/n,raw=True)
    x["aroon_down"] = l.rolling(n,min_periods=n).apply(lambda z:100*(np.argmin(z)+1)/n,raw=True)
    mfm = (((c-l)-(h-c))/(h-l).replace(0,np.nan)).fillna(0)
    mfv = mfm*v
    x["cmf20"] = mfv.rolling(20,min_periods=20).sum()/v.rolling(20,min_periods=20).sum().replace(0,np.nan)
    tp=(h+l+c)/3
    raw_mf=tp*v
    pos=raw_mf.where(tp.diff()>0,0.0).rolling(14,min_periods=14).sum()
    neg=raw_mf.where(tp.diff()<0,0.0).rolling(14,min_periods=14).sum()
    x["mfi14"]=100-100/(1+pos/neg.replace(0,np.nan))
    x["donchian_high20"]=h.rolling(20,min_periods=20).max().shift(1)
    x["donchian_low20"]=l.rolling(20,min_periods=20).min().shift(1)
    x["donchian_breakout"]=c>x["donchian_high20"]
    x["keltner_upper"]=x["ema20"]+1.5*atr
    x["keltner_breakout"]=c>x["keltner_upper"]
    mid=c.rolling(20,min_periods=20).mean()
    sd=c.rolling(20,min_periods=20).std(ddof=0)
    upper,lower=mid+2*sd,mid-2*sd
    x["bb_percent_b"]=(c-lower)/(upper-lower).replace(0,np.nan)
    x["bb_width"]=100*(upper-lower)/mid.replace(0,np.nan)
    x["bb_width_median50"]=x["bb_width"].rolling(50,min_periods=30).median()
    pv=(tp*v).groupby(x["session_date"]).cumsum()
    cv=v.groupby(x["session_date"]).cumsum()
    x["vwap"]=pv/cv.replace(0,np.nan)
    x["vwap_slope5"]=x["vwap"]-x.groupby("session_date")["vwap"].shift(5)
    x["vwap_reclaim"]=(c>x["vwap"])&(c.shift(1)<=x["vwap"].shift(1))&(x["vwap_slope5"]>0)
    slot=x["bar_slot"].astype(int)
    x["slot_volume_median20"]=x.assign(_slot=slot).groupby("_slot")["volume"].transform(lambda s:s.shift(1).rolling(20,min_periods=10).median())
    x["rvol_slot20"]=v/x["slot_volume_median20"].replace(0,np.nan)
    or_hi=x["high"].where(slot<30).groupby(x["session_date"]).transform("max")
    x["opening_range_high30"]=or_hi
    x["orb30"]=(slot>=30)&(c>or_hi)
    x["sig_adx_di_trend"]=(x["adx14"]>20)&(plus_di>minus_di)&(c>x["ema20"])
    x["sig_aroon_trend"]=(x["aroon_up"]>70)&(x["aroon_down"]<30)&(c>x["ema20"])
    x["sig_cmf_trend"]=(x["cmf20"]>0)&(c>x["ema20"])&(x["ema20_slope5"]>0)
    x["sig_mfi_trend"]=x["mfi14"].between(50,80)&(c>x["ema20"])
    x["sig_donchian_rvol"]=x["donchian_breakout"]&(x["rvol_slot20"]>=1.2)
    x["sig_keltner_adx"]=x["keltner_breakout"]&(x["adx14"]>20)&(plus_di>minus_di)
    x["sig_orb_rvol"]=x["orb30"]&(x["rvol_slot20"]>=1.2)&(c>x["vwap"])
    x["sig_vwap_reclaim_cmf"]=x["vwap_reclaim"]&(x["cmf20"]>0)
    x["sig_bb_break_adx"]=(x["bb_percent_b"]>1)&(x["bb_width"]>x["bb_width_median50"])&(x["adx14"]>20)
    x["sig_regime_stack"]=(x["adx14"]>20)&(plus_di>minus_di)&(x["cmf20"]>0)&(x["rvol_slot20"]>=1.1)&(c>x["vwap"])
    return x

def aggregate_5m(df: pd.DataFrame) -> pd.DataFrame:
    rows=[]
    for _,g in df.groupby("session_date",sort=True):
        g=g.sort_values("ts").copy().reset_index(drop=True)
        g["bar_slot"]=np.arange(len(g))
        g["_bucket"]=g["bar_slot"]//5
        z=g.groupby("_bucket",sort=True).agg(ts=("ts","first"),open=("open","first"),high=("high","max"),low=("low","min"),close=("close","last"),volume=("volume","sum"),session_date=("session_date","first"),bar_slot=("bar_slot","min")).reset_index(drop=True)
        if len(g)%5: z=z.iloc[:-1]
        rows.append(z)
    return pd.concat(rows,ignore_index=True)

def eval_signal(x:pd.DataFrame,signal:str,horizon_bars:int,timeframe:str)->dict:
    entry=x["open"].shift(-1)
    exit_=x["close"].shift(-horizon_bars)
    same=x["session_date"].eq(x["session_date"].shift(-horizon_bars))
    ret=(exit_/entry-1)*10000
    valid=x[signal].fillna(False)&same&entry.notna()&exit_.notna()&ret.notna()
    chosen=[];last={}
    for i in np.flatnonzero(valid.to_numpy()):
        day=x["session_date"].iloc[i]
        if i-last.get(day,-10**9)>=horizon_bars:
            chosen.append(i);last[day]=i
    mins=horizon_bars*(1 if timeframe=="1m" else 5)
    if not chosen:
        return {"timeframe":timeframe,"signal":signal,"horizon_min":mins,"trades":0,"active_days":0,"mean_gross_bps":np.nan,"median_gross_bps":np.nan,"win_rate_pct":np.nan,"profit_factor":np.nan,"mean_after_4bps":np.nan,"mean_after_8bps":np.nan,"mean_after_12bps":np.nan,"ci95_low":np.nan,"ci95_high":np.nan}
    vals=ret.iloc[chosen].to_numpy(dtype=float)
    days=x.iloc[chosen]["session_date"].to_numpy()
    daily=pd.DataFrame({"day":days,"ret":vals}).groupby("day")["ret"].mean().to_numpy()
    rng=np.random.default_rng(SEED)
    samples=rng.choice(daily,size=(BOOTSTRAP_REPS,len(daily)),replace=True).mean(axis=1)
    gains=vals[vals>0].sum();losses=-vals[vals<0].sum();mean=float(vals.mean())
    return {"timeframe":timeframe,"signal":signal,"horizon_min":mins,"trades":len(vals),"active_days":len(daily),"mean_gross_bps":round(mean,4),"median_gross_bps":round(float(np.median(vals)),4),"win_rate_pct":round(float((vals>0).mean()*100),2),"profit_factor":round(float(gains/losses),3) if losses else np.nan,"mean_after_4bps":round(mean-4,4),"mean_after_8bps":round(mean-8,4),"mean_after_12bps":round(mean-12,4),"ci95_low":round(float(np.quantile(samples,.025)),4),"ci95_high":round(float(np.quantile(samples,.975)),4)}

def run_frame(x:pd.DataFrame,timeframe:str)->pd.DataFrame:
    x=add_indicators(x)
    signals=[c for c in x.columns if c.startswith("sig_")]
    horizons=(5,15,30) if timeframe=="1m" else (3,6,12)
    return pd.DataFrame([eval_signal(x,s,h,timeframe) for s in signals for h in horizons])

def main():
    import psycopg
    url=os.environ.get("DATABASE_URL")
    if not url: raise SystemExit("DATABASE_URL secret missing")
    with psycopg.connect(url,connect_timeout=15,options="-c default_transaction_read_only=on") as conn:
        df=pd.read_sql("SELECT ts,open,high,low,close,volume FROM research.odr_market_bars_rth WHERE symbol=%s AND feed='sip' AND timeframe='1Min' ORDER BY ts",conn,params=("AAPL",))
    if df.empty: raise SystemExit("No AAPL SIP RTH rows found")
    df["ts"]=pd.to_datetime(df["ts"],utc=True)
    df["session_date"]=df.ts.dt.tz_convert("America/New_York").dt.date
    if df.ts.duplicated().any() or not df.ts.is_monotonic_increasing: raise SystemExit("Duplicate/non-monotonic timestamps")
    bad=(df.low>df.high)|(df.low>df.open)|(df.low>df.close)|(df.high<df.open)|(df.high<df.close)|(df.volume<0)
    if bad.any(): raise SystemExit(f"Invalid OHLCV rows: {int(bad.sum())}")
    df["bar_slot"]=df.groupby("session_date").cumcount()
    one=run_frame(df.reset_index(drop=True),"1m")
    five_df=aggregate_5m(df)
    five=run_frame(five_df,"5m")
    result=pd.concat([one,five],ignore_index=True).sort_values(["timeframe","horizon_min","mean_after_4bps"],ascending=[True,True,False],na_position="last")
    result.to_csv(OUT/"aapl_v4_results.csv",index=False)
    meta={"symbol":"AAPL","source_rows_1m":len(df),"sessions":int(df.session_date.nunique()),"rows_5m":len(five_df),"first_bar":str(df.ts.min()),"last_bar":str(df.ts.max()),"unique_timestamps":int(df.ts.nunique()),"invalid_ohlcv":int(bad.sum()),"partial_5m_groups_dropped":int(df.groupby("session_date").size().mod(5).gt(0).sum())}
    lines=["# AAPL Indicator Research V4 — expanded indicator families","","> Research-only. No production integration or signal approval. 1m SIP OHLCV only; 5m bars are derived from the same 1m archive. No quotes/order-book/depth data.","","## Data validation"]
    lines += [f"- **{k}:** {v}" for k,v in meta.items()]
    lines += ["","## Method","- 1m tests: 5/15/30-minute holding horizons. Derived 5m tests: 15/30/60-minute holding horizons.","- Signals are evaluated after candle close; entry is next candle open; exit is close at the specified horizon. Cross-session events are excluded.","- One position per signal at a time per session; cooldown equals the holding horizon. This is not a combined portfolio simulation.","- Fixed indicator periods and thresholds were declared before running; no parameter optimization.","- Same-slot relative volume compares current bar volume with the median of the prior 20 sessions at the same minute slot; current session is excluded.","- Opening range uses the first 30 RTH minutes; breakout signals are eligible only after that range is complete.","- 95% interval is a percentile bootstrap over active-session mean returns (2,000 replications, seed 42); it does not remove multiple-testing bias.","- Cost sensitivities subtract 4/8/12 bps round trip; these are assumptions, not measured AAPL fills/spreads/fees.","- The 5m series is aggregated from the same 1m SIP data; it is not independent data.","","## Results — all signals",result.to_markdown(index=False),"","## Indicator definitions","- ADX / +DI / -DI: Wilder-smoothed directional movement, period 14.","- Aroon: 25-bar high/low recency.","- Chaikin Money Flow: 20-bar close-location money flow divided by volume.","- MFI: 14-bar typical-price money-flow ratio.","- Donchian: prior 20-bar high breakout; channel excludes current bar.","- Keltner: EMA20 plus/minus 1.5 × ATR14.","- Bollinger %B and bandwidth: 20-bar SMA ± 2 standard deviations.","- NATR: ATR14 normalized by close.","- Seasonality-adjusted RVOL: current volume / median volume at same RTH minute slot over prior 20 sessions.","- ORB: close above first 30-minute high after the range completes.","- VWAP reclaim: close crosses above session VWAP with positive 5-bar VWAP slope.","- Regime stack: ADX/DI trend + positive CMF + seasonality-adjusted RVOL + price above VWAP.","","## Research interpretation and limitations","- The historical window was already used in V1–V3; all V4 results are exploratory and are not an untouched holdout.","- A positive gross mean is not sufficient. A candidate requires a positive lower confidence bound after realistic execution costs on a future untouched holdout.","- OHLCV does not identify true bid/ask delta, queue position, hidden liquidity, absorption, or actual market impact.","- A per-signal cooldown event study can overstate deployability because it does not combine competing signals under shared capital, position limits, and realistic order fills.","- Do not promote any V4 signal to Intraday/ODR production. Freeze the best pre-declared candidate(s) and validate only on newly accumulated future sessions.",""]
    (OUT/"AAPL_INDICATOR_RESEARCH_V4.md").write_text("\n".join(lines),encoding="utf-8")
    print("DATA",meta)
    print(result.sort_values("mean_after_4bps",ascending=False).head(20).to_string(index=False))

if __name__=="__main__": main()
