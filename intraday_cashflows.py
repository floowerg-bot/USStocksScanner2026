"""
INTRADAY CASH FLOWS V1.3

Read-only Alpaca Trading API account activity reader.

Safety:
- GET requests only.
- Reads non-trade activities.
- Uses server-side created_at filtering through after/until.
- Uses documented page_token pagination.
- Accepts only explicitly classified activity types.
- Rejects unknown activity types and subtypes.
- Validates net_amount for every activity.
- Never returns a usable partial cash-flow total.
"""

import os
import logging
import requests

from datetime import datetime, timezone, date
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
# Alpaca's signed net_amount is preserved.
CASH_FLOW_TYPES = {
    "CSD",
    "CSW",
    "CSR",
    "ACATC",
}


# Only activities with clear income, dividend or fee semantics.
# Everything else is rejected unless explicitly reviewed.
KNOWN_PNL_ACTIVITY_TYPES = {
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
    "WH",
}


# Known FEE subtypes documented by Alpaca.
# Any other non-empty subtype is rejected.
ALLOWED_ACTIVITY_SUBTYPES = {
    "FEE": {
        "ICF",
        "EPI",
    },
}


# Explicitly ambiguous or unsupported activity types.
# Unknown types are rejected automatically as well.
BLOCKED_ACTIVITY_TYPES = {
    "ACATS",
    "ALLOC",
    "CORR",
    "DTCS",
    "DVF",
    "ECEXP",
    "ECJL",
    "EXTRD",
    "FIMAT",
    "FOPT",
    "FXCNV",
    "FXTRD",
    "INVPNL",
    "JNL",
    "JNLC",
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
    "OPXRC",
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
    "SWP",
    "VOF",
}


# ==========================================================
# INPUT VALIDATION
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
        raise ValueError(
            "Invalid activity net_amount"
        )

    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(
            "Invalid activity net_amount"
        )

    if not amount.is_finite():
        raise ValueError(
            "Non-finite activity net_amount"
        )

    return amount


def _validate_activity_date(value, activity_id):
    """
    Validate the documented activity date.

    This is not used as created_at.
    Alpaca's after/until filters perform time filtering
    using the activity creation timestamp.
    """

    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"Missing activity date: {activity_id}"
        )

    raw = value.strip()

    try:
        if len(raw) == 10:
            date.fromisoformat(raw)
        else:
            parsed = datetime.fromisoformat(
                raw.replace("Z", "+00:00")
            )

            if parsed.tzinfo is None:
                raise ValueError(
                    "Activity date timestamp has no timezone"
                )

    except ValueError as exc:
        raise ValueError(
            f"Invalid activity date: {activity_id}: {exc}"
        )


def _validate_currency(activity):
    currency = activity.get("currency")

    if currency is None:
        return

    if (
        not isinstance(currency, str)
        or currency.strip().upper() != "USD"
    ):
        raise ValueError(
            f"Unsupported activity currency: {activity.get('id')}"
        )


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

def _process_activity(activity):
    if not isinstance(activity, dict):
        raise ValueError(
            "Invalid activity record"
        )

    activity_id = activity.get("id")

    if (
        not isinstance(activity_id, str)
        or not activity_id.strip()
    ):
        raise ValueError(
            "Activity ID is missing"
        )

    activity_type = activity.get("activity_type")

    if (
        not isinstance(activity_type, str)
        or not activity_type.strip()
    ):
        raise ValueError(
            f"Activity type is missing: {activity_id}"
        )

    activity_type = activity_type.strip().upper()

    _validate_activity_date(
        activity.get("date"),
        activity_id,
    )

    # Validate every activity amount, not only deposits
    # and withdrawals.
    amount = _parse_amount(
        activity.get("net_amount")
    )

    # Reject unsupported currencies for every activity.
    _validate_currency(activity)

    # Activity subtypes are free-form and non-exhaustive.
    # Only explicitly approved subtypes are accepted.
    subtype = activity.get("activity_sub_type")

    if subtype is not None:
        if not isinstance(subtype, str):
            raise ValueError(
                f"Invalid activity subtype: {activity_id}"
            )

        subtype = subtype.strip().upper()

        if subtype:
            allowed = ALLOWED_ACTIVITY_SUBTYPES.get(
                activity_type,
                set(),
            )

            if subtype not in allowed:
                raise ValueError(
                    f"Unclassified activity subtype: "
                    f"{activity_type}/{subtype}"
                )

    # External cash movements.
    if activity_type in CASH_FLOW_TYPES:
        return {
            "id": activity_id,
            "activity_type": activity_type,
            "net_amount": amount,
            "cash_flow": True,
        }

    # Explicitly blocked activity types.
    if activity_type in BLOCKED_ACTIVITY_TYPES:
        raise ValueError(
            "Ambiguous balance activity blocks verification: "
            f"{activity_type}"
        )

    # Clearly classified investment income/fees.
    if activity_type in KNOWN_PNL_ACTIVITY_TYPES:
        return {
            "id": activity_id,
            "activity_type": activity_type,
            "net_amount": amount,
            "cash_flow": False,
        }

    # Fail closed for every unrecognized type.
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
    Retrieve non-trade activities for the requested interval.

    verified=True only when:
    - The requested interval is valid.
    - Every returned page is retrieved.
    - Pagination reaches a short or empty final page.
    - Every activity has a unique ID.
    - Every activity date and amount is valid.
    - Every activity type and subtype is classified.
    - No ambiguous balance activity is present.
    - All cash-flow amounts are valid.

    Any failure returns no usable total.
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
                    raw_activity
                )

                activity_id = processed["id"]

                if activity_id in seen_ids:
                    raise ValueError(
                        f"Duplicate activity ID: {activity_id}"
                    )

                seen_ids.add(activity_id)
                classified_count += 1

                if processed["cash_flow"]:
                    total_cash_flows += (
                        processed["net_amount"]
                    )
                    cash_flow_count += 1

            # A short or empty page indicates pagination completion.
            if len(page) < PAGE_SIZE:
                break

            last_id = page[-1].get("id")

            if (
                not isinstance(last_id, str)
                or not last_id.strip()
            ):
                raise ValueError(
                    "Cannot continue pagination: "
                    "last activity ID missing"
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
            "net_cash_flows_decimal": str(total_cash_flows),
            "activity_count": records_seen,
            "classified_count": classified_count,
            "cash_flow_count": cash_flow_count,
            "pages_read": pages_read,
            "baseline_at": baseline_at.isoformat(),
            "as_of": as_of.isoformat(),
            "reason": (
                "All retrieved non-trade activities were "
                "paginated and classified successfully"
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
            "net_cash_flows_decimal": None,
            "activity_count": records_seen,
            "classified_count": classified_count,
            "cash_flow_count": cash_flow_count,
            "pages_read": pages_read,
            "reason": str(exc),
        }
