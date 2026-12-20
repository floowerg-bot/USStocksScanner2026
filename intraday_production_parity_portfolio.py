"""READ_ONLY portfolio replay for production-parity candidates."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from collections import defaultdict

import pandas as pd
import pandas_market_calendars as mcal

from intraday_risk import calculate_position_size, validate_trade

NY = "America/New_York"
SLIPPAGE = 5 / 10000


def load_bars(cache: Path, symbols: set[str], feed: str):
    result = {}
    for symbol in sorted(symbols):
        path = cache / f"{symbol}_{feed}_1m.csv"
        if not path.exists():
            continue
        frame = pd.read_csv(path, index_col=0, parse_dates=True)
        frame.index = pd.to_datetime(frame.index, utc=True)
        result[symbol] = frame.sort_index()
    return result


def run(report: dict, bars: dict, starting_equity: float = 100000.0):
    events = sorted(report.get("events", []), key=lambda x: (x["entry_time"], x["symbol"]))
    by_time = defaultdict(list)
    for event in events:
        by_time[pd.Timestamp(event["entry_time"])].append(event)

    timestamps = sorted(set().union(*(set(frame.index) for frame in bars.values()))) if bars else []
    schedule = mcal.get_calendar("NYSE").schedule(
        start_date=min(timestamps).tz_convert(NY).date(),
        end_date=max(timestamps).tz_convert(NY).date(),
    ) if timestamps else pd.DataFrame()
    close_by_day = {
        idx.date(): pd.Timestamp(row["market_close"]).tz_convert("UTC")
        for idx, row in schedule.iterrows()
    }

    cash = float(starting_equity)
    positions = {}
    current_day = None
    session_start_equity = float(starting_equity)
    closed = []
    rejected = defaultdict(int)
    equity_curve = []
    max_open_positions_observed = 0

    for ts in timestamps:
        day = ts.tz_convert(NY).date()
        if current_day != day:
            marked_positions = sum(p["notional"] for p in positions.values())
            session_start_equity = cash + marked_positions
            current_day = day
        bar_by_symbol = {
            symbol: frame.loc[ts]
            for symbol, frame in bars.items()
            if ts in frame.index
        }

        # Exits first; stop wins if stop and target touch in the same 1m bar.
        for symbol in list(positions):
            if symbol not in bar_by_symbol:
                continue
            pos = positions[symbol]
            bar = bar_by_symbol[symbol]
            stop_hit = float(bar["Low"]) <= pos["stop"]
            target_hit = float(bar["High"]) >= pos["target"]
            exit_price = None
            reason = None
            if stop_hit:
                exit_price, reason = pos["stop"] * (1 - SLIPPAGE), "STOP"
            elif target_hit:
                exit_price, reason = pos["target"] * (1 - SLIPPAGE), "TARGET"
            elif ts >= close_by_day.get(day, ts + pd.Timedelta(days=1)) - pd.Timedelta(minutes=10):
                exit_price, reason = float(bar["Close"]) * (1 - SLIPPAGE), "PRE_CLOSE"

            if exit_price is not None:
                pnl = (exit_price - pos["entry"]) * pos["shares"]
                cash += pos["notional"] + pnl
                closed.append({
                    **pos, "symbol": symbol, "exit_time": ts.isoformat(),
                    "exit_price": exit_price, "exit_reason": reason,
                    "pnl": pnl, "r_multiple": pnl / pos["initial_risk"] if pos["initial_risk"] else None,
                })
                del positions[symbol]

        unrealized = 0.0
        for symbol, pos in positions.items():
            bar = bar_by_symbol.get(symbol)
            mark = float(bar["Close"]) if bar is not None else pos["entry"]
            unrealized += (mark - pos["entry"]) * pos["shares"]
        equity = cash + sum(p["notional"] for p in positions.values()) + unrealized
        day_pnl = equity - session_start_equity
        equity_curve.append({"time": ts.isoformat(), "equity": equity, "daily_pnl": day_pnl})

        for event in by_time.get(ts, []):
            symbol = event["symbol"]
            if symbol in positions:
                rejected["already_open"] += 1
                continue
            if len(positions) >= 3:
                rejected["max_positions"] += 1
                continue
            if day_pnl <= -session_start_equity * 0.015:
                rejected["daily_loss_guard"] += 1
                continue

            # The parity report exports these normalized keys explicitly.
            signal_entry = float(event["entry"])
            entry = float(event.get("entry_price_raw", signal_entry)) * (1 + SLIPPAGE)
            stop = float(event["stop_loss"])
            target = float(event["target"])
            sizing = calculate_position_size(
                account_equity=equity,
                entry_price=entry,
                stop_price=stop,
                direction="BUY",
            )
            if not sizing.get("valid"):
                rejected["invalid_size"] += 1
                continue
            shares = min(int(sizing["shares"]), math.floor(cash / entry))
            if shares <= 0:
                rejected["buying_power"] += 1
                continue
            notional = shares * entry
            risk_amount = shares * abs(entry - stop)
            if risk_amount > equity * 0.005 + 0.01:
                rejected["risk_cap"] += 1
                continue
            validation = validate_trade(
                signal="BUY", account_equity=equity,
                open_positions=len(positions), daily_pnl=day_pnl,
                entry_price=entry, stop_price=stop, target_price=target,
                session_start_equity=session_start_equity,
            )
            if not validation.get("approved"):
                rejected["risk_validation"] += 1
                continue

            cash -= notional
            positions[symbol] = {
                "entry_time": ts.isoformat(), "entry": entry,
                "signal_entry": signal_entry,
                "stop": stop, "target": target, "shares": shares,
                "notional": notional, "initial_risk": risk_amount,
                "signal": event["signal"], "score": event["score"],
            }
            max_open_positions_observed = max(max_open_positions_observed, len(positions))

    for symbol, pos in list(positions.items()):
        frame = bars[symbol]
        ts = frame.index[-1]
        price = float(frame.iloc[-1]["Close"]) * (1 - SLIPPAGE)
        pnl = (price - pos["entry"]) * pos["shares"]
        cash += pos["notional"] + pnl
        closed.append({
            **pos, "symbol": symbol, "exit_time": ts.isoformat(),
            "exit_price": price, "exit_reason": "DATA_END",
            "pnl": pnl, "r_multiple": pnl / pos["initial_risk"] if pos["initial_risk"] else None,
        })

    wins = sum(t["pnl"] > 0 for t in closed)
    losses = sum(t["pnl"] < 0 for t in closed)
    gross_profit = sum(t["pnl"] for t in closed if t["pnl"] > 0)
    gross_loss = -sum(t["pnl"] for t in closed if t["pnl"] < 0)
    net_pnl = sum(t["pnl"] for t in closed)
    ending = starting_equity + net_pnl
    peak = float(starting_equity)
    max_drawdown_pct = 0.0
    for point in equity_curve:
        peak = max(peak, float(point["equity"]))
        if peak > 0:
            max_drawdown_pct = max(max_drawdown_pct, (peak - float(point["equity"])) / peak * 100)
    avg_r = (
        sum(t["r_multiple"] for t in closed if t["r_multiple"] is not None) /
        sum(t["r_multiple"] is not None for t in closed)
        if closed else None
    )
    return {
        "mode": "READ_ONLY_PRODUCTION_PARITY_PORTFOLIO",
        "starting_equity": starting_equity,
        "ending_equity": ending,
        "net_pnl": net_pnl,
        "return_pct": (ending / starting_equity - 1) * 100,
        "closed_trades": len(closed),
        "wins": wins,
        "losses": losses,
        "win_rate_pct": wins / len(closed) * 100 if closed else None,
        "profit_factor": gross_profit / gross_loss if gross_loss else None,
        "expectancy_per_trade": net_pnl / len(closed) if closed else None,
        "average_r_multiple": avg_r,
        "max_drawdown_pct": max_drawdown_pct,
        "max_open_positions_limit": 3,
        "max_open_positions_observed": max_open_positions_observed,
        "risk_per_trade": 0.005,
        "max_daily_loss": 0.015,
        "rejections": dict(rejected),
        "exit_reasons": {
            reason: sum(t["exit_reason"] == reason for t in closed)
            for reason in ("STOP", "TARGET", "PRE_CLOSE", "DATA_END")
        },
        "trades": closed,
        "equity_curve": equity_curve,
        "limitations": [
            "Research-only synthetic $100,000 starting equity; historical production account equity and verified cash flows are unavailable.",
            "Stop and target are the production dynamic structural levels; fill is assumed at next 1m open plus 5 bps and is not a historical broker fill.",
            "Exit uses 5 bps adverse slippage; spread, halts and partial fills are not modeled.",
            "Daily loss guard uses simulated marked-to-market equity.",
            "Data-end liquidation is not a normal strategy exit.",
            "No live trading or broker order calls are made.",
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True)
    parser.add_argument("--cache-dir", default=".intraday_backtest_cache")
    parser.add_argument("--feed", default="iex")
    parser.add_argument("--starting-equity", type=float, default=100000.0)
    parser.add_argument("--output-dir", default="intraday_production_parity_portfolio_output")
    args = parser.parse_args()
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    symbols = {event["symbol"] for event in report.get("events", [])}
    bars = load_bars(Path(args.cache_dir), symbols, args.feed.lower())
    result = run(report, bars, args.starting_equity)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "production_parity_portfolio.json"
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    summary = {k: v for k, v in result.items() if k not in ("trades", "equity_curve")}
    print(json.dumps(summary, indent=2), flush=True)
    print(f"Saved report: {path}", flush=True)


if __name__ == "__main__":
    main()
