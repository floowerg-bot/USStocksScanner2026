"""Read-only six-month ODR structural-target research across Nasdaq-100 + Dow Jones.

Fetches SIP minute bars, replays unchanged production ODR entries/stops, then
replaces only the target with a confirmed resistance-zone target for comparison.
No database, Telegram, order, or Render calls are made.
"""
import concurrent.futures
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import intraday_odr as odr
from intraday_odr import fetch_alpaca_bars, backtest_odr_symbol, _clean
from intraday_universe import get_odr_market_symbols
from odr_structural_targets import select_structural_target

log = logging.getLogger(__name__)

NY = "America/New_York"
FEED = "sip"
HISTORY_DAYS = 183
SLIPPAGE_BPS = float(os.getenv("ODR_BACKTEST_SLIPPAGE_BPS", "5"))
FEE_BPS = float(os.getenv("ODR_BACKTEST_FEE_BPS", "0"))
COST_RATE = (SLIPPAGE_BPS + FEE_BPS) / 10000.0
MAX_WORKERS = max(1, min(4, int(os.getenv("ODR_RESEARCH_WORKERS", "3"))))

# Bump only when signal, target, replay, or cost semantics change. Logging-only
# commits must not invalidate expensive, already validated symbol checkpoints.
CHECKPOINT_LOGIC_VERSION = "odr-exhaustive-exits-v1"
LEGACY_COMPATIBLE_CHECKPOINT_COMMITS = {"ca9ab91d195116e9ec6259baa3f0fe810d770ea7"}

# Alpaca Basic request budget: serialize calls with a small global spacing.
_request_lock = threading.Lock()
_last_request_at = 0.0
_original_requests_get = odr.requests.get


def _rate_limited_get(*args, **kwargs):
    """Serialize requests and retry transient Alpaca/network throttling safely."""
    global _last_request_at
    retryable = {429, 500, 502, 503, 504}
    for attempt in range(6):
        with _request_lock:
            wait = 0.35 - (time.monotonic() - _last_request_at)
            if wait > 0:
                time.sleep(wait)
            _last_request_at = time.monotonic()
        try:
            response = _original_requests_get(*args, **kwargs)
            if response.status_code not in retryable or attempt == 5:
                return response
            retry_after = response.headers.get("Retry-After")
            try:
                delay = max(1.0, min(60.0, float(retry_after))) if retry_after else min(30.0, 2 ** attempt)
            except (TypeError, ValueError):
                delay = min(30.0, 2 ** attempt)
            log.warning("Transient HTTP %s; retry %s/5 after %.1fs",
                        response.status_code, attempt + 1, delay)
            response.close()
        except requests.RequestException:
            if attempt == 5:
                raise
            delay = min(30.0, 2 ** attempt)
            log.warning("Transient request error; retry %s/5 after %.1fs", attempt + 1, delay,
                        exc_info=True)
        time.sleep(delay)
    raise RuntimeError("Unreachable retry state")


odr.requests.get = _rate_limited_get


def _fetch_history(symbol, start, end):
    last_error = None

    def report(event):
        kind = event.get("event")
        if kind == "page_started":
            print(
                f"[FETCH] {symbol} page={event.get('page')} starting "
                f"received_pages={event.get('pages_received')} "
                f"bars={event.get('bars_received')}",
                flush=True,
            )
        elif kind == "page_received":
            print(
                f"[FETCH] {symbol} page={event.get('page')} received "
                f"page_bars={event.get('page_bars')} "
                f"total_bars={event.get('bars_received')} "
                f"elapsed={event.get('elapsed_seconds')}s",
                flush=True,
            )

    for attempt in range(3):
        try:
            print(
                f"[FETCH] {symbol} attempt={attempt + 1}/3 "
                f"window={start.isoformat()}..{end.isoformat()} feed={FEED}",
                flush=True,
            )
            frame, diag = fetch_alpaca_bars(
                symbol, start, end, page_limit=10000, max_pages=20,
                progress_callback=report, feed=FEED
            )
            print(
                f"[FETCH] {symbol} complete pages={diag.get('pages')} "
                f"bars={diag.get('bars')} first={diag.get('first_bar')} "
                f"last={diag.get('last_bar')}",
                flush=True,
            )
            return frame, diag
        except Exception as exc:
            last_error = exc
            print(
                f"[FETCH] {symbol} attempt={attempt + 1}/3 "
                f"failed: {type(exc).__name__}: {exc}",
                flush=True,
            )
            if attempt < 2:
                delay = 2 ** (attempt + 1)
                print(f"[FETCH] {symbol} retrying after {delay}s", flush=True)
                time.sleep(delay)
    raise RuntimeError(f"Historical fetch failed after retries: {type(last_error).__name__}: {last_error}")


