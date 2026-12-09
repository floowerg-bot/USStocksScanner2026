import json, sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "production-src"))
from intraday_odr import backtest_odr_symbol, SLIPPAGE_BPS, FEE_BPS

DATA = ROOT / "comparison-output" / "minute_ohlcv_iex_sip_outer.csv.gz"
SYMBOLS = [
    "AAPL","MSFT","NVDA","AMZN","GOOGL","META","AVGO","TSLA","COST","NFLX",
    "AMD","ADBE","PEP","CSCO","QCOM","INTC","AMGN","TXN","INTU","HON",
    "AMAT","BKNG","SBUX","GILD","ISRG","MU","LRCX","ADI","PANW","VRTX"
]
EARLY_CLOSE_DATE = date(2026, 11, 27)

def run_one(task):
    feed, symbol, frame = task
    result = backtest_odr_symbol(symbol, frame)
    trades = result.get("trades", [])
    resolved = [t for t in trades if t["status"] in ("TARGET_HIT", "STOP_HIT")]
    targets = sum(t["status"] == "TARGET_HIT" for t in trades)
    row = {
        "feed": feed, "symbol": symbol, "bars": result.get("bars", 0),
        "sessions": result.get("sessions", 0), "trades": len(trades),
        "targets": targets,
        "stops": sum(t["status"] == "STOP_HIT" for t in trades),
        "expired": sum(t["status"] == "EXPIRED" for t in trades),
        "win_rate_pct": round(targets / len(resolved) * 100, 3) if resolved else None,
        "average_net_return_pct": round(sum(t["return_pct"] for t in trades) / len(trades), 5) if trades else None,
        "expectancy_resolved_pct": round(sum(t["return_pct"] for t in resolved) / len(resolved), 5) if resolved else None,
    }
    return feed, symbol, row, trades

def main():
    if not DATA.exists():
        raise SystemExit(f"Missing paired OHLCV artifact: {DATA}")
    paired = pd.read_csv(DATA, compression="gzip", parse_dates=["timestamp"])
    tasks = []
    for feed in ("iex", "sip"):
        for symbol in SYMBOLS:
            cols = ["timestamp"] + [f"{feed}_{c}" for c in ("open","high","low","close","volume")]
            part = paired.loc[paired.symbol.eq(symbol), cols].dropna().copy()
            part = part.rename(columns={
                f"{feed}_open":"Open", f"{feed}_high":"High", f"{feed}_low":"Low",
                f"{feed}_close":"Close", f"{feed}_volume":"Volume"
            }).set_index("timestamp").sort_index()
            if part.index.tz is None:
                part.index = part.index.tz_localize("UTC")
            ny = part.index.tz_convert("America/New_York")
            # RTH only; 2026-11-27 was a 13:00 ET early close.
            keep = [(ts.time() >= time(9,30) and ts.time() < time(16,0)
                     and not (ts.date() == EARLY_CLOSE_DATE and ts.time() >= time(13,0)))
                    for ts in ny]
            part = part.loc[keep]
            tasks.append((feed, symbol, part))

    rows, trades_by_feed = [], {"iex": [], "sip": []}
    completed = 0
    with ProcessPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(run_one, task) for task in tasks]
        for future in as_completed(futures):
            feed, symbol, row, trades = future.result()
            rows.append(row)
            trades_by_feed[feed].extend([{**t, "feed": feed} for t in trades])
            completed += 1
            print(f"ODR_PROGRESS {completed}/60 feed={feed} symbol={symbol} bars={row['bars']} trades={row['trades']}", flush=True)

    summary = {}
    for feed in ("iex", "sip"):
        trades = trades_by_feed[feed]
        resolved = [t for t in trades if t["status"] in ("TARGET_HIT", "STOP_HIT")]
        targets = sum(t["status"] == "TARGET_HIT" for t in trades)
        summary[feed] = {
            "symbols_requested": 30,
            "symbols_backtested": sum(1 for r in rows if r["feed"] == feed and r["sessions"] > 0),
            "total_bars": sum(r["bars"] for r in rows if r["feed"] == feed),
            "total_trades": len(trades), "resolved_trades": len(resolved),
            "target_hits": targets,
            "stop_hits": sum(t["status"] == "STOP_HIT" for t in trades),
            "expired": sum(t["status"] == "EXPIRED" for t in trades),
            "win_rate_pct": round(targets / len(resolved) * 100, 3) if resolved else None,
            "average_net_return_pct": round(sum(t["return_pct"] for t in trades) / len(trades), 5) if trades else None,
            "expectancy_resolved_pct": round(sum(t["return_pct"] for t in resolved) / len(resolved), 5) if resolved else None,
            "average_mfe_pct": round(sum(t["mfe_pct"] for t in trades) / len(trades), 5) if trades else None,
            "average_mae_pct": round(sum(t["mae_pct"] for t in trades) / len(trades), 5) if trades else None,
            "slippage_bps_per_side": SLIPPAGE_BPS,
            "fee_bps_per_side": FEE_BPS,
        }
    out = ROOT / "comparison-output"
    (out / "odr_iex_sip_backtest_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    pd.DataFrame(rows).sort_values(["feed", "symbol"]).to_csv(out / "odr_iex_sip_backtest_per_symbol.csv", index=False)
    pd.DataFrame(trades_by_feed["iex"] + trades_by_feed["sip"]).to_csv(out / "odr_iex_sip_backtest_trades.csv", index=False)
    print("ODR_30_SYMBOL_BACKTEST_SUMMARY=" + json.dumps(summary, sort_keys=True), flush=True)
    print("ODR_SYMBOL_ROWS=" + str(len(rows)) + " ODR_TRADE_ROWS=" + str(sum(map(len, trades_by_feed.values()))), flush=True)

if __name__ == "__main__":
    main()
