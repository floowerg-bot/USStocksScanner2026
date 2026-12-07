"""Read-only ODR indicator ablation research. Does not alter production signals or submit orders."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo
import math

import pandas as pd
import intraday_odr as odr

NY = ZoneInfo("America/New_York")
VARIANTS = ("baseline", "vwap_hold", "rsi_divergence", "relative_volume", "absorption", "combined")


def _session_key(ts):
    return ts.tz_convert(NY).date()


def _rsi_bullish_divergence(frame, lookback=40):
    """Two confirmed local lows: price lower low while RSI forms a higher low."""
    df = frame.tail(lookback).copy()
    if len(df) < 20:
        return False
    rsi = odr._rsi(df.Close)
    pivots = []
    for i in range(1, len(df) - 1):
        if (float(df.Low.iloc[i]) <= float(df.Low.iloc[i - 1])
                and float(df.Low.iloc[i]) < float(df.Low.iloc[i + 1])
                and pd.notna(rsi.iloc[i])):
            pivots.append((float(df.Low.iloc[i]), float(rsi.iloc[i])))
    if len(pivots) < 2:
        return False
    p0, p1 = pivots[-2], pivots[-1]
    return p1[0] < p0[0] and p1[1] > p0[1]


def _cumulative_volume_profiles(frame):
    """Map each prior session's cumulative RTH volume by minute slot (0..389)."""
    profiles = {}
    ny = frame.index.tz_convert(NY)
    work = frame.copy()
    work["_date"] = ny.date
    work["_slot"] = ny.hour * 60 + ny.minute - 570
    for day, group in work.groupby("_date", sort=True):
        group = group[(group["_slot"] >= 0) & (group["_slot"] < 390)]
        if group.empty:
            continue
        slots = group["_slot"].astype(int)
        profiles[day] = pd.Series(group.Volume.astype(float).cumsum().to_numpy(), index=slots).groupby(level=0).last()
    return profiles


def _relative_volume_ok(day, i, profiles, prior_dates, minimum=5, threshold=1.20):
    ts = day.index[i].tz_convert(NY)
    slot = ts.hour * 60 + ts.minute - 570
    if slot < 0 or slot >= 390:
        return False, None
    prior = []
    for d in prior_dates[-20:]:
        series = profiles.get(d)
        if series is not None and slot in series.index:
            prior.append(float(series.loc[slot]))
    if len(prior) < minimum:
        return False, None
    current = float(day.Volume.iloc[:i + 1].sum())
    median = float(pd.Series(prior).median())
    if median <= 0:
        return False, None
    ratio = current / median
    return ratio >= threshold, ratio


def _vwap_hold(day, i, bars=3):
    if i + 1 < bars:
        return False
    sample = day.iloc[:i + 1]
    typical = (sample.High + sample.Low + sample.Close) / 3.0
    cumulative_volume = float(sample.Volume.sum())
    if cumulative_volume <= 0:
        return False
    vwap = float((typical * sample.Volume).sum() / cumulative_volume)
    closes = sample.Close.tail(bars)
    return bool((closes > vwap).all())


def _metrics(trades):
    resolved = [x for x in trades if x["status"] in ("TARGET_HIT", "STOP_HIT")]
    wins = [x for x in resolved if x["status"] == "TARGET_HIT"]
    returns = [float(x["return_pct"]) for x in trades]
    resolved_returns = [float(x["return_pct"]) for x in resolved]
    gross_wins = sum(x for x in resolved_returns if x > 0)
    gross_losses = abs(sum(x for x in resolved_returns if x < 0))
    equity, peak, max_dd = 0.0, 0.0, 0.0
    for value in returns:
        equity += value
        peak = max(peak, equity)
        max_dd = min(max_dd, equity - peak)
    return {
        "trades": len(trades),
        "resolved": len(resolved),
        "targets": len(wins),
        "stops": sum(x["status"] == "STOP_HIT" for x in resolved),
        "expired": sum(x["status"] == "EXPIRED" for x in trades),
        "win_rate_pct": round(100 * len(wins) / len(resolved), 3) if resolved else None,
        "expectancy_resolved_pct": round(sum(resolved_returns) / len(resolved), 5) if resolved else None,
        "average_net_return_pct": round(sum(returns) / len(returns), 5) if returns else None,
        "profit_factor": round(gross_wins / gross_losses, 4) if gross_losses else None,
        "max_drawdown_pct": round(max_dd, 5),
    }


