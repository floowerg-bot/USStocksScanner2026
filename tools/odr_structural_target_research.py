"""Replay existing ODR signals with structural targets; no live/DB access."""
import argparse
import json
import os
import sys
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from odr_structural_targets import select_structural_target

COST_RATE = 0.001  # 5 bps entry + 5 bps exit, matching the source replay.


def load_market(path):
    raw = pd.read_csv(path, compression="gzip")
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=True)
    frames = {}
    bars15 = {}
    for feed in ("iex", "sip"):
        cols = [f"{feed}_{x}" for x in ("open", "high", "low", "close", "volume")]
        part = raw[["timestamp", "symbol"] + cols].copy()
        part.columns = ["timestamp", "symbol", "open", "high", "low", "close", "volume"]
        part = part.dropna(subset=["open", "high", "low", "close"])
        part["ny_date"] = part["timestamp"].dt.tz_convert("America/New_York").dt.date
        for symbol, group in part.groupby("symbol", sort=False):
            minute_days = {d: g.sort_values("timestamp") for d, g in group.groupby("ny_date")}
            frames[(feed, symbol)] = minute_days
            indexed = group.set_index("timestamp").sort_index()
            b = indexed.resample("15min", label="left", closed="left").agg(
                open=("open", "first"), high=("high", "max"), low=("low", "min"),
                close=("close", "last"), volume=("volume", "sum")
            ).dropna(subset=["open", "high", "low", "close"])
            ny = b.index.tz_convert("America/New_York")
            mins = ny.hour * 60 + ny.minute
            bars15[(feed, symbol)] = b.loc[(mins >= 570) & (mins < 960)]
    return frames, bars15


def run(trades_path, market_path, output_dir):
    trades = pd.read_csv(trades_path)
    minute_days, bars15 = load_market(market_path)
    rows = []
    for trade in trades.itertuples(index=False):
        feed, symbol = trade.feed, trade.symbol
        session_date = pd.Timestamp(trade.session_date).date()
        day = minute_days.get((feed, symbol), {}).get(session_date)
        if day is None:
            rows.append({"feed": feed, "symbol": symbol, "accepted": False,
                         "status": "DATA_MISSING", "return_pct": 0.0})
            continue
        entry_at = pd.Timestamp(trade.entry_at)
        future = day.loc[day.timestamp >= entry_at]
        decision = select_structural_target(
            bars15.get((feed, symbol)), trade.signal_at, float(trade.entry),
            float(trade.stop), min_rr=1.5, lookback_sessions=20
        )
        if not decision["accepted"] or future.empty:
            rows.append({
                "feed": feed, "symbol": symbol, "session_date": str(session_date),
                "accepted": False, "target": decision.get("target"),
                "risk_reward": decision.get("risk_reward"), "target_source": decision.get("source"),
                "status": "REJECTED", "return_pct": 0.0, "reason": decision.get("reason")
            })
            continue
        target = float(decision["target"])
        stop = float(trade.stop)
        status, raw_exit = "EXPIRED", float(future.close.iloc[-1])
        for bar in future.itertuples(index=False):
            if float(bar.low) <= stop:
                status, raw_exit = "STOP_HIT", stop
                break
            if float(bar.high) >= target:
                status, raw_exit = "TARGET_HIT", target
                break
        exit_fill = raw_exit * (1 - COST_RATE)
        net = (exit_fill / float(trade.entry) - 1) * 100
        rows.append({
            "feed": feed, "symbol": symbol, "session_date": str(session_date),
            "accepted": True, "entry": float(trade.entry), "target": target, "stop": stop,
            "risk_reward": decision["risk_reward"], "target_source": decision.get("source"),
            "status": status, "return_pct": round(net, 5), "reason": decision.get("reason")
        })

    result = pd.DataFrame(rows)
    os.makedirs(output_dir, exist_ok=True)
    result.to_csv(os.path.join(output_dir, "odr_structural_target_trades.csv"), index=False)
    summary = {"method": "lower edge of nearest confirmed 15m resistance zone or previous completed session resistance zone",
               "min_reward_risk": 1.5, "lookback_sessions": 20,
               "costs": "5 bps slippage per side; no fees; stop takes precedence on same bar",
               "signals": len(result), "feeds": {}}
    for feed, group in result.groupby("feed"):
        accepted = group[group.accepted == True]
        resolved = accepted[accepted.status.isin(["TARGET_HIT", "STOP_HIT"])]
        summary["feeds"][feed] = {
            "signals": int(len(group)), "accepted": int(len(accepted)),
            "rejected": int((group.status == "REJECTED").sum()),
            "targets": int((accepted.status == "TARGET_HIT").sum()),
            "stops": int((accepted.status == "STOP_HIT").sum()),
            "expired": int((accepted.status == "EXPIRED").sum()),
            "resolved_win_rate_pct": round((accepted.status == "TARGET_HIT").sum() / len(resolved) * 100, 3) if len(resolved) else None,
            "average_net_return_accepted_pct": round(accepted.return_pct.mean(), 5) if len(accepted) else None,
            "average_net_return_per_signal_pct": round(group.return_pct.sum() / len(group), 5) if len(group) else None,
            "expectancy_resolved_pct": round(resolved.return_pct.mean(), 5) if len(resolved) else None,
            "average_reward_risk": round(accepted.risk_reward.mean(), 3) if len(accepted) else None,
        }
    with open(os.path.join(output_dir, "odr_structural_target_summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trades", required=True)
    parser.add_argument("--market", required=True)
    parser.add_argument("--output", default="comparison-output")
    args = parser.parse_args()
    run(args.trades, args.market, args.output)