def _summarize_trades(trades):
    resolved = [t for t in trades if t.get("status") in ("TARGET_HIT", "STOP_HIT")]
    targets = sum(t.get("status") == "TARGET_HIT" for t in trades)
    stops = sum(t.get("status") == "STOP_HIT" for t in trades)
    returns = [float(t.get("return_pct", 0.0)) for t in trades]
    return {
        "trades": len(trades),
        "resolved": len(resolved),
        "targets": targets,
        "stops": stops,
        "expired": sum(t.get("status") == "EXPIRED" for t in trades),
        "win_rate_pct": round(targets / len(resolved) * 100, 3) if resolved else None,
        "average_net_return_pct": round(sum(returns) / len(returns), 5) if returns else None,
        "expectancy_resolved_pct": round(
            sum(float(t.get("return_pct", 0.0)) for t in resolved) / len(resolved), 5
        ) if resolved else None,
    }


def _summarize_structural_trades(trades):
    accepted = [t for t in trades if t.get('accepted')]
    resolved = [t for t in accepted if t.get('status') in ('TARGET_HIT', 'STOP_HIT')]
    targets = sum(t.get('status') == 'TARGET_HIT' for t in accepted)
    returns = [float(t.get('return_pct', 0.0)) for t in accepted]
    all_returns = [float(t.get('return_pct', 0.0)) for t in trades]
    return {
        'signals': len(trades), 'accepted': len(accepted), 'rejected': len(trades) - len(accepted),
        'targets': targets, 'stops': sum(t.get('status') == 'STOP_HIT' for t in accepted),
        'expired': sum(t.get('status') == 'EXPIRED' for t in accepted), 'resolved': len(resolved),
        'resolved_win_rate_pct': round(targets / len(resolved) * 100, 3) if resolved else None,
        'average_net_return_accepted_pct': round(sum(returns) / len(returns), 5) if returns else None,
        'average_net_return_per_signal_pct': round(sum(all_returns) / len(all_returns), 5) if all_returns else None,
        'expectancy_resolved_pct': round(sum(float(t.get('return_pct', 0.0)) for t in resolved) / len(resolved), 5) if resolved else None,
        'average_reward_risk': round(sum(float(t.get('risk_reward', 0.0)) for t in accepted) / len(accepted), 3) if accepted else None,
    }

def _summarize_baseline_trades(trades):
    resolved = [t for t in trades if t.get('status') in ('TARGET_HIT', 'STOP_HIT')]
    targets = sum(t.get('status') == 'TARGET_HIT' for t in trades)
    returns = [float(t.get('return_pct', 0.0)) for t in trades]
    return {
        'trades': len(trades), 'resolved': len(resolved), 'targets': targets,
        'stops': sum(t.get('status') == 'STOP_HIT' for t in trades),
        'expired': sum(t.get('status') == 'EXPIRED' for t in trades),
        'resolved_win_rate_pct': round(targets / len(resolved) * 100, 3) if resolved else None,
        'average_net_return_pct': round(sum(returns) / len(returns), 5) if returns else None,
        'expectancy_resolved_pct': round(sum(float(t.get('return_pct', 0.0)) for t in resolved) / len(resolved), 5) if resolved else None,
    }

