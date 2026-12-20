"""READ_ONLY research backtest for Failed Breakout -> Retest -> Reclaim.

Consumes the exact six-month 1-minute IEX cache created by intraday_backtest.py.
No broker account/order endpoints are used. IEX volume-derived pressure is only
an approximation; it is not true bid/ask delta or proof of institutional flow.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import intraday_backtest as bt

NY = "America/New_York"


def _load_cached_frames(cache_dir: str, symbols: list[str], feed: str) -> dict[str, pd.DataFrame]:
    root = Path(cache_dir)
    frames: dict[str, pd.DataFrame] = {}
    for symbol in symbols:
        csv_path = root / f"{symbol}_{feed}_1m.csv"
        meta_path = root / f"{symbol}_{feed}_1m.json"
        if not csv_path.exists() or not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("symbol") != symbol or meta.get("feed") != feed:
            continue
        frame = pd.read_csv(csv_path, index_col=0, parse_dates=True)
        frame.index = pd.to_datetime(frame.index, utc=True)
        frame = bt._regular_session_only(frame)
        if not frame.empty:
            frames[symbol] = frame
    return frames


def _lower_wick_rejection(row: pd.Series, min_wick_fraction: float = 0.30) -> bool:
    high, low = float(row.High), float(row.Low)
    opn, close = float(row.Open), float(row.Close)
    span = high - low
    if not math.isfinite(span) or span <= 0:
        return False
    lower_wick = min(opn, close) - low
    close_location = (close - low) / span
    return lower_wick / span >= min_wick_fraction and close_location >= 0.50


def _positive_volume_pressure(frame: pd.DataFrame, end_idx: int, lookback: int = 3) -> bool:
    """Bar-direction x volume proxy; not consolidated order-flow delta."""
    start = max(1, end_idx - lookback + 1)
    part = frame.iloc[start:end_idx + 1]
    if len(part) < lookback:
        return False
    signed = np.sign(part.Close.to_numpy() - part.Open.to_numpy()) * part.Volume.to_numpy()
    total = float(part.Volume.sum())
    return total > 0 and float(signed.sum()) / total >= 0.20


def _breaker_zone(five: pd.DataFrame, breakout_idx: int, lookback: int = 6):
    """Last bearish 5m candle before breakout; used as an explicit proxy zone."""
    start = max(0, breakout_idx - lookback)
    prior = five.iloc[start:breakout_idx]
    bearish = prior[prior.Close < prior.Open]
    if bearish.empty:
        return None
    row = bearish.iloc[-1]
    return float(min(row.Open, row.Close)), float(max(row.Open, row.Close))


def _simulate_trade(
    five: pd.DataFrame,
    entry_idx: int,
    stop: float,
    target: float,
    slippage_bps: float = 5.0,
    max_hold_bars: int = 24,
) -> dict | None:
    if entry_idx >= len(five):
        return None
    entry_row = five.iloc[entry_idx]
    entry_day = five.index[entry_idx].tz_convert(NY).date()
    raw_entry = float(entry_row.Open)
    slip = slippage_bps / 10000.0
    entry = raw_entry * (1.0 + slip)
    risk = entry - stop
    if not all(math.isfinite(x) for x in (entry, stop, target, risk)) or risk <= 0:
        return None
    if target <= entry:
        return None

    last_idx = min(len(five) - 1, entry_idx + max_hold_bars - 1)
    exit_idx = entry_idx
    raw_exit = float(entry_row.Close)
    reason = "TIME_EXIT"
    for j in range(entry_idx, last_idx + 1):
        row = five.iloc[j]
        if five.index[j].tz_convert(NY).date() != entry_day:
            break
        lo, hi = float(row.Low), float(row.High)
        exit_idx = j
        # Conservative ambiguity handling: stop wins if both levels trade.
        if lo <= stop and hi >= target:
            raw_exit, reason = stop, "STOP_AND_TARGET_SAME_BAR_STOP_FIRST"
            break
        if lo <= stop:
            raw_exit, reason = stop, "STOP"
            break
        if hi >= target:
            raw_exit, reason = target, "TARGET_1_PRIOR_BREAKOUT_HIGH"
            break
        raw_exit = float(row.Close)

    exit_price = raw_exit * (1.0 - slip)
    pnl_per_share = exit_price - entry
    r_multiple = pnl_per_share / risk
    return {
        "entry_time": five.index[entry_idx].isoformat(),
        "exit_time": five.index[exit_idx].isoformat(),
        "entry_price": round(entry, 5),
        "exit_price": round(exit_price, 5),
        "stop_price": round(stop, 5),
        "target_1_breakout_high": round(target, 5),
        "risk_per_share": round(risk, 5),
        "pnl_per_share": round(pnl_per_share, 5),
        "r_multiple": round(r_multiple, 5),
        "exit_reason": reason,
        "holding_minutes": int((exit_idx - entry_idx + 1) * 5),
    }


def detect_failed_breakout_retests(
    raw: pd.DataFrame,
    symbol: str,
    *,
    require_breaker: bool = False,
    slippage_bps: float = 5.0,
    min_reward_risk: float = 1.50,
    max_fail_bars: int = 12,
    max_retest_bars: int = 12,
    same_session_only: bool = False,
    prepared_five: pd.DataFrame | None = None,
) -> list[dict]:
    """Detect prior-high breakout, failed acceptance, defended retest, reclaim.

    All levels and conditions use bars available at or before confirmation.
    Entry is at the next 5-minute bar open.
    """
    five = prepared_five.copy() if prepared_five is not None else bt._resample_session(bt._regular_session_only(raw), 5)
    if len(five) < 40:
        return []
    if "ATR" not in five.columns:
        five["ATR"] = bt._atr(five, 14)
    trades: list[dict] = []
    i = 20
    while i < len(five) - 1:
        atr = float(five.iloc[i].ATR) if pd.notna(five.iloc[i].ATR) else np.nan
        if not math.isfinite(atr) or atr <= 0:
            i += 1
            continue
        prior = five.iloc[i - 12:i]
        level = float(prior.High.max())
        row = five.iloc[i]
        if not (float(row.High) > level + 0.05 * atr and float(row.Close) > level):
            i += 1
            continue

        breakout_idx = i
        breakout_day = five.index[breakout_idx].tz_convert(NY).date()
        breakout_peak = float(row.High)
        breaker = _breaker_zone(five, breakout_idx)
        fail_idx = None
        phase_end = min(len(five) - 1, breakout_idx + max_fail_bars)
        if same_session_only:
            while phase_end > breakout_idx and five.index[phase_end].tz_convert(NY).date() != breakout_day:
                phase_end -= 1
        for j in range(breakout_idx + 1, phase_end + 1):
            if same_session_only and five.index[j].tz_convert(NY).date() != breakout_day:
                break
            breakout_peak = max(breakout_peak, float(five.iloc[j].High))
            current_atr = float(five.iloc[j].ATR) if pd.notna(five.iloc[j].ATR) else atr
            if float(five.iloc[j].Close) < level - 0.05 * current_atr:
                fail_idx = j
                break
        if fail_idx is None:
            i = phase_end + 1
            continue

        failure_day = five.index[fail_idx].tz_convert(NY).date()
        retest_end = min(len(five) - 2, fail_idx + max_retest_bars)
        if same_session_only:
            while retest_end > fail_idx and five.index[retest_end].tz_convert(NY).date() != failure_day:
                retest_end -= 1
        fired = False
        for j in range(fail_idx + 1, retest_end + 1):
            if same_session_only and five.index[j].tz_convert(NY).date() != failure_day:
                break
            current = five.iloc[j]
            current_atr = float(current.ATR) if pd.notna(current.ATR) else atr
            tol = 0.30 * current_atr
            recent_start = max(fail_idx + 1, j - 5)
            rejection_idxs = [
                k for k in range(recent_start, j + 1)
                if abs(float(five.iloc[k].Low) - level) <= tol
                and float(five.iloc[k].Close) >= level - 0.25 * current_atr
                and _lower_wick_rejection(five.iloc[k])
            ]
            if len(rejection_idxs) < 2:
                continue
            if not _positive_volume_pressure(five, j, lookback=3):
                continue
            if j < 2 or float(current.Close) <= float(five.iloc[j - 2:j].High.max()):
                continue

            support_low = min(float(five.iloc[k].Low) for k in rejection_idxs)
            stop = support_low - 0.15 * current_atr
            entry_est = float(five.iloc[j + 1].Open) * (1 + slippage_bps / 10000.0)
            target = breakout_peak
            risk = entry_est - stop
            reward = target - entry_est
            if risk <= 0 or reward <= 0 or reward / risk < min_reward_risk:
                continue
            breaker_confluence = bool(
                breaker is not None and breaker[0] <= level + tol and breaker[1] >= level - tol
            )
            if require_breaker and not breaker_confluence:
                continue

            trade = _simulate_trade(five, j + 1, stop, target, slippage_bps=slippage_bps)
            if trade is None:
                continue
            trade.update({
                "symbol": symbol,
                "prior_high": round(level, 5),
                "breakout_peak": round(breakout_peak, 5),
                "support_low": round(support_low, 5),
                "breakout_time": five.index[breakout_idx].isoformat(),
                "failed_breakout_time": five.index[fail_idx].isoformat(),
                "confirmation_time": five.index[j].isoformat(),
                "rejection_candles": len(rejection_idxs),
                "breaker_confluence": breaker_confluence,
                "volume_pressure_proxy": "positive_3bar_signed_volume",
                "target_method": "prior_breakout_peak_first_target",
            })
            trades.append(trade)
            i = j + 1
            fired = True
            break
        if not fired:
            i = retest_end + 1
    return trades


def summarize(trades: list[dict]) -> dict:
    if not trades:
        return {"trades": 0, "wins": 0, "losses": 0, "win_rate_pct": None,
                "profit_factor": None, "expectancy_r": None, "max_drawdown_r": None}
    rs = np.array([float(t["r_multiple"]) for t in trades], dtype=float)
    wins = rs[rs > 0]
    losses = rs[rs <= 0]
    gross_win, gross_loss = float(wins.sum()), abs(float(losses.sum()))
    equity = np.cumsum(rs)
    peaks = np.maximum.accumulate(np.r_[0.0, equity])
    dd = np.r_[0.0, equity] - peaks
    return {
        "trades": int(len(rs)),
        "wins": int((rs > 0).sum()),
        "losses": int((rs <= 0).sum()),
        "win_rate_pct": round(float((rs > 0).mean() * 100), 2),
        "profit_factor": round(gross_win / gross_loss, 3) if gross_loss else None,
        "expectancy_r": round(float(rs.mean()), 4),
        "average_r": round(float(rs.mean()), 4),
        "max_drawdown_r": round(float(dd.min()), 3),
        "total_r": round(float(rs.sum()), 3),
        "median_holding_minutes": round(float(np.median([t["holding_minutes"] for t in trades])), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Failed breakout retest READ_ONLY research backtest")
    parser.add_argument("--months", type=int, default=6)
    parser.add_argument("--feed", default="iex")
    parser.add_argument("--symbols", default=",".join(bt.DEFAULT_SYMBOLS))
    parser.add_argument("--cache-dir", default=".intraday_backtest_cache")
    parser.add_argument("--output-dir", default="intraday_failed_breakout_output")
    args = parser.parse_args()
    feed = args.feed.lower()
    symbols = list(dict.fromkeys(bt._valid_symbol(s) for s in args.symbols.split(",") if s.strip()))
    frames = _load_cached_frames(args.cache_dir, symbols, feed)
    if not frames:
        raise RuntimeError("No matching cached OHLCV data found; run intraday_backtest.py first.")

    base_trades, breaker_trades = [], []
    same_session_trades, same_session_breaker_trades = [], []
    symbol_started = time.perf_counter()
    per_symbol = {}
    for number, (symbol, frame) in enumerate(frames.items(), start=1):
        five = bt._resample_session(frame, 5)
        if not five.empty:
            five["ATR"] = bt._atr(five, 14)
        before = (len(base_trades), len(breaker_trades), len(same_session_trades), len(same_session_breaker_trades))
        base_trades.extend(detect_failed_breakout_retests(frame, symbol, require_breaker=False, prepared_five=five))
        breaker_trades.extend(detect_failed_breakout_retests(frame, symbol, require_breaker=True, prepared_five=five))
        same_session_trades.extend(detect_failed_breakout_retests(frame, symbol, require_breaker=False, same_session_only=True, prepared_five=five))
        same_session_breaker_trades.extend(detect_failed_breakout_retests(frame, symbol, require_breaker=True, same_session_only=True, prepared_five=five))
        elapsed = time.perf_counter() - symbol_started
        avg = elapsed / number
        per_symbol[symbol] = {
            "baseline_candidates": len(base_trades) - before[0],
            "breaker_candidates": len(breaker_trades) - before[1],
            "same_session_candidates": len(same_session_trades) - before[2],
            "same_session_breaker_candidates": len(same_session_breaker_trades) - before[3],
        }
        print(json.dumps({
            "event": "failed_breakout_symbol_complete",
            "symbol": symbol,
            "symbol_number": number,
            "symbols_total": len(frames),
            "symbols_remaining": len(frames) - number,
            "elapsed_seconds": round(elapsed, 2),
            "estimated_remaining_seconds": round(avg * (len(frames) - number), 1),
            **per_symbol[symbol],
        }), flush=True)

    base_trades.sort(key=lambda t: t["entry_time"])
    breaker_trades.sort(key=lambda t: t["entry_time"])
    same_session_trades.sort(key=lambda t: t["entry_time"])
    same_session_breaker_trades.sort(key=lambda t: t["entry_time"])
    report = {
        "strategy": "FAILED_BREAKOUT_RETEST_RECLAIM",
        "mode": "READ_ONLY_RESEARCH_ONLY",
        "feed": feed.upper(),
        "months_requested": int(args.months),
        "symbols_requested": len(symbols),
        "symbols_with_data": sorted(frames),
        "per_symbol": per_symbol,
        "first_bar": min(frame.index.min() for frame in frames.values()).isoformat(),
        "last_bar": max(frame.index.max() for frame in frames.values()).isoformat(),
        "baseline_filter": summarize(base_trades),
        "breaker_block_confluence_filter": summarize(breaker_trades),
        "same_session_only_filter": summarize(same_session_trades),
        "same_session_breaker_block_filter": summarize(same_session_breaker_trades),
        "cross_session_baseline_trades": sum(
            datetime.fromisoformat(t["breakout_time"]).date()
            != datetime.fromisoformat(t["failed_breakout_time"]).date()
            for t in base_trades
        ),
        "baseline_trades": base_trades,
        "breaker_block_trades": breaker_trades,
        "same_session_trades": same_session_trades,
        "same_session_breaker_trades": same_session_breaker_trades,
        "limitations": [
            "Alpaca IEX is a partial-market feed, not consolidated US-market volume.",
            "Signed-volume pressure is an OHLCV proxy, not true bid/ask delta or proof of institutional activity.",
            "Breaker Block is represented by the last bearish 5-minute candle before the breakout; this is a testable proxy, not discretionary chart annotation.",
            "This first pass uses the prior breakout peak as target 1; Fibonacci and measured-move targets require a separate paired-exit experiment.",
            "Per-trade R statistics are event-level and do not yet impose the production portfolio's concurrent-position/capital constraints.",
            "The same-session variant requires breakout, failure, retest, confirmation, and entry to remain within one New York trading session; the unrestricted variant may carry breakout context across sessions.",
        ],
        "assumptions": {
            "prior_high_lookback_5m_bars": 12,
            "breakout_buffer_atr": 0.05,
            "max_wait_for_failure_5m_bars": 12,
            "max_wait_for_retest_5m_bars": 12,
            "same_session_variant": "all setup stages constrained to the breakout NY session",
            "minimum_rejection_candles": 2,
            "lower_wick_fraction_of_range": 0.30,
            "signed_volume_proxy_lookback": 3,
            "minimum_signed_volume_ratio": 0.20,
            "minimum_reward_risk_to_prior_peak": 1.50,
            "entry": "next 5-minute bar open after confirmation close",
            "stop": "below lowest rejection-candle low minus 0.15 x 5m ATR",
            "exit_ambiguity": "stop first",
            "max_holding_bars": 24,
            "slippage_bps_each_side": 5.0,
        },
    }
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = out / f"failed_breakout_retest_{stamp}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if "trades" not in k}, indent=2))
    print(f"Saved report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
