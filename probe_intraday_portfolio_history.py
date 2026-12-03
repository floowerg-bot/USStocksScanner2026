
"""
INTRADAY PORTFOLIO HISTORY PROBE V1.3

READ-ONLY diagnostic.
GET requests only.
No database writes.
No order submission.
Never enables cash-flow verification or Risk Guard.
"""

import os
import sys
import math
import json
import requests

from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo


NY = ZoneInfo("America/New_York")
UTC = timezone.utc

BASE_URL = os.getenv(
    "ALPACA_BASE_URL",
    "https://paper-api.alpaca.markets/v2"
).rstrip("/")

API_KEY = os.getenv("ALPACA_API_KEY")
SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")

ACTIVITY_PAGE_SIZE = 100
ACTIVITY_MAX_PAGES = 100
ACTIVITY_LOOKBACK_DAYS = 7

CASH_RELATED_ACTIVITY_TYPES = {
    "CSD", "CSW", "JNLC", "JNLS", "DIV",
    "DIVC", "DIVNRA", "DIVROC", "DIVFR",
    "INT", "FEE", "MA", "NC", "ACATC", "ACATS",
}


def finite_number(value):
    try:
        return (
            not isinstance(value, bool)
            and math.isfinite(float(value))
        )
    except (TypeError, ValueError, OverflowError):
        return False


