
"""
INTRADAY PORTFOLIO HISTORY PROBE V1.1

READ-ONLY diagnostic.
GET requests only.
No database writes.
No order submission.
Never enables cash-flow verification.

Purpose:
1. Inspect Alpaca Portfolio History.
2. Independently inspect non-trade Account Activities for the
   same baseline-to-now interval, including cash-related activity.
3. Report completeness and structure without enabling Risk Guard.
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

ACTIVITY_PAGE_SIZE = 100
ACTIVITY_MAX_PAGES = 100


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
        "orders_submitted": 0,
        "database_writes": 0,
        "cash_flows_verified": False,
        "risk_guard_enabled": False,
    }, indent=2))
    sys.exit(1)


def get_json(session, url, params, label):
    try:
        response = session.get(
            url,
            params=params,
            timeout=30,
        )
    except requests.RequestException as exc:
        fail(f"{label} GET request failed: {type(exc).__name__}")

    if response.status_code != 200:
        fail(f"{label} HTTP status: {response.status_code}")

    try:
        return response.json(), response.status_code
    except ValueError:
        fail(f"{label} returned invalid JSON")


def fetch_non_trade_activities(session, start, end):
    """
    Fetch every non-trade activity created after baseline and
    before the probe end time. Uses Alpaca's documented page_token
    pagination. A capped/incomplete scan is treated as failure.
    """
    url = f"{BASE_URL}/account/activities"

    params = {
        "category": "non_trade_activity",
        "after": start.isoformat(),
        "until": end.isoformat(),
        "direction": "asc",
        "page_size": ACTIVITY_PAGE_SIZE,
    }

    activities = []
    page_tokens_seen = set()
    pages_fetched = 0

    while True:
        payload, _ = get_json(
            session,
            url,
            params,
            "Account Activities",
        )

        if not isinstance(payload, list):
            fail("Account Activities response is not a JSON array")

        if any(not isinstance(item, dict) for item in payload):
            fail("Account Activities contains a non-object entry")

        pages_fetched += 1
        activities.extend(payload)

        if len(payload) < ACTIVITY_PAGE_SIZE:
            break

        last_id = payload[-1].get("id")

        if not isinstance(last_id, str) or not last_id.strip():
            fail("Account Activities pagination is missing the last activity ID")

        if last_id in page_tokens_seen:
            fail("Account Activities pagination returned a repeated page token")

        page_tokens_seen.add(last_id)

        if pages_fetched >= ACTIVITY_MAX_PAGES:
            fail("Account Activities pagination safety limit reached; results may be incomplete")

        params["page_token"] = last_id

    ids = [item.get("id") for item in activities]

    if any(not isinstance(item_id, str) or not item_id for item_id in ids):
        fail("Account Activities contains an entry without a valid ID")

    if len(ids) != len(set(ids)):
        fail("Account Activities pagination returned duplicate activity IDs")

    return activities, pages_fetched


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

    headers = {
        "APCA-API-KEY-ID": API_KEY,
        "APCA-API-SECRET-KEY": SECRET_KEY,
        "Accept": "application/json",
    }

    session = requests.Session()
    session.headers.update(headers)

    # 1) Portfolio History: GET only.
    history_url = f"{BASE_URL}/account/portfolio/history"

    history_params = {
        "start": session_start.isoformat(),
        "end": now.isoformat(),
        "timeframe": "1Min",
        "intraday_reporting": "continuous",
        "pnl_reset": "per_day",
        "cashflow_types": "ALL",
    }

    payload, history_status = get_json(
        session,
        history_url,
        history_params,
        "Portfolio History",
    )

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

    portfolio_cashflow_valid = isinstance(cashflow, dict)
    portfolio_cashflow_types = []
    portfolio_nonzero_cells = 0

    if portfolio_cashflow_valid:
        portfolio_cashflow_types = sorted(cashflow.keys())

        for activity_type, values in cashflow.items():

            if not isinstance(activity_type, str):
                fail("Invalid Portfolio History cashflow activity type")

            if not isinstance(values, list):
                fail("Invalid Portfolio History cashflow values array")

            if len(values) != count:
                fail(
                    "Portfolio History cashflow array length mismatch: "
                    f"{activity_type}"
                )

            if not all(finite_number(x) for x in values):
                fail(
                    "Invalid Portfolio History cashflow values: "
                    f"{activity_type}"
                )

            portfolio_nonzero_cells += sum(
                1 for value in values
                if float(value) != 0.0
            )

    # 2) Independent Account Activities check: non-trade activities only.
    activities, activity_pages = fetch_non_trade_activities(
        session,
        session_start,
        now,
    )

    activity_types = sorted({
        str(item.get("activity_type", "UNKNOWN"))
        for item in activities
    })

    activity_amounts_valid = True
    activity_net_amount_total = 0.0
    activities_with_amount = 0
    missing_amount_types = []

    for item in activities:
        amount = item.get("net_amount")

        if not finite_number(amount):
            activity_amounts_valid = False
            missing_amount_types.append(
                str(item.get("activity_type", "UNKNOWN"))
            )
            continue

        activity_net_amount_total += float(amount)
        activities_with_amount += 1

    activity_amounts_valid = (
        activity_amounts_valid
        and activities_with_amount == len(activities)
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
        "database_writes": 0,
        "portfolio_history": {
            "http_status": history_status,
            "timeframe": payload.get("timeframe"),
            "data_points": count,
            "first_timestamp_ny": first_time.isoformat(),
            "last_timestamp_ny": last_time.isoformat(),
            "base_value_present": finite_number(
                payload.get("base_value")
            ),
            "equity_array_valid": True,
            "pnl_array_valid": True,
            "cashflow_field_present": portfolio_cashflow_valid,
            "cashflow_types_returned": portfolio_cashflow_types,
            "nonzero_cashflow_cells": portfolio_nonzero_cells,
            "cashflow_arrays_valid": portfolio_cashflow_valid,
        },
        "account_activities": {
            "endpoint": "/account/activities",
            "category": "non_trade_activity",
            "query_start": session_start.isoformat(),
            "query_end": now.isoformat(),
            "query_complete": True,
            "pages_fetched": activity_pages,
            "activity_count": len(activities),
            "activity_types_returned": activity_types,
            "all_net_amounts_valid": activity_amounts_valid,
            "activities_with_net_amount": activities_with_amount,
            "activities_missing_net_amount": len(activities) - activities_with_amount,
            "missing_net_amount_activity_types": sorted(
                set(missing_amount_types)
            ),
            "net_amount_total": round(activity_net_amount_total, 8),
            "empty_result_means_no_activities_returned": (
                len(activities) == 0
            ),
        },
        "cash_flows_verified": False,
        "risk_guard_enabled": False,
        "note": (
            "Account Activities is an independent diagnostic source. "
            "A complete query does not by itself authorize cash-flow "
            "verification or Risk Guard activation."
        ),
    }

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
