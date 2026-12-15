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

def _pivot_levels(bars: pd.DataFrame, available_at: pd.Timestamp,
                   entry: float, bar_minutes: int, source: str,
                   lookback: int, sides: int = 2) -> list[dict]:
    """Return only overhead pivots whose right-side confirmation bars have closed."""
    if bars is None or bars.empty or "High" not in bars:
        return []
    closed = bars.loc[
        (bars.index + pd.Timedelta(minutes=bar_minutes)) <= available_at
    ]
    highs = pd.to_numeric(closed["High"], errors="coerce").dropna().tail(lookback)
    values = highs.tolist()
    found = []
    for i in range(sides, len(values) - sides):
        high = float(values[i])
        left = values[i-sides:i]
        right = values[i+1:i+sides+1]
        if high > entry and high >= max(left) and high > max(right):
            found.append({"price": round(high, 4), "source": source})
    return found


def _confirmed_levels(five: pd.DataFrame, fifteen: pd.DataFrame,
                      raw: pd.DataFrame, available_at: pd.Timestamp,
                      entry: float, atr: float) -> list[dict]:
    """Build point-in-time resistance from 5m/15m pivots and prior-session highs."""
    candidates = []
    candidates.extend(_pivot_levels(
        five, available_at, entry, 5, "CONFIRMED_5M_PIVOT", 240, 2
    ))
    candidates.extend(_pivot_levels(
        fifteen, available_at, entry, 15, "CONFIRMED_15M_PIVOT", 160, 2
    ))

    # A completed prior regular session high is known before today's open.
    if raw is not None and not raw.empty:
        local = raw.copy()
        local.index = local.index.tz_convert(NY)
        signal_day = available_at.tz_convert(NY).date()
        prior = local.loc[[d < signal_day for d in local.index.date]]
        if not prior.empty:
            daily_highs = prior.groupby(prior.index.date)["High"].max().tail(5)
            for day, high in daily_highs.items():
                level = float(high)
                if math.isfinite(level) and level > entry:
                    candidates.append({
                        "price": round(level, 4),
                        "source": "PRIOR_SESSION_HIGH",
                        "session": str(day),
                    })

    # Collapse near-identical levels; prefer prior-session and then 15m levels.
    priority = {
        "PRIOR_SESSION_HIGH": 0,
        "CONFIRMED_15M_PIVOT": 1,
        "CONFIRMED_5M_PIVOT": 2,
    }
    candidates.sort(key=lambda x: (
        x["price"], priority.get(x["source"], 9)
    ))
    tolerance = max(float(atr) * 0.08, float(entry) * 0.0005)
    clustered = []
    for candidate in candidates:
        if clustered and abs(candidate["price"] - clustered[-1]["price"]) <= tolerance:
            if priority[candidate["source"]] < priority[clustered[-1]["source"]]:
                clustered[-1] = candidate
        else:
            clustered.append(candidate)
    return sorted(clustered, key=lambda x: x["price"])


def _target(entry: float, stop: float, atr: float,
            levels: list[dict]) -> tuple[float | None, str, dict | None]:
    """Select the nearest real overhead level; never fabricate an ATR target."""
    rounded_entry = round(entry, 4)
    risk = rounded_entry - round(stop, 4)
    if risk <= 0:
        return None, "INVALID_STOP", None
    if not levels:
        return None, "REJECTED_NO_CONFIRMED_RESISTANCE", None

    nearest = levels[0]
    resistance = float(nearest["price"])
    buffer = max(float(atr) * 0.10, rounded_entry * 0.0008)
    target = math.floor((resistance - buffer) * 10000 + 1e-9) / 10000
    reward = target - rounded_entry
    rr = reward / risk
    if reward + 1e-9 < 2.0 * risk:
        return None, "REJECTED_NEAR_RESISTANCE", nearest
    if rr > 8.0:
        return None, "REJECTED_TARGET_TOO_FAR", nearest
    if target <= rounded_entry:
        return None, "REJECTED_INVALID_TARGET", nearest
    return target, nearest["source"], nearest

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
            five = bt._resample_session(frame, 5)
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
                available_at = signal_ts + pd.Timedelta(minutes=1)
                levels = _confirmed_levels(
                    five, fifteen, frame, available_at, entry, atr
                )
                dyn_target, method, selected_level = _target(
                    entry, stop, atr, levels
                )
                if dyn_target is None:
                    rejected.append({
                        **common, "method": method,
                        "nearest_resistance": selected_level,
                        "candidate_count": len(levels),
                    })
                    continue
                dynamic = _simulate(frame, ix, raw_entry, stop, dyn_target, slip)
                all_dynamic.append({
                    **common, "target": dyn_target, "method": method,
                    "target_resistance": selected_level["price"],
                    "target_source": selected_level["source"], **dynamic
                })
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
        "dynamic_rejected_total": len(rejected),
        "dynamic_rejection_reasons": {
            k: sum(x["method"] == k for x in rejected)
            for k in sorted({x["method"] for x in rejected})
        },
        "dynamic_target_methods": {k: sum(t["method"] == k for t in all_dynamic)
                                   for k in sorted({t["method"] for t in all_dynamic})},
        "target_policy": {
            "sources": ["confirmed 5m pivots", "confirmed 15m pivots", "completed prior-session highs"],
            "minimum_reward_risk": 2.0,
            "maximum_reward_risk": 8.0,
            "front_run_buffer": "max(0.10 x 5m ATR, 0.08% of entry)",
            "fallback_to_synthetic_ATR_target": False,
            "no_confirmed_resistance": "reject signal"
        },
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
