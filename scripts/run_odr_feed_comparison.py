#!/usr/bin/env python3
"""Read-only matched-period ODR replay on Alpaca IEX and SIP feeds.

Checks out the production ODR module from intraday-production, but never imports
its service app/state or writes to Neon. The same 30 symbols, exact time window,
signal code, and cost assumptions are used for both feeds.
"""
from __future__ import annotations
import csv, json, sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

NY=ZoneInfo("America/New_York")
SYMBOLS=["AAPL","MSFT","NVDA","AMZN","GOOGL","META","AVGO","TSLA","COST","NFLX",
"AMD","ADBE","PEP","CSCO","QCOM","INTC","AMGN","TXN","INTU","HON","AMAT",
"BKNG","SBUX","GILD","ISRG","MU","LRCX","ADI","PANW","VRTX"]

def main():
    engine=Path("odr_engine")
    if not (engine/"intraday_odr.py").is_file():
        raise RuntimeError("Pinned intraday-production ODR engine checkout is missing")
    sys.path.insert(0,str(engine))
    from intraday_odr import run_odr_six_month_backtest

    # Both feeds end at exactly 2026-12-10 16:00 ET. SIP gets a future
    # wrapper timestamp solely to apply its built-in 16-minute access buffer.
    iex_now=datetime(2026,12,10,16,0,tzinfo=NY)
    sip_now=datetime(2026,12,10,16,16,tzinfo=NY)
    results={}
    for feed,now in (("iex",iex_now),("sip",sip_now)):
        print(f"START ODR replay feed={feed} symbols={len(SYMBOLS)}",flush=True)
        result=run_odr_six_month_backtest(SYMBOLS,now=now,feed=feed)
        results[feed]=result
        print(json.dumps({
            "feed":feed,"success":result.get("success"),
            "symbols_backtested":result.get("symbols_backtested"),
            "coverage_errors":len(result.get("coverage_errors",[])),
            "trades":result.get("total_trades"),
            "targets":result.get("target_hits"),"stops":result.get("stop_hits"),
            "expired":result.get("expired"),
            "win_rate_pct":result.get("win_rate_pct"),
            "expectancy_pct_per_trade":result.get("expectancy_pct_per_trade")
        },indent=2),flush=True)

    Path("artifacts").mkdir(exist_ok=True)
    Path("artifacts/odr_iex_sip_comparison.json").write_text(json.dumps(results,indent=2,default=str))
    fields=["feed","success","symbols_requested","symbols_backtested","coverage_errors",
            "total_trades","resolved_trades","target_hits","stop_hits","expired",
            "win_rate_pct","average_return_pct","expectancy_pct_per_trade",
            "average_mfe_pct","average_mae_pct","slippage_bps_per_side","fee_bps_per_side"]
    with open("artifacts/odr_feed_summary.csv","w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for feed,r in results.items(): w.writerow({"feed":feed,**{k:r.get(k) for k in fields if k!="feed"}})

    per=[]
    for feed,r in results.items():
        for item in r.get("per_symbol",[]):
            trades=item.get("trades",[])
            targets=sum(t.get("status")=="TARGET_HIT" for t in trades)
            stops=sum(t.get("status")=="STOP_HIT" for t in trades)
            expired=sum(t.get("status")=="EXPIRED" for t in trades)
            resolved=targets+stops
            per.append({"feed":feed,"symbol":item.get("symbol"),"bars":item.get("bars"),
                "sessions":item.get("sessions"),"trades":len(trades),"targets":targets,
                "stops":stops,"expired":expired,
                "win_rate_pct":round(targets/resolved*100,3) if resolved else None,
                "expectancy_resolved_pct":round(sum(t.get("return_pct",0) for t in trades if t.get("status") in ("TARGET_HIT","STOP_HIT"))/resolved,5) if resolved else None})
    with open("artifacts/odr_per_symbol.csv","w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=["feed","symbol","bars","sessions","trades","targets","stops","expired","win_rate_pct","expectancy_resolved_pct"])
        w.writeheader();w.writerows(per)

    if not results["iex"].get("per_symbol") or not results["sip"].get("per_symbol"):
        raise RuntimeError("One or both feeds produced no per-symbol replay results")
    if results["iex"].get("symbols_backtested") != len(SYMBOLS):
        raise RuntimeError("IEX replay did not cover all 30 symbols")
    if results["sip"].get("symbols_backtested") != len(SYMBOLS):
        raise RuntimeError("SIP replay did not cover all 30 symbols")
    print("SUCCESS: matched-period IEX vs SIP ODR replay completed for all 30 symbols",flush=True)

if __name__=="__main__":
    main()