def decimal_amount(value):
    if isinstance(value, bool) or value is None:
        return None

    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def iso_utc(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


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
        fail(
            f"{label} GET request failed: "
            f"{type(exc).__name__}"
        )

    if response.status_code != 200:
        fail(f"{label} HTTP status: {response.status_code}")

    try:
        return response.json(), response.status_code
    except ValueError:
        fail(f"{label} returned invalid JSON")


def fetch_activities(session, start, end):
    """Fetch all non-trade activities with pagination."""

    url = f"{BASE_URL}/account/activities"

    params = {
        "category": "non_trade_activity",
        "after": iso_utc(start),
        "until": iso_utc(end),
        "direction": "asc",
        "page_size": ACTIVITY_PAGE_SIZE,
    }

    activities = []
    tokens_seen = set()
    pages_fetched = 0

    while True:
        payload, _ = get_json(
            session, url, params, "Account Activities"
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
            fail("Account Activities pagination is missing the last ID")

        if last_id in tokens_seen:
            fail("Account Activities pagination returned a repeated token")

        tokens_seen.add(last_id)

        if pages_fetched >= ACTIVITY_MAX_PAGES:
            fail("Account Activities pagination safety limit reached")

        params["page_token"] = last_id

    ids = [item.get("id") for item in activities]

    if any(not isinstance(item_id, str) or not item_id for item_id in ids):
        fail("Account Activities contains an entry without a valid ID")

    if len(ids) != len(set(ids)):
        fail("Account Activities returned duplicate activity IDs")

    return activities, pages_fetched


def fetch_jnlc_activities(session, start, end):
    """
    Fetch JNLC entries directly using Alpaca's typed endpoint.
    GET only. Only an allowlist of non-secret fields is returned.
    """

    url = f"{BASE_URL}/account/activities/JNLC"

    params = {
        "after": iso_utc(start),
        "until": iso_utc(end),
        "direction": "asc",
        "page_size": ACTIVITY_PAGE_SIZE,
    }

    records = []
    tokens_seen = set()
    pages_fetched = 0

    while True:
        payload, _ = get_json(
            session, url, params, "JNLC Activities"
        )

        if not isinstance(payload, list):
            fail("JNLC Activities response is not a JSON array")

        if any(not isinstance(item, dict) for item in payload):
            fail("JNLC Activities contains a non-object entry")

        pages_fetched += 1
        records.extend(payload)

        if len(payload) < ACTIVITY_PAGE_SIZE:
            break

        last_id = payload[-1].get("id")

        if not isinstance(last_id, str) or not last_id.strip():
            fail("JNLC pagination is missing the last activity ID")

        if last_id in tokens_seen:
            fail("JNLC pagination returned a repeated token")

        tokens_seen.add(last_id)

        if pages_fetched >= ACTIVITY_MAX_PAGES:
            fail("JNLC pagination safety limit reached")

        params["page_token"] = last_id

    ids = [item.get("id") for item in records]

    if any(not isinstance(item_id, str) or not item_id for item_id in ids):
        fail("JNLC response contains an entry without a valid ID")

    if len(ids) != len(set(ids)):
        fail("JNLC response contains duplicate activity IDs")

    safe_fields = (
        "id", "activity_type", "date", "created_at",
        "updated_at", "net_amount", "description",
        "status", "journal_type", "entry_type",
        "transfer_type", "symbol", "qty", "price",
        "side", "type", "transaction_time",
    )

    details = [
        {
            key: item[key]
            for key in safe_fields
            if key in item and item[key] is not None
        }
        for item in records
    ]

    total = Decimal("0")
    valid_amounts = 0
    invalid_amounts = 0

    for item in records:
        amount = decimal_amount(item.get("net_amount"))

        if amount is None:
            invalid_amounts += 1
        else:
            total += amount
            valid_amounts += 1

    return {
        "endpoint": "/account/activities/JNLC",
        "activity_type_requested": "JNLC",
        "activity_count": len(records),
        "pages_fetched": pages_fetched,
        "query_complete": True,
        "query_start_utc": iso_utc(start),
        "query_end_utc": iso_utc(end),
        "net_amount_total": round(float(total), 8),
        "valid_net_amount_count": valid_amounts,
        "missing_or_invalid_net_amount_count": invalid_amounts,
        "records": details,
        "note": (
            "JNLC is a cash journal entry type. The record details "
            "alone do not establish whether the journal is an external "
            "deposit, withdrawal, internal transfer, or profit. "
            "No reconciliation or cash-flow certification is performed."
        ),
    }


def validate_portfolio_history(payload):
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
    cashflow_totals = {}
    nonzero_cells = 0

    if cashflow_valid:
        cashflow_types = sorted(cashflow.keys())

        for activity_type, values in cashflow.items():
            if not isinstance(activity_type, str):
                fail("Invalid Portfolio History cashflow activity type")

            if not isinstance(values, list) or len(values) != count:
                fail(
                    "Portfolio History cashflow array length mismatch: "
                    f"{activity_type}"
                )

            if not all(finite_number(x) for x in values):
                fail(
                    "Invalid Portfolio History cashflow values: "
                    f"{activity_type}"
                )

            cashflow_totals[activity_type] = round(
                sum(float(value) for value in values), 8
            )

            nonzero_cells += sum(
                1 for value in values if float(value) != 0.0
            )

    first_time = datetime.fromtimestamp(int(timestamps[0]), NY)
    last_time = datetime.fromtimestamp(int(timestamps[-1]), NY)

    return {
        "http_status": 200,
        "timeframe": payload.get("timeframe"),
        "data_points": count,
        "first_timestamp_ny": first_time.isoformat(),
        "last_timestamp_ny": last_time.isoformat(),
        "base_value_present": finite_number(payload.get("base_value")),
        "equity_array_valid": True,
        "pnl_array_valid": True,
        "cashflow_field_present": cashflow_valid,
        "cashflow_types_returned": cashflow_types,
        "cashflow_totals_by_type": cashflow_totals,
        "nonzero_cashflow_cells": nonzero_cells,
        "cashflow_arrays_valid": cashflow_valid,
    }


def summarize_activities(activities):
    totals_by_type = defaultdict(Decimal)
    counts_by_type = defaultdict(int)
    missing_amount_types = set()
    cash_related_totals = defaultdict(Decimal)

    all_amounts_valid = True
    total_net_amount = Decimal("0")
    valid_amount_count = 0

    dates_seen = set()
    unknown_types = set()

    for item in activities:
        activity_type = str(
            item.get("activity_type") or "UNKNOWN"
        ).upper()

        counts_by_type[activity_type] += 1

        activity_date = item.get("date")

        if isinstance(activity_date, str) and activity_date:
            dates_seen.add(activity_date[:10])

        if activity_type == "UNKNOWN":
            unknown_types.add(activity_type)

        amount = decimal_amount(item.get("net_amount"))

        if amount is None:
            all_amounts_valid = False
            missing_amount_types.add(activity_type)
            continue

        total_net_amount += amount
        totals_by_type[activity_type] += amount
        valid_amount_count += 1

        if activity_type in CASH_RELATED_ACTIVITY_TYPES:
            cash_related_totals[activity_type] += amount

    return {
        "activity_count": len(activities),
        "activity_types_returned": sorted(counts_by_type.keys()),
        "activity_counts_by_type": dict(sorted(counts_by_type.items())),
        "net_amount_totals_by_type": {
            key: round(float(value), 8)
            for key, value in sorted(totals_by_type.items())
        },
        "cash_related_types_returned": sorted(
            key for key in counts_by_type
            if key in CASH_RELATED_ACTIVITY_TYPES
        ),
        "cash_related_net_amounts_by_type": {
            key: round(float(value), 8)
            for key, value in sorted(cash_related_totals.items())
        },
        "unknown_activity_types": sorted(unknown_types),
        "all_net_amounts_valid": (
            all_amounts_valid
            and valid_amount_count == len(activities)
        ),
        "activities_with_net_amount": valid_amount_count,
        "activities_missing_net_amount": (
            len(activities) - valid_amount_count
        ),
        "missing_net_amount_activity_types": sorted(
            missing_amount_types
        ),
        "net_amount_total_all_activity_types": round(
            float(total_net_amount), 8
        ),
        "activity_dates_returned": sorted(dates_seen),
        "empty_result_means_no_activities_returned": (
            len(activities) == 0
        ),
    }


def main():
    if not API_KEY or not SECRET_KEY:
        fail("Required Alpaca environment variables are missing")

    now_ny = datetime.now(NY)

    if now_ny.weekday() >= 5:
        fail("Run this probe on a weekday")

    session_start_ny = datetime.combine(
        now_ny.date(),
        time(9, 25),
        tzinfo=NY,
    )

    if now_ny <= session_start_ny:
        fail("Current time is before today's baseline window")

    if not BASE_URL.startswith("https://"):
        fail("Alpaca API URL must use HTTPS")

    session_start_utc = session_start_ny.astimezone(UTC)
    now_utc = now_ny.astimezone(UTC)

    activity_start_utc = (
        session_start_utc - timedelta(days=ACTIVITY_LOOKBACK_DAYS)
    )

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
        "start": iso_utc(session_start_utc),
        "end": iso_utc(now_utc),
        "timeframe": "1Min",
        "intraday_reporting": "continuous",
        "pnl_reset": "per_day",
        "cashflow_types": "ALL",
    }

    history_payload, history_status = get_json(
        session,
        history_url,
        history_params,
        "Portfolio History",
    )

    portfolio_summary = validate_portfolio_history(history_payload)
    portfolio_summary["http_status"] = history_status

    # 2) General non-trade activities.
    activities, activity_pages = fetch_activities(
        session,
        activity_start_utc,
        now_utc,
    )

    # 3) Dedicated JNLC lookup.
    jnlc_summary = fetch_jnlc_activities(
        session,
        activity_start_utc,
        now_utc,
    )

    activity_summary = summarize_activities(activities)
    activity_summary.update({
        "endpoint": "/account/activities",
        "category": "non_trade_activity",
        "lookback_days": ACTIVITY_LOOKBACK_DAYS,
        "query_start_utc": iso_utc(activity_start_utc),
        "query_end_utc": iso_utc(now_utc),
        "pages_fetched": activity_pages,
        "query_complete": True,
    })

    result = {
        "status": "STRUCTURE_VALID",
        "probe_version": "1.3",
        "read_only": True,
        "orders_submitted": 0,
        "database_writes": 0,
        "portfolio_history": portfolio_summary,
        "account_activities": activity_summary,
        "jnlc_dedicated_lookup": jnlc_summary,
        "cross_source_reconciliation": {
            "status": "NOT_PERFORMED",
            "reason": (
                "Activity records and Portfolio History cashflow "
                "series have not been proven to share identical "
                "date, timing, and classification semantics."
            ),
        },
        "cash_flows_verified": False,
        "risk_guard_enabled": False,
        "note": (
            "A complete empty activity response means only that "
            "no activities were returned by this query. It does "
            "not prove that cash flows were zero. Activity totals "
            "are diagnostic and are not approved for P/L or risk "
            "calculations."
        ),
    }

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
