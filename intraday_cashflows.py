
"""
INTRADAY CASH FLOWS V1.0

Read-only Alpaca account activity reader.

Features:
- Reads non-trade account activities.
- Uses the existing Alpaca API credentials.
- Handles pagination and duplicate detection.
- Verifies activity timestamps and amounts.
- Recognizes documented external cash-flow types.
- Blocks verification for ambiguous or unknown activities.

SECURITY:
- GET requests only.
- No orders or account modifications.
- No assumption that missing activities mean zero cash flow.
"""

import os
import math
import logging
import requests

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation


logger = logging.getLogger(__name__)

BASE_URL = os.getenv(
    "ALPACA_BASE_URL",
    "https://paper-api.alpaca.markets/v2",
).rstrip("/")

API_KEY = os.getenv("ALPACA_API_KEY")
SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")

PAGE_SIZE = 100
MAX_PAGES = 100
REQUEST_TIMEOUT = 20

SESSION = requests.Session()


# ==========================================================
# ACTIVITY CLASSIFICATION
# ==========================================================

# External cash movements.
# The signed net_amount is used as returned by Alpaca.
CASH_FLOW_TYPES = {
    "CSD",
    "CSW",
    "ACATC",
}


# Known activities that are not external deposits,
# withdrawals, or cash transfers.
#
# These are deliberately separate from CASH_FLOW_TYPES.
# Any activity not listed in either set blocks verification.
KNOWN_NON_CASH_FLOW_TYPES = {
    "CFEE",
    "CGD",
    "CIL",
    "DIV",
    "DIVCGL",
    "DIVCGS",
    "DIVFEE",
    "DIVFT",
    "DIVNRA",
    "DIVROC",
    "DIVTW",
    "DIVTXEX",
    "DIVWH",
    "FEE",
    "INT",
    "INTNRA",
    "INTTW",
    "MA",
    "NC",
    "OPASN",
    "OPCA",
    "OPCSH",
    "OPEXC",
    "OPEXP",
    "OPTRD",
    "PTC",
    "PTR",
    "REO",
    "REORG",
    "SC",
    "SPIN",
    "SPLIT",
    "SSO",
    "SSP",
    "SUB",
    "VOF",
    "WH",
    "FIMAT",
    "FXCNV",
    "FXTRD",
    "INVPNL",
}


# ==========================================================
# VALIDATION
# ==========================================================

def _parse_datetime(value, field_name):
    if not isinstance(value, datetime):
        raise ValueError(
            f"{field_name} must be a datetime"
        )

    if value.tzinfo is None:
        raise ValueError(
            f"{field_name} must be timezone-aware"
        )

    return value.astimezone(timezone.utc)