def _one_symbol(symbol, start, end):
    frame, fetch_diag = _fetch_history(symbol, start, end)
    clean = _clean(frame, history=True)
    if clean is None:
        raise RuntimeError("No valid regular-session minute bars")
    ny = clean.index.tz_convert(NY)
    sessions = int(pd.Index(ny.date).nunique())
    span_days = int((clean.index[-1] - clean.index[0]).total_seconds() // 86400) if len(clean) > 1 else 0
    coverage_complete = sessions >= 100 and len(clean) >= 30000 and span_days >= 150
    coverage = {
        "symbol": symbol, "feed": FEED, "bars": int(len(clean)),
        "sessions": sessions, "span_days": span_days,
        "coverage_complete": coverage_complete,
        "first_bar": clean.index[0].isoformat(),
        "last_bar": clean.index[-1].isoformat(),
        "api_pages": fetch_diag.get("pages"),
    }
    if not coverage_complete:
        raise RuntimeError(f"Six-month coverage incomplete: {coverage}")

    baseline = backtest_odr_symbol(symbol, clean)
    base_trades = baseline.get("trades", [])
    bars15 = clean.resample("15min", label="left", closed="left").agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
    }).dropna(subset=["Open", "High", "Low", "Close"])
    bars15 = bars15.rename(columns={
        "Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"
    })

    # Group once; repeated full-frame boolean scans per session made this
    # quadratic in the number of sessions and expensive across the full universe.
    ny_dates = clean.index.tz_convert(NY).date
    day_frames = {
        session_date: group
        for session_date, group in clean.groupby(ny_dates, sort=True)
    }
    structural_trades = []
    for trade in base_trades:
        decision = select_structural_target(
            bars15, trade["signal_at"], float(trade["entry"]), float(trade["stop"]),
            min_rr=1.5, lookback_sessions=20
        )
        session_date = pd.Timestamp(trade["session_date"]).date()
        day = day_frames.get(session_date)
        if not decision["accepted"] or day is None:
            structural_trades.append({
                "symbol": symbol, "feed": FEED, "session_date": str(session_date),
                "signal_at": trade.get("signal_at"), "entry_at": trade.get("entry_at"),
                "accepted": False, "target": decision.get("target"),
                "stop": float(trade["stop"]), "risk_reward": decision.get("risk_reward"),
                "target_source": decision.get("source"), "status": "REJECTED",
                "return_pct": 0.0, "reason": decision.get("reason"),
            })
            continue
        future = day.loc[day.index >= pd.Timestamp(trade["entry_at"])]
        if future.empty:
            structural_trades.append({
                "symbol": symbol, "feed": FEED, "session_date": str(session_date),
                "signal_at": trade.get("signal_at"), "entry_at": trade.get("entry_at"),
                "accepted": False, "target": decision["target"], "stop": float(trade["stop"]),
                "risk_reward": decision["risk_reward"], "target_source": decision.get("source"),
                "status": "REJECTED", "return_pct": 0.0, "reason": "No post-entry bars",
            })
            continue
        target, stop = float(decision["target"]), float(trade["stop"])
        status, raw_exit = "EXPIRED", float(future.Close.iloc[-1])
        for bar in future.itertuples():
            if float(bar.Low) <= stop:
                status, raw_exit = "STOP_HIT", stop
                break
            if float(bar.High) >= target:
                status, raw_exit = "TARGET_HIT", target
                break
        exit_fill = raw_exit * (1 - COST_RATE)
        net = (exit_fill / float(trade["entry"]) - 1) * 100
        structural_trades.append({
            "symbol": symbol, "feed": FEED, "session_date": str(session_date),
            "signal_at": trade.get("signal_at"), "entry_at": trade.get("entry_at"),
            "accepted": True, "entry": float(trade["entry"]), "target": target,
            "stop": stop, "risk_reward": decision["risk_reward"],
            "target_source": decision.get("source"), "status": status,
            "return_pct": round(net, 5), "reason": decision.get("reason"),
        })

    return {
        "coverage": coverage,
        "baseline_trades": base_trades,
        "exit_variant_trades": baseline.get("exit_variant_trades", {}),
        "structural_trades": structural_trades,
        "baseline_summary": _summarize_trades(base_trades),
    }


