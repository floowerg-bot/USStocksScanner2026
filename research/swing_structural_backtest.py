"""Walk-forward comparison of legacy fixed levels vs structural Swing plans.

This is a research-only, long-only OHLCV simulation. Signals are evaluated using
bars available through the signal close; exits use only the following six
completed sessions. It models next-session opening entries and conservative gap/stop handling; it does not include
AAOIFI screening or live trading.
"""
import argparse
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

from market_data import download_history
from swing_strategy import build_trade_plan

TICKERS = [
    "AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "AVGO", "TSLA",
    "COST", "NFLX", "AMD", "QCOM", "CSCO", "AMGN", "ADP", "HON",
    "IBM", "INTU", "TXN", "AMAT", "BKNG", "PEP", "TMUS", "ISRG",
    "ORCL", "WMT", "JPM", "V", "UNH", "CAT",
]
HORIZON = 6
ROUND_TRIP_COST = 0.001


def legacy_signal(frame):
    close = frame["Close"].astype(float)
    high = frame["High"].astype(float)
    low = frame["Low"].astype(float)
    volume = frame["Volume"].astype(float)
    if len(frame) < 60:
        return False
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    gain, loss = delta.clip(lower=0), -delta.clip(upper=0)
    ag = gain.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
    al = loss.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
    rsi = (100 - 100 / (1 + ag / al.replace(0, float("nan")))).fillna(100)
    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    sig = macd.ewm(span=9, adjust=False).mean()
    price, e20, e50 = float(close.iloc[-1]), float(ema20.iloc[-1]), float(ema50.iloc[-1])
    rv, mv, sv = float(rsi.iloc[-1]), float(macd.iloc[-1]), float(sig.iloc[-1])
    avg_volume = float(volume.iloc[-21:-1].mean())
    volume_ratio = float(volume.iloc[-1] / avg_volume) if avg_volume > 0 else 0.0
    resistance = float(high.iloc[-21:-1].max())
    distance_resistance = (resistance - price) / price
    distance_ema = (price - e20) / e20 if e20 else 0.0
    trend = price > e20 and e20 > e50
    mixed = price > e20 and price > e50
    bullish = mv > sv
    score = (
        (25 if trend else 15 if mixed else 0)
        + (20 if bullish else 0)
        + (15 if 50 <= rv <= 68 else 8 if 45 <= rv < 50 or 68 < rv <= 70 else 4 if 40 <= rv < 45 else 0)
        + (15 if volume_ratio >= 1.20 else 10 if volume_ratio >= 0.80 else 5 if volume_ratio >= 0.50 else 0)
        + (15 if price > resistance or (distance_resistance >= 0.03 and distance_ema <= 0.08)
           else 8 if distance_resistance >= 0.015 and distance_ema <= 0.12 else 0)
        + (10 if price > resistance and volume_ratio >= 1.20 else 5 if price > resistance else 0)
    )
    near_resistance = price <= resistance and distance_resistance < 0.015
    extended = distance_ema > 0.12
    return (
        score >= 75 and trend and bullish and 50 <= rv <= 68
        and volume_ratio >= 0.80 and not near_resistance and not extended
    )


def simulate_one(frame, signal_index, planned_entry, target, stop):
    """Enter next session at its open; reject gaps that invalidate the plan."""
    entry_index = signal_index + 1
    future = frame.iloc[entry_index:entry_index + HORIZON]
    if len(future) < HORIZON or "Open" not in frame.columns:
        return None
    entry = float(future["Open"].iloc[0])
    target, stop = float(target), float(stop)
    if not all(math.isfinite(x) and x > 0 for x in (entry, target, stop)):
        return None
    if entry >= target or entry <= stop or stop >= entry:
        return None
    risk = (entry - stop) / entry
    if risk <= 0:
        return None

    def result(status, exit_price):
        raw = (float(exit_price) / entry) - 1
        net = raw - ROUND_TRIP_COST
        return {"status": status, "entry_price": round(entry, 6),
                "exit_price": round(float(exit_price), 6),
                "return_pct": net * 100, "r_multiple": net / risk}

    for _, bar in future.iterrows():
        open_price = float(bar["Open"])
        high, low = float(bar["High"]), float(bar["Low"])
        if open_price <= stop:
            return result("STOP_GAP", open_price)
        if open_price >= target:
            return result("TARGET_GAP", open_price)
        target_hit, stop_hit = high >= target, low <= stop
        if stop_hit:  # conservative when daily OHLC cannot reveal event order
            return result("STOP", stop)
        if target_hit:
            return result("TARGET", target)
    return result("EXPIRED", float(future["Close"].iloc[-1]))

