"""Replay actual structural targets with conservative time-based exits.

Consumes the completed run-32 artifact, fetches only the accepted symbol/session
minute bars from SIP, and compares the original structural target/stop with
15/30/45-minute time caps. No database, Telegram, order, or Render calls.
"""
import argparse
import concurrent.futures
import json
import os
import sys
import threading
import time
from datetime import datetime, time as dt_time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import intraday_odr as odr
from intraday_odr import fetch_alpaca_bars

NY = ZoneInfo("America/New_York")
FEED = "sip"
SLIPPAGE_BPS = float(os.getenv("ODR_BACKTEST_SLIPPAGE_BPS", "5"))
FEE_BPS = float(os.getenv("ODR_BACKTEST_FEE_BPS", "0"))
COST_RATE = (SLIPPAGE_BPS + FEE_BPS) / 10000.0
MAX_WORKERS = max(1, min(6, int(os.getenv("ODR_RESEARCH_WORKERS", "4"))))
VARIANTS = {
    "structural_target_stop": None,
    "structural_time_exit_15m": 15,
    "structural_time_exit_30m": 30,
    "structural_time_exit_45m": 45,
}

_request_lock = threading.Lock()
_last_request_at = 0.0
_original_get = requests.get


def _rate_limited_get(*args, **kwargs):
    """Stay below the Alpaca Basic historical-data request budget."""
    global _last_request_at
    retryable = {429, 500, 502, 503, 504}
    for attempt in range(6):
        with _request_lock:
            wait = 0.36 - (time.monotonic() - _last_request_at)
            if wait > 0:
                time.sleep(wait)
            _last_request_at = time.monotonic()
        try:
            response = _original_get(*args, **kwargs)
            if response.status_code not in retryable or attempt == 5:
                return response
            retry_after = response.headers.get("Retry-After")
            try:
                delay = max(1.0, min(60.0, float(retry_after))) if retry_after else min(30.0, 2 ** attempt)
            except (TypeError, ValueError):
                delay = min(30.0, 2 ** attempt)
            response.close()
        except requests.RequestException:
            if attempt == 5:
                raise
            delay = min(30.0, 2 ** attempt)
        time.sleep(delay)
    raise RuntimeError("Unreachable retry state")


odr.requests.get = _rate_limited_get


def _session_bounds(session_date):
    day = pd.Timestamp(session_date).date()
    start = datetime.combine(day, dt_time(9, 30), tzinfo=NY)
    end = datetime.combine(day, dt_time(16, 0), tzinfo=NY)
    return pd.Timestamp(start).tz_convert("UTC"), pd.Timestamp(end).tz_convert("UTC")


def _fetch_session(symbol, session_date):
    start, end = _session_bounds(session_date)
    last_error = None
    for attempt in range(3):
        try:
            frame, diag = fetch_alpaca_bars(
                symbol, start, end, page_limit=10000, max_pages=2, feed=FEED
            )
            if frame.empty:
                raise RuntimeError(f"No SIP minute bars for {symbol} {session_date}")
            ny = frame.index.tz_convert(NY)
            frame = frame.loc[(ny.date == pd.Timestamp(session_date).date())]
            if frame.empty:
                raise RuntimeError(f"No regular-session bars for {symbol} {session_date}")
            return frame
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(2 ** (attempt + 1))
    raise RuntimeError(f"{symbol} {session_date}: {type(last_error).__name__}: {last_error}")