def _checkpoint_path(checkpoint_dir, symbol):
    safe = "".join(ch for ch in symbol if ch.isalnum() or ch in "-_")
    return os.path.join(checkpoint_dir, safe + ".json")


def _write_checkpoint(checkpoint_dir, symbol, item, start, end):
    path = _checkpoint_path(checkpoint_dir, symbol)
    tmp = path + ".tmp"
    payload = {
        "research_commit": os.getenv("GITHUB_SHA", "local"),
        "research_logic_version": CHECKPOINT_LOGIC_VERSION,
        "symbol": symbol, "start": start.isoformat(), "end": end.isoformat(),
        "result": item,
    }
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, separators=(",", ":"))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _load_checkpoint(checkpoint_dir, symbol, start, end):
    path = _checkpoint_path(checkpoint_dir, symbol)
    try:
        with open(path, encoding="utf-8") as handle:
            saved = json.load(handle)
        compatible_logic = (
            saved.get("research_logic_version") == CHECKPOINT_LOGIC_VERSION
            or saved.get("research_commit") in LEGACY_COMPATIBLE_CHECKPOINT_COMMITS
        )
        if (not compatible_logic
                or saved.get("symbol") != symbol
                or saved.get("start") != start.isoformat()
                or saved.get("end") != end.isoformat()):
            return None
        item = saved.get("result")
        if not isinstance(item, dict) or item.get("coverage", {}).get("coverage_complete") is not True:
            return None
        return item
    except (OSError, ValueError, TypeError):
        return None


