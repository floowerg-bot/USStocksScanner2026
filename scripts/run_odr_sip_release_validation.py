"""Run a complete six-month ODR SIP validation without writing to Neon or sending Telegram messages."""
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from intraday_odr import run_odr_six_month_backtest

SYMBOLS = [
    "AAPL", "ADBE", "ADI", "AMAT", "AMD", "AMGN", "AMZN", "AVGO",
    "BKNG", "COST", "CSCO", "GILD", "GOOGL", "HON", "INTC", "INTU",
    "ISRG", "LRCX", "META", "MSFT", "MU", "NFLX", "NVDA", "PANW",
    "PEP", "QCOM", "SBUX", "TSLA", "TXN", "VRTX",
]
OUTPUT = Path("odr_sip_release_validation.json")


def progress(event):
    safe = {
        key: value for key, value in event.items()
        if key not in {"api_key", "secret", "headers"}
    }
    print("ODR_VALIDATION_PROGRESS " + json.dumps(safe, default=str), flush=True)


def main():
    if not os.getenv("ALPACA_API_KEY") or not os.getenv("ALPACA_SECRET_KEY"):
        raise RuntimeError(
            "Missing ALPACA_API_KEY / ALPACA_SECRET_KEY GitHub Actions secrets; "
            "no historical data request was made."
        )

    started = datetime.now(ZoneInfo("America/New_York"))
    print(
        "Starting read-only six-month ODR SIP validation for "
        + str(len(SYMBOLS)) + " fixed-universe symbols.",
        flush=True,
    )
    result = run_odr_six_month_backtest(
        SYMBOLS,
        now=started,
        progress_callback=progress,
        feed="sip",
    )
    report = {
        "validation_type": "ODR_SIX_MONTH_SIP_RELEASE_GATE",
        "started_at": started.isoformat(),
        "completed_at": datetime.now(ZoneInfo("America/New_York")).isoformat(),
        "requested_universe": SYMBOLS,
        "requested_symbols": len(SYMBOLS),
        "result": result,
        "safety": {
            "database_writes": False,
            "telegram_messages": False,
            "orders_submitted": 0,
            "execution_mode": "READ_ONLY",
        },
    }
    OUTPUT.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(
        "ODR_VALIDATION_SUMMARY "
        + json.dumps({
            "success": result.get("success"),
            "feed": result.get("feed"),
            "symbols_requested": result.get("symbols_requested"),
            "symbols_backtested": result.get("symbols_backtested"),
            "coverage_errors": result.get("coverage_errors"),
            "total_trades": result.get("total_trades"),
            "resolved_trades": result.get("resolved_trades"),
            "target_hits": result.get("target_hits"),
            "stop_hits": result.get("stop_hits"),
            "win_rate_pct": result.get("win_rate_pct"),
            "expectancy_pct_per_trade": result.get("expectancy_pct_per_trade"),
        }, default=str),
        flush=True,
    )
    return 0 if result.get("success") and result.get("symbols_backtested") == len(SYMBOLS) else 2


if __name__ == "__main__":
    sys.exit(main())