def simulate_structural_exit(trade, bars, max_bars=None):
    """Use the exact per-stock structural target and original invalidation stop."""
    entry = float(trade["entry"])
    target = float(trade["target"])
    stop = float(trade["stop"])
    entry_at = pd.Timestamp(trade["entry_at"])
    if entry_at.tzinfo is None:
        raise ValueError("entry_at must be timezone-aware")
    future = bars.loc[bars.index >= entry_at.tz_convert("UTC")]
    if future.empty:
        raise ValueError("No post-entry bars")

    status = "EXPIRED"
    raw_exit = float(future.Close.iloc[-1])
    bars_held = len(future)
    for index, bar in enumerate(future.itertuples(), start=1):
        # Conservative intrabar assumption: stop wins if stop and target touch
        # in the same 1-minute candle. A time cap is checked only after both.
        if float(bar.Low) <= stop:
            status, raw_exit, bars_held = "STOP_HIT", stop, index
            break
        if float(bar.High) >= target:
            status, raw_exit, bars_held = "TARGET_HIT", target, index
            break
        if max_bars is not None and index >= int(max_bars):
            status, raw_exit, bars_held = "TIME_EXIT", float(bar.Close), index
            break

    window = future.iloc[:bars_held]
    exit_fill = raw_exit * (1.0 - COST_RATE)
    net_return = (exit_fill / entry - 1.0) * 100.0
    mfe = (float(window.High.max()) / entry - 1.0) * 100.0
    mae = (float(window.Low.min()) / entry - 1.0) * 100.0
    return {
        "symbol": trade["symbol"],
        "session_date": str(trade["session_date"]),
        "variant": "structural_target_stop" if max_bars is None else f"structural_time_exit_{max_bars}m",
        "status": status,
        "entry": entry,
        "target": target,
        "stop": stop,
        "risk_reward": float(trade["risk_reward"]),
        "target_source": trade.get("target_source"),
        "target_distance_pct": round((target / entry - 1.0) * 100.0, 5),
        "stop_distance_pct": round((1.0 - stop / entry) * 100.0, 5),
        "return_pct": round(net_return, 5),
        "mfe_pct": round(mfe, 5),
        "mae_pct": round(mae, 5),
        "bars_held": int(bars_held),
    }


def _signature(trade):
    return {
        key: trade.get(key)
        for key in ("symbol", "session_date", "entry_at", "entry", "target", "stop", "risk_reward")
    }


def _checkpoint_path(root, trade):
    safe = "".join(c for c in str(trade["symbol"]) if c.isalnum() or c in "-_")
    return root / f"{safe}_{trade['session_date']}.json"


def _load_cached(root, trade):
    path = _checkpoint_path(root, trade)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("signature") == _signature(trade):
            rows = payload.get("rows")
            if isinstance(rows, list) and len(rows) == len(VARIANTS):
                return rows
    except (OSError, ValueError, TypeError):
        pass
    return None


def _save_cached(root, trade, rows):
    path = _checkpoint_path(root, trade)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"signature": _signature(trade), "rows": rows}), encoding="utf-8")
    os.replace(tmp, path)


