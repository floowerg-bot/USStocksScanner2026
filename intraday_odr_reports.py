"""Read-only reconstruction of ODR backtest reports from durable per-symbol rows."""
from __future__ import annotations

from typing import Any

import intraday_odr as odr


def _json_object(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        import json
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _number_values(trades, key):
    values = []
    for trade in trades:
        value = trade.get(key)
        if value is None:
            continue
        try:
            values.append(float(value))
        except (TypeError, ValueError):
            continue
    return values


def reconstruct_odr_backtest_report(requested_symbols, persisted_rows, feed=None):
    """Rebuild the normal ODR aggregate without fetching market data or writing state.

    A symbol counts as accounted for only when its durable row is either a valid
    completed result or an explicit coverage_gap record. Missing/invalid rows
    fail closed and are never silently interpreted as zero-trade symbols.
    """
    requested = list(dict.fromkeys(
        str(symbol).strip().upper() for symbol in (requested_symbols or [])
        if str(symbol).strip()
    ))
    rows = {}
    for raw in persisted_rows or []:
        row = dict(raw or {})
        symbol = str(row.get("symbol") or "").strip().upper()
        if symbol:
            rows[symbol] = row

    per_symbol = []
    coverage_errors = []
    missing_symbols = []
    for symbol in requested:
        row = rows.get(symbol)
        if row is None:
            missing_symbols.append(symbol)
            continue
        status = str(row.get("status") or "").strip().lower()
        coverage = _json_object(row.get("coverage"))
        result = _json_object(row.get("result"))
        if status == "completed" and isinstance(result.get("trades"), list):
            result.setdefault("symbol", symbol)
            per_symbol.append(result)
        elif status == "coverage_gap":
            coverage.setdefault("symbol", symbol)
            coverage.setdefault("error", "Historical coverage was not sufficient.")
            coverage_errors.append(coverage)
        else:
            missing_symbols.append(symbol)

    trades = [
        trade
        for symbol_result in per_symbol
        for trade in (symbol_result.get("trades") or [])
        if isinstance(trade, dict)
    ]
    resolved = [
        trade for trade in trades
        if trade.get("status") in ("TARGET_HIT", "STOP_HIT")
    ]
    wins = [trade for trade in resolved if trade.get("status") == "TARGET_HIT"]
    stops = [trade for trade in resolved if trade.get("status") == "STOP_HIT"]
    returns = _number_values(trades, "return_pct")
    mfe = _number_values(trades, "mfe_pct")
    mae = _number_values(trades, "mae_pct")
    target_times = _number_values(
        [trade for trade in wins if trade.get("time_to_target_minutes") is not None],
        "time_to_target_minutes",
    )

    confidence = {}
    for bucket in ("70-79", "80-89", "90-100"):
        subset = [trade for trade in trades if trade.get("confidence_bucket") == bucket]
        subset_resolved = [
            trade for trade in subset
            if trade.get("status") in ("TARGET_HIT", "STOP_HIT")
        ]
        subset_wins = [
            trade for trade in subset_resolved
            if trade.get("status") == "TARGET_HIT"
        ]
        subset_returns = _number_values(subset_resolved, "return_pct")
        confidence[bucket] = {
            "trades": len(subset),
            "targets": len(subset_wins),
            "stops": len(subset_resolved) - len(subset_wins),
            "expired": sum(trade.get("status") == "EXPIRED" for trade in subset),
            "win_rate_pct": round(len(subset_wins) / len(subset_resolved) * 100, 3)
            if subset_resolved else None,
            "expectancy_pct": round(sum(subset_returns) / len(subset_returns), 5)
            if subset_returns else None,
        }

    accounted = len(per_symbol) + len(coverage_errors)
    complete = bool(requested) and accounted == len(requested) and not missing_symbols
    has_coverage_gaps = bool(coverage_errors)
    if not complete:
        report_status = "INCOMPLETE_PERSISTENCE"
    elif has_coverage_gaps:
        report_status = "RECOVERED_WITH_COVERAGE_GAPS"
    else:
        report_status = "RECOVERED_COMPLETE"

    selected_feed = str(feed or "").strip().lower() or next(
        (
            str(_json_object(row.get("coverage")).get("feed") or "").lower()
            for row in rows.values()
            if _json_object(row.get("coverage")).get("feed")
        ),
        "unknown",
    )
    return {
        "report_status": report_status,
        "report_complete": complete,
        "success": complete and not has_coverage_gaps and bool(per_symbol),
        "period_days": odr.HISTORY_DAYS,
        "feed": selected_feed,
        "symbols_requested": len(requested),
        "symbols_persisted": accounted,
        "symbols_backtested": len(per_symbol),
        "coverage_errors": coverage_errors,
        "missing_symbols": missing_symbols,
        "total_trades": len(trades),
        "resolved_trades": len(resolved),
        "target_hits": len(wins),
        "stop_hits": len(stops),
        "failed_signal_rate_pct": round(len(stops) / len(resolved) * 100, 3)
        if resolved else None,
        "expired": sum(trade.get("status") == "EXPIRED" for trade in trades),
        "win_rate_pct": round(len(wins) / len(resolved) * 100, 3)
        if resolved else None,
        "average_return_pct": round(sum(returns) / len(returns), 5) if returns else None,
        "expectancy_pct_per_trade": round(
            sum(_number_values(resolved, "return_pct")) / len(resolved), 5
        ) if resolved else None,
        "average_mfe_pct": round(sum(mfe) / len(mfe), 5) if mfe else None,
        "average_mae_pct": round(sum(mae) / len(mae), 5) if mae else None,
        "average_time_to_target_minutes": round(
            sum(target_times) / len(target_times), 2
        ) if target_times else None,
        "confidence_breakdown": confidence,
        # Older durable rows may predate paired-exit persistence. Never render
        # empty/default variant metrics as if they were measured results.
        "exit_variant_analysis": (
            odr._merge_odr_exit_variant_summaries(per_symbol)
            if per_symbol and all(
                isinstance(item.get("exit_variant_analysis"), dict)
                and item.get("exit_variant_analysis")
                for item in per_symbol
            ) else {}
        ),
        "exit_variant_analysis_available": bool(per_symbol) and all(
            isinstance(item.get("exit_variant_analysis"), dict)
            and bool(item.get("exit_variant_analysis"))
            for item in per_symbol
        ),
        "slippage_bps_per_side": odr.SLIPPAGE_BPS,
        "fee_bps_per_side": odr.FEE_BPS,
        "per_symbol": per_symbol,
        "execution_mode": "READ_ONLY",
        "orders_submitted": 0,
        "reconstructed_from_persisted_symbols": True,
        "methodology": {
            "lookahead": False,
            "scan_cadence": "Every five minutes, matching production ODR scan cadence",
            "entry": "Next 1-minute bar open after confirmed signal",
            "costs": "Configured slippage and fees applied on both entry and exit",
            "same_bar_target_stop": "STOP_HIT takes precedence",
            "failed_signal_proxy": "STOP_HIT rate among resolved confirmations; not a claim about every false WATCH",
            "unresolved": "Expired at session close and excluded from resolved win rate",
            "exit_variants": "Exploratory paired replay on identical confirmed entries; diagnostic scenarios only.",
        },
    }
