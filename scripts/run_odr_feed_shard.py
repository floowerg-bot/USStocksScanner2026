#!/usr/bin/env python3
"""One read-only ODR feed/shard replay; no DB writes and no order APIs."""
from __future__ import annotations
import json, os, sys, time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import requests

NY=ZoneInfo("America/New_York")
SYMBOLS=["AAPL","MSFT","NVDA","AMZN","GOOGL","META","AVGO","TSLA","COST","NFLX",
"AMD","ADBE","PEP","CSCO","QCOM","INTC","AMGN","TXN","INTU","HON","AMAT",
"BKNG","SBUX","GILD","ISRG","MU","LRCX","ADI","PANW","VRTX"]
SHARD_SIZE=5
ENGINE_COMMIT="35a6b801e33d28ad45be469db7c5c2155c8eecba"

def install_rate_limit_retry():
    original_get=requests.get
    def resilient_get(*args,**kwargs):
        for attempt in range(8):
            response=original_get(*args,**kwargs)
            if response.status_code==429 or response.status_code>=500:
                if attempt==7: response.raise_for_status()
                retry_after=response.headers.get("Retry-After")
                try: delay=float(retry_after) if retry_after else min(2**attempt,30)
                except (TypeError,ValueError): delay=min(2**attempt,30)
                time.sleep(max(1.0,min(delay,45.0)))
                continue
            return response
        raise RuntimeError("Alpaca historical API retry limit exceeded")
    requests.get=resilient_get

def main():
    feed=os.environ["ODR_FEED"].strip().lower()
    shard=int(os.environ["ODR_SHARD"])
    if feed not in ("iex","sip") or not 0<=shard<6:
        raise ValueError("Invalid ODR feed or shard index")
    symbols=SYMBOLS[shard*SHARD_SIZE:(shard+1)*SHARD_SIZE]
    if len(symbols)!=SHARD_SIZE: raise RuntimeError("Shard symbol partition is incomplete")
    install_rate_limit_retry()
    engine=Path("odr_engine")
    if not (engine/"intraday_odr.py").is_file():
        raise RuntimeError("Pinned ODR engine checkout missing")
    sys.path.insert(0,str(engine))
    from intraday_odr import run_odr_six_month_backtest

    iex_now=datetime(2026,12,10,16,0,tzinfo=NY)
    sip_now=datetime(2026,12,10,16,16,tzinfo=NY)
    now=iex_now if feed=="iex" else sip_now
    print(f"START feed={feed} shard={shard}/5 symbols={symbols} engine={ENGINE_COMMIT}",flush=True)
    result=run_odr_six_month_backtest(symbols,now=now,feed=feed)
    result["shard"]=shard
    result["shard_symbols"]=symbols
    result["engine_commit"]=ENGINE_COMMIT
    result["matched_period_end_et"]="2026-12-10T16:00:00-05:00"
    Path("artifacts").mkdir(exist_ok=True)
    out=Path(f"artifacts/odr_{feed}_shard_{shard}.json")
    out.write_text(json.dumps(result,indent=2,default=str))
    print(json.dumps({
        "feed":feed,"shard":shard,"symbols_requested":len(symbols),
        "symbols_backtested":result.get("symbols_backtested"),
        "coverage_errors":len(result.get("coverage_errors",[])),
        "trades":result.get("total_trades"),"targets":result.get("target_hits"),
        "stops":result.get("stop_hits"),"expired":result.get("expired"),
        "win_rate_pct":result.get("win_rate_pct"),
        "expectancy_pct_per_trade":result.get("expectancy_pct_per_trade"),
        "artifact":str(out)
    },indent=2),flush=True)
    if not result.get("per_symbol"):
        raise RuntimeError(f"No usable {feed} ODR results in shard {shard}")

if __name__=="__main__": main()