def _load_accepted_trades(input_dir):
    input_dir = Path(input_dir)
    trades = []
    for path in sorted(input_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        result = payload.get("result", {})
        trades.extend(t for t in result.get("structural_trades", []) if t.get("accepted") is True)
    if not trades:
        raise RuntimeError(f"No accepted structural trades found in {input_dir}")
    keys = [(t["symbol"], str(t["session_date"])) for t in trades]
    if len(keys) != len(set(keys)):
        raise RuntimeError("Duplicate accepted symbol/session trades in source checkpoints")
    return trades


def _summarize(rows):
    if not rows:
        return {"trades": 0}
    returns = pd.Series([float(x["return_pct"]) for x in rows], dtype="float64")
    gains = float(returns[returns > 0].sum())
    losses = float(-returns[returns < 0].sum())
    counts = pd.Series([x["status"] for x in rows]).value_counts().to_dict()
    resolved = counts.get("TARGET_HIT", 0) + counts.get("STOP_HIT", 0)
    return {
        "trades": len(rows),
        "targets": counts.get("TARGET_HIT", 0),
        "stops": counts.get("STOP_HIT", 0),
        "time_exits": counts.get("TIME_EXIT", 0),
        "expired": counts.get("EXPIRED", 0),
        "positive_return_rate_pct": round(float((returns > 0).mean() * 100), 3),
        "resolved_target_win_rate_pct": round(counts.get("TARGET_HIT", 0) / resolved * 100, 3) if resolved else None,
        "average_net_return_pct": round(float(returns.mean()), 5),
        "median_net_return_pct": round(float(returns.median()), 5),
        "profit_factor": round(gains / losses, 4) if losses else None,
        "average_mfe_pct": round(sum(float(x["mfe_pct"]) for x in rows) / len(rows), 5),
        "average_mae_pct": round(sum(float(x["mae_pct"]) for x in rows) / len(rows), 5),
        "average_bars_held": round(sum(int(x["bars_held"]) for x in rows) / len(rows), 2),
    }


def run(input_dir="prior-research/checkpoints", output_dir="structural-exit-output"):
    input_dir, output_dir = Path(input_dir), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = output_dir / "checkpoints"
    cache_dir.mkdir(parents=True, exist_ok=True)

    trades = _load_accepted_trades(input_dir)
    cached_rows, pending = [], []
    for trade in trades:
        cached = _load_cached(cache_dir, trade)
        if cached is None:
            pending.append(trade)
        else:
            cached_rows.extend(cached)
    print(f"Accepted structural trades={len(trades)}; resumed={len(cached_rows)//len(VARIANTS)}; pending={len(pending)}", flush=True)

    errors = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_WORKERS, max(1, len(pending)))) as pool:
        futures = {pool.submit(_fetch_session, t["symbol"], t["session_date"]): t for t in pending}
        completed = 0
        for future in concurrent.futures.as_completed(futures):
            trade = futures[future]
            try:
                bars = future.result()
                rows = [
                    simulate_structural_exit(trade, bars, max_bars=max_bars)
                    for max_bars in VARIANTS.values()
                ]
                _save_cached(cache_dir, trade, rows)
                cached_rows.extend(rows)
            except Exception as exc:
                errors.append({"symbol": trade["symbol"], "session_date": str(trade["session_date"]), "error": str(exc)[:400]})
            completed += 1
            if completed % 50 == 0 or completed == len(pending):
                print(f"Replayed {completed}/{len(pending)} pending sessions; errors={len(errors)}", flush=True)

    rows_by_variant = {
        name: [row for row in cached_rows if row["variant"] == name]
        for name in VARIANTS
    }
    all_dates = [pd.Timestamp(t["session_date"]).date() for t in trades]
    split_cutoff = max(all_dates) - pd.Timedelta(days=60)
    summary = {
        "status": "complete" if not errors and len(cached_rows) == len(trades) * len(VARIANTS) else "incomplete",
        "source_accepted_trades": len(trades),
        "replayed_trades": len(cached_rows) // len(VARIANTS),
        "failed_sessions": len(errors),
        "feed": FEED,
        "slippage_bps_per_side": SLIPPAGE_BPS,
        "fee_bps_per_side": FEE_BPS,
        "target_method": "unchanged nearest confirmed 15-minute / previous-session resistance-zone price per stock",
        "stop_method": "unchanged original ODR structural invalidation stop",
        "same_bar_rule": "STOP_HIT takes precedence over TARGET_HIT; target/stop checked before time cap",
        "time_exit_bars": [15, 30, 45],
        "split_cutoff_session_date": str(split_cutoff),
        "variants": {},
        "errors": errors,
    }
    for name, variant_rows in rows_by_variant.items():
        summary["variants"][name] = {
            "all": _summarize(variant_rows),
            "in_sample": _summarize([x for x in variant_rows if pd.Timestamp(x["session_date"]).date() < split_cutoff]),
            "out_of_sample": _summarize([x for x in variant_rows if pd.Timestamp(x["session_date"]).date() >= split_cutoff]),
        }
    pd.DataFrame(cached_rows).to_csv(output_dir / "odr_structural_exit_variant_trades.csv", index=False)
    (output_dir / "odr_structural_exit_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    if summary["status"] != "complete":
        raise RuntimeError(f"Structural exit replay incomplete: {len(errors)} failed sessions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", default="prior-research/checkpoints")
    parser.add_argument("--output-dir", default="structural-exit-output")
    args = parser.parse_args()
    run(args.input_dir, args.output_dir)
