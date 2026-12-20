"""Production-parity READ_ONLY signal replay for Intraday.

Replays the live analyze_intraday_signal() implementation on point-in-time
closed 1m/5m/15m bars. It deliberately does not duplicate scoring logic.
This first stage audits signal parity and emits next-minute-open candidates;
portfolio/execution simulation is a separate stage.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

import pandas as pd

import intraday_backtest as bt
import intraday_signals as live

NY = "America/New_York"


def _closed_resample(raw: pd.DataFrame, minutes: int, asof_close: pd.Timestamp) -> pd.DataFrame:
    """Return only resampled candles whose scheduled bucket end is <= asof."""
    if raw.empty:
        return raw.copy()
    bars = bt._resample_session(raw, minutes)
    if bars.empty:
        return bars
    ends = bars.index + pd.Timedelta(minutes=minutes)
    return bars.loc[ends <= asof_close].copy()


def replay_symbol(raw: pd.DataFrame, symbol: str, *, allow_prior_session_15m: bool = False) -> list[dict]:
    bars = bt._regular_session_only(raw)
    if len(bars) < 100:
        return []
    five_all = bt._resample_session(bars, 5)
    fifteen_all = bt._resample_session(bars, 15)
    events: list[dict] = []
    last_key = None

    # Evaluate on every closed 1m candle. 5m/15m inputs are clipped by close
    # timestamp, so the current unfinished bucket can never leak into analysis.
    for pos in range(99, len(bars) - 1):
        one = bars.iloc[:pos + 1]
        asof_close = one.index[-1] + pd.Timedelta(minutes=1)
        # Live scanner cadence is based on completed 5-minute candles.
        if asof_close.tz_convert(NY).minute % 5 != 0:
            continue
        five = five_all.loc[(five_all.index + pd.Timedelta(minutes=5)) <= asof_close]
        fifteen = fifteen_all.loc[(fifteen_all.index + pd.Timedelta(minutes=15)) <= asof_close]
        if five.empty or fifteen.empty:
            continue
        session_date = asof_close.tz_convert(NY).date()
        session5 = five.loc[five.index.tz_convert(NY).date == session_date]
        if session5.empty:
            continue

        # Avoid multiple identical evaluations on the same 1m candle.
        key = (one.index[-1], five.index[-1], fifteen.index[-1])
        if key == last_key:
            continue
        last_key = key

        result = live.analyze_intraday_signal(
            bars_1m=one,
            bars_5m=five,
            bars_15m=fifteen,
            session_bars_5m=session5,
            allow_prior_session_15m=allow_prior_session_15m,
        )
        if not result.get("entry_ready"):
            continue

        next_bar = bars.iloc[pos + 1]
        entry_time = bars.index[pos + 1]
        if entry_time.date() != bars.index[pos].date():
            continue
        entry = float(next_bar.Open)
        atr = float(result["atr"])
        stop = entry - 1.5 * atr
        target = entry + 2.0 * (entry - stop)
        events.append({
            "symbol": symbol,
            "signal_time": asof_close.isoformat(),
            "signal_bar_1m": one.index[-1].isoformat(),
            "signal_bar_5m": five.index[-1].isoformat(),
            "signal": result["signal"],
            "score": int(result["score"]),
            "entry_time": entry_time.isoformat(),
            "entry_price_raw": entry,
            "entry_price_slipped": entry * (1 + 5 / 10000),
            "stop_price": stop,
            "target_price": target,
            "atr": atr,
            "rsi": result["rsi"],
            "volume_ratio": result["volume_ratio"],
            "vwap": result["vwap"],
            "resistance": result["resistance"],
            "near_resistance": result["near_resistance"],
            "entry_deviation_atr": result["entry_deviation_atr"],
            "signal_reasons": result.get("reasons", []),
            "model": "live_analyze_intraday_signal",
        })
    return events


def main() -> int:
    parser = argparse.ArgumentParser(description="Production-parity Intraday signal replay")
    parser.add_argument("--feed", default="iex")
    parser.add_argument("--symbols", default=",".join(bt.DEFAULT_SYMBOLS))
    parser.add_argument("--cache-dir", default=".intraday_backtest_cache")
    parser.add_argument("--output-dir", default="intraday_production_parity_output")
    parser.add_argument("--allow-prior-session-15m", action="store_true")
    args = parser.parse_args()
    symbols = list(dict.fromkeys(bt._valid_symbol(s) for s in args.symbols.split(",") if s.strip()))
    root = Path(args.cache_dir)
    all_events: list[dict] = []
    coverage: dict[str, int] = {}
    for symbol in symbols:
        csv_path = root / f"{symbol}_{args.feed.lower()}_1m.csv"
        meta_path = root / f"{symbol}_{args.feed.lower()}_1m.json"
        if not csv_path.exists() or not meta_path.exists():
            coverage[symbol] = 0
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("symbol") != symbol or meta.get("feed") != args.feed.lower():
            coverage[symbol] = 0
            continue
        frame = pd.read_csv(csv_path, index_col=0, parse_dates=True)
        frame.index = pd.to_datetime(frame.index, utc=True)
        events = replay_symbol(frame, symbol, allow_prior_session_15m=args.allow_prior_session_15m)
        coverage[symbol] = len(events)
        all_events.extend(events)

    all_events.sort(key=lambda row: (row["entry_time"], row["symbol"]))
    report = {
        "mode": "READ_ONLY_PRODUCTION_PARITY_SIGNAL_REPLAY",
        "feed": args.feed.upper(),
        "symbols_requested": len(symbols),
        "symbols_with_candidates": sum(v > 0 for v in coverage.values()),
        "candidate_count": len(all_events),
        "coverage_by_symbol": coverage,
        "first_entry": all_events[0]["entry_time"] if all_events else None,
        "last_entry": all_events[-1]["entry_time"] if all_events else None,
        "signal_counts": {
            label: sum(row["signal"] == label for row in all_events)
            for label in ("BUY", "STRONG BUY")
        },
        "limitations": [
            "This reuses the production signal function and therefore matches production scoring logic, but does not yet model the live scheduler polling cadence.",
            "Entries are next 1-minute bar opens; exits and portfolio constraints are not yet simulated in this stage.",
            "ATR 1.5x stop and 2R target are research execution assumptions, not a claim that all current production exits use these exact levels.",
            "IEX is a partial-market feed, not consolidated volume.",
            "Closed-bar timing is enforced by clipping 5m/15m buckets to their close timestamps.",
        ],
        "events": all_events,
    }
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = out / f"production_parity_{stamp}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "events"}, indent=2))
    print(f"Saved report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
