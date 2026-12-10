"""Isolated point-in-time comparison of legacy 2R vs structural targets.

Uses the exact same signal timestamps and next-minute-open entries for both
variants. Long-only, same ATR stop, stop-first intrabar ambiguity, 5 bps
slippage per side. This is a signal-level target study, not portfolio sizing.
"""
from __future__ import annotations
import json, math, os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import intraday_backtest as bt

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
SYMBOLS = bt.DEFAULT_SYMBOLS

def _confirmed_levels(fifteen: pd.DataFrame, available_at: pd.Timestamp,
                      entry: float, lookback: int = 160) -> list[float]:
    # 15m bars are timestamped at their start; only candles fully closed
    # by the signal's availability time may participate.
    closed = fifteen.loc[(fifteen.index + pd.Timedelta(minutes=15)) <= available_at]
    highs = pd.to_numeric(closed["High"], errors="coerce").dropna().tail(lookback).tolist()
    found = []
    for i in range(2, len(highs) - 2):
        h = float(highs[i])
        if h > entry and h >= max(highs[i-2:i]) and h > max(highs[i+1:i+3]):
            found.append(round(h, 4))
    return sorted(set(found))

def _target(entry: float, stop: float, atr: float, levels: list[float],
            row: pd.Series) -> tuple[float | None, str]:
    risk = round(entry, 4) - round(stop, 4)
    if risk <= 0:
        return None, "INVALID_STOP"
    nearest = levels[0] if levels else None
    if nearest is not None:
        buf = max(atr * 0.05, round(entry, 4) * 0.0005)
        target = nearest - buf
        reward = target - round(entry, 4)
        if reward + 1e-9 < 2.0 * risk:
            return None, "REJECTED_NEAR_RESISTANCE"
        if reward <= 10.0 * risk + 1e-9:
            return math.ceil(target * 10000 - 1e-9) / 10000, "STRUCTURAL_15M"
    rr = 2.0
    if bool(row.get("TREND_OK", False)): rr += 0.50
    vol = row.get("5M_VOLUME_RATIO")
    if pd.notna(vol):
        if float(vol) >= 1.50: rr += 0.50
        elif float(vol) >= 1.20: rr += 0.25
    if str(row.get("SETUP", "")) == "ORB": rr += 0.50
    rsi = row.get("5M_RSI")
    if pd.notna(rsi) and 55 <= float(rsi) <= 68: rr += 0.25
    rr = min(4.0, rr)
    raw = round(entry, 4) + risk * rr
    return math.ceil(raw * 10000 - 1e-9) / 10000, "ATR_MOMENTUM_PROJECTION"

def _simulate(frame: pd.DataFrame, entry_i: int, entry: float, stop: float,
              target: float, slip_bps: float) -> dict:
    entry_fill = entry * (1 + slip_bps / 10000)
    exit_raw, reason, exit_ts = None, "OPEN_AT_END", None
    entry_day = frame.index[entry_i].tz_convert(NY).date()
    for j in range(entry_i, len(frame)):
        ts, bar = frame.index[j], frame.iloc[j]
        if ts.tz_convert(NY).date() != entry_day:
            break
        op, hi, lo, cl = map(float, (bar.Open, bar.High, bar.Low, bar.Close))
        if op <= stop:
            exit_raw, reason, exit_ts = op, "STOP_GAP", ts; break
        if op >= target:
            exit_raw, reason, exit_ts = op, "TARGET_GAP", ts; break
        if lo <= stop and hi >= target:
            exit_raw, reason, exit_ts = stop, "STOP_AND_TARGET_SAME_BAR_STOP_FIRST", ts; break
        if lo <= stop:
            exit_raw, reason, exit_ts = stop, "STOP", ts; break
        if hi >= target:
            exit_raw, reason, exit_ts = target, "TARGET", ts; break
        # Close at the final available regular-session minute.
        if j == len(frame)-1 or frame.index[j+1].tz_convert(NY).date() != entry_day:
            exit_raw, reason, exit_ts = cl, "SESSION_CLOSE", ts; break
    if exit_raw is None:
        last = frame.iloc[-1]
        exit_raw, exit_ts = float(last.Close), frame.index[-1]
    exit_fill = exit_raw * (1 - slip_bps / 10000)
    net = exit_fill - entry_fill
    risk = entry_fill - stop
    return {"exit_reason": reason, "net_per_share": net,
            "r_multiple": net/risk if risk > 0 else 0.0,
            "win": net > 0, "exit_time": str(exit_ts)}

def _metrics(trades: list[dict]) -> dict:
    if not trades:
        return {"trades": 0, "wins": 0, "losses": 0, "win_rate_pct": 0.0,
                "avg_net_per_share": 0.0, "avg_R": 0.0, "total_net_per_share": 0.0}
    wins = sum(t["win"] for t in trades)
    return {"trades": len(trades), "wins": wins, "losses": len(trades)-wins,
            "win_rate_pct": round(100*wins/len(trades), 2),
            "avg_net_per_share": round(sum(t["net_per_share"] for t in trades)/len(trades), 5),
            "avg_R": round(sum(t["r_multiple"] for t in trades)/len(trades), 4),
            "total_net_per_share": round(sum(t["net_per_share"] for t in trades), 4),
            "exit_reasons": {k: sum(t["exit_reason"] == k for t in trades)
                             for k in sorted({t["exit_reason"] for t in trades})}}

