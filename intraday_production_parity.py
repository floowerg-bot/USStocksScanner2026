"""Optimized READ_ONLY production-parity replay.

The production analyzer remains the source of truth. Full-history indicators
are computed once, then exact precomputed values are passed in bounded windows:
25 bars for each timeframe and the full current-session 5m VWAP window.
The replay-only wrapper prevents redundant indicator recomputation; no scoring
or signal rules are reimplemented here.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import time
from pathlib import Path
from datetime import datetime, timezone

import pandas as pd

import intraday_backtest as bt
import intraday_signals as live
import intraday_engine as engine
from intraday_risk import calculate_trade_levels

NY = "America/New_York"
INDICATOR_COLUMNS = ("EMA9", "EMA20", "RSI", "ATR", "AVG_VOLUME", "VOLUME_RATIO")
WINDOW_BARS = 25

# Replay-process-only optimization. The live module's original function is
# retained for the one-time full-history calculation. Calls made by the live
# analyzer then reuse those exact columns instead of recalculating them.
_ORIGINAL_ADD_INDICATORS = live._add_indicators
_ORIGINAL_SESSION_VWAP = live.calculate_session_vwap


def _reuse_precomputed_session_vwap(session_bars: pd.DataFrame):
    if (
        isinstance(session_bars, pd.DataFrame)
        and not session_bars.empty
        and "SESSION_VWAP" in session_bars.columns
    ):
        value = pd.to_numeric(session_bars["SESSION_VWAP"], errors="coerce").iloc[-1]
        return float(value) if pd.notna(value) else None
    return _ORIGINAL_SESSION_VWAP(session_bars)


def _reuse_precomputed_indicators(frame: pd.DataFrame) -> pd.DataFrame:
    if all(column in frame.columns for column in INDICATOR_COLUMNS):
        return frame.copy()
    return _ORIGINAL_ADD_INDICATORS(frame)


def _closed_resample(raw: pd.DataFrame, minutes: int, asof_close: pd.Timestamp) -> pd.DataFrame:
    """Return only resampled candles whose scheduled bucket end is <= asof."""
    if raw.empty:
        return raw.copy()
    bars = bt._resample_session(raw, minutes)
    if bars.empty:
        return bars
    ends = bars.index + pd.Timedelta(minutes=minutes)
    return bars.loc[ends <= asof_close].copy()


def _prepare_symbol_frames(raw: pd.DataFrame):
    bars = bt._regular_session_only(raw)
    if len(bars) < 100:
        return bars, bars.copy(), bars.copy()
    one = _ORIGINAL_ADD_INDICATORS(bars)
    five = _ORIGINAL_ADD_INDICATORS(bt._resample_session(bars, 5))
    # Exact cumulative session VWAP, calculated once per 5m candle.
    # The production formula is typical-price*volume / cumulative volume.
    session_keys = pd.Series(five.index.tz_convert(NY).date, index=five.index)
    typical_price = (five["High"] + five["Low"] + five["Close"]) / 3
    cumulative_value = (typical_price * five["Volume"]).groupby(session_keys).cumsum()
    cumulative_volume = five["Volume"].groupby(session_keys).cumsum()
    five["SESSION_VWAP"] = cumulative_value / cumulative_volume.replace(0, float("nan"))
    fifteen = _ORIGINAL_ADD_INDICATORS(bt._resample_session(bars, 15))
    return one, five, fifteen


def replay_symbol(
    raw: pd.DataFrame,
    symbol: str,
    *,
    allow_prior_session_15m: bool = False,
    stats: dict | None = None,
) -> list[dict]:
    one_all, five_all, fifteen_all = _prepare_symbol_frames(raw)
    if len(one_all) < 100 or five_all.empty or fifteen_all.empty:
        if stats is not None:
            stats.update({"evaluations": 0, "candidate_count": 0, "signal_candidates": 0, "level_rejected_count": 0, "level_rejections": []})
        return []

    # Install the reuse wrapper only inside this research process. Production
    # calls without precomputed columns continue through the original function.
    live._add_indicators = _reuse_precomputed_indicators
    live.calculate_session_vwap = _reuse_precomputed_session_vwap

    events: list[dict] = []
    level_rejections: list[dict] = []
    signal_candidates = 0
    last_key = None
    evaluations = 0
    started = time.perf_counter()
    five_ends = five_all.index + pd.Timedelta(minutes=5)
    fifteen_ends = fifteen_all.index + pd.Timedelta(minutes=15)
    # Pre-index session ranges once; do not rescan every historical 5m date
    # at each evaluation (that would reintroduce quadratic work).
    five_session_bounds = {}
    target_candidate_cache: dict[int, list[float]] = {}
    for position, session_day in enumerate(five_all.index.tz_convert(NY).date):
        if session_day not in five_session_bounds:
            five_session_bounds[session_day] = [position, position + 1]
        else:
            five_session_bounds[session_day][1] = position + 1

    # Iterate over the already prepared 1m index; only bounded tails are copied.
    for pos in range(99, len(one_all) - 1):
        asof_close = one_all.index[pos] + pd.Timedelta(minutes=1)
        if asof_close.tz_convert(NY).minute % 5 != 0:
            continue

        five_pos = five_ends.searchsorted(asof_close, side="right") - 1
        fifteen_pos = fifteen_ends.searchsorted(asof_close, side="right") - 1
        if five_pos < 0 or fifteen_pos < 0:
            continue

        session_date = asof_close.tz_convert(NY).date()
        five_closed = five_all.iloc[:five_pos + 1]
        fifteen_closed = fifteen_all.iloc[:fifteen_pos + 1]
        session_bounds = five_session_bounds.get(session_date)
        if session_bounds is None:
            continue
        session_start, session_stop = session_bounds
        session_end = min(five_pos + 1, session_stop)
        if session_end <= session_start:
            continue
        session5 = five_all.iloc[session_start:session_end]

        key = (one_all.index[pos], five_closed.index[-1], fifteen_closed.index[-1])
        if key == last_key:
            continue
        last_key = key
        evaluations += 1

        # These windows preserve every value the production analyzer reads:
        # min 25-candle validation, last 20 completed 5m bars + current,
        # last two 1m/5m candles, and the latest 15m trend row. Indicators were
        # computed on the complete history first, so EMA/RSI/ATR are unchanged.
        one = one_all.iloc[max(0, pos - (WINDOW_BARS - 1)):pos + 1]
        five = five_closed.iloc[max(0, len(five_closed) - WINDOW_BARS):]
        fifteen = fifteen_closed.iloc[max(0, len(fifteen_closed) - WINDOW_BARS):]

        result = live.analyze_intraday_signal(
            bars_1m=one,
            bars_5m=five,
            bars_15m=fifteen,
            session_bars_5m=session5,
            allow_prior_session_15m=allow_prior_session_15m,
        )
        if not result.get("entry_ready"):
            if evaluations % 1000 == 0:
                elapsed = time.perf_counter() - started
                print(json.dumps({
                    "event": "replay_progress",
                    "symbol": symbol,
                    "evaluations": evaluations,
                    "candidates": len(events),
                    "elapsed_seconds": round(elapsed, 2),
                }), flush=True)
            continue

        if pos + 1 >= len(one_all):
            continue
        entry_time = one_all.index[pos + 1]
        if entry_time.tz_convert(NY).date() != one_all.index[pos].tz_convert(NY).date():
            continue

        signal_candidates += 1
        next_bar = one_all.iloc[pos + 1]
        fill_entry_raw = float(next_bar["Open"])
        signal_entry = float(result["entry_price"])
        atr = float(result["atr"])
        # Match production's analytical level path: confirmed 15m swing
        # resistance candidates + calculate_trade_levels(dynamic_target=True).
        if fifteen_pos not in target_candidate_cache:
            # Cache all positive confirmed 15m swing highs for this closed
            # 15m state; filter by the current analytical entry afterwards.
            target_candidate_cache[fifteen_pos] = engine._target_resistance_candidates(
                fifteen_closed, 0.000001
            )
        target_candidates = [
            value for value in target_candidate_cache[fifteen_pos]
            if value > signal_entry
        ]
        levels = calculate_trade_levels(
            direction="BUY",
            entry_price=signal_entry,
            atr=atr,
            support=result.get("support"),
            resistance=result.get("resistance"),
            risk_reward=2.0,
            target_candidates=target_candidates,
            dynamic_target=True,
            volume_ratio=result.get("volume_ratio"),
            trend_aligned=result.get("trend_aligned", False),
            breakout=result.get("breakout", False),
            rsi=result.get("rsi"),
        )
        if not isinstance(levels, dict) or not levels.get("valid", False):
            reason = levels.get("reason", "Invalid production trade levels") if isinstance(levels, dict) else "Invalid production trade levels response"
            level_rejections.append({
                "symbol": symbol,
                "signal_time": asof_close.isoformat(),
                "signal": result["signal"],
                "score": int(result["score"]),
                "reason": reason,
                "target_method": levels.get("target_method") if isinstance(levels, dict) else None,
            })
            continue
        events.append({
            "symbol": symbol,
            "signal_time": asof_close.isoformat(),
            "signal_bar_1m": one_all.index[pos].isoformat(),
            "signal_bar_5m": five_closed.index[-1].isoformat(),
            "signal": result["signal"],
            "score": int(result["score"]),
            "entry_time": entry_time.isoformat(),
            "signal_entry": float(levels["entry"]),
            "entry_price_raw": fill_entry_raw,
            "entry_price_slipped": fill_entry_raw * (1 + 5 / 10000),
            "stop_loss": float(levels["stop_loss"]),
            "target": float(levels["target"]),
            "target_method": levels.get("target_method"),
            "target_resistance": levels.get("target_resistance"),
            "risk_reward": float(levels["risk_reward"]),
            "risk_per_share": float(levels["risk_per_share"]),
            "reward_per_share": float(levels["reward_per_share"]),
            # Compatibility aliases for portfolio simulation.
            "entry": float(levels["entry"]),
            "stop_price": float(levels["stop_loss"]),
            "target_price": float(levels["target"]),
            "atr": atr,
            "rsi": result["rsi"],
            "volume_ratio": result["volume_ratio"],
            "vwap": result["vwap"],
            "resistance": result["resistance"],
            "near_resistance": result["near_resistance"],
            "entry_deviation_atr": result["entry_deviation_atr"],
            "signal_reasons": result.get("reasons", []),
            "model": "live_analyze_intraday_signal+production_calculate_trade_levels",
        })
        if evaluations % 1000 == 0:
            elapsed = time.perf_counter() - started
            print(json.dumps({
                "event": "replay_progress",
                "symbol": symbol,
                "evaluations": evaluations,
                "candidates": len(events),
                "elapsed_seconds": round(elapsed, 2),
            }), flush=True)

    if stats is not None:
        stats.update({
            "evaluations": evaluations,
            "candidate_count": len(events),
            "signal_candidates": signal_candidates,
            "level_rejected_count": len(level_rejections),
            "level_rejections": level_rejections,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        })
    return events




def _write_symbol_checkpoint(output_dir: str | Path, symbol: str, status: str, events: list[dict], stats: dict):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    safe_symbol = "".join(ch for ch in symbol if ch.isalnum() or ch in ("-", "_"))
    path = output / f"partial_{safe_symbol}.json"
    payload = {
        "symbol": symbol,
        "status": status,
        "events": events,
        "stats": stats,
        "saved_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _replay_cached_symbol(
    symbol: str,
    csv_path: str,
    meta_path: str,
    feed: str,
    allow_prior_session_15m: bool,
):
    csv_file = Path(csv_path)
    meta_file = Path(meta_path)
    if not csv_file.exists() or not meta_file.exists():
        return symbol, [], {"status": "CACHE_MISSING", "evaluations": 0, "candidate_count": 0}, "CACHE_MISSING"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    if meta.get("symbol") != symbol or meta.get("feed") != feed:
        return symbol, [], {"status": "CACHE_METADATA_MISMATCH", "evaluations": 0, "candidate_count": 0}, "CACHE_METADATA_MISMATCH"
    frame = pd.read_csv(csv_file, index_col=0, parse_dates=True)
    frame.index = pd.to_datetime(frame.index, utc=True)
    if len(frame) < 100:
        return symbol, [], {"status": "NO_DATA", "evaluations": 0, "candidate_count": 0}, "NO_DATA"
    stats: dict = {}
    events = replay_symbol(
        frame,
        symbol,
        allow_prior_session_15m=allow_prior_session_15m,
        stats=stats,
    )
    return symbol, events, stats, "COMPLETE"


def main() -> int:
    parser = argparse.ArgumentParser(description="Optimized production-parity Intraday replay")
    parser.add_argument("--feed", default="iex")
    parser.add_argument("--symbols", default=",".join(bt.DEFAULT_SYMBOLS))
    parser.add_argument("--cache-dir", default=".intraday_backtest_cache")
    parser.add_argument("--output-dir", default="intraday_production_parity_output")
    parser.add_argument("--allow-prior-session-15m", action="store_true")
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    if args.workers < 1 or args.workers > 4:
        parser.error("--workers must be between 1 and 4")
    symbols = list(dict.fromkeys(bt._valid_symbol(s) for s in args.symbols.split(",") if s.strip()))
    root = Path(args.cache_dir)
    all_events: list[dict] = []
    coverage: dict[str, int] = {}
    per_symbol: dict[str, dict] = {}
    all_level_rejections: list[dict] = []
    run_started = time.perf_counter()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    print(json.dumps({
        "event": "replay_started",
        "symbols_total": len(symbols),
        "feed": args.feed.upper(),
        "indicator_strategy": "full_history_once_then_bounded_windows",
        "window_bars": WINDOW_BARS,
        "workers": args.workers,
    }), flush=True)


    futures = {}
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for symbol in symbols:
            csv_path = root / f"{symbol}_{args.feed.lower()}_1m.csv"
            meta_path = root / f"{symbol}_{args.feed.lower()}_1m.json"
            future = pool.submit(
                _replay_cached_symbol,
                symbol,
                str(csv_path),
                str(meta_path),
                args.feed.lower(),
                args.allow_prior_session_15m,
            )
            futures[future] = symbol

        completed = 0
        for future in as_completed(futures):
            symbol = futures[future]
            try:
                result_symbol, events, stats, status = future.result()
                coverage[result_symbol] = len(events)
                all_events.extend(events)
                all_level_rejections.extend(stats.get("level_rejections", []))
                per_symbol[result_symbol] = {
                    "status": status,
                    **{k: v for k, v in stats.items() if k != "level_rejections"},
                }
                _write_symbol_checkpoint(
                    output_dir, result_symbol, status, events,
                    {k: v for k, v in stats.items() if k != "level_rejections"},
                )
            except Exception as exc:
                per_symbol[symbol] = {"status": "ERROR", "error": str(exc)}
                coverage[symbol] = 0
                _write_symbol_checkpoint(output_dir, symbol, "ERROR", [], {"error": str(exc)})
            completed += 1
            elapsed = time.perf_counter() - run_started
            avg = elapsed / completed
            print(json.dumps({
                "event": "symbol_complete",
                "symbol": symbol,
                "completed": completed,
                "total": len(symbols),
                "remaining": len(symbols) - completed,
                "elapsed_seconds": round(elapsed, 2),
                "estimated_remaining_seconds": round(avg * (len(symbols) - completed), 1),
                "candidate_count": coverage.get(symbol, 0),
                "status": per_symbol[symbol].get("status"),
            }), flush=True)

    all_events.sort(key=lambda row: (row["entry_time"], row["symbol"]))
    report = {
        "mode": "READ_ONLY_PRODUCTION_PARITY_SIGNAL_REPLAY",
        "algorithm_version": "optimized_precompute_bounded_windows_production_levels_v3_parallel",
        "feed": args.feed.upper(),
        "symbols_requested": len(symbols),
        "workers": args.workers,
        "symbols_failed": [s for s, v in per_symbol.items() if v.get("status") != "COMPLETE"],
        "symbols_with_entry_ready_signals": sum(v.get("signal_candidates", 0) > 0 for v in per_symbol.values()),
        "symbols_with_valid_production_levels": sum(v > 0 for v in coverage.values()),
        "candidate_count": sum(v.get("signal_candidates", 0) for v in per_symbol.values()),
        "level_valid_count": len(all_events),
        "level_rejected_count": len(all_level_rejections),
        "level_rejection_reasons": {
            reason: sum(x["reason"] == reason for x in all_level_rejections)
            for reason in sorted({x["reason"] for x in all_level_rejections})
        },
        "target_method_counts": {
            method: sum(x["target_method"] == method for x in all_events)
            for method in sorted({x["target_method"] for x in all_events})
        },
        "coverage_by_symbol": coverage,
        "per_symbol": per_symbol,
        "total_evaluations": sum(x.get("evaluations", 0) for x in per_symbol.values()),
        "runtime_seconds": round(time.perf_counter() - run_started, 3),
        "first_entry": all_events[0]["entry_time"] if all_events else None,
        "last_entry": all_events[-1]["entry_time"] if all_events else None,
        "signal_counts": {
            label: sum(row["signal"] == label for row in all_events) + sum(x["signal"] == label for x in all_level_rejections)
            for label in ("BUY", "STRONG BUY")
        },
        "level_valid_signal_counts": {
            label: sum(row["signal"] == label for row in all_events)
            for label in ("BUY", "STRONG BUY")
        },
        "level_rejections": all_level_rejections,
        "limitations": [
            "The live analyze_intraday_signal function remains the scoring source; this replay precomputes EMA/RSI/ATR/volume and exact cumulative session VWAP once, then passes bounded tails with those exact values.",
            "Trade levels use the production intraday_risk.calculate_trade_levels(dynamic_target=True) and intraday_engine._target_resistance_candidates.",
            "Entry fill is assumed at the next 1-minute open with 5 bps adverse slippage; this can differ from the production analytical entry and is not a historical broker fill.",
            "IEX is a partial-market feed, not consolidated volume.",
            "Closed 5m/15m bucket end timestamps are enforced before analysis.",
        ],
        "events": all_events,
    }
    out = output_dir
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = out / f"production_parity_{stamp}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "events"}, indent=2), flush=True)
    print(f"Saved report: {path}", flush=True)
    if report["symbols_failed"]:
        raise RuntimeError(f"Production parity incomplete for symbols: {report['symbols_failed']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
