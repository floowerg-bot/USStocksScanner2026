import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, time as dt_time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "production-src"))
from intraday_odr import backtest_odr_symbol, SLIPPAGE_BPS, FEE_BPS

OUT = ROOT / "comparison-output"
DATA = OUT / "minute_ohlcv_iex_sip_outer.csv.gz"
WORK = OUT / "odr_worker_frames"
SYMBOLS = [
    "AAPL","MSFT","NVDA","AMZN","GOOGL","META","AVGO","TSLA","COST","NFLX",
    "AMD","ADBE","PEP","CSCO","QCOM","INTC","AMGN","TXN","INTU","HON",
    "AMAT","BKNG","SBUX","GILD","ISRG","MU","LRCX","ADI","PANW","VRTX"
]
FEEDS = ("iex", "sip")
EARLY_CLOSE_DATE = date(2026, 11, 27)


def _write_json_atomic(path, value):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    temp.replace(path)


def _run_one(task):
    feed, symbol, frame_path = task
    started = time.monotonic()
    frame = pd.read_pickle(frame_path)

    def progress(event):
        if event.get("event") == "backtest_session_complete":
            n = int(event.get("completed_sessions", 0))
            total = int(event.get("total_sessions", 0))
            if n == 1 or n % 10 == 0 or n == total:
                print(
                    f"ODR_SESSION feed={feed} symbol={symbol} "
                    f"sessions={n}/{total} trades={event.get('trades_found', 0)}",
                    flush=True,
                )

    result = backtest_odr_symbol(symbol, frame, progress_callback=progress)
    trades = result.get("trades", [])
    resolved = [t for t in trades if t["status"] in ("TARGET_HIT", "STOP_HIT")]
    targets = sum(t["status"] == "TARGET_HIT" for t in trades)
    row = {
        "feed": feed, "symbol": symbol, "bars": int(result.get("bars", 0)),
        "sessions": int(result.get("sessions", 0)), "trades": len(trades),
        "targets": targets,
        "stops": sum(t["status"] == "STOP_HIT" for t in trades),
        "expired": sum(t["status"] == "EXPIRED" for t in trades),
        "win_rate_pct": round(targets / len(resolved) * 100, 3) if resolved else None,
        "average_net_return_pct": round(sum(t["return_pct"] for t in trades) / len(trades), 5) if trades else None,
        "expectancy_resolved_pct": round(sum(t["return_pct"] for t in resolved) / len(resolved), 5) if resolved else None,
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "error": None,
    }
    return feed, symbol, row, trades


