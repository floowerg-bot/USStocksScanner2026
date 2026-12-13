#!/usr/bin/env python3
"""Aggregate the 12 parallel ODR feed/shard reports into matched feed summaries."""
from __future__ import annotations
import csv, json
from pathlib import Path
from statistics import mean
import sys

def main():
    engine=Path("odr_engine")
    sys.path.insert(0,str(engine))
    from intraday_odr import _merge_odr_exit_variant_summaries
    files=sorted(Path("artifacts/shards").glob("odr-shard-*/*.json"))
    if len(files)!=12:
        raise RuntimeError(f"Expected 12 shard artifacts (6 per feed), received {len(files)}")
    shards={"iex":[],"sip":[]}
    for path in files:
        data=json.loads(path.read_text())
        feed=data.get("feed")
        if feed not in shards: raise RuntimeError(f"Unexpected feed in {path}")
        shards[feed].append(data)
    if any(len(shards[f])!=6 for f in shards):
        raise RuntimeError("Each feed must contain exactly six shard reports")

    summaries={}
    for feed in ("iex","sip"):
        parts=shards[feed]
        per=[x for part in parts for x in part.get("per_symbol",[])]
        errors=[x for part in parts for x in part.get("coverage_errors",[])]
        trades=[t for item in per for t in item.get("trades",[])]
        resolved=[t for t in trades if t.get("status") in ("TARGET_HIT","STOP_HIT")]
        targets=sum(t.get("status")=="TARGET_HIT" for t in trades)
        stops=sum(t.get("status")=="STOP_HIT" for t in trades)
        expired=sum(t.get("status")=="EXPIRED" for t in trades)
        returns=[float(t.get("return_pct",0)) for t in trades]
        resolved_returns=[float(t.get("return_pct",0)) for t in resolved]
        mfe=[float(t.get("mfe_pct",0)) for t in trades]
        mae=[float(t.get("mae_pct",0)) for t in trades]
        target_times=[float(t["time_to_target_minutes"]) for t in trades if t.get("status")=="TARGET_HIT" and t.get("time_to_target_minutes") is not None]
        confidence={}
        for bucket in ("70-79","80-89","90-100"):
            subset=[t for t in trades if t.get("confidence_bucket")==bucket]
            sub_res=[t for t in subset if t.get("status") in ("TARGET_HIT","STOP_HIT")]
            sub_wins=sum(t.get("status")=="TARGET_HIT" for t in sub_res)
            confidence[bucket]={
                "trades":len(subset),"targets":sub_wins,"stops":len(sub_res)-sub_wins,
                "expired":sum(t.get("status")=="EXPIRED" for t in subset),
                "win_rate_pct":round(sub_wins/len(sub_res)*100,3) if sub_res else None,
                "expectancy_pct":round(mean(float(t.get("return_pct",0)) for t in sub_res),5) if sub_res else None}
        result={
            "success":bool(per) and not errors,"period_days":183,"feed":feed,
            "symbols_requested":30,"symbols_backtested":len(per),"coverage_errors":errors,
            "total_trades":len(trades),"resolved_trades":len(resolved),
            "target_hits":targets,"stop_hits":stops,"expired":expired,
            "win_rate_pct":round(targets/len(resolved)*100,3) if resolved else None,
            "average_return_pct":round(mean(returns),5) if returns else None,
            "expectancy_pct_per_trade":round(mean(resolved_returns),5) if resolved_returns else None,
            "average_mfe_pct":round(mean(mfe),5) if mfe else None,
            "average_mae_pct":round(mean(mae),5) if mae else None,
            "average_time_to_target_minutes":round(mean(target_times),2) if target_times else None,
            "confidence_breakdown":confidence,
            "exit_variant_analysis":_merge_odr_exit_variant_summaries(per),
            "slippage_bps_per_side":5.0,"fee_bps_per_side":0.0,
            "trades":trades,"per_symbol":per,
            "methodology":parts[0].get("methodology",{}),
            "execution_mode":"READ_ONLY","orders_submitted":0,
            "engine_commit":"35a6b801e33d28ad45be469db7c5c2155c8eecba",
            "matched_period_end_et":"2026-12-10T16:00:00-05:00"}
        summaries[feed]=result

    Path("artifacts/final").mkdir(parents=True,exist_ok=True)
    Path("artifacts/final/odr_iex_sip_comparison.json").write_text(json.dumps(summaries,indent=2,default=str))
    fields=["feed","success","symbols_requested","symbols_backtested","coverage_errors","total_trades",
      "resolved_trades","target_hits","stop_hits","expired","win_rate_pct","average_return_pct",
      "expectancy_pct_per_trade","average_mfe_pct","average_mae_pct","average_time_to_target_minutes"]
    with open("artifacts/final/odr_feed_summary.csv","w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for feed,result in summaries.items():
            row={k:result.get(k) for k in fields}
            row["coverage_errors"]=len(result["coverage_errors"])
            w.writerow(row)
    per_rows=[]
    symbols=["AAPL","MSFT","NVDA","AMZN","GOOGL","META","AVGO","TSLA","COST","NFLX",
      "AMD","ADBE","PEP","CSCO","QCOM","INTC","AMGN","TXN","INTU","HON","AMAT",
      "BKNG","SBUX","GILD","ISRG","MU","LRCX","ADI","PANW","VRTX"]
    for feed,result in summaries.items():
        completed={x["symbol"]:x for x in result["per_symbol"]}
        errors={str(x.get("symbol")):x for x in result["coverage_errors"]}
        for symbol in symbols:
            item=completed.get(symbol)
            if item:
                trades=item.get("trades",[])
                wins=sum(t.get("status")=="TARGET_HIT" for t in trades)
                stops=sum(t.get("status")=="STOP_HIT" for t in trades)
                resolved=wins+stops
                per_rows.append({"feed":feed,"symbol":symbol,"coverage_complete":True,
                  "bars":item.get("bars"),"sessions":item.get("sessions"),"trades":len(trades),
                  "targets":wins,"stops":stops,"expired":sum(t.get("status")=="EXPIRED" for t in trades),
                  "win_rate_pct":round(wins/resolved*100,3) if resolved else None,
                  "expectancy_resolved_pct":round(mean(float(t.get("return_pct",0)) for t in trades if t.get("status") in ("TARGET_HIT","STOP_HIT")),5) if resolved else None,
                  "coverage_error":None})
            else:
                err=errors.get(symbol,{})
                per_rows.append({"feed":feed,"symbol":symbol,"coverage_complete":False,
                  "bars":err.get("bars"),"sessions":err.get("sessions_found"),"trades":0,
                  "targets":0,"stops":0,"expired":0,"win_rate_pct":None,
                  "expectancy_resolved_pct":None,"coverage_error":err.get("error") or "Coverage threshold not met"})
    with open("artifacts/final/odr_per_symbol.csv","w",newline="") as f:
        cols=["feed","symbol","coverage_complete","bars","sessions","trades","targets","stops","expired","win_rate_pct","expectancy_resolved_pct","coverage_error"]
        w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(per_rows)
    for feed,result in summaries.items():
        print(json.dumps({"feed":feed,"symbols_backtested":result["symbols_backtested"],
          "coverage_errors":len(result["coverage_errors"]),"trades":result["total_trades"],
          "targets":result["target_hits"],"stops":result["stop_hits"],"expired":result["expired"],
          "win_rate_pct":result["win_rate_pct"],"expectancy_pct_per_trade":result["expectancy_pct_per_trade"]},indent=2))
    if any(not summaries[f]["per_symbol"] for f in summaries):
        raise RuntimeError("No per-symbol results for one feed")

if __name__=="__main__": main()
