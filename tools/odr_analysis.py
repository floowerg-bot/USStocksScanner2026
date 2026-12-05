#!/usr/bin/env python3
"""Offline ODR backtest analysis. Reads exported JSON only; never connects to Render or Neon."""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
RESOLVED = {"TARGET_HIT", "STOP_HIT"}


def _number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _trades_from_payload(payload):
    """Accept aggregate result JSON or per-symbol Neon export rows."""
    if not isinstance(payload, dict):
        raise ValueError("Input JSON root must be an object")

    direct = payload.get("trades")
    if isinstance(direct, list):
        return [t for t in direct if isinstance(t, dict)]

    collected = []
    per_symbol = payload.get("per_symbol")
    if isinstance(per_symbol, list):
        for item in per_symbol:
            if isinstance(item, dict):
                collected.extend(t for t in item.get("trades", []) if isinstance(t, dict))
        return collected

    rows = payload.get("symbols") or payload.get("records") or payload.get("rows")
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            result = row.get("result", {})
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except json.JSONDecodeError:
                    continue
            if isinstance(result, dict):
                collected.extend(t for t in result.get("trades", []) if isinstance(t, dict))
        return collected

    raise ValueError("No trades, per_symbol, symbols, records, or rows array found")


def _entry_time(trade):
    raw = trade.get("entry_at") or trade.get("signal_at")
    if not raw:
        return None
    try:
        stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return None
        return stamp.astimezone(NY)
    except (TypeError, ValueError):
        return None


def _entry_window(trade):
    stamp = _entry_time(trade)
    if stamp is None:
        return "UNKNOWN"
    minute = stamp.hour * 60 + stamp.minute
    if minute < 570 or minute >= 960:
        return "OUT_OF_SESSION"
    if minute < 600:
        return "09:30-10:00"
    if minute < 660:
        return "10:00-11:00"
    if minute < 720:
        return "11:00-12:00"
    if minute < 840:
        return "12:00-14:00"
    return "14:00-16:00"


def _profit_factor(trades):
    wins = sum(max(0.0, _number(t.get("return_pct")) or 0.0)
               for t in trades if (_number(t.get("return_pct")) or 0.0) > 0)
    losses = abs(sum(min(0.0, _number(t.get("return_pct")) or 0.0)
                     for t in trades if (_number(t.get("return_pct")) or 0.0) < 0))
    if losses == 0:
        return None if wins == 0 else "INF"
    return round(wins / losses, 4)


def _stats(trades):
    resolved = [t for t in trades if str(t.get("status", "")).upper() in RESOLVED]
    targets = [t for t in resolved if str(t.get("status", "")).upper() == "TARGET_HIT"]
    stops = [t for t in resolved if str(t.get("status", "")).upper() == "STOP_HIT"]
    returns = [v for t in resolved if (v := _number(t.get("return_pct"))) is not None]
    all_returns = [v for t in trades if (v := _number(t.get("return_pct"))) is not None]
    mfe = [v for t in trades if (v := _number(t.get("mfe_pct"))) is not None]
    mae = [v for t in trades if (v := _number(t.get("mae_pct"))) is not None]
    return {
        "trades": len(trades),
        "resolved": len(resolved),
        "targets": len(targets),
        "stops": len(stops),
        "expired": sum(str(t.get("status", "")).upper() == "EXPIRED" for t in trades),
        "win_rate_pct": round(len(targets) / len(resolved) * 100, 3) if resolved else None,
        "profit_factor": _profit_factor(resolved),
        "expectancy_pct": round(mean(returns), 5) if returns else None,
        "average_all_trade_return_pct": round(mean(all_returns), 5) if all_returns else None,
        "average_mfe_pct": round(mean(mfe), 5) if mfe else None,
        "average_mae_pct": round(mean(mae), 5) if mae else None,
    }


def _group_stats(trades, key_fn):
    groups = defaultdict(list)
    for trade in trades:
        groups[key_fn(trade)].append(trade)
    return {key: _stats(items) for key, items in sorted(groups.items())}


def analyze_result(payload):
    trades = _trades_from_payload(payload)
    symbols = _group_stats(trades, lambda t: str(t.get("symbol") or "UNKNOWN").upper())
    entry_windows = _group_stats(trades, _entry_window)
    score_buckets = _group_stats(
        trades,
        lambda t: str(t.get("confidence_bucket") or (
            "UNKNOWN" if _number(t.get("score")) is None else
            "70-79" if float(t["score"]) < 80 else
            "80-89" if float(t["score"]) < 90 else "90-100"
        )),
    )
    return {
        "overall": _stats(trades),
        "symbols": symbols,
        "entry_windows": entry_windows,
        "score_buckets": score_buckets,
        "trade_count": len(trades),
        "trades": trades,
    }