def main():
    feed = os.getenv("ALPACA_DATA_FEED", "iex").lower()
    bt.DATA_FEED = feed
    months = int(os.getenv("BACKTEST_MONTHS", "6"))
    end = datetime.now(UTC)
    start = end - timedelta(days=round(30.4375 * months))
    cfg = bt.BacktestConfig(months=months, slippage_bps=5.0, commission_per_share=0.0)
    all_legacy, all_dynamic, rejected, coverage = [], [], [], []
    for symbol in SYMBOLS:
        try:
            raw = bt.load_symbol_data(symbol, start, end, cfg)
            if raw.empty:
                coverage.append({"symbol": symbol, "bars": 0, "status": "NO_DATA"}); continue
            frame = bt._regular_session_only(raw)
            signals = bt._build_signal_frame(frame, cfg)
            fifteen = bt._resample_session(frame, 15)
            if signals.empty:
                coverage.append({"symbol": symbol, "bars": len(frame), "status": "INSUFFICIENT_HISTORY"}); continue
            signal_rows = signals.loc[signals["SIGNAL"].ne("")]
            n_before = len(all_legacy)
            for signal_ts, row in signal_rows.iterrows():
                ix = frame.index.searchsorted(signal_ts, side="right")
                if ix >= len(frame): continue
                entry_ts = frame.index[ix]
                if entry_ts.tz_convert(NY).date() != signal_ts.tz_convert(NY).date(): continue
                raw_entry = float(frame.iloc[ix].Open)
                slip = 5.0
                entry = raw_entry * (1 + slip/10000)
                atr = float(row.get("SIGNAL_ATR", float("nan")))
                if not math.isfinite(atr) or atr <= 0: continue
                stop = round(entry - atr * 1.5, 4)
                risk = round(entry, 4) - stop
                if risk <= 0: continue
                legacy_target = math.ceil((round(entry,4) + risk*2.0)*10000 - 1e-9)/10000
                legacy = _simulate(frame, ix, raw_entry, stop, legacy_target, slip)
                common = {"symbol": symbol, "signal_time": str(signal_ts),
                          "entry_time": str(entry_ts), "entry": round(entry,4),
                          "stop": stop, "setup": str(row.get("SETUP","")),
                          "signal": str(row.get("SIGNAL",""))}
                all_legacy.append({**common, "target": legacy_target, **legacy})
                levels = _confirmed_levels(fifteen, signal_ts + pd.Timedelta(minutes=1), entry)
                dyn_target, method = _target(entry, stop, atr, levels, row)
                if dyn_target is None:
                    rejected.append({**common, "method": method,
                                     "nearest_resistance": levels[0] if levels else None})
                    continue
                dynamic = _simulate(frame, ix, raw_entry, stop, dyn_target, slip)
                all_dynamic.append({**common, "target": dyn_target,
                                    "method": method, **dynamic})
            coverage.append({"symbol": symbol, "bars": len(frame),
                             "signals": len(signal_rows), "legacy_trades": len(all_legacy)-n_before,
                             "status": "OK"})
        except Exception as exc:
            coverage.append({"symbol": symbol, "status": "ERROR", "error": str(exc)})
    out = {
        "study": "same_signals_same_entries_target_only_comparison",
        "period_start_utc": start.isoformat(), "period_end_utc": end.isoformat(),
        "feed": feed.upper(), "symbols_requested": len(SYMBOLS),
        "symbols_with_data": sum(x.get("status") == "OK" for x in coverage),
        "slippage_bps_each_side": 5.0, "commission_per_share": 0.0,
        "assumptions": ["1m OHLCV; 15m pivots require two closed bars to the right",
                        "same signal and next available 1m open for both variants",
                        "ATR 1.5 stop held constant; stop-first if both touched",
                        "same-session exit; independent signal-level trades",
                        "no portfolio concurrency or position sizing in this isolated study"],
        "legacy_fixed_2R": _metrics(all_legacy),
        "dynamic_structural": _metrics(all_dynamic),
        "dynamic_rejected_for_minimum_2R": len(rejected),
        "dynamic_target_methods": {k: sum(t["method"] == k for t in all_dynamic)
                                   for k in sorted({t["method"] for t in all_dynamic})},
        "coverage": coverage, "legacy_trades": all_legacy,
        "dynamic_trades": all_dynamic, "rejected_signals": rejected
    }
    Path("target_validation_report.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    pd.DataFrame(all_legacy).to_csv("target_validation_legacy.csv", index=False)
    pd.DataFrame(all_dynamic).to_csv("target_validation_dynamic.csv", index=False)
    print(json.dumps({k:v for k,v in out.items() if k not in
                      ("coverage","legacy_trades","dynamic_trades","rejected_signals")}, indent=2))
    print("Coverage:", json.dumps(coverage))
    if not all_legacy:
        raise SystemExit("No legacy trades generated; data or signal coverage insufficient.")
if __name__ == "__main__":
    main()
