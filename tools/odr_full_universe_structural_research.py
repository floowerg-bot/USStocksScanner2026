"""Read-only six-month ODR structural-target research across Nasdaq-100 + Dow Jones.

Fetches SIP minute bars, replays unchanged production ODR entries/stops, then
replaces only the target with a confirmed resistance-zone target for comparison.
No database, Telegram, order, or Render calls are made.
"""
import concurrent.futures
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import intraday_odr as odr
from intraday_odr import fetch_alpaca_bars, backtest_odr_symbol, _clean
from intraday_universe import get_odr_market_symbols
from odr_structural_targets import select_structural_target

NY = "America/New_York"
FEED = "sip"
HISTORY_DAYS = 183
SLIPPAGE_BPS = float(os.getenv("ODR_BACKTEST_SLIPPAGE_BPS", "5"))
FEE_BPS = float(os.getenv("ODR_BACKTEST_FEE_BPS", "0"))
COST_RATE = (SLIPPAGE_BPS + FEE_BPS) / 10000.0
MAX_WORKERS = max(1, min(4, int(os.getenv("ODR_RESEARCH_WORKERS", "3"))))

# Alpaca Basic request budget: serialize calls with a small global spacing.
_request_lock = threading.Lock()
_last_request_at = 0.0
_original_requests_get = odr.requests.get


def _rate_limited_get(*args, **kwargs):
    global _last_request_at
    with _request_lock:
        now = time.monotonic()
        wait = 0.35 - (now - _last_request_at)
        if wait > 0:
            time.sleep(wait)
        _last_request_at = time.monotonic()
    return _original_requests_get(*args, **kwargs)


odr.requests.get = _rate_limited_get


def _fetch_history(symbol, start, end):
    last_error = None
    for attempt in range(3):
        try:
            return fetch_alpaca_bars(
                symbol, start, end, page_limit=10000, max_pages=20, feed=FEED
            )
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(2 ** (attempt + 1))
    raise RuntimeError(f"Historical fetch failed after retries: {last_error}")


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

    ny_dates = clean.index.tz_convert(NY).date
    day_frames = {
        d: clean.loc[[x == d for x in ny_dates]]
        for d in pd.Index(ny_dates).unique()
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
        "structural_trades": structural_trades,
        "baseline_summary": _summarize_trades(base_trades),
    }


def run(output_dir="comparison-output"):
    os.makedirs(output_dir, exist_ok=True)
    symbols = get_odr_market_symbols(force_refresh=True)
    end = pd.Timestamp(datetime.now(timezone.utc)) - pd.Timedelta(minutes=16)
    start = end - pd.Timedelta(days=HISTORY_DAYS)
    results, errors = [], []
    print(f"Universe ready: {len(symbols)} symbols; feed={FEED}; window={start}..{end}", flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(symbols))) as pool:
        future_map = {pool.submit(_one_symbol, symbol, start, end): symbol for symbol in symbols}
        completed = 0
        for future in concurrent.futures.as_completed(future_map):
            symbol = future_map[future]
            completed += 1
            try:
                item = future.result()
                results.append(item)
                cov = item["coverage"]
                print(
                    f"[{completed}/{len(symbols)}] {symbol} complete "
                    f"bars={cov['bars']} sessions={cov['sessions']} "
                    f"baseline_trades={len(item['baseline_trades'])}",
                    flush=True,
                )
            except Exception as exc:
                errors.append({"symbol": symbol, "error": str(exc)[:500]})
                print(f"[{completed}/{len(symbols)}] {symbol} FAILED: {exc}", flush=True)

    baseline_all = [t for r in results for t in r["baseline_trades"]]
    structural_all = [t for r in results for t in r["structural_trades"]]
    split_cutoff = (end - pd.Timedelta(days=60)).date()
    def _trade_date(trade):
        return pd.Timestamp(trade.get("session_date")).date()
    baseline_in = [t for t in baseline_all if _trade_date(t) < split_cutoff]
    baseline_oos = [t for t in baseline_all if _trade_date(t) >= split_cutoff]
    structural_in = [t for t in structural_all if _trade_date(t) < split_cutoff]
    structural_oos = [t for t in structural_all if _trade_date(t) >= split_cutoff]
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
        "chronological_validation": {
            "split_cutoff_session_date": str(split_cutoff),
            "method": "last 60 calendar days are out-of-sample; earlier observations are in-sample",
            "periods": period_summaries,
        },
        "coverage": [r["coverage"] for r in results],
        "errors": errors,
    }
    pd.DataFrame(structural_all).to_csv(os.path.join(output_dir, "odr_full_universe_structural_trades.csv"), index=False)
    pd.DataFrame([{
        **r["coverage"],
        "baseline_trades": len(r["baseline_trades"]),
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