def _iso_utc(value):
    return (
        value.astimezone(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _parse_amount(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("Invalid activity net_amount")

    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Invalid activity net_amount")

    if not amount.is_finite():
        raise ValueError("Non-finite activity net_amount")

    return amount


def _headers():
    if not API_KEY or not SECRET_KEY:
        raise RuntimeError(
            "Missing Alpaca API credentials"
        )

    return {
        "APCA-API-KEY-ID": API_KEY,
        "APCA-API-SECRET-KEY": SECRET_KEY,
        "Accept": "application/json",
    }


# ==========================================================
# API REQUEST
# ==========================================================

def _get_page(params, get_fn=None):
    """
    Perform one GET request.

    get_fn is injectable for unit testing.
    """

    if get_fn is None:
        get_fn = SESSION.get

    response = get_fn(
        f"{BASE_URL}/account/activities",
        headers=_headers(),
        params=params,
        timeout=REQUEST_TIMEOUT,
    )

    response.raise_for_status()

    payload = response.json()

    if not isinstance(payload, list):
        raise ValueError(
            "Unexpected Alpaca activities response"
        )

    return payload


# ==========================================================
# ACTIVITY PROCESSING
# ==========================================================

def _process_activity(
    activity,
    baseline_at,
    as_of,
):
    if not isinstance(activity, dict):
        raise ValueError("Invalid activity record")

    activity_id = activity.get("id")

    if (
        not isinstance(activity_id, str)
        or not activity_id.strip()
    ):
        raise ValueError("Activity ID is missing")

    activity_type = activity.get("activity_type")

    if (
        not isinstance(activity_type, str)
        or not activity_type.strip()
    ):
        raise ValueError("Activity type is missing")

    activity_type = activity_type.strip().upper()

    # created_at is required because the API's after/until
    # filters operate on activity creation timestamps.
    created_at_value = activity.get("created_at")

    if not isinstance(created_at_value, str):
        raise ValueError(
            f"Missing created_at for activity {activity_id}"
        )

    try:
        created_at = datetime.fromisoformat(
            created_at_value.replace("Z", "+00:00")
        )
    except ValueError:
        raise ValueError(
            f"Invalid created_at for activity {activity_id}"
        )

    if created_at.tzinfo is None:
        raise ValueError(
            f"Naive created_at for activity {activity_id}"
        )

    created_at = created_at.astimezone(timezone.utc)

    if not (baseline_at < created_at <= as_of):
        raise ValueError(
            f"Activity timestamp outside requested window: {activity_id}"
        )

    if activity_type in CASH_FLOW_TYPES:
        currency = activity.get("currency")

        if currency is not None:
            if (
                not isinstance(currency, str)
                or currency.strip().upper() != "USD"
            ):
                raise ValueError(
                    f"Unsupported cash-flow currency: {activity_id}"
                )

        amount = _parse_amount(
            activity.get("net_amount")
        )

        return {
            "id": activity_id,
            "activity_type": activity_type,
            "created_at": created_at,
            "net_amount": amount,
            "cash_flow": True,
        }

    if activity_type in KNOWN_NON_CASH_FLOW_TYPES:
        return {
            "id": activity_id,
            "activity_type": activity_type,
            "created_at": created_at,
            "net_amount": Decimal("0"),
            "cash_flow": False,
        }

    raise ValueError(
        f"Unclassified activity type: {activity_type}"
    )


# ==========================================================
# PUBLIC INTERFACE
# ==========================================================

def fetch_verified_cash_flows(
    baseline_at,
    as_of=None,
    get_fn=None,
):
    """
    Retrieve and verify all non-trade activities
    between the session baseline and the requested time.

    Returns:
        verified=True only when:
        - Every page was retrieved.
        - Every record has a unique ID.
        - Every record has a valid timestamp.
        - Every activity type is classified.
        - All external cash-flow amounts are valid.
    """

    try:
        baseline_at = _parse_datetime(
            baseline_at,
            "baseline_at",
        )

        if as_of is None:
            as_of = datetime.now(timezone.utc)

        as_of = _parse_datetime(
            as_of,
            "as_of",
        )

        if as_of <= baseline_at:
            raise ValueError(
                "as_of must be later than baseline_at"
            )

        total_cash_flows = Decimal("0")
        activities = []
        seen_ids = set()
        page_tokens = set()

        page_token = None
        pages_read = 0

        while True:
            if pages_read >= MAX_PAGES:
                raise ValueError(
                    "Maximum activity pagination limit reached"
                )

            params = {
                "category": "non_trade_activity",
                "after": _iso_utc(baseline_at),
                "until": _iso_utc(as_of),
                "direction": "asc",
                "page_size": PAGE_SIZE,
            }

            if page_token is not None:
                params["page_token"] = page_token

            page = _get_page(
                params=params,
                get_fn=get_fn,
            )

            pages_read += 1

            if len(page) > PAGE_SIZE:
                raise ValueError(
                    "Activity page exceeded requested page size"
                )

            for raw_activity in page:
                processed = _process_activity(
                    activity=raw_activity,
                    baseline_at=baseline_at,
                    as_of=as_of,
                )

                activity_id = processed["id"]

                if activity_id in seen_ids:
                    raise ValueError(
                        f"Duplicate activity ID: {activity_id}"
                    )

                seen_ids.add(activity_id)

                if processed["cash_flow"]:
                    total_cash_flows += (
                        processed["net_amount"]
                    )

                activities.append(processed)

            # A short or empty page confirms completion.
            if len(page) < PAGE_SIZE:
                break

            last_id = page[-1].get("id")

            if (
                not isinstance(last_id, str)
                or not last_id.strip()
            ):
                raise ValueError(
                    "Cannot continue pagination: last activity ID missing"
                )

            if last_id in page_tokens:
                raise ValueError(
                    "Repeated pagination token"
                )

            page_tokens.add(last_id)
            page_token = last_id

        return {
            "available": True,
            "verified": True,
            "net_cash_flows": float(total_cash_flows),
            "activity_count": len(activities),
            "cash_flow_count": sum(
                1 for item in activities
                if item["cash_flow"]
            ),
            "pages_read": pages_read,
            "baseline_at": baseline_at.isoformat(),
            "as_of": as_of.isoformat(),
            "reason": (
                "All non-trade activities retrieved "
                "and classified successfully"
            ),
        }

    except Exception as exc:
        logger.exception(
            "Alpaca cash-flow verification failed"
        )

        return {
            "available": False,
            "verified": False,
            "net_cash_flows": None,
            "activity_count": 0,
            "cash_flow_count": 0,
            "pages_read": 0,
            "reason": str(exc),
        }
