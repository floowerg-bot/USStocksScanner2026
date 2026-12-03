"""
INTRADAY PORTFOLIO HISTORY PROBE V1.0

READ-ONLY diagnostic.
GET requests only.
No database writes.
No order submission.
Never enables cash-flow verification.

Purpose:
Inspect Alpaca Portfolio History response using
cashflow_types=ALL and explicit session timestamps.
"""

import os
import sys
import math
import json
import requests

from datetime import datetime, time
from zoneinfo import ZoneInfo


NY = ZoneInfo("America/New_York")

BASE_URL = os.getenv(
    "ALPACA_BASE_URL",
    "https://paper-api.alpaca.markets/v2"
).rstrip("/")

API_KEY = os.getenv("ALPACA_API_KEY")
SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")


def finite_number(value):
    try:
        return (
            not isinstance(value, bool)
            and math.isfinite(float(value))
        )
    except (TypeError, ValueError, OverflowError):
        return False


def fail(message):
    print(json.dumps({
        "status": "FAILED",
        "reason": message,
        "read_only": True,
    }, indent=2))
    sys.exit(1)


def main():

    if not API_KEY or not SECRET_KEY:
        fail("Required Alpaca environment variables are missing")

    now = datetime.now(NY)

    if now.weekday() >= 5:
        fail("Run this probe on a weekday")

    session_start = datetime.combine(
        now.date(),
        time(9, 25),
        tzinfo=NY,
    )

    if now <= session_start:
        fail("Current time is before today's baseline window")

    if not BASE_URL.startswith("https://"):
        fail("Alpaca API URL must use HTTPS")

    url = f"{BASE_URL}/account/portfolio/history"

    params = {
        "start": session_start.isoformat(),
        "end": now.isoformat(),
        "timeframe": "1Min",
        "intraday_reporting": "continuous",
        "pnl_reset": "per_day",
        "cashflow_types": "ALL",
    }

    headers = {
        "APCA-API-KEY-ID": API_KEY,
        "APCA-API-SECRET-KEY": SECRET_KEY,
        "Accept": "application/json",
    }

    try:
        response = requests.get(
            url,
            headers=headers,
            params=params,
            timeout=30,
        )
    except requests.RequestException as exc:
        fail(f"GET request failed: {type(exc).__name__}")

    if response.status_code != 200:
        fail(
            f"Portfolio History HTTP status: "
            f"{response.status_code}"
        )

    try:
        payload = response.json()
    except ValueError:
        fail("Portfolio History returned invalid JSON")

    if not isinstance(payload, dict):
        fail("Unexpected Portfolio History response")

    timestamps = payload.get("timestamp")
    equity = payload.get("equity")
    pnl = payload.get("profit_loss")
    cashflow = payload.get("cashflow")

    if not isinstance(timestamps, list) or not timestamps:
        fail("No timestamp data returned")

    if not isinstance(equity, list):
        fail("Equity array is missing")

    if not isinstance(pnl, list):
        fail("Profit/loss array is missing")

    count = len(timestamps)

    if len(equity) != count or len(pnl) != count:
        fail("Portfolio History arrays have different lengths")

    if not all(finite_number(x) for x in timestamps):
        fail("Invalid timestamps")

    if not all(finite_number(x) for x in equity):
        fail("Invalid equity values")

    if not all(finite_number(x) for x in pnl):
        fail("Invalid P/L values")

    if any(
        timestamps[i] >= timestamps[i + 1]
        for i in range(count - 1)
    ):
        fail("Timestamps are not strictly increasing")

    cashflow_valid = isinstance(cashflow, dict)

    cashflow_types = []
    nonzero_cells = 0

    if cashflow_valid:

        cashflow_types = sorted(cashflow.keys())

        for activity_type, values in cashflow.items():

            if not isinstance(activity_type, str):
                fail("Invalid cashflow activity type")

            if not isinstance(values, list):
                fail("Invalid cashflow values array")

            if len(values) != count:
                fail(
                    f"Cashflow array length mismatch: "
                    f"{activity_type}"
                )

            if not all(finite_number(x) for x in values):
                fail(
                    f"Invalid cashflow values: "
                    f"{activity_type}"
                )

            nonzero_cells += sum(
                1 for value in values
                if float(value) != 0.0
            )

    first_time = datetime.fromtimestamp(
        int(timestamps[0]), NY
    )

    last_time = datetime.fromtimestamp(
        int(timestamps[-1]), NY
    )

    result = {
        "status": "STRUCTURE_VALID",
        "read_only": True,
        "orders_submitted": 0,
        "http_status": response.status_code,
        "timeframe": payload.get("timeframe"),
        "data_points": count,
        "first_timestamp_ny": first_time.isoformat(),
        "last_timestamp_ny": last_time.isoformat(),
        "base_value_present": finite_number(
            payload.get("base_value")
        ),
        "equity_array_valid": True,
        "pnl_array_valid": True,
        "cashflow_field_present": cashflow_valid,
        "cashflow_types_returned": cashflow_types,
        "nonzero_cashflow_cells": nonzero_cells,
        "cashflow_arrays_valid": cashflow_valid,
        "cash_flows_verified": False,
        "risk_guard_enabled": False,
    }

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
