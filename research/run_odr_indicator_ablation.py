"""CLI entrypoint for the isolated ODR indicator ablation."""
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from research.odr_indicator_ablation_v1 import run_odr_indicator_ablation

DEFAULT_SYMBOLS = (
    "AAPL ADBE ADI AMAT AMD AMGN AMZN AVGO BKNG COST CSCO GILD GOOGL "
    "INTC INTU ISRG LRCX META MSFT MU NFLX NVDA PANW PEP QCOM SBUX "
    "TSLA TXN HON VRTX"
)


def main():
    symbols = os.getenv("ODR_RESEARCH_SYMBOLS", DEFAULT_SYMBOLS).replace(",", " ").split()
    feed = os.getenv("ODR_RESEARCH_FEED", "sip").strip().lower()
    now = datetime.now(ZoneInfo("America/New_York"))
    result = run_odr_indicator_ablation(symbols, now=now, feed=feed)
    output = Path(os.getenv("ODR_RESEARCH_OUTPUT", "odr_indicator_ablation_report.json"))
    output.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "feed": result["feed"],
        "symbols_requested": result["symbols_requested"],
        "symbols_completed": result["symbols_completed"],
        "coverage_errors": len(result["coverage_errors"]),
        "variants": result["variants"],
        "execution_mode": result["execution_mode"],
        "orders_submitted": result["orders_submitted"],
    }, indent=2))
    if result["symbols_completed"] == 0:
        raise SystemExit("No symbols passed the six-month data coverage gate")


if __name__ == "__main__":
    main()