def compare_results(baseline_payload, filtered_payload):
    baseline = _trades_from_payload(baseline_payload)
    filtered = _trades_from_payload(filtered_payload)

    def key(t):
        return (
            str(t.get("symbol", "")).upper(),
            str(t.get("session_date", "")),
        )

    base_map = {key(t): t for t in baseline}
    filt_map = {key(t): t for t in filtered}
    common = set(base_map) & set(filt_map)
    base_winners = {k for k, t in base_map.items() if str(t.get("status", "")).upper() == "TARGET_HIT"}
    base_losers = {k for k, t in base_map.items() if str(t.get("status", "")).upper() == "STOP_HIT"}
    kept_winners = len(common & base_winners)
    excluded_losers = len(base_losers - set(filt_map))
    base_stats = _stats(baseline)
    filtered_stats = _stats(filtered)
    return {
        "baseline": base_stats,
        "filtered": filtered_stats,
        "signals_filtered_out": max(0, len(baseline) - len(filtered)),
        "baseline_winners_retained": kept_winners,
        "baseline_winners_total": len(base_winners),
        "baseline_losers_excluded": excluded_losers,
        "baseline_losers_total": len(base_losers),
        "matched_trade_keys": len(common),
        "unmatched_filtered_keys": len(set(filt_map) - set(base_map)),
        "win_rate_change_pp": (
            round(filtered_stats["win_rate_pct"] - base_stats["win_rate_pct"], 3)
            if filtered_stats["win_rate_pct"] is not None and base_stats["win_rate_pct"] is not None else None
        ),
        "expectancy_change_pct": (
            round(filtered_stats["expectancy_pct"] - base_stats["expectancy_pct"], 5)
            if filtered_stats["expectancy_pct"] is not None and base_stats["expectancy_pct"] is not None else None
        ),
        "warning": "Paired retention metrics use (symbol, session_date); ensure both runs use identical dates, data feed, and execution assumptions.",
    }


def _fmt(value):
    return "N/A" if value is None else str(value)


def _markdown_table(rows, columns):
    header = "| " + " | ".join(columns) + " |"
    sep = "| " + " | ".join("---" for _ in columns) + " |"
    body = []
    for row in rows:
        body.append("| " + " | ".join(_fmt(row.get(c)) for c in columns) + " |")
    return "\n".join([header, sep] + body)


def build_report(analysis, comparison=None):
    overall = analysis["overall"]
    lines = [
        "# ODR Backtest Analysis",
        "",
        "> Offline analysis of exported backtest results. No live strategy, Render service, or database is modified.",
        "",
        "## Overall",
        "",
        _markdown_table([overall], [
            "trades", "resolved", "targets", "stops", "expired",
            "win_rate_pct", "profit_factor", "expectancy_pct",
            "average_all_trade_return_pct", "average_mfe_pct", "average_mae_pct",
        ]),
        "",
        "## By symbol",
        "",
        _markdown_table(
            [{"symbol": k, **v} for k, v in analysis["symbols"].items()],
            ["symbol", "trades", "resolved", "targets", "stops", "expired",
             "win_rate_pct", "profit_factor", "expectancy_pct", "average_mfe_pct", "average_mae_pct"],
        ),
        "",
        "## By New York entry time",
        "",
        _markdown_table(
            [{"entry_window": k, **v} for k, v in analysis["entry_windows"].items()],
            ["entry_window", "trades", "resolved", "targets", "stops",
             "win_rate_pct", "profit_factor", "expectancy_pct"],
        ),
        "",
        "## By score bucket",
        "",
        _markdown_table(
            [{"score_bucket": k, **v} for k, v in analysis["score_buckets"].items()],
            ["score_bucket", "trades", "resolved", "targets", "stops",
             "win_rate_pct", "profit_factor", "expectancy_pct"],
        ),
        "",
    ]
    if comparison is not None:
        lines += [
            "## Baseline vs filtered strategy",
            "",
            _markdown_table([comparison], [
                "signals_filtered_out", "baseline_winners_retained", "baseline_winners_total",
                "baseline_losers_excluded", "baseline_losers_total", "matched_trade_keys",
                "win_rate_change_pp", "expectancy_change_pct",
            ]),
            "",
            comparison["warning"],
            "",
        ]
    return "\n".join(lines)


def write_csv(path, rows):
    rows = list(rows)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    columns = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def run(input_path, out_dir, compare_path=None):
    payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
    analysis = analyze_result(payload)
    comparison = None
    if compare_path:
        comparison = compare_results(payload, json.loads(Path(compare_path).read_text(encoding="utf-8")))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "odr_report.md").write_text(build_report(analysis, comparison), encoding="utf-8")
    write_csv(out / "trades.csv", analysis["trades"])
    write_csv(out / "by_symbol.csv", [{"symbol": k, **v} for k, v in analysis["symbols"].items()])
    write_csv(out / "by_entry_window.csv", [{"entry_window": k, **v} for k, v in analysis["entry_windows"].items()])
    write_csv(out / "by_score_bucket.csv", [{"score_bucket": k, **v} for k, v in analysis["score_buckets"].items()])
    machine_summary = {k: v for k, v in analysis.items() if k != "trades"}\n    machine_summary["comparison"] = comparison\n    (out / "analysis.json").write_text(
        json.dumps(machine_summary,
                   indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_json", help="Exported ODR backtest JSON")
    parser.add_argument("--out", default="odr-analysis", help="Output directory")
    parser.add_argument("--compare", help="Optional filtered-strategy JSON for paired comparison")
    args = parser.parse_args()
    output = run(args.input_json, args.out, args.compare)
    print(f"ODR analysis written to: {output.resolve()}")


if __name__ == "__main__":
    main()