def run(output_dir="comparison-output"):
    os.makedirs(output_dir, exist_ok=True)
    checkpoint_dir = os.path.join(output_dir, "checkpoints")
    os.makedirs(checkpoint_dir, exist_ok=True)
    symbols = get_odr_market_symbols(force_refresh=True)
    # Pin the replay cutoff to UTC midnight for the current date. This keeps
    # the six-month window stable for the whole UTC day, so a rerun can reuse
    # completed per-symbol checkpoints instead of invalidating them every minute.
    end = pd.Timestamp(datetime.now(timezone.utc).date(), tz="UTC")
    start = end - pd.Timedelta(days=HISTORY_DAYS)
    results, errors = [], []
    resumed = 0
    for symbol in symbols:
        cached = _load_checkpoint(checkpoint_dir, symbol, start, end)
        if cached is not None:
            results.append(cached)
            resumed += 1
    print(
        f"Universe ready: {len(symbols)} symbols; feed={FEED}; "
        f"window={start}..{end}; resumed={resumed}; pending={len(symbols)-resumed}",
        flush=True,
    )

    pending = [symbol for symbol in symbols
               if _load_checkpoint(checkpoint_dir, symbol, start, end) is None]
    completed = resumed
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_WORKERS, max(1, len(pending)))) as pool:
        future_map = {pool.submit(_one_symbol, symbol, start, end): symbol for symbol in pending}
        for future in concurrent.futures.as_completed(future_map):
            symbol = future_map[future]
            try:
                item = future.result()
                _write_checkpoint(checkpoint_dir, symbol, item, start, end)
                results.append(item)
                completed += 1
                cov = item["coverage"]
                print(
                    f"[{completed}/{len(symbols)}] {symbol} checkpointed "
                    f"bars={cov['bars']} sessions={cov['sessions']} "
                    f"baseline_trades={len(item['baseline_trades'])}",
                    flush=True,
                )
            except Exception as exc:
                errors.append({"symbol": symbol, "error": str(exc)[:500]})
                completed += 1
                print(f"[{completed}/{len(symbols)}] {symbol} FAILED: {exc}", flush=True)

    baseline_all = [t for r in results for t in r["baseline_trades"]]
    structural_all = [t for r in results for t in r["structural_trades"]]
    variant_names = sorted({name for r in results for name in r.get("exit_variant_trades", {})})
    variant_all = {
        name: [t for r in results for t in r.get("exit_variant_trades", {}).get(name, [])]
        for name in variant_names
    }
    split_cutoff = (end - pd.Timedelta(days=60)).date()
    def _trade_date(trade):
        return pd.Timestamp(trade.get("session_date")).date()
    baseline_in = [t for t in baseline_all if _trade_date(t) < split_cutoff]
    baseline_oos = [t for t in baseline_all if _trade_date(t) >= split_cutoff]
    structural_in = [t for t in structural_all if _trade_date(t) < split_cutoff]
    structural_oos = [t for t in structural_all if _trade_date(t) >= split_cutoff]
    exit_variant_summaries = {
        name: {
            "all": _summarize_trades(trades),
            "in_sample": _summarize_trades([t for t in trades if _trade_date(t) < split_cutoff]),
            "out_of_sample": _summarize_trades([t for t in trades if _trade_date(t) >= split_cutoff]),
        }
        for name, trades in variant_all.items()
    }
    baseline_summary = _summarize_baseline_trades(baseline_all)
    structural_summary = _summarize_structural_trades(structural_all)
    period_summaries = {
        "in_sample_before_last_60_calendar_days": {
            "baseline": _summarize_baseline_trades(baseline_in),
            "structural_target": _summarize_structural_trades(structural_in),
        },
        "out_of_sample_last_60_calendar_days": {
            "baseline": _summarize_baseline_trades(baseline_oos),
            "structural_target": _summarize_structural_trades(structural_oos),
        },
    }
    summary = {
        "status": "complete" if not errors and len(results) == len(symbols) else "incomplete",
        "universe": "dynamic Nasdaq-100 + Dow Jones; deduplicated",
        "symbols_requested": len(symbols),
        "symbols_completed": len(results),
        "symbols_failed": len(errors),
        "feed": FEED,
        "history_days": HISTORY_DAYS,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "slippage_bps_per_side": SLIPPAGE_BPS,
        "fee_bps_per_side": FEE_BPS,
        "target_method": "lower edge of nearest confirmed 15m resistance zone / previous completed session resistance zone",
        "target_min_reward_risk": 1.5,
        "lookback_sessions": 20,
        "same_bar_rule": "STOP_HIT takes precedence",
        "baseline": baseline_summary,
        "structural_target": structural_summary,
        "exit_policy_experiments": exit_variant_summaries,
        "exit_policy_method": "Same confirmed entries replayed against alternative fixed-R targets, wider stops, and 15/30/45-minute time exits; stop-first same-bar rule; 5 bps slippage per side.",
        "chronological_validation": {
            "split_cutoff_session_date": str(split_cutoff),
            "method": "last 60 calendar days are out-of-sample; earlier observations are in-sample",
            "periods": period_summaries,
        },
        "coverage": [r["coverage"] for r in results],
        "errors": errors,
    }
    pd.DataFrame(structural_all).to_csv(os.path.join(output_dir, "odr_full_universe_structural_trades.csv"), index=False)
    variant_rows = []
    for name, trades in variant_all.items():
        for trade in trades:
            variant_rows.append({"variant": name, **trade})
    pd.DataFrame(variant_rows).to_csv(os.path.join(output_dir, "odr_full_universe_exit_variant_trades.csv"), index=False)
    pd.DataFrame([{
        **r["coverage"],
        "baseline_trades": len(r["baseline_trades"]),
        "exit_variant_names": len(r.get("exit_variant_trades", {})),
        "structural_accepted": sum(t.get("accepted") for t in r["structural_trades"]),
        "structural_rejected": sum(not t.get("accepted") for t in r["structural_trades"]),
        "structural_targets": sum(t.get("status") == "TARGET_HIT" for t in r["structural_trades"]),
        "structural_stops": sum(t.get("status") == "STOP_HIT" for t in r["structural_trades"]),
    } for r in results]).to_csv(os.path.join(output_dir, "odr_full_universe_per_symbol.csv"), index=False)
    with open(os.path.join(output_dir, "odr_full_universe_structural_summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps({k: v for k, v in summary.items() if k != "coverage"}, indent=2), flush=True)
    if errors:
        raise RuntimeError(f"{len(errors)} of {len(symbols)} symbols failed; refusing to call research complete")


if __name__ == "__main__":
    run()