def summarize(trades):
    valid = [x for x in trades if x["return_pct"] is not None]
    wins = [x for x in valid if x["return_pct"] > 0]
    gains = sum(x["return_pct"] for x in valid if x["return_pct"] > 0)
    losses = abs(sum(x["return_pct"] for x in valid if x["return_pct"] < 0))
    return {
        "trades": len(trades),
        "target": sum(x["status"] in ("TARGET", "TARGET_GAP") for x in trades),
        "stop": sum(x["status"] in ("STOP", "STOP_GAP") for x in trades),
        "expired": sum(x["status"] == "EXPIRED" for x in trades),
        "ambiguous": sum(x["status"] == "AMBIGUOUS" for x in trades),
        "win_rate_pct": round(len(wins) / len(valid) * 100, 2) if valid else None,
        "avg_return_pct": round(sum(x["return_pct"] for x in valid) / len(valid), 3) if valid else None,
        "expectancy_r": round(sum(x["r_multiple"] for x in valid) / len(valid), 3) if valid else None,
        "profit_factor": round(gains / losses, 3) if losses else None,
    }


def evaluate(frame, structural, start_index=65):
    trades = []
    first = max(65, int(start_index))
    last = len(frame) - HORIZON
    for i in range(first, last):
        history = frame.iloc[:i + 1]
        if structural:
            plan = build_trade_plan(history)
            if not plan.get("entry_allowed"):
                continue
            planned_entry = float(plan["price"])
            target = float(plan["target_price"])
            stop = float(plan["stop_price"])
        else:
            if not legacy_signal(history):
                continue
            planned_entry = float(history["Close"].iloc[-1])
            target, stop = planned_entry * 1.10, planned_entry * 0.95
        outcome = simulate_one(frame, i, planned_entry, target, stop)
        if outcome:
            trades.append(outcome)
    return trades


def rejection_counts(frame):
    from collections import Counter
    counts = Counter()
    for i in range(65, len(frame) - HORIZON):
        plan = build_trade_plan(frame.iloc[:i + 1])
        if not plan.get("entry_allowed"):
            counts[str(plan.get("plan_reason") or "UNKNOWN")] += 1
    return dict(counts)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--period", default="2y")
    parser.add_argument("--output", default="swing-structural-backtest.json")
    args = parser.parse_args()

    results = {}
    loaded_symbols = 0
    all_legacy, all_structural = [], []
    all_legacy_holdout, all_structural_holdout = [], []
    for symbol in TICKERS:
        try:
            data = download_history(symbol, period=args.period, interval="1d", auto_adjust=True)
            if data is None or data.empty:
                results[symbol] = {"error": "NO_DATA"}
                continue
            if isinstance(data.columns, pd.MultiIndex):
                data.columns = [c[0] for c in data.columns]
            required = ["High", "Low", "Close", "Volume"]
            if not set(required).issubset(data.columns):
                results[symbol] = {"error": "MISSING_OHLCV"}
                continue
            data = data.dropna(subset=required).copy()
            if len(data) < 100:
                results[symbol] = {"error": "INSUFFICIENT_HISTORY", "bars": len(data)}
                continue
            loaded_symbols += 1
            split = int(len(data) * 0.70)
            legacy = evaluate(data, structural=False, start_index=65)
            structural = evaluate(data, structural=True, start_index=65)
            legacy_holdout = evaluate(data, structural=False, start_index=split)
            structural_holdout = evaluate(data, structural=True, start_index=split)
            all_legacy.extend(legacy)
            all_structural.extend(structural)
            all_legacy_holdout.extend(legacy_holdout)
            all_structural_holdout.extend(structural_holdout)
            results[symbol] = {
                "bars": len(data),
                "legacy_full": summarize(legacy),
                "structural_full": summarize(structural),
                "legacy_holdout": summarize(legacy_holdout),
                "structural_holdout": summarize(structural_holdout),
                "structural_rejections": rejection_counts(data),
            }
        except Exception as exc:
            results[symbol] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}

    if loaded_symbols < 24:
        raise RuntimeError(
            f"Insufficient universe coverage for a valid comparison: {loaded_symbols}/{len(TICKERS)}"
        )

    report = {
        "method": "signal_close_next_session_open_gap_aware_conservative_stop_first_6_sessions",
        "period": args.period,
        "symbols": len(TICKERS),
        "symbols_with_valid_history": loaded_symbols,
        "round_trip_cost_pct": ROUND_TRIP_COST * 100,
        "structural_holdout_only_last_30pct": True,
        "aggregate": {
            "legacy_full": summarize(all_legacy),
            "structural_full": summarize(all_structural),
            "legacy_holdout": summarize(all_legacy_holdout),
            "structural_holdout": summarize(all_structural_holdout),
        },
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
