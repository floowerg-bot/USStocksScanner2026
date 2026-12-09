import json, os, sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "production-src"))
from intraday_odr import backtest_odr_symbol, SLIPPAGE_BPS, FEE_BPS

data_path = ROOT / "comparison-output" / "minute_ohlcv_iex_sip_outer.csv.gz"
if not data_path.exists():
    raise SystemExit(f"Missing paired OHLCV artifact: {data_path}")

symbols = [
    "AAPL","MSFT","NVDA","AMZN","GOOGL","META","AVGO","TSLA","COST","NFLX",
    "AMD","ADBE","PEP","CSCO","QCOM","INTC","AMGN","TXN","INTU","HON",
    "AMAT","BKNG","SBUX","GILD","ISRG","MU","LRCX","ADI","PANW","VRTX"
]
paired = pd.read_csv(data_path, compression="gzip", parse_dates=["timestamp"])
outputs = {}
all_symbol_rows = []
all_trade_rows = []

for feed in ("iex", "sip"):
    feed_trades = []
    for symbol in symbols:
        cols = ["timestamp"] + [f"{feed}_{c}" for c in ("open","high","low","close","volume")]
        frame = paired.loc[paired.symbol.eq(symbol), cols].dropna()
        frame = frame.rename(columns={
            f"{feed}_open":"Open", f"{feed}_high":"High", f"{feed}_low":"Low",
            f"{feed}_close":"Close", f"{feed}_volume":"Volume"
        }).set_index("timestamp").sort_index()
        result = backtest_odr_symbol(symbol, frame)
        trades = result.get("trades", [])
        feed_trades.extend(trades)
        resolved = [t for t in trades if t["status"] in ("TARGET_HIT","STOP_HIT")]
        targets = sum(t["status"] == "TARGET_HIT" for t in trades)
        stops = sum(t["status"] == "STOP_HIT" for t in trades)
        all_symbol_rows.append({
            "feed":feed, "symbol":symbol, "bars":result.get("bars",0),
            "sessions":result.get("sessions",0), "trades":len(trades),
            "targets":targets, "stops":stops,
            "expired":sum(t["status"] == "EXPIRED" for t in trades),
            "win_rate_pct":round(targets/len(resolved)*100,3) if resolved else None,
            "average_net_return_pct":round(sum(t["return_pct"] for t in trades)/len(trades),5) if trades else None,
            "expectancy_resolved_pct":round(sum(t["return_pct"] for t in resolved)/len(resolved),5) if resolved else None
        })
    resolved = [t for t in feed_trades if t["status"] in ("TARGET_HIT","STOP_HIT")]
    targets = sum(t["status"] == "TARGET_HIT" for t in feed_trades)
    stops = sum(t["status"] == "STOP_HIT" for t in feed_trades)
    outputs[feed] = {
        "symbols":len(symbols), "symbols_with_backtest":sum(1 for r in all_symbol_rows if r["feed"]==feed and r["sessions"]>0),
        "trades":len(feed_trades), "resolved":len(resolved), "targets":targets, "stops":stops,
        "expired":sum(t["status"] == "EXPIRED" for t in feed_trades),
        "win_rate_pct":round(targets/len(resolved)*100,3) if resolved else None,
        "average_net_return_pct":round(sum(t["return_pct"] for t in feed_trades)/len(feed_trades),5) if feed_trades else None,
        "expectancy_resolved_pct":round(sum(t["return_pct"] for t in resolved)/len(resolved),5) if resolved else None,
        "average_mfe_pct":round(sum(t["mfe_pct"] for t in feed_trades)/len(feed_trades),5) if feed_trades else None,
        "average_mae_pct":round(sum(t["mae_pct"] for t in feed_trades)/len(feed_trades),5) if feed_trades else None,
        "slippage_bps_per_side":SLIPPAGE_BPS, "fee_bps_per_side":FEE_BPS
    }
    all_trade_rows.extend([{**t,"feed":feed} for t in feed_trades])

out = ROOT / "comparison-output"
out.mkdir(exist_ok=True)
(out / "odr_iex_sip_backtest_summary.json").write_text(json.dumps(outputs, indent=2), encoding="utf-8")
pd.DataFrame(all_symbol_rows).to_csv(out / "odr_iex_sip_backtest_per_symbol.csv", index=False)
pd.DataFrame(all_trade_rows).to_csv(out / "odr_iex_sip_backtest_trades.csv", index=False)
print("ODR_30_SYMBOL_BACKTEST_SUMMARY=" + json.dumps(outputs, sort_keys=True))
print("ODR_SYMBOL_ROWS=" + str(len(all_symbol_rows)) + " ODR_TRADE_ROWS=" + str(len(all_trade_rows)))