def _persist_progress(rows, trades, errors, completed):
    _write_json_atomic(OUT / "odr_iex_sip_backtest_progress.json", {
        "completed_tasks": completed,
        "expected_tasks": len(SYMBOLS) * len(FEEDS),
        "completed_symbols": len(rows),
        "trade_rows": len(trades),
        "errors": errors,
        "updated_at_epoch": time.time(),
    })


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    if not DATA.exists():
        raise SystemExit(f"Missing paired OHLCV artifact: {DATA}")

    # Load the large paired file once. Split it to local per-symbol/feed pickle
    # files so worker processes receive only small paths, never large DataFrames.
    print("ODR_STAGE load_paired_data", flush=True)
    paired = pd.read_csv(DATA, compression="gzip", parse_dates=["timestamp"])
    required = {"symbol", "timestamp"}
    if not required.issubset(paired.columns):
        raise SystemExit(f"Paired artifact missing required columns: {sorted(required - set(paired.columns))}")

    tasks = []
    for feed in FEEDS:
        for symbol in SYMBOLS:
            cols = ["timestamp"] + [f"{feed}_{c}" for c in ("open", "high", "low", "close", "volume")]
            missing = [c for c in cols if c not in paired.columns]
            if missing:
                raise SystemExit(f"Paired artifact missing {feed}/{symbol} columns: {missing}")
            part = paired.loc[paired.symbol.eq(symbol), cols].dropna().copy()
            part = part.rename(columns={
                f"{feed}_open": "Open", f"{feed}_high": "High", f"{feed}_low": "Low",
                f"{feed}_close": "Close", f"{feed}_volume": "Volume",
            }).set_index("timestamp").sort_index()
            if part.index.tz is None:
                part.index = part.index.tz_localize("UTC")
            ny = part.index.tz_convert("America/New_York")
            keep = [
                ts.time() >= dt_time(9, 30)
                and ts.time() < dt_time(16, 0)
                and not (ts.date() == EARLY_CLOSE_DATE and ts.time() >= dt_time(13, 0))
                for ts in ny
            ]
            part = part.loc[keep]
            if part.empty:
                raise SystemExit(f"No RTH bars for {feed}/{symbol}; refusing incomplete replay")
            frame_path = WORK / f"{feed}_{symbol}.pkl"
            part.to_pickle(frame_path)
            tasks.append((feed, symbol, str(frame_path)))

    del paired
    if len(tasks) != len(SYMBOLS) * len(FEEDS):
        raise SystemExit(f"Expected 60 tasks, prepared {len(tasks)}")
    print(f"ODR_STAGE prepared_tasks={len(tasks)} workers=4", flush=True)

    rows, trades, errors = [], [], []
    # A bounded worker count avoids the memory spike and dataframe-pickling
    # overhead of sending 60 full frames to six processes at once.
    with ProcessPoolExecutor(max_workers=4) as pool:
        future_map = {pool.submit(_run_one, task): task[:2] for task in tasks}
        for future in as_completed(future_map):
            feed, symbol = future_map[future]
            try:
                got_feed, got_symbol, row, task_trades = future.result()
                if (got_feed, got_symbol) != (feed, symbol):
                    raise RuntimeError("Worker returned a mismatched feed/symbol identity")
                rows.append(row)
                trades.extend([{**t, "feed": feed} for t in task_trades])
                print(
                    f"ODR_TASK_COMPLETE {len(rows)}/60 feed={feed} symbol={symbol} "
                    f"sessions={row['sessions']} bars={row['bars']} trades={row['trades']} "
                    f"elapsed_s={row['elapsed_seconds']}",
                    flush=True,
                )
            except Exception as exc:
                error = {"feed": feed, "symbol": symbol, "error": repr(exc)[:1000]}
                errors.append(error)
                rows.append({
                    "feed": feed, "symbol": symbol, "bars": 0, "sessions": 0,
                    "trades": 0, "targets": 0, "stops": 0, "expired": 0,
                    "win_rate_pct": None, "average_net_return_pct": None,
                    "expectancy_resolved_pct": None, "elapsed_seconds": None,
                    "error": error["error"],
                })
                print(f"ODR_TASK_ERROR feed={feed} symbol={symbol} error={error['error']}", flush=True)

            # Checkpoint after every completed task, not only at the end.
            pd.DataFrame(rows).sort_values(["feed", "symbol"]).to_csv(
                OUT / "odr_iex_sip_backtest_per_symbol.csv", index=False
            )
            pd.DataFrame(trades).to_csv(OUT / "odr_iex_sip_backtest_trades.csv", index=False)
            _persist_progress(rows, trades, errors, len(rows))

    summary = {}
    for feed in FEEDS:
        feed_rows = [r for r in rows if r["feed"] == feed]
        feed_trades = [t for t in trades if t["feed"] == feed]
        resolved = [t for t in feed_trades if t["status"] in ("TARGET_HIT", "STOP_HIT")]
        targets = sum(t["status"] == "TARGET_HIT" for t in feed_trades)
        summary[feed] = {
            "symbols_requested": len(SYMBOLS),
            "symbols_backtested": sum(r["sessions"] > 0 and r["error"] is None for r in feed_rows),
            "total_bars": sum(r["bars"] for r in feed_rows),
            "total_sessions": sum(r["sessions"] for r in feed_rows),
            "total_trades": len(feed_trades), "resolved_trades": len(resolved),
            "target_hits": targets,
            "stop_hits": sum(t["status"] == "STOP_HIT" for t in feed_trades),
            "expired": sum(t["status"] == "EXPIRED" for t in feed_trades),
            "win_rate_pct": round(targets / len(resolved) * 100, 3) if resolved else None,
            "average_net_return_pct": round(sum(t["return_pct"] for t in feed_trades) / len(feed_trades), 5) if feed_trades else None,
            "expectancy_resolved_pct": round(sum(t["return_pct"] for t in resolved) / len(resolved), 5) if resolved else None,
            "average_mfe_pct": round(sum(t["mfe_pct"] for t in feed_trades) / len(feed_trades), 5) if feed_trades else None,
            "average_mae_pct": round(sum(t["mae_pct"] for t in feed_trades) / len(feed_trades), 5) if feed_trades else None,
            "slippage_bps_per_side": SLIPPAGE_BPS,
            "fee_bps_per_side": FEE_BPS,
            "errors": [e for e in errors if e["feed"] == feed],
        }

    result = {
        "status": "complete" if len(rows) == 60 and not errors else "partial",
        "expected_tasks": 60, "completed_tasks": len(rows), "errors": errors,
        "methodology": {
            "strategy_source": "unchanged intraday-production/intraday_odr.py",
            "scan_cadence": "Every five minutes; exact production backtest_odr_symbol implementation",
            "entry": "Next 1-minute bar open after confirmed signal",
            "costs": "Production-configured slippage and fees applied on both sides",
            "same_bar_stop_target": "STOP_HIT takes precedence",
            "session_calendar": "RTH 09:30-16:00 ET; 2026-11-27 early close at 13:00 ET",
            "data_handling": "Feed-specific non-null OHLCV; no cross-feed fill or interpolation",
            "execution_mode": "READ_ONLY; no orders submitted",
        },
        "feeds": summary,
    }
    _write_json_atomic(OUT / "odr_iex_sip_backtest_summary.json", result)
    print("ODR_30_SYMBOL_BACKTEST_SUMMARY=" + json.dumps(result, sort_keys=True), flush=True)
    if result["status"] != "complete":
        raise SystemExit(f"Replay incomplete: {len(rows)}/60 tasks, {len(errors)} errors")


if __name__ == "__main__":
    main()