def backtest_indicator_ablation_symbol(symbol, frame):
    """Replay same ODR confirmations/exits; compare incremental filters without changing base rules."""
    df = odr._clean(frame, history=True)
    if df is None:
        return {"symbol": symbol, "coverage": "EMPTY", "variants": {}}
    cost_rate = (odr.SLIPPAGE_BPS + odr.FEE_BPS) / 10000.0
    ny = df.index.tz_convert(NY)
    work = df.copy()
    work["_session"] = ny.date
    profiles = _cumulative_volume_profiles(df)
    dates = sorted(profiles)
    results = {name: [] for name in VARIANTS}
    for session_date, day in work.groupby("_session", sort=True):
        day = day.drop(columns=["_session"])
        if len(day) < 20:
            continue
        prior_dates = [d for d in dates if d < session_date]
        selected = None
        for i in range(15, len(day) - 1, 5):
            candidate = odr.analyze_odr(day.iloc[:i + 1])
            if candidate.get("status") != "CONFIRMED":
                continue
            vwap_hold = _vwap_hold(day, i)
            divergence = _rsi_bullish_divergence(day.iloc[:i + 1])
            rvol_ok, rvol = _relative_volume_ok(day, i, profiles, prior_dates)
            absorption = bool(candidate.get("seller_absorption_estimate"))
            gates = {
                "vwap_hold": vwap_hold,
                "rsi_divergence": divergence,
                "relative_volume": rvol_ok,
                "absorption": absorption,
            }
            entry_raw = float(day.Open.iloc[i + 1])
            entry_fill = entry_raw * (1 + cost_rate)
            stop, target = float(candidate["stop_loss"]), float(candidate["target_price"])
            if not (stop < entry_fill < target):
                continue
            if (target - entry_fill) / (entry_fill - stop) < 1.5:
                continue
            selected = (i, i + 1, candidate, entry_fill, stop, target, gates, rvol)
            break
        if selected is None:
            continue
        signal_i, entry_i, candidate, entry_fill, stop, target, gates, rvol = selected
        variant_gates = {
            "baseline": True,
            "vwap_hold": gates["vwap_hold"],
            "rsi_divergence": gates["rsi_divergence"],
            "relative_volume": gates["relative_volume"],
            "absorption": gates["absorption"],
            "combined": all(gates.values()),
        }
        for variant, passed in variant_gates.items():
            if not passed:
                continue
            exit_result = odr._simulate_odr_exit(day, entry_i, entry_fill, stop, target, cost_rate)
            results[variant].append({
                "symbol": symbol,
                "session_date": str(session_date),
                "signal_at": day.index[signal_i].isoformat(),
                "entry_at": day.index[entry_i].isoformat(),
                **exit_result,
                "rvol": round(rvol, 4) if rvol is not None else None,
                "gates": gates,
            })
    return {
        "symbol": symbol,
        "coverage": "PROVIDED_FRAME",
        "variants": {name: {"metrics": _metrics(trades), "trades": trades}
                     for name, trades in results.items()},
    }


def run_odr_indicator_ablation(symbols, now=None, feed="sip", progress_callback=None):
    """Fetch six-month history and run read-only paired indicator variants; no DB writes."""
    selected_feed = odr._resolve_feed(feed)
    now = odr._ny(now)
    symbols = list(dict.fromkeys(str(s).strip().upper() for s in symbols if s))[:30]
    per_symbol, errors = [], []
    for index, symbol in enumerate(symbols, start=1):
        try:
            frame, coverage = odr.fetch_alpaca_1m_history(
                symbol, now=now, days=odr.HISTORY_DAYS, feed=selected_feed
            )
            if not coverage.get("coverage_complete"):
                errors.append({"symbol": symbol, "reason": "INCOMPLETE_COVERAGE", "coverage": coverage})
                continue
            result = backtest_indicator_ablation_symbol(symbol, frame)
            result["coverage"] = coverage
            per_symbol.append(result)
            if progress_callback:
                progress_callback({"completed": index, "total": len(symbols), "symbol": symbol,
                                   "status": "complete", "variants": list(VARIANTS)})
        except Exception as exc:
            errors.append({"symbol": symbol, "reason": str(exc)[:300]})
            if progress_callback:
                progress_callback({"completed": index, "total": len(symbols), "symbol": symbol,
                                   "status": "failed", "reason": str(exc)[:200]})
    merged = {}
    for variant in VARIANTS:
        trades = [t for item in per_symbol for t in item["variants"][variant]["trades"]]
        merged[variant] = _metrics(trades)
    return {
        "feed": selected_feed,
        "period_days": odr.HISTORY_DAYS,
        "symbols_requested": len(symbols),
        "symbols_completed": len(per_symbol),
        "coverage_errors": errors,
        "variants": merged,
        "per_symbol": per_symbol,
        "execution_mode": "READ_ONLY",
        "orders_submitted": 0,
        "methodology": {
            "entry": "Unchanged ODR confirmation; next 1-minute bar open",
            "exit": "Unchanged ODR structural stop and target; stop wins same-bar ambiguity",
            "incremental_filters": ["three closes above current-session VWAP", "bullish RSI divergence",
                                    "1.20x cumulative relative volume vs prior 20 sessions at same minute",
                                    "existing seller-absorption proxy"],
            "existing_features_not_re-added": ["ATR stop", "higher-low structure", "swing breakout",
                                                "VWAP reclaim", "RSI momentum"],
            "limitations": ["Relative-volume gate requires at least five prior sessions at the same minute",
                            "Seller absorption is a price/volume proxy, not direct hidden-liquidity data",
                            "Combined-filter sample size may be materially smaller",
                            "No strategy change is recommended from in-sample results alone"],
            "no_database_writes": True,
        },
    }
