"""Temporary read-only Alpaca SIP historical coverage diagnostic for the 30 ODR symbols."""
import json
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
from intraday_engine import DEFAULT_SYMBOLS
from intraday_odr import fetch_alpaca_1m_history

log = logging.getLogger("intraday.odr_sip_coverage")
NY = ZoneInfo("America/New_York")

def run_odr_sip_coverage_diagnostic():
    started_at = datetime.now(NY)
    overall_started = time.monotonic()
    results = []
    log.info("TEMP ODR SIP diagnostic started symbols=%s period_days=183 feed=sip", len(DEFAULT_SYMBOLS))
    for symbol in DEFAULT_SYMBOLS:
        symbol_started = time.monotonic()
        page_events = []
        try:
            def on_progress(event):
                if event.get("event") == "page_received":
                    page_events.append({
                        "page": event.get("page"),
                        "http_status": event.get("http_status"),
                        "page_bars": event.get("page_bars"),
                        "elapsed_seconds": event.get("elapsed_seconds"),
                    })
            frame, diag = fetch_alpaca_1m_history(
                symbol, now=started_at, days=183,
                progress_callback=on_progress, feed="sip",
            )
            sessions = int(pd.Index(frame.index.tz_convert(NY).date).nunique()) if len(frame) else 0
            span_days = int((frame.index[-1] - frame.index[0]).total_seconds() // 86400) if len(frame) > 1 else 0
            gaps_over_5m = 0
            max_gap_minutes = 0.0
            if len(frame) > 1:
                local_dates = pd.Series(frame.index.tz_convert(NY).date, index=frame.index)
                diffs = frame.index.to_series().diff().dt.total_seconds().div(60)
                same_session = local_dates.eq(local_dates.shift(1))
                intraday_gaps = diffs[(same_session) & (diffs > 5)]
                gaps_over_5m = int(len(intraday_gaps))
                max_gap_minutes = round(float(intraday_gaps.max()), 2) if len(intraday_gaps) else 0.0
            bars = int(len(frame))
            complete = sessions >= 100 and bars >= 30000 and span_days >= 150 and bool(diag.get("coverage_complete"))
            item = {
                "symbol": symbol, "status": "success" if complete else "coverage_gap",
                "feed": "sip", "period_days_requested": 183,
                "bars_rth": bars, "sessions": sessions, "span_days": span_days,
                "first_bar": frame.index[0].isoformat() if bars else None,
                "last_bar": frame.index[-1].isoformat() if bars else None,
                "pages": len(page_events),
                "http_statuses": sorted(set(e["http_status"] for e in page_events if e["http_status"] is not None)),
                "requests": len(page_events), "gaps_over_5m_same_session": gaps_over_5m,
                "max_gap_minutes_same_session": max_gap_minutes,
                "duration_seconds": round(time.monotonic() - symbol_started, 2),
                "coverage_complete": complete,
            }
        except Exception as exc:
            response = getattr(exc, "response", None)
            item = {
                "symbol": symbol, "status": "error", "feed": "sip",
                "period_days_requested": 183, "error": str(exc)[:500],
                "http_status": getattr(response, "status_code", None),
                "pages": len(page_events), "requests": len(page_events),
                "http_statuses": sorted(set(e["http_status"] for e in page_events if e["http_status"] is not None)),
                "duration_seconds": round(time.monotonic() - symbol_started, 2),
            }
        results.append(item)
        log.info("TEMP ODR SIP SYMBOL RESULT: %s", json.dumps(item, sort_keys=True, default=str))
    successful = sum(1 for item in results if item.get("coverage_complete") is True)
    summary = {
        "feed": "sip", "period_days_requested": 183,
        "symbols_requested": len(DEFAULT_SYMBOLS), "symbols_complete": successful,
        "symbols_with_gaps_or_errors": len(results) - successful,
        "total_requests": sum(int(item.get("requests", 0)) for item in results),
        "total_bars_rth": sum(int(item.get("bars_rth", 0)) for item in results),
        "duration_seconds": round(time.monotonic() - overall_started, 2),
        "started_at": started_at.isoformat(), "ended_at": datetime.now(NY).isoformat(),
        "results": results,
    }
    log.info("TEMP ODR SIP 30-SYMBOL DIAGNOSTIC COMPLETE: %s", json.dumps(summary, sort_keys=True, default=str))
    return summary
