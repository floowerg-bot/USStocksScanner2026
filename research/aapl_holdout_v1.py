#!/usr/bin/env python3
"""AAPL future holdout V1 evaluator. Offline-only; never connects to services."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from aapl_indicator_audit_v5 import add_indicators, aggregate_5m

CUTOFF_UTC = pd.Timestamp("2026-12-04T20:59:00Z")
MAX_QUOTE_AGE = pd.Timedelta(seconds=5)
HOLD_MINUTES = 30
BOOTSTRAP_REPS = 10_000
BOOTSTRAP_SEED = 42
MIN_TRADES = 60
MIN_ACTIVE_SESSIONS = 40
MIN_SESSIONS = 60
STARTING_CASH = 100_000.0


def _sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_csv(path: str | Path, required: set[str]) -> pd.DataFrame:
    frame = pd.read_csv(path)
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(f"{path}: missing columns {sorted(missing)}")
    return frame


def load_and_validate_inputs(
    bars_path: str | Path,
    manifest_path: str | Path,
    quotes_path: str | Path,
    fees_path: str | Path,
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    bars = _read_csv(
        bars_path,
        {"ts", "open", "high", "low", "close", "volume", "symbol", "feed", "timeframe"},
    )
    manifest = _read_csv(manifest_path, {"session_date", "expected_minutes", "calendar", "calendar_version"})
    quotes = _read_csv(quotes_path, {"ts", "bid", "ask", "symbol", "feed", "quote_type"})
    fees = json.loads(Path(fees_path).read_text(encoding="utf-8"))

    if set(bars["symbol"].astype(str)) != {"AAPL"}:
        raise ValueError("Holdout bars must contain AAPL only")
    if set(bars["feed"].astype(str).str.lower()) != {"sip"}:
        raise ValueError("Holdout requires SIP only; IEX or mixed feeds are rejected")
    if set(bars["timeframe"].astype(str).str.lower()) != {"1min"}:
        raise ValueError("Source bars must be 1Min")
    bars["ts"] = pd.to_datetime(bars["ts"], utc=True, errors="raise")
    if set(quotes["symbol"].astype(str)) != {"AAPL"}:
        raise ValueError("Quote data must contain AAPL only")
    if set(quotes["feed"].astype(str).str.lower()) != {"sip"}:
        raise ValueError("Quote data must use SIP only")
    if set(quotes["quote_type"].astype(str).str.upper()) != {"NBBO"}:
        raise ValueError("Quote data must identify consolidated NBBO quotes")
    quotes["ts"] = pd.to_datetime(quotes["ts"], utc=True, errors="raise")
    bars = bars.sort_values("ts").reset_index(drop=True)
    quotes = quotes.sort_values("ts").reset_index(drop=True)
    if bars.empty or quotes.empty:
        raise ValueError("Bars and quotes must both be non-empty")
    if bars["ts"].duplicated().any() or not bars["ts"].is_monotonic_increasing:
        raise ValueError("Bar timestamps must be unique and strictly increasing")
    if quotes["ts"].duplicated().any() or not quotes["ts"].is_monotonic_increasing:
        raise ValueError("Quote timestamps must be unique and strictly increasing")
    if bars["ts"].min() <= CUTOFF_UTC:
        raise ValueError("Pre-cutoff rows detected: discovery data cannot enter the holdout")
    if not np.isfinite(bars[["open", "high", "low", "close", "volume"]].to_numpy(float)).all():
        raise ValueError("OHLCV contains non-finite values")
    o, h, l, c, v = (bars[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    if (h < l).any() or (h < np.maximum(o, c)).any() or (l > np.minimum(o, c)).any() or (v < 0).any():
        raise ValueError("Invalid OHLCV values")

    bars["session_date"] = bars["ts"].dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    manifest["session_date"] = pd.to_datetime(manifest["session_date"], errors="raise").dt.strftime("%Y-%m-%d")
    if manifest["session_date"].duplicated().any():
        raise ValueError("Duplicate session dates in manifest")
    if set(manifest["calendar"].astype(str).str.upper()) != {"XNYS"}:
        raise ValueError("Session manifest must identify the XNYS exchange calendar")
    if manifest["calendar_version"].astype(str).str.strip().eq("").any():
        raise ValueError("Session manifest must record its calendar version")
    if (manifest["expected_minutes"] <= 0).any() or (manifest["expected_minutes"] % 5 != 0).any():
        raise ValueError("Every expected RTH session must have a positive minute count divisible by five")
    if set(bars["session_date"]) != set(manifest["session_date"]):
        raise ValueError("Bar sessions and XNYS session manifest do not match exactly")
    expected = dict(zip(manifest.session_date, manifest.expected_minutes.astype(int)))
    for day, group in bars.groupby("session_date", sort=True):
        g = group.sort_values("ts")
        if len(g) != expected[day]:
            raise ValueError(f"{day}: expected {expected[day]} RTH bars, received {len(g)}")
        diffs = g["ts"].diff().dropna()
        if not diffs.eq(pd.Timedelta(minutes=1)).all():
            raise ValueError(f"{day}: missing or irregular 1-minute bars")
        local = g["ts"].dt.tz_convert("America/New_York")
        if local.iloc[0].strftime("%H:%M") != "09:30":
            raise ValueError(f"{day}: first RTH bar must start at 09:30 New York time")
        if local.iloc[-1].strftime("%H:%M") != (pd.Timestamp("09:30") + pd.Timedelta(minutes=expected[day]-1)).strftime("%H:%M"):
            raise ValueError(f"{day}: last RTH bar does not match manifest duration")

    quotes[["bid", "ask"]] = quotes[["bid", "ask"]].apply(pd.to_numeric, errors="raise")
    if not np.isfinite(quotes[["bid", "ask"]].to_numpy(float)).all():
        raise ValueError("Quotes contain non-finite prices")
    if (quotes[["bid", "ask"]] <= 0).any().any() or (quotes["ask"] < quotes["bid"]).any():
        raise ValueError("Quotes must be positive and non-crossed")
    quotes["session_date"] = quotes["ts"].dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    if quotes["ts"].min() <= CUTOFF_UTC:
        raise ValueError("Pre-cutoff quote rows detected")

    required_fee_keys = {
        "commission_per_share_usd", "other_fee_per_share_usd",
        "sell_notional_fee_rate", "source", "effective_date",
    }
    if not required_fee_keys.issubset(fees):
        raise ValueError(f"Fee file must include {sorted(required_fee_keys)}")
    if not str(fees["source"]).strip() or not str(fees["effective_date"]).strip():
        raise ValueError("Fee source and effective date must be documented")
    for key in ("commission_per_share_usd", "other_fee_per_share_usd", "sell_notional_fee_rate"):
        fees[key] = float(fees[key])
        if not math.isfinite(fees[key]) or fees[key] < 0:
            raise ValueError(f"Invalid fee value: {key}")
    bars.attrs["calendar"] = "XNYS"
    bars.attrs["calendar_versions"] = sorted(set(manifest["calendar_version"].astype(str)))
    return bars, quotes, fees


def _quote_at_or_after(quotes: pd.DataFrame, timestamp: pd.Timestamp, session: str) -> dict | None:
    i = int(quotes["ts"].searchsorted(timestamp, side="left"))
    if i >= len(quotes):
        return None
    row = quotes.iloc[i]
    age = row.ts - timestamp
    if row.session_date != session or age < pd.Timedelta(0) or age > MAX_QUOTE_AGE:
        return None
    if row.ask < row.bid or row.bid <= 0:
        return None
    return {"ts": row.ts, "bid": float(row.bid), "ask": float(row.ask), "age_ms": age.total_seconds() * 1000}


def build_trade_candidates(bars: pd.DataFrame, quotes: pd.DataFrame, fees: dict) -> pd.DataFrame:
    five = aggregate_5m(bars)
    if five.empty or five.groupby("session_date").size().eq(0).any():
        raise ValueError("No complete 5-minute bars")
    enriched = add_indicators(five)
    if "sig_bb_break_adx" not in enriched:
        raise ValueError("Frozen V5 primary signal is missing")
    rows = []
    for i in np.flatnonzero(enriched["sig_bb_break_adx"].fillna(False).to_numpy()):
        signal = enriched.iloc[i]
        day = str(signal.session_date)
        entry_decision = signal.ts + pd.Timedelta(minutes=5)
        exit_decision = entry_decision + pd.Timedelta(minutes=HOLD_MINUTES)
        entry = _quote_at_or_after(quotes, entry_decision, day)
        exit_ = _quote_at_or_after(quotes, exit_decision, day)
        if entry is None or exit_ is None:
            rows.append({
                "session_date": day, "signal_ts": signal.ts, "entry_decision_ts": entry_decision,
                "exit_decision_ts": exit_decision, "status": "UNEXECUTABLE_QUOTE",
            })
            continue
        gross_bps = (exit_["bid"] / entry["ask"] - 1.0) * 10_000
        rows.append({
            "session_date": day, "signal_ts": signal.ts, "entry_decision_ts": entry_decision,
            "entry_quote_ts": entry["ts"], "entry_quote_age_ms": entry["age_ms"],
            "entry_bid": entry["bid"], "entry_ask": entry["ask"],
            "exit_decision_ts": exit_decision, "exit_quote_ts": exit_["ts"],
            "exit_quote_age_ms": exit_["age_ms"], "exit_bid": exit_["bid"], "exit_ask": exit_["ask"],
            "gross_bps": gross_bps, "status": "QUOTE_VALID",
        })
    return pd.DataFrame(rows)


def _fees_per_share(fees: dict) -> float:
    return fees["commission_per_share_usd"] + fees["other_fee_per_share_usd"]


def simulate_portfolio(candidates: pd.DataFrame, fees: dict, quotes: pd.DataFrame | None = None) -> tuple[pd.DataFrame, dict]:
    valid = candidates[candidates.status.eq("QUOTE_VALID")].sort_values("entry_decision_ts")
    cash = STARTING_CASH
    available_at = pd.Timestamp.min.tz_localize("UTC")
    trades, equity_points = [], [cash]
    for _, row in valid.iterrows():
        if row.entry_decision_ts < available_at:
            continue
        per_share_fee = _fees_per_share(fees)
        shares = math.floor(cash / (float(row.entry_ask) + per_share_fee))
        if shares < 1:
            continue
        entry_notional = shares * float(row.entry_ask)
        entry_fees = shares * per_share_fee
        buy_cost = entry_notional + entry_fees
        exit_notional = shares * float(row.exit_bid)
        exit_fees = shares * per_share_fee + exit_notional * fees["sell_notional_fee_rate"]
        net_pnl = exit_notional - exit_fees - buy_cost
        cash += net_pnl
        net_bps = net_pnl / entry_notional * 10_000
        if quotes is not None:
            holding_quotes = quotes[
                quotes["ts"].between(row.entry_quote_ts, row.exit_quote_ts, inclusive="both")
            ]
            for quote in holding_quotes.itertuples(index=False):
                marked_exit = shares * float(quote.bid)
                estimated_exit_fees = shares * per_share_fee + marked_exit * fees["sell_notional_fee_rate"]
                equity_points.append(cash - net_pnl - buy_cost + marked_exit - estimated_exit_fees)
        trades.append({
            **row.to_dict(), "shares": shares, "entry_notional_usd": entry_notional,
            "entry_fees_usd": entry_fees, "exit_notional_usd": exit_notional,
            "exit_fees_usd": exit_fees, "net_pnl_usd": net_pnl,
            "net_bps": net_bps, "cash_after_exit_usd": cash,
        })
        equity_points.append(cash)
        available_at = row.exit_decision_ts
    ledger = pd.DataFrame(trades)
    equity = np.asarray(equity_points, dtype=float)
    peaks = np.maximum.accumulate(equity)
    drawdowns = np.divide(equity - peaks, peaks, out=np.zeros_like(equity), where=peaks > 0)
    summary = {
        "starting_cash_usd": STARTING_CASH,
        "ending_cash_usd": round(cash, 2),
        "portfolio_return_pct": round((cash / STARTING_CASH - 1) * 100, 6),
        "executed_trades": int(len(ledger)),
        "max_drawdown_pct": round(float(drawdowns.min() * 100), 6),
        "skipped_due_to_overlap_or_funding": int(len(valid) - len(ledger)),
        "exposure_minutes": int(len(ledger) * HOLD_MINUTES),
        "equity_marks": int(len(equity_points)),
    }
    return ledger, summary


def holm_bonferroni(p_values: list[float]) -> list[float]:
    """Return Holm family-wise adjusted p-values in the original input order."""
    values = np.asarray(p_values, dtype=float)
    if values.ndim != 1 or len(values) == 0:
        raise ValueError("At least one p-value is required")
    if not np.isfinite(values).all() or ((values < 0) | (values > 1)).any():
        raise ValueError("P-values must be finite and between zero and one")
    order = np.argsort(values, kind="stable")
    adjusted_sorted = np.maximum.accumulate(
        (len(values) - np.arange(len(values))) * values[order]
    )
    adjusted_sorted = np.minimum(adjusted_sorted, 1.0)
    adjusted = np.empty_like(adjusted_sorted)
    adjusted[order] = adjusted_sorted
    return adjusted.tolist()


def bootstrap_net_expectancy(ledger: pd.DataFrame) -> dict:
    if ledger.empty:
        return {
            "mean_net_bps": None, "median_net_bps": None, "win_rate_pct": None,
            "profit_factor": None, "worst_trade_net_bps": None,
            "worst_session_mean_net_bps": None, "ci95_low": None,
            "ci95_high": None, "p_one_sided": None, "active_sessions": 0,
        }
    daily_series = ledger.groupby("session_date")["net_bps"].mean()
    daily = daily_series.to_numpy(float)
    observed = float(daily.mean())
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    draws = rng.choice(daily, size=(BOOTSTRAP_REPS, len(daily)), replace=True).mean(axis=1)
    centered = draws - observed
    p_value = (int(np.count_nonzero(centered >= observed)) + 1) / (BOOTSTRAP_REPS + 1)
    values = ledger["net_bps"].to_numpy(float)
    gains = float(values[values > 0].sum())
    losses = float(-values[values < 0].sum())
    return {
        "mean_net_bps": observed,
        "median_net_bps": float(np.median(values)),
        "win_rate_pct": float((values > 0).mean() * 100),
        "profit_factor": float(gains / losses) if losses > 0 else None,
        "worst_trade_net_bps": float(values.min()),
        "worst_session_mean_net_bps": float(daily_series.min()),
        "ci95_low": float(np.quantile(draws, 0.025)),
        "ci95_high": float(np.quantile(draws, 0.975)),
        "p_one_sided": float(p_value),
        "active_sessions": int(len(daily)),
    }


def run_holdout(bars_path: str, manifest_path: str, quotes_path: str, fees_path: str, output_dir: str) -> dict:
    bars, quotes, fees = load_and_validate_inputs(bars_path, manifest_path, quotes_path, fees_path)
    candidates = build_trade_candidates(bars, quotes, fees)
    ledger, portfolio = simulate_portfolio(candidates, fees, quotes)
    stats = bootstrap_net_expectancy(ledger)
    sessions = int(bars["session_date"].nunique())
    trades = int(len(ledger))
    gates = {
        "minimum_sessions": sessions >= MIN_SESSIONS,
        "minimum_trades": trades >= MIN_TRADES,
        "minimum_active_sessions": stats.get("active_sessions", 0) >= MIN_ACTIVE_SESSIONS,
        "quote_coverage": bool(not candidates.empty and candidates.status.eq("QUOTE_VALID").all()),
        "net_expectancy_positive_ci": bool(stats.get("ci95_low") is not None and stats["ci95_low"] > 0),
        "one_sided_p_below_005": bool(stats.get("p_one_sided") is not None and stats["p_one_sided"] < 0.05),
        "portfolio_net_profitable": portfolio["ending_cash_usd"] > portfolio["starting_cash_usd"],
    }
    passed = all(gates.values())
    result = {
        "protocol": "AAPL Future Holdout V1",
        "status": "PASS_RESEARCH_ONLY" if passed else "INCONCLUSIVE" if not any(gates.values()) or not (gates["minimum_sessions"] and gates["minimum_trades"] and gates["minimum_active_sessions"]) else "FAIL",
        "discovery_cutoff_utc": CUTOFF_UTC.isoformat(),
        "source": {"symbol": "AAPL", "feed": "SIP", "timeframe": "1Min", "bars": int(len(bars)), "sessions": sessions,
                   "quotes": int(len(quotes)), "calendar": bars.attrs.get("calendar"), "calendar_versions": bars.attrs.get("calendar_versions"), "first_bar_utc": bars.ts.min().isoformat(), "last_bar_utc": bars.ts.max().isoformat()},
        "input_sha256": {"bars": _sha256_file(bars_path), "session_manifest": _sha256_file(manifest_path), "quotes": _sha256_file(quotes_path), "fees": _sha256_file(fees_path)},
        "trade_candidates": int(len(candidates)),
        "unexecutable_candidates": int(candidates.status.ne("QUOTE_VALID").sum()),
        "portfolio": portfolio,
        "statistics": stats,
        "gates": gates,
        "fees": fees,
        "note": "Research-only; no production approval or order execution.",
    }
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    candidates.to_csv(out / "aapl_holdout_v1_candidates.csv", index=False)
    ledger.to_csv(out / "aapl_holdout_v1_trade_ledger.csv", index=False)
    (out / "aapl_holdout_v1_summary.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bars", required=True)
    parser.add_argument("--session-manifest", required=True)
    parser.add_argument("--quotes", required=True)
    parser.add_argument("--fees", required=True)
    parser.add_argument("--output", default="research-output/aapl-holdout-v1")
    args = parser.parse_args()
    result = run_holdout(args.bars, args.session_manifest, args.quotes, args.fees, args.output)
    print(json.dumps(result, indent=2, default=str))
    if result["status"] != "PASS_RESEARCH_ONLY":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
