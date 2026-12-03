
"""
INTRADAY CASH FLOWS V1.1

Read-only Alpaca account activity reader.

Features:
- Reads all non-trade account activities.
- Uses existing Alpaca API credentials.
- Handles documented pagination.
- Detects duplicate and malformed activities.
- Classifies known external cash movements.
- Blocks verification for ambiguous or unknown activity types.
- Reports partial retrieval diagnostics without trusting partial totals.

SECURITY:
- GET requests only.
- No orders or account modifications.
- No assumption that missing activities mean zero cash flow.
"""

import os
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
# Signed net_amount is used exactly as returned by Alpaca.
CASH_FLOW_TYPES = {
    "CSD",
    "CSW",
    "CSR",
    "ACATC",
}


# Known non-external-cash-flow activities.
#
# Ambiguous cash journals, securities transfers and blockchain
# transfers are deliberately NOT whitelisted.
# They must block verification until their treatment is proven.
KNOWN_NON_CASH_FLOW_TYPES = {
    "ACATS",
    "ALLOC",
    "CFEE",
    "CGD",
    "CIL",
    "CORR",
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
    "DTCS",
    "DVF",
    "ECEXP",
    "EXTRD",
    "FEE",
    "FIMAT",
    "FXCNV",
    "FXTRD",
    "INT",
    "INTNRA",
    "INTTW",
    "INVPNL",
    "JNLS",
    "MA",
    "MEM",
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
    "SEG",
    "SPIN",
    "SPLIT",
    "SSO",
    "SSP",
    "SUB",
    "VOF",
    "WH",
}


# These are intentionally unclassified:
# JNL, JNLC, ECJL, OCT, FOPT and any future/unknown code.
# The function fails closed when they are encountered.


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

def _process_activity(activity, baseline_at, as_of):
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
        raise ValueError(
            f"Activity type is missing: {activity_id}"
        )

    activity_type = activity_type.strip().upper()

    # Alpaca's creation timestamp is used for filtering.
    # Settlement date is not a substitute.
    created_at_value = activity.get("created_at")

    if not isinstance(created_at_value, str):
        raise ValueError(
            f"Missing created_at: {activity_id}"
        )

    try:
        created_at = datetime.fromisoformat(
            created_at_value.replace("Z", "+00:00")
        )
    except ValueError:
        raise ValueError(
            f"Invalid created_at: {activity_id}"
        )

    if created_at.tzinfo is None:
        raise ValueError(
            f"Naive created_at: {activity_id}"
        )

    created_at = created_at.astimezone(timezone.utc)

    if not (baseline_at < created_at <= as_of):
        raise ValueError(
            f"Activity outside requested window: {activity_id}"
        )

    if activity_type in CASH_FLOW_TYPES:
        currency = activity.get("currency")

        # Missing currency is not accepted as USD.
        if (
            not isinstance(currency, str)
            or currency.strip().upper() != "USD"
        ):
            raise ValueError(
                f"Missing or unsupported cash-flow currency: "
                f"{activity_id}"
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
    Retrieve and classify all non-trade activities between
    the session baseline and the requested timestamp.

    verified=True only when:
    - Every requested page was retrieved.
    - Pagination reached a short/empty final page.
    - Every activity has a unique ID.
    - Every activity has a valid creation timestamp.
    - Every activity type is classified.
    - All cash-flow amounts and currencies are valid.

    Any uncertainty returns verified=False and no usable total.
    """

    pages_read = 0
    records_seen = 0
    classified_count = 0
    cash_flow_count = 0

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

        seen_ids = set()
        page_tokens = set()

        page_token = None
        previous_created_at = None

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
                records_seen += 1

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

                created_at = processed["created_at"]

                if (
                    previous_created_at is not None
                    and created_at < previous_created_at
                ):
                    raise ValueError(
                        "Activities are not in ascending timestamp order"
                    )

                previous_created_at = created_at
                classified_count += 1

                if processed["cash_flow"]:
                    total_cash_flows += (
                        processed["net_amount"]
                    )
                    cash_flow_count += 1

            # A short or empty page ends the documented
            # page-token pagination sequence.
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

        if classified_count != records_seen:
            raise ValueError(
                "Not all retrieved activities were classified"
            )

        return {
            "available": True,
            "verified": True,
            "net_cash_flows": float(total_cash_flows),
            "activity_count": records_seen,
            "classified_count": classified_count,
            "cash_flow_count": cash_flow_count,
            "pages_read": pages_read,
            "baseline_at": baseline_at.isoformat(),
            "as_of": as_of.isoformat(),
            "reason": (
                "All retrieved non-trade activities "
                "were paginated and classified successfully"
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
            "activity_count": records_seen,
            "classified_count": classified_count,
            "cash_flow_count": cash_flow_count,
            "pages_read": pages_read,
            "reason": str(exc),
        }
