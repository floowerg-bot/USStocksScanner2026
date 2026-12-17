
"""
INTRADAY ENGINE V1.7

Alpaca IEX market data
Signals V1.6 - BUY ONLY
Risk V1.5
State V1.1 - Neon PostgreSQL

Independent from Swing V10.
Read-only API access.
No orders are submitted.

STRATEGY:
- BUY and STRONG BUY opportunities only.
- No short selling.
- Take Profit and Stop Loss only.
- No breakeven or trailing-stop management.

SECURITY:
- GET requests only.
- No POST, PATCH, PUT or DELETE.
- Missing session baseline blocks risk approval.
- Cash flows are reconciled from Alpaca account activities (GET only).
- Unknown or unsupported transfers block risk approval.
- Technical analysis continues when Neon is unavailable.
- Analytical trade levels are calculated before risk approval.
- Session baseline is captured only by the dedicated
  function during the five minutes before the official market open.
- No automatic order submission.
"""

import os
import math
import logging
import time
import requests
import pandas as pd

from concurrent.futures import ThreadPoolExecutor
from threading import local

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from intraday_signals import analyze_intraday_signal

from intraday_risk import (
    calculate_trade_levels,
    calculate_position_size,
    validate_trade,
    check_daily_loss_guard,
    should_close_before_market_close,
)

from intraday_state import (
    initialize_intraday_state,
    record_session_start,
    get_session_start,
    calculate_daily_pnl,
    record_cash_flow_verification,
)

logger = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")

_STATE_INITIALIZED = False


# ==========================================================
# CONFIGURATION
# ==========================================================

ALPACA_BASE_URL = os.getenv(
    "ALPACA_BASE_URL",
    "https://paper-api.alpaca.markets/v2"
).rstrip("/")

ALPACA_DATA_URL = os.getenv(
    "ALPACA_DATA_URL",
    "https://data.alpaca.markets"
).rstrip("/")

ALPACA_API_KEY = os.getenv("ALPACA_API_KEY")
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")

DATA_FEED = os.getenv(
    "ALPACA_DATA_FEED",
    "iex"
).strip().lower()

MAX_SYMBOLS = 200
MARKET_DATA_BATCH_SIZE = 50
MAX_ANALYSIS_WORKERS = 4

# Curated liquid US equities universe. Every symbol in this list receives
# the same full 1m/5m/15m technical analysis; this is not a pre-filtered shortlist.
DEFAULT_SYMBOLS = [
    "AAPL",
    "MSFT",
    "NVDA",
    "AMZN",
    "GOOGL",
    "META",
    "AVGO",
    "TSLA",
    "COST",
    "NFLX",
    "AMD",
    "ADBE",
    "PEP",
    "CSCO",
    "QCOM",
    "INTC",
    "AMGN",
    "TXN",
    "INTU",
    "HON",
    "AMAT",
    "BKNG",
    "SBUX",
    "GILD",
    "ISRG",
    "MU",
    "LRCX",
    "ADI",
    "PANW",
    "VRTX",
    "ABNB",
    "ACN",
    "AIG",
    "ALL",
    "AMT",
    "ANET",
    "AON",
    "APH",
    "APP",
    "ARM",
    "ASML",
    "AXON",
    "BA",
    "BAC",
    "BAX",
    "BBY",
    "BDX",
    "BEN",
    "BIIB",
    "BK",
    "BLK",
    "BMY",
    "BR",
    "BSX",
    "C",
    "CARR",
    "CAT",
    "CB",
    "CBOE",
    "CCI",
    "CCL",
    "CDNS",
    "CEG",
    "CHD",
    "CI",
    "CINF",
    "CL",
    "CME",
    "CMCSA",
    "CMG",
    "CMI",
    "CNP",
    "COF",
    "COP",
    "COR",
    "CRM",
    "CRWD",
    "CSX",
    "CTAS",
    "CTSH",
    "CVS",
    "CVX",
    "DASH",
    "DE",
    "DECK",
    "DELL",
    "DG",
    "DHI",
    "DHR",
    "DIS",
    "DLR",
    "DOV",
    "DOW",
    "DPZ",
    "DTE",
    "DUOL",
    "EBAY",
    "ECL",
    "EL",
    "EMR",
    "EOG",
    "EQIX",
    "ETN",
    "ETSY",
    "EXC",
    "F",
    "FAST",
    "FCX",
    "FDX",
    "FI",
    "FIS",
    "FITB",
    "FSLR",
    "GD",
    "GE",
    "GEV",
    "GPN",
    "GS",
    "HCA",
    "HD",
    "HES",
    "HIG",
    "HLT",
    "HPE",
    "HPQ",
    "HUM",
    "IBM",
    "ICE",
    "IDXX",
    "IFF",
    "ITW",
    "JCI",
    "JPM",
    "KDP",
    "KHC",
    "KKR",
    "KLAC",
    "KMB",
    "KMI",
    "KO",
    "KR",
    "LLY",
    "LOW",
    "LULU",
    "LVS",
    "MA",
    "MAR",
    "MCD",
    "MCHP",
    "MDT",
    "MELI",
    "MMC",
    "MMM",
    "MO",
    "MPC",
    "MRK",
    "MRNA",
    "MS",
    "MSI",
    "NEE",
    "NEM",
    "NKE",
    "NOW",
    "NRG",
    "NSC",
    "NTAP",
    "NTRS",
    "NUE",
    "NXPI",
    "O",
    "ODFL",
    "OKE",
    "ORCL",
    "ORLY",
    "OTIS",
    "OXY",
    "PLD",
    "PLTR",
    "PM",
    "PNC",
    "PPG",
    "PRU",
    "PYPL",
    "RBLX",
    "REGN",
    "ROK",
    "ROST",
    "RTX",
    "SRE",
    "SCHW",
    "SHW",
    "SLB",
    "SMCI",
    "SNPS",
    "SO",
    "SPGI",
    "STX",
    "SYK",
    "T",
    "TEAM",
]


OPENING_RANGE_MINUTES = 15
HISTORY_LIMIT = 200
SESSION_LIMIT = 1000

# Multi-symbol bars default to the beginning of the current day when start
# is omitted. Include recent completed sessions so the 15Min trend has enough
# history, while keeping each timeframe's request below Alpaca's 10k aggregate
# page limit for a 50-symbol batch.
HISTORY_LOOKBACK = {
    # Keep 1Min scoped to the current session's recent window. Its 25-bar
    # minimum is intentionally met from today's live candles, not yesterday.
    "1Min": timedelta(hours=12),
    # Trend frames include prior regular sessions so early-session analysis
    # does not fail merely because today's 5m/15m candles have not accumulated.
    "5Min": timedelta(days=5),
    "15Min": timedelta(days=5),
}

CANDLE_CLOSE_BUFFER_SECONDS = 2

MAX_CANDLE_AGE_SECONDS = {
    "1Min": 180,
    "5Min": 480,
    "15Min": 1200,
}

MIN_SESSION_BARS = 1
PRIOR_SESSION_15M_MAX_AGE_SECONDS = 5 * 24 * 60 * 60

CLOSE_BEFORE_MARKET_END_MINUTES = 10
MAX_CLOCK_DIFFERENCE_SECONDS = 300

RISK_PER_TRADE = 0.005
MAX_OPEN_POSITIONS = 3

SHORT_EXECUTION_ENABLED = False


# ==========================================================
# GENERAL HELPERS
# ==========================================================

def _positive(value):
    try:
        if isinstance(value, bool):
            return False
        number = float(value)
        return math.isfinite(number) and number > 0
    except (TypeError, ValueError, OverflowError):
        return False


def _finite_number(value):
    try:
        if isinstance(value, bool):
            return False
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _as_ny(value=None):
    if value is None:
        return datetime.now(NY)

    if not isinstance(value, datetime):
        raise ValueError("now must be a datetime")

    if value.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    return value.astimezone(NY)


def _as_utc(value=None):
    if value is None:
        return datetime.now(UTC)

    if not isinstance(value, datetime):
        raise ValueError("now must be a datetime")

    if value.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    return value.astimezone(UTC)


def _valid_symbol(symbol):
    if not isinstance(symbol, str):
        raise ValueError("Symbol must be a string")

    symbol = symbol.strip().upper()

    if (
        not symbol
        or len(symbol) > 10
        or not symbol.replace(".", "").replace("-", "").isalnum()
    ):
        raise ValueError("Invalid stock symbol")

    return symbol


def _parse_bool(value):
    if isinstance(value, bool):
        return value

    if isinstance(value, str):
        return value.strip().lower() in (
            "true", "1", "yes"
        )

    return False


def _state_success(payload):
    if payload is True:
        return True

    if not isinstance(payload, dict):
        return False

    return bool(
        payload.get("success")
        or payload.get("available")
    )


def _ensure_state():
    """
    Initialize Neon state once after successful initialization.

    Failed initialization is retried on the next call.
    """

    global _STATE_INITIALIZED

    if _STATE_INITIALIZED:
        return {
            "available": True,
            "message": "Neon state initialized",
        }

    try:
        response = initialize_intraday_state()

        if not _state_success(response):
            return {
                "available": False,
                "message": (
                    response.get("message", "Neon initialization failed")
                    if isinstance(response, dict)
                    else "Neon initialization failed"
                ),
            }

        _STATE_INITIALIZED = True

        return {
            "available": True,
            "message": "Neon state initialized",
        }

    except Exception as exc:
        logger.exception("Neon state initialization failed")

        return {
            "available": False,
            "message": str(exc),
        }


# ==========================================================
# NEON SESSION STATE
# ==========================================================

def get_intraday_session_state(
    current_equity,
    now=None,
):
    """
    Read today's baseline from Neon.

    P/L is calculated for display only when cash flows
    are unverified.

    Unverified P/L is NEVER passed to risk validation.
    """

    now = _as_ny(now)

    output = {
        "state_available": False,
        "state_message": None,
        "session_equity_available": False,
        "session_start_equity": None,
        "daily_pnl": None,
        "daily_pnl_available": False,
        "daily_pnl_verified": False,
        "daily_pnl_risk_usable": False,
        "daily_pnl_message": "Daily P/L unavailable",
        "daily_pnl_source": "NEON",
        "cash_flows_verified": False,
        "cash_flow_verification_saved": False,
        "cash_flow_verification_checked_at": None,
        "cash_flow_activity_count": 0,
        "cash_flow_page_count": 0,
        "risk_inputs_available": False,
    }

    if not _positive(current_equity):
        output["state_message"] = "Invalid current account equity"
        return output

    state_status = _ensure_state()

    if not state_status["available"]:
        output["state_message"] = state_status["message"]
        return output

    output["state_available"] = True

    try:
        baseline = get_session_start(
            session_date=now.date()
        )

    except Exception as exc:
        logger.exception("Unable to read session baseline")

        output["state_message"] = (
            f"Unable to read session baseline: {exc}"
        )
        return output

    if not isinstance(baseline, dict):
        output["state_message"] = "Invalid Neon baseline response"
        return output

    if not baseline.get("available"):
        output["state_message"] = baseline.get(
            "reason",
            "Session baseline is unavailable",
        )
        return output

    if not baseline.get("baseline_valid"):
        output["state_message"] = baseline.get(
            "reason",
            "Session baseline is invalid",
        )
        return output

    session_equity = baseline.get("session_start_equity")

    if not _positive(session_equity):
        output["state_message"] = "Invalid session baseline equity"
        return output

    output["session_equity_available"] = True
    output["session_start_equity"] = float(session_equity)
    output["state_message"] = "Session baseline loaded from Neon"

    # Verify every non-trade account activity since the exact
    # pre-market baseline. Persist every attempt so a later audit can
    # distinguish transient Alpaca failures from unsupported activity.
    baseline_captured_at = baseline.get("captured_at")

    def persist_cash_flow_audit(
        verified,
        reason,
        result=None,
        error_type=None,
    ):
        result = result if isinstance(result, dict) else {}
        activity_count = result.get("activity_count", 0)
        page_count = result.get("page_count", 0)
        activity_types = result.get("activity_type_counts", {})
        output["cash_flow_activity_count"] = (
            activity_count
            if isinstance(activity_count, int)
            and not isinstance(activity_count, bool)
            and activity_count >= 0
            else 0
        )
        output["cash_flow_page_count"] = (
            page_count
            if isinstance(page_count, int)
            and not isinstance(page_count, bool)
            and page_count >= 0
            else 0
        )
        activity_summary = (
            ", ".join(
                f"{key}:{value}"
                for key, value in sorted(activity_types.items())
            )
            if isinstance(activity_types, dict) and activity_types
            else None
        )

        try:
            audit = record_cash_flow_verification(
                baseline_captured_at=baseline_captured_at,
                session_date=now.date(),
                checked_at=now.astimezone(UTC),
                verified=verified,
                net_cash_flows=(
                    result.get("net_cash_flows")
                    if verified
                    else None
                ),
                activity_count=(
                    activity_count
                    if isinstance(activity_count, int)
                    and not isinstance(activity_count, bool)
                    and activity_count >= 0
                    else 0
                ),
                page_count=(
                    page_count
                    if isinstance(page_count, int)
                    and not isinstance(page_count, bool)
                    and page_count >= 0
                    else 0
                ),
                source="alpaca_account_activities",
                activity_types_summary=activity_summary,
                reason=reason,
                error_type=error_type,
            )
            output["cash_flow_verification_saved"] = bool(
                isinstance(audit, dict) and audit.get("saved")
            )
            output["cash_flow_verification_checked_at"] = (
                audit.get("checked_at")
                if isinstance(audit, dict)
                else None
            )
            return output["cash_flow_verification_saved"]
        except Exception:
            logger.exception(
                "Unable to persist cash-flow verification audit"
            )
            output["cash_flow_verification_saved"] = False
            return False

    def record_estimated_pnl(reason):
        """
        Persist and expose an informational P/L estimate when cash flows
        cannot be verified. This estimate must never authorize risk.
        """
        try:
            pnl_result = calculate_daily_pnl(
                current_equity=float(current_equity),
                net_cash_flows=None,
                session_date=now.date(),
                snapshot_at=now.astimezone(UTC),
                cash_flows_verified=False,
            )
        except Exception as exc:
            logger.exception("Estimated daily P/L calculation failed")
            output["daily_pnl_message"] = (
                f"{str(reason)[:300]}; estimated P/L unavailable: {str(exc)[:300]}"
            )
            return

        if not isinstance(pnl_result, dict) or not pnl_result.get("available"):
            detail = (
                pnl_result.get("reason", "Daily P/L unavailable")
                if isinstance(pnl_result, dict)
                else "Invalid daily P/L response"
            )
            output["daily_pnl_message"] = f"{str(reason)[:300]}; {detail}"
            return

        estimated = pnl_result.get("daily_pnl")
        if not _finite_number(estimated):
            output["daily_pnl_message"] = (
                f"{str(reason)[:300]}; estimated P/L returned an invalid value"
            )
            return

        output["daily_pnl"] = float(estimated)
        output["daily_pnl_available"] = True
        output["daily_pnl_verified"] = False
        output["daily_pnl_risk_usable"] = False
        output["risk_inputs_available"] = False
        output["daily_pnl_message"] = (
            f"Estimated P/L only; cash flows are not verified. {str(reason)[:300]}"
        )

    try:
        cash_flow_result = get_verified_net_cash_flows(
            baseline_captured_at=baseline_captured_at,
            now=now,
        )

    except Exception as exc:
        logger.exception("Alpaca cash-flow verification failed")
        failure_reason = (
            f"{getattr(exc, 'error_type', type(exc).__name__)}: "
            f"{str(exc)[:700]}"
        )
        failure_details = {
            "activity_count": getattr(exc, "activity_count", 0),
            "page_count": getattr(exc, "page_count", 0),
            "activity_type_counts": getattr(
                exc,
                "activity_type_counts",
                {},
            ),
        }
        audit_saved = persist_cash_flow_audit(
            verified=False,
            reason=failure_reason,
            result=failure_details,
            error_type=getattr(exc, "error_type", type(exc).__name__),
        )
        audit_message = (
            f"Cash-flow verification failed: {failure_reason}"
            if audit_saved
            else "Cash-flow verification failed and its audit could not be saved"
        )
        record_estimated_pnl(audit_message)
        return output

    if (
        not isinstance(cash_flow_result, dict)
        or not cash_flow_result.get("verified")
        or not _finite_number(cash_flow_result.get("net_cash_flows"))
    ):
        failure_reason = (
            cash_flow_result.get(
                "reason",
                "Cash flows could not be verified",
            )
            if isinstance(cash_flow_result, dict)
            else "Invalid cash-flow verification response"
        )
        audit_saved = persist_cash_flow_audit(
            verified=False,
            reason=failure_reason,
            result=cash_flow_result,
            error_type=(
                cash_flow_result.get("error_type", "InvalidVerificationResponse")
                if isinstance(cash_flow_result, dict)
                else "InvalidVerificationResponse"
            ),
        )
        audit_message = (
            str(failure_reason)
            if audit_saved
            else "Cash flows could not be verified and audit could not be saved"
        )
        record_estimated_pnl(audit_message)
        return output

    success_reason = cash_flow_result.get(
        "reason",
        "Cash flows reconciled from Alpaca account activities",
    )
    audit_saved = persist_cash_flow_audit(
        verified=True,
        reason=success_reason,
        result=cash_flow_result,
    )

    # Risk remains fail-closed unless the verification evidence itself
    # has been durably recorded in Neon.
    if not audit_saved:
        record_estimated_pnl(
            "Cash flows were verified but their audit could not be persisted; risk authorization is blocked"
        )
        return output

    output["net_cash_flows"] = cash_flow_result["net_cash_flows"]
    output["cash_flows_verified"] = True
    output["cash_flow_activity_count"] = cash_flow_result.get(
        "activity_count", 0
    )
    output["cash_flow_page_count"] = cash_flow_result.get(
        "page_count", 0
    )

    try:
        pnl_result = calculate_daily_pnl(
            current_equity=float(current_equity),
            net_cash_flows=cash_flow_result["net_cash_flows"],
            session_date=now.date(),
            snapshot_at=now.astimezone(UTC),
            cash_flows_verified=True,
        )

    except Exception as exc:
        logger.exception("Daily P/L calculation failed")
        output["daily_pnl_message"] = (
            f"Daily P/L calculation failed: {exc}"
        )
        return output

    if not isinstance(pnl_result, dict):
        output["daily_pnl_message"] = (
            "Invalid daily P/L response from Neon"
        )
        return output

    if not pnl_result.get("available"):
        output["daily_pnl_message"] = pnl_result.get(
            "reason",
            "Daily P/L unavailable",
        )
        return output

    estimated_pnl = pnl_result.get("daily_pnl")

    if not _finite_number(estimated_pnl):
        output["daily_pnl_message"] = (
            "Daily P/L returned an invalid value"
        )
        return output

    output["daily_pnl"] = float(estimated_pnl)
    output["daily_pnl_available"] = True

    # Only explicitly verified cash flows can authorize risk.
    verified = bool(
        pnl_result.get("daily_pnl_verified", False)
        and pnl_result.get("risk_usable", False)
    )

    output["daily_pnl_verified"] = verified
    output["daily_pnl_risk_usable"] = verified
    output["risk_inputs_available"] = verified

    output["daily_pnl_message"] = pnl_result.get(
        "reason",
        (
            "Verified daily P/L"
            if verified
            else "Estimated P/L only: cash flows are not verified"
        ),
    )

    return output


def capture_intraday_session_start(now=None):
    """
    Explicit baseline capture function.

    Allowed only during the five minutes before the official
    market open, according to Alpaca's daily market calendar.

    This function is NOT called automatically by scanning.
    """

    now = _as_ny(now)

    if now.weekday() >= 5:
        return {
            "success": False,
            "reason": "Cannot capture baseline on weekends",
        }

    session = get_market_session(now.date())
    if not session:
        return {
            "success": False,
            "reason": "No official market session for this date",
        }

    capture_start = session["open"] - timedelta(minutes=5)
    capture_end = session["open"]

    if not (capture_start <= now < capture_end):
        return {
            "success": False,
            "reason": "Baseline capture is allowed only during the five minutes before the official market open",
        }

    state_status = _ensure_state()

    if not state_status["available"]:
        return {
            "success": False,
            "reason": state_status["message"],
        }

    try:
        account = get_paper_account()

        equity = account.get("equity")

        if not _positive(equity):
            return {
                "success": False,
                "reason": "Invalid account equity",
            }

        result = record_session_start(
            session_start_equity=float(equity),
            captured_at=now.astimezone(UTC),
            session_date=now.date(),
        )

        if not isinstance(result, dict):
            return {
                "success": bool(result),
                "reason": "Baseline capture result received",
            }

        return result

    except Exception as exc:
        logger.exception("Session baseline capture failed")

        return {
            "success": False,
            "reason": str(exc),
        }


# ==========================================================
# HTTP SESSION - GET ONLY
# ==========================================================

SESSION = requests.Session()
_HTTP_LOCAL = local()


def _headers():
    if not ALPACA_API_KEY or not ALPACA_SECRET_KEY:
        raise RuntimeError(
            "Missing ALPACA_API_KEY or ALPACA_SECRET_KEY"
        )

    return {
        "APCA-API-KEY-ID": ALPACA_API_KEY,
        "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY,
        "Accept": "application/json",
    }


def _get(url, params=None, timeout=20):
    # Each worker owns its own requests.Session; requests.Session is not
    # documented as thread-safe and must not be shared across scan workers.
    session = getattr(_HTTP_LOCAL, "session", None)
    if session is None:
        session = requests.Session()
        _HTTP_LOCAL.session = session

    response = session.get(
        url,
        headers=_headers(),
        params=params,
        timeout=timeout,
    )

    response.raise_for_status()
    return response.json()


# ==========================================================
# VERIFIED CASH-FLOW RECONCILIATION - READ ONLY
# ==========================================================

CASH_FLOW_ACTIVITY_TYPES = {
    "CSD",   # Cash deposit (+)
    "CSW",   # Cash withdrawal (-)
    "ACATC", # ACATS cash transfer
    "JNLC",  # Only the confirmed simulated $100,000 entry is excluded below
}

# Alpaca Support ticket 412251 (2026-12-15) confirmed that the
# $100,000 JNLC entry in this paper account is a simulated starting
# cash adjustment, not trading profit or an external cash transfer.
# Exclude only this exact known adjustment; unknown JNLC amounts fail
# closed and require manual reconciliation.
SIMULATED_JNLC_ADJUSTMENT_AMOUNT = 100000.0
SIMULATED_JNLC_AMOUNT_TOLERANCE = 0.000001

UNSUPPORTED_TRANSFER_ACTIVITY_TYPES = {
    "ACATS", # Securities transfer: valuation must be reconciled
    "FOPT",  # Free-of-payment securities transfer
    "OCT",   # On-chain asset transfer
}

SUPPORTED_NON_CASH_ACTIVITY_TYPES = {
    "ALLOC", "CFEE", "CGD", "CIL", "CORR", "CSR",
    "DIV", "DIVCGL", "DIVCGS", "DIVFEE", "DIVFT",
    "DIVNRA", "DIVROC", "DIVTW", "DIVTXEX", "DIVWH",
    "DTCS", "DVF", "ECEXP", "EXTRD", "FEE", "FIMAT",
    "FXCNV", "FXTRD", "INT", "INTNRA", "INTTW",
    "INVPNL", "MA", "MEM", "NC", "OPASN", "OPCA",
    "OPCSH", "OPEXC", "OPEXP", "OPTRD", "PTC", "PTR",
    "REO", "REORG", "SC", "SEG", "SPIN", "SPLIT",
    "SSO", "SSP", "SUB", "VOF", "WH",
}

class CashFlowVerificationError(ValueError):
    """Fail-closed reconciliation error carrying partial audit diagnostics."""

    def __init__(
        self,
        message,
        activity_count=0,
        page_count=0,
        activity_type_counts=None,
        error_type="CashFlowReconciliationError",
    ):
        super().__init__(message)
        self.activity_count = activity_count
        self.page_count = page_count
        self.activity_type_counts = dict(activity_type_counts or {})
        self.error_type = error_type


def get_verified_net_cash_flows(baseline_captured_at, now=None):
    """
    Reconcile all non-trade account activity since the session baseline.

    Returns partial diagnostic counts on any reconciliation failure.
    This function performs GET requests only.
    """

    if not isinstance(baseline_captured_at, str):
        raise ValueError("Session baseline timestamp is unavailable")

    baseline_time = datetime.fromisoformat(
        baseline_captured_at.replace("Z", "+00:00")
    )

    if baseline_time.tzinfo is None:
        raise ValueError("Session baseline timestamp has no timezone")

    end_time = _as_utc(now)

    if baseline_time.astimezone(UTC) >= end_time:
        raise ValueError("Invalid cash-flow verification time window")

    params = {
        "category": "non_trade_activity",
        "after": baseline_time.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "until": end_time.isoformat().replace("+00:00", "Z"),
        "direction": "asc",
        "page_size": 100,
    }

    net_cash_flows = 0.0
    activity_count = 0
    page_count = 0
    activity_type_counts = {}
    excluded_simulated_adjustment_count = 0
    previous_page_token = None

    def failure(reason, error_type="CashFlowReconciliationError"):
        raise CashFlowVerificationError(
            str(reason)[:1000],
            activity_count=activity_count,
            page_count=page_count,
            activity_type_counts=activity_type_counts,
            error_type=error_type,
        )

    while True:
        try:
            payload = _get(
                f"{ALPACA_BASE_URL}/account/activities",
                params=params,
            )
        except Exception as exc:
            raise CashFlowVerificationError(
                f"{type(exc).__name__}: {str(exc)[:700]}",
                activity_count=activity_count,
                page_count=page_count,
                activity_type_counts=activity_type_counts,
                error_type=type(exc).__name__,
            ) from exc

        if not isinstance(payload, list):
            return failure(
                "Unexpected Alpaca account activities response",
                "InvalidActivitiesResponse",
            )

        if not payload:
            break

        page_count += 1

        for activity in payload:
            if not isinstance(activity, dict):
                return failure(
                    "Invalid account activity record",
                    "InvalidActivityRecord",
                )

            activity_type = str(
                activity.get("activity_type", "")
            ).strip().upper()

            activity_type = activity_type or "UNKNOWN"
            activity_type_counts[activity_type] = (
                activity_type_counts.get(activity_type, 0) + 1
            )
            activity_count += 1

            if activity_type in CASH_FLOW_ACTIVITY_TYPES:
                raw_amount = activity.get("net_amount")

                if not _finite_number(raw_amount):
                    return failure(
                        f"{activity_type} activity has no valid net_amount",
                        "InvalidCashFlowAmount",
                    )

                amount = float(raw_amount)

                if activity_type == "JNLC":
                    if (
                        abs(
                            amount - SIMULATED_JNLC_ADJUSTMENT_AMOUNT
                        )
                        <= SIMULATED_JNLC_AMOUNT_TOLERANCE
                    ):
                        excluded_simulated_adjustment_count += 1
                        continue

                    return failure(
                        "JNLC cash journal is not the verified $100,000 "
                        "simulated paper-account adjustment; manual "
                        "reconciliation is required",
                        "UnclassifiedCashJournal",
                    )

                if activity_type == "CSD" and amount < 0:
                    return failure(
                        "Cash deposit has an invalid negative amount",
                        "InvalidCashDepositAmount",
                    )

                if activity_type == "CSW" and amount > 0:
                    return failure(
                        "Cash withdrawal has an invalid positive amount",
                        "InvalidCashWithdrawalAmount",
                    )

                net_cash_flows += amount

            elif activity_type in UNSUPPORTED_TRANSFER_ACTIVITY_TYPES:
                return failure(
                    f"{activity_type} asset transfer requires manual reconciliation",
                    "UnsupportedAssetTransfer",
                )

            elif activity_type not in SUPPORTED_NON_CASH_ACTIVITY_TYPES:
                return failure(
                    f"Unrecognized account activity type: {activity_type}",
                    "UnknownActivityType",
                )

        if len(payload) < 100:
            break

        page_token = payload[-1].get("id")

        if not page_token or page_token == previous_page_token:
            return failure(
                "Alpaca activity pagination could not be verified",
                "PaginationVerificationError",
            )

        if page_count >= 50:
            return failure(
                "Cash-flow activity history exceeded the safe page limit",
                "ActivityPageLimitExceeded",
            )

        previous_page_token = page_token
        params["page_token"] = page_token

    if not math.isfinite(net_cash_flows):
        return failure(
            "Calculated net cash flows are invalid",
            "InvalidNetCashFlowTotal",
        )

    return {
        "verified": True,
        "net_cash_flows": round(net_cash_flows, 6),
        "activity_count": activity_count,
        "page_count": page_count,
        "activity_type_counts": activity_type_counts,
        "excluded_simulated_adjustment_count": (
            excluded_simulated_adjustment_count
        ),
        "error_type": None,
        "reason": (
            (
                "Cash flows reconciled from Alpaca account activities; "
                f"excluded {excluded_simulated_adjustment_count} confirmed "
                "$100,000 JNLC simulated paper-balance adjustment(s)"
            )
            if excluded_simulated_adjustment_count
            else (
                "Cash flows reconciled from Alpaca account activities"
                if activity_count
                else "No cash-flow activities found in the complete Alpaca activity window"
            )
        ),
    }


# ==========================================================
# ACCOUNT
# ==========================================================

def get_paper_account():
    payload = _get(f"{ALPACA_BASE_URL}/account")

    try:
        equity = float(payload.get("equity"))
        cash = float(payload.get("cash"))
        buying_power = float(payload.get("buying_power"))
    except (TypeError, ValueError):
        raise ValueError(
            "Invalid numeric values in Alpaca account response"
        )

    if not math.isfinite(equity) or equity <= 0:
        raise ValueError("Invalid current account equity")

    if not math.isfinite(cash):
        raise ValueError("Invalid account cash")

    if not math.isfinite(buying_power) or buying_power < 0:
        raise ValueError("Invalid account buying power")

    return {
        "status": payload.get("status"),
        "currency": payload.get("currency"),
        "equity": equity,
        "cash": cash,
        "buying_power": buying_power,
        "trading_blocked": _parse_bool(
            payload.get("trading_blocked", False)
        ),
        "shorting_enabled": _parse_bool(
            payload.get("shorting_enabled", False)
        ),
    }


# ==========================================================
# OPEN POSITIONS
# ==========================================================

def get_open_positions():
    payload = _get(f"{ALPACA_BASE_URL}/positions")

    if not isinstance(payload, list):
        raise ValueError("Unexpected Alpaca positions response")

    positions = []

    for item in payload:
        symbol = str(
            item.get("symbol", "")
        ).upper().strip()

        if not symbol:
            raise ValueError("Invalid position symbol")

        try:
            quantity = float(item.get("qty", 0))
        except (TypeError, ValueError):
            raise ValueError(
                f"Invalid position quantity for {symbol}"
            )

        if not math.isfinite(quantity):
            raise ValueError(
                f"Invalid position quantity for {symbol}"
            )

        if quantity == 0:
            continue

        try:
            unrealized_pl = float(
                item.get("unrealized_pl", 0)
            )
        except (TypeError, ValueError):
            unrealized_pl = None

        positions.append({
            "symbol": symbol,
            "qty": quantity,
            "side": item.get("side"),
            "market_value": item.get("market_value"),
            "unrealized_pl": unrealized_pl,
        })

    return positions


def calculate_positions_unrealized_pnl(positions):
    """
    Open-position unrealized P/L only.
    This is NOT full daily P/L.
    """

    if not isinstance(positions, list):
        return None

    total = 0.0

    for position in positions:
        if not isinstance(position, dict):
            return None

        value = position.get("unrealized_pl")

        if not _finite_number(value):
            return None

        total += float(value)

    return round(total, 4)


# ==========================================================
# DAILY P/L VALIDATION
# ==========================================================

def validate_daily_pnl(daily_pnl):
    if daily_pnl is None:
        return False, None, "Daily P/L is unavailable"

    if not _finite_number(daily_pnl):
        return False, None, "Daily P/L is invalid"

    return True, float(daily_pnl), "Daily P/L available"


# ==========================================================
# ASSET ELIGIBILITY
# ==========================================================

def get_asset_details(symbol):
    symbol = _valid_symbol(symbol)

    payload = _get(
        f"{ALPACA_BASE_URL}/assets/{symbol}"
    )

    if not isinstance(payload, dict):
        raise ValueError("Unexpected Alpaca asset response")

    return {
        "symbol": symbol,
        "status": payload.get("status"),
        "tradable": _parse_bool(payload.get("tradable", False)),
        "shortable": _parse_bool(payload.get("shortable", False)),
        "easy_to_borrow": _parse_bool(
            payload.get("easy_to_borrow", False)
        ),
        "fractionable": _parse_bool(
            payload.get("fractionable", False)
        ),
    }


def validate_asset_for_direction(asset, account, direction):
    # Strategy is BUY-only. SELL is not a valid opportunity.
    if direction != "BUY":
        return False, "Only BUY direction is supported"

    if not asset.get("tradable", False):
        return False, "Asset is not tradable"

    if asset.get("status") != "active":
        return False, "Asset is not active"

    return True, "Asset eligible"


# ==========================================================
# MARKET CLOCK
# ==========================================================

def get_market_clock():
    payload = _get(f"{ALPACA_BASE_URL}/clock")

    if not isinstance(payload, dict):
        raise ValueError("Invalid Alpaca market clock response")

    return payload


# Alpaca's calendar supplies the authoritative session open/close for each date,
# including holidays and early closes. Cache briefly to avoid needless API calls.
_MARKET_SESSION_CACHE = {}
_MARKET_SESSION_CACHE_TTL_SECONDS = 300


def get_market_session(session_date=None, force_refresh=False):
    """Return today's official regular-session boundaries in New York time."""
    session_date = session_date or datetime.now(NY).date()
    date_key = session_date.isoformat()
    cached = _MARKET_SESSION_CACHE.get(date_key)
    now_epoch = time.time()
    if (
        not force_refresh
        and cached
        and now_epoch - cached["fetched_at"] < _MARKET_SESSION_CACHE_TTL_SECONDS
    ):
        return cached["session"]

    payload = _get(
        f"{ALPACA_BASE_URL}/calendar",
        params={"start": date_key, "end": date_key},
    )
    if not isinstance(payload, list):
        raise ValueError("Invalid Alpaca calendar response")
    matching = [item for item in payload if item.get("date") == date_key]
    if len(matching) != 1:
        _MARKET_SESSION_CACHE[date_key] = {
            "fetched_at": now_epoch,
            "session": None,
        }
        return None

    item = matching[0]
    try:
        open_time = datetime.strptime(item["open"], "%H:%M").time()
        close_time = datetime.strptime(item["close"], "%H:%M").time()
        session = {
            "date": date_key,
            "open": datetime.combine(session_date, open_time, tzinfo=NY),
            "close": datetime.combine(session_date, close_time, tzinfo=NY),
            "source": "alpaca_calendar",
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Malformed Alpaca calendar session") from exc

    if session["close"] <= session["open"]:
        raise ValueError("Alpaca calendar returned invalid session boundaries")

    _MARKET_SESSION_CACHE[date_key] = {
        "fetched_at": now_epoch,
        "session": session,
    }
    return session


def _clock_datetime(value):
    if not value:
        raise ValueError("Missing market clock datetime")

    parsed = pd.Timestamp(value)

    if pd.isna(parsed):
        raise ValueError("Invalid market clock datetime")

    if parsed.tzinfo is None:
        parsed = parsed.tz_localize("UTC")

    # Alpaca timestamps may carry nanoseconds; Python datetime supports microseconds.
    # Floor explicitly to avoid emitting a Pandas precision-loss warning per symbol.
    return parsed.floor("us").to_pydatetime().astimezone(NY)


def is_regular_market_open(market_clock=None):
    if market_clock is None:
        market_clock = get_market_clock()

    return bool(market_clock.get("is_open", False))


def is_opening_range_period(now=None):
    now = _as_ny(now)
    session = get_market_session(now.date())
    if not session:
        return False
    start = session["open"]
    end = min(
        start + timedelta(minutes=OPENING_RANGE_MINUTES),
        session["close"],
    )
    return start <= now < end


def is_regular_session(now=None, market_clock=None):
    now = _as_ny(now)

    if now.weekday() >= 5:
        return False

    if market_clock is None:
        market_clock = get_market_clock()

    if not isinstance(market_clock, dict):
        return False

    if not market_clock.get("is_open", False):
        return False

    try:
        clock_now = _clock_datetime(
            market_clock.get("timestamp")
        )
        close_time = _clock_datetime(
            market_clock.get("next_close")
        )
    except Exception:
        logger.exception("Invalid Alpaca market clock")
        return False

    difference = abs(
        (now - clock_now).total_seconds()
    )

    if difference > MAX_CLOCK_DIFFERENCE_SECONDS:
        return False

    if now.date() != close_time.date():
        return False

    session = get_market_session(now.date())
    if not session:
        return False

    # Calendar boundaries are authoritative; the live clock independently
    # confirms that Alpaca considers the market open.
    return session["open"] <= now < session["close"] and now < close_time


def get_market_close_time(market_clock):
    if not isinstance(market_clock, dict):
        return None

    if not market_clock.get("is_open", False):
        return None

    try:
        return _clock_datetime(
            market_clock.get("next_close")
        )
    except Exception:
        logger.exception("Unable to parse market close time")
        return None


def is_closing_window(now, market_clock):
    close_time = get_market_close_time(market_clock)

    if close_time is None:
        return True

    now = _as_ny(now)

    if close_time.date() != now.date():
        return True

    current_minutes = now.hour * 60 + now.minute
    close_minutes = close_time.hour * 60 + close_time.minute

    return should_close_before_market_close(
        current_minutes=current_minutes,
        market_close_minutes=close_minutes,
        minutes_before_close=CLOSE_BEFORE_MARKET_END_MINUTES,
    )


# ==========================================================
# BAR FETCHING
# ==========================================================

def get_stock_bars(
    symbol,
    timeframe,
    limit=HISTORY_LIMIT,
    start=None,
    end=None,
    max_pages=50,
):
    symbol = _valid_symbol(symbol)

    if timeframe not in ("1Min", "5Min", "15Min"):
        raise ValueError("Unsupported timeframe")

    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise ValueError("Invalid bar limit")

    if not 1 <= limit <= 1000:
        raise ValueError("Bar limit must be between 1 and 1000")

    try:
        max_pages = int(max_pages)
    except (TypeError, ValueError):
        raise ValueError("Invalid maximum page count")
    if not 1 <= max_pages <= 50:
        raise ValueError("Maximum page count must be between 1 and 50")

    url = (
        f"{ALPACA_DATA_URL}/v2/stocks/"
        f"{symbol}/bars"
    )

    params = {
        "timeframe": timeframe,
        "limit": limit,
        "feed": DATA_FEED,
        "adjustment": "raw",
        "sort": "desc",
    }

    if start is not None:
        params["start"] = start

    if end is not None:
        params["end"] = end

    # Alpaca caps each page at 1,000 bars. Follow every page so an older
    # ACTIVE recommendation is not evaluated only against the newest minutes.
    bars = []
    page_token = None
    previous_page_token = None
    page_count = 0

    while True:
        request_params = dict(params)
        if page_token:
            request_params["page_token"] = page_token

        payload = _get(url, params=request_params)
        page_bars = payload.get("bars") or []

        if not isinstance(page_bars, list):
            raise ValueError("Unexpected Alpaca bars response")

        bars.extend(page_bars)
        next_page_token = payload.get("next_page_token")

        if not next_page_token:
            break

        if next_page_token == previous_page_token:
            raise ValueError("Alpaca bars pagination token did not advance")

        if page_count + 1 >= max_pages:
            logger.info(
                "Alpaca bars page cap reached symbol=%s timeframe=%s pages=%s",
                symbol, timeframe, page_count + 1,
            )
            break

        page_count += 1
        previous_page_token = next_page_token
        page_token = next_page_token

    if not bars:
        return pd.DataFrame()

    df = pd.DataFrame(bars)

    df = df.rename(columns={
        "o": "Open",
        "h": "High",
        "l": "Low",
        "c": "Close",
        "v": "Volume",
        "t": "Timestamp",
    })

    required = [
        "Open", "High", "Low",
        "Close", "Volume", "Timestamp",
    ]

    if not all(col in df.columns for col in required):
        raise ValueError("Unexpected Alpaca bar format")

    df["Timestamp"] = pd.to_datetime(
        df["Timestamp"],
        utc=True,
        errors="coerce",
    )

    for col in ("Open", "High", "Low", "Close", "Volume"):
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce",
        )

    df = df.dropna(subset=required)

    df = df[
        (df["Open"] > 0)
        & (df["High"] > 0)
        & (df["Low"] > 0)
        & (df["Close"] > 0)
        & (df["Volume"] >= 0)
        & (df["High"] >= df["Low"])
        & (df["High"] >= df["Open"])
        & (df["High"] >= df["Close"])
        & (df["Low"] <= df["Open"])
        & (df["Low"] <= df["Close"])
    ]

    df = df.sort_values("Timestamp")
    df = df.drop_duplicates("Timestamp", keep="last")
    df = df.set_index("Timestamp")

    return df[
        ["Open", "High", "Low", "Close", "Volume"]
    ]


# ==========================================================
# CLOSED CANDLE FILTER
# ==========================================================

def remove_unclosed_candle(df, timeframe, now=None):
    if df is None or df.empty:
        return pd.DataFrame()

    now = _as_utc(now)

    minutes = {
        "1Min": 1,
        "5Min": 5,
        "15Min": 15,
    }.get(timeframe)

    if minutes is None:
        raise ValueError("Unsupported timeframe")

    result = df.copy()

    if not isinstance(result.index, pd.DatetimeIndex):
        raise ValueError("Bars must have a DatetimeIndex")

    if result.index.tz is None:
        raise ValueError("Bar timestamps must be timezone-aware")

    result.index = result.index.tz_convert(UTC)

    duration = timedelta(minutes=minutes)
    buffer = timedelta(seconds=CANDLE_CLOSE_BUFFER_SECONDS)

    candle_close = result.index + duration + buffer

    result = result.loc[
        candle_close <= pd.Timestamp(now)
    ]

    return result.sort_index()


# ==========================================================
# CANDLE FRESHNESS
# ==========================================================

def validate_candle_freshness(
    df,
    timeframe,
    now=None,
    allow_prior_session_15m=False,
):
    if df is None or df.empty:
        return False, "No candles available"

    if timeframe not in MAX_CANDLE_AGE_SECONDS:
        return False, "Unsupported timeframe"

    if not isinstance(df.index, pd.DatetimeIndex):
        return False, "Invalid candle timestamps"

    if df.index.tz is None:
        return False, "Timezone missing from candle timestamps"

    now = _as_utc(now)

    latest_start = df.index[-1].to_pydatetime().astimezone(UTC)

    duration_minutes = {
        "1Min": 1,
        "5Min": 5,
        "15Min": 15,
    }[timeframe]

    latest_close = latest_start + timedelta(
        minutes=duration_minutes
    )

    age = (now - latest_close).total_seconds()

    if age < -CANDLE_CLOSE_BUFFER_SECONDS:
        return False, "Latest candle is not closed"

    age = max(0, age)

    max_age = MAX_CANDLE_AGE_SECONDS[timeframe]

    # At the open, the last completed 15m candle belongs to the prior
    # regular session. It is valid as higher-timeframe trend context only;
    # current 1m/5m data must still pass their strict freshness checks.
    if allow_prior_session_15m and timeframe == "15Min":
        now_ny = now.astimezone(NY)
        latest_close_ny = latest_close.astimezone(NY)
        if (
            is_opening_range_period(now_ny)
            and latest_close_ny.date() < now_ny.date()
        ):
            max_age = PRIOR_SESSION_15M_MAX_AGE_SECONDS

    if age > max_age:
        return False, (
            f"Stale {timeframe} data: "
            f"{int(age)} seconds since candle close"
        )

    return True, "Fresh data"


# ==========================================================
# SESSION DATA
# ==========================================================

def get_session_bars(symbol, timeframe, now=None):
    now = _as_ny(now)

    session = get_market_session(now.date())
    if not session:
        return pd.DataFrame()
    session_start = session["open"]

    if now <= session_start:
        return pd.DataFrame()

    start_utc = session_start.astimezone(UTC)
    end_utc = now.astimezone(UTC)

    return get_stock_bars(
        symbol=symbol,
        timeframe=timeframe,
        limit=SESSION_LIMIT,
        start=start_utc.isoformat(),
        end=end_utc.isoformat(),
    )


def filter_current_session_bars(
    df,
    now=None,
    market_close=None,
):
    if df is None or df.empty:
        return pd.DataFrame()

    now = _as_ny(now)

    if not isinstance(df.index, pd.DatetimeIndex):
        return pd.DataFrame()

    if df.index.tz is None:
        return pd.DataFrame()

    result = df.copy()
    result.index = result.index.tz_convert(NY)

    result = result[result.index.date == now.date()]
    session = get_market_session(now.date())
    if not session:
        return pd.DataFrame()
    result = result[result.index >= session["open"]]

    close_limit = (
        market_close.astimezone(NY)
        if isinstance(market_close, datetime)
        and market_close.date() == now.date()
        else session["close"]
    )
    close_limit = close_limit.time()

    result = result[result.index.time < close_limit]
    result = result[result.index <= now]

    return result.sort_index().tz_convert(UTC)


def filter_regular_session_history(df, now=None):
    if df is None or df.empty:
        return pd.DataFrame()

    if not isinstance(df.index, pd.DatetimeIndex):
        return pd.DataFrame()

    if df.index.tz is None:
        return pd.DataFrame()

    now_utc = _as_utc(now)
    result = df.copy()
    result.index = result.index.tz_convert(NY)

    # Apply each trading date's own official open/close. This removes
    # pre/post-market bars and correctly clips early-close sessions.
    session_mask = pd.Series(False, index=result.index)
    for session_date in set(result.index.date):
        session = get_market_session(session_date)
        if not session:
            continue
        session_mask |= (
            (result.index.date == session_date)
            & (result.index >= session["open"])
            & (result.index < session["close"])
        )

    result = result[session_mask.to_numpy()]
    result = result[
        result.index.tz_convert(UTC) <= now_utc
    ]

    return result.sort_index().tz_convert(UTC)


# ==========================================================
# HISTORICAL DATA
# ==========================================================

def get_historical_bars(symbol, timeframe, now=None):
    """Fetch one bounded page of recent bars for signal indicators.

    The signal model needs at least 25 candles and uses short EMA/RSI/
    breakout lookbacks. Pulling and paginating 30 days of 1-minute data
    for every watchlist symbol multiplied requests into the thousands
    per scan and triggered Alpaca HTTP 429 rate limits. The latest
    HISTORY_LIMIT candles are sufficient for the model and keep each
    timeframe to one market-data request per symbol.
    """
    now = _as_utc(now)

    bars = get_stock_bars(
        symbol=symbol,
        timeframe=timeframe,
        limit=HISTORY_LIMIT,
        end=now.isoformat(),
        max_pages=1,
    )

    return filter_regular_session_history(
        bars,
        now=now,
    )


def _alpaca_bars_to_frame(bars):
    """Convert Alpaca compact bar records into a validated OHLCV frame."""
    if not bars:
        return pd.DataFrame()

    df = pd.DataFrame(bars)
    df = df.rename(columns={
        "o": "Open",
        "h": "High",
        "l": "Low",
        "c": "Close",
        "v": "Volume",
        "t": "Timestamp",
    })

    required = ["Open", "High", "Low", "Close", "Volume", "Timestamp"]
    if not all(column in df.columns for column in required):
        raise ValueError("Unexpected Alpaca multi-symbol bar format")

    df["Timestamp"] = pd.to_datetime(df["Timestamp"], utc=True, errors="coerce")
    for column in ("Open", "High", "Low", "Close", "Volume"):
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.dropna(subset=required)
    df = df[
        (df["Open"] > 0)
        & (df["High"] > 0)
        & (df["Low"] > 0)
        & (df["Close"] > 0)
        & (df["Volume"] >= 0)
        & (df["High"] >= df["Low"])
        & (df["High"] >= df["Open"])
        & (df["High"] >= df["Close"])
        & (df["Low"] <= df["Open"])
        & (df["Low"] <= df["Close"])
    ]
    df = df.sort_values("Timestamp").drop_duplicates("Timestamp", keep="last")
    return df.set_index("Timestamp")[["Open", "High", "Low", "Close", "Volume"]]


def get_multi_stock_bars(symbols, timeframe, now=None, limit_per_symbol=HISTORY_LIMIT):
    """
    Fetch bounded OHLCV history for a batch of symbols in one Alpaca request
    stream. Alpaca's multi-symbol limit is aggregate, so batches are sized
    to keep the expected response below 10,000 bars per page.
    """
    clean = [_valid_symbol(symbol) for symbol in symbols]
    if not clean:
        return {}
    if timeframe not in ("1Min", "5Min", "15Min"):
        raise ValueError("Unsupported timeframe")

    now = _as_utc(now)
    collected = {symbol: [] for symbol in clean}
    url = f"{ALPACA_DATA_URL}/v2/stocks/bars"
    params = {
        "symbols": ",".join(clean),
        "timeframe": timeframe,
        "limit": min(10000, len(clean) * int(limit_per_symbol)),
        "feed": DATA_FEED,
        "adjustment": "raw",
        "sort": "desc",
        "start": (now - HISTORY_LOOKBACK[timeframe]).isoformat(),
        "end": now.isoformat(),
    }

    page_token = None
    previous_page_token = None
    for page_number in range(20):
        request_params = dict(params)
        if page_token:
            request_params["page_token"] = page_token
        payload = _get(url, params=request_params)
        bars_by_symbol = payload.get("bars") or {}
        if not isinstance(bars_by_symbol, dict):
            raise ValueError("Unexpected Alpaca multi-symbol bars response")

        for returned_symbol, rows in bars_by_symbol.items():
            normalized = str(returned_symbol).strip().upper()
            if normalized in collected and isinstance(rows, list):
                collected[normalized].extend(rows)

        next_page_token = payload.get("next_page_token")
        if not next_page_token:
            break
        if next_page_token == previous_page_token:
            raise ValueError("Alpaca multi-symbol pagination token did not advance")
        if page_number == 19:
            raise ValueError("Alpaca multi-symbol pagination page cap reached")
        previous_page_token = next_page_token
        page_token = next_page_token

    output = {}
    for symbol, rows in collected.items():
        frame = filter_regular_session_history(
            _alpaca_bars_to_frame(rows),
            now=now,
        )
        # The API limit is aggregate across all symbols. Cap the final frame
        # per symbol as well, so a multi-page response cannot exceed the
        # engine's documented HISTORY_LIMIT for any one symbol.
        output[symbol] = frame.tail(int(limit_per_symbol))
    return output


def fetch_watchlist_market_data(symbols, now=None, market_clock=None):
    """
    Fetch all three analysis timeframes for every watchlist symbol.
    Four batches of 50 symbols require 12 market-data request streams for
    the 200-symbol universe, rather than hundreds of per-symbol requests.
    """
    now = _as_ny(now)
    output = {
        symbol: {
            "bars_1m": pd.DataFrame(),
            "bars_5m": pd.DataFrame(),
            "bars_15m": pd.DataFrame(),
            "session_bars_5m": pd.DataFrame(),
            "error": None,
        }
        for symbol in symbols
    }
    request_count = 0

    for offset in range(0, len(symbols), MARKET_DATA_BATCH_SIZE):
        batch = symbols[offset:offset + MARKET_DATA_BATCH_SIZE]
        for timeframe, key in (
            ("1Min", "bars_1m"),
            ("5Min", "bars_5m"),
            ("15Min", "bars_15m"),
        ):
            request_count += 1
            try:
                frames = get_multi_stock_bars(
                    batch,
                    timeframe,
                    now=now,
                    limit_per_symbol=HISTORY_LIMIT,
                )
            except Exception as exc:
                logger.exception(
                    "Batch market-data fetch failed timeframe=%s batch_start=%s",
                    timeframe,
                    offset,
                )
                for symbol in batch:
                    output[symbol]["error"] = (
                        f"{timeframe} batch data request failed: {str(exc)[:250]}"
                    )
                break

            for symbol in batch:
                output[symbol][key] = frames.get(symbol, pd.DataFrame())

    for symbol in symbols:
        item = output[symbol]
        if item["error"]:
            continue
        item["session_bars_5m"] = filter_current_session_bars(
            item["bars_5m"],
            now=now,
            market_close=get_market_close_time(market_clock) if market_clock else None,
        )

    return output, request_count


# ==========================================================
# TIMEFRAME SYNCHRONIZATION
# ==========================================================

def validate_timeframe_synchronization(
    bars_1m,
    bars_5m,
    bars_15m,
    allow_prior_session_15m=False,
):
    frames = {
        "1m": (bars_1m, 1),
        "5m": (bars_5m, 5),
        "15m": (bars_15m, 15),
    }

    close_times = {}

    for name, (frame, minutes) in frames.items():
        if (
            frame is None
            or frame.empty
            or not isinstance(frame.index, pd.DatetimeIndex)
            or frame.index.tz is None
        ):
            return False, f"Invalid {name} data"

        close_times[name] = (
            frame.index[-1]
            + pd.Timedelta(minutes=minutes)
        )

    latest_1m = close_times["1m"]
    latest_5m = close_times["5m"]
    latest_15m = close_times["15m"]

    if latest_1m < latest_5m:
        return False, "1m candle closes before 5m signal candle"

    if latest_1m > latest_5m + pd.Timedelta(minutes=2):
        return False, "1m and 5m data are not synchronized"

    if latest_15m > latest_1m:
        return False, "15m trend data is newer than entry data"

    if (
        latest_1m - latest_15m > pd.Timedelta(minutes=20)
        and not allow_prior_session_15m
    ):
        return False, "15m trend data is too old"

    return True, "Timeframes synchronized"


# ==========================================================
# ANALYSIS RESULT HELPERS
# ==========================================================

def _blocked_result(
    base_result,
    status,
    reason,
    signal="AVOID",
):
    return {
        **base_result,
        "status": status,
        "signal": signal,
        "entry_ready": False,
        "execution_candidate": False,
        "order_submitted": False,
        "reason": reason,
    }


def _risk_unavailable_reasons(
    session_available,
    pnl_verified,
):
    reasons = []

    if not session_available:
        reasons.append(
            "Valid session-start equity is unavailable"
        )

    if not pnl_verified:
        reasons.append(
            "Daily P/L is not verified for risk authorization"
        )

    return reasons


def _target_resistance_candidates(bars_15m, entry_price, lookback=160):
    """
    Return confirmed overhead 15-minute swing highs from closed candles.
    A pivot needs two candles on each side, preventing use of an
    unconfirmed latest high. Values are sorted nearest-first.
    """
    if (
        not isinstance(bars_15m, pd.DataFrame)
        or bars_15m.empty
        or "High" not in bars_15m.columns
    ):
        return []

    entry = _positive(entry_price)
    if entry is None:
        return []

    highs = (
        pd.to_numeric(bars_15m["High"], errors="coerce")
        .dropna()
        .tail(max(5, int(lookback)))
        .tolist()
    )
    if len(highs) < 5:
        return []

    candidates = []
    for index in range(2, len(highs) - 2):
        high = float(highs[index])
        left = highs[index - 2:index]
        right = highs[index + 1:index + 3]
        if (
            high > entry
            and high >= max(left)
            and high > max(right)
        ):
            candidates.append(round(high, 4))

    return sorted(set(candidates))


# ==========================================================
# ANALYZE ONE STOCK
# ==========================================================

def analyze_stock(
    symbol,
    session_start_equity=None,
    daily_pnl=None,
    now=None,
    account=None,
    positions=None,
    market_clock=None,
    daily_pnl_display=None,
    daily_pnl_verified=False,
    risk_usable=False,
    market_data=None,
):
    """
    Analyze one symbol.

    BUY-only strategy.

    Technical analysis and analytical trade levels can
    continue without Neon risk approval.

    Risk approval requires:
    - Valid session-start equity.
    - Verified daily P/L.
    - Explicit risk_usable=True.
    - Daily loss guard approval.
    - Asset eligibility.
    - Valid position sizing and buying power.

    Trade levels are analytical only.
    No orders are submitted.
    """

    now = _as_ny(now)
    symbol = _valid_symbol(symbol)

    session_available = _positive(session_start_equity)

    if account is None:
        account = get_paper_account()

    if positions is None:
        positions = get_open_positions()

    if market_clock is None:
        market_clock = get_market_clock()

    if not isinstance(positions, list):
        raise ValueError("Actual positions list is required")

    if not isinstance(account, dict):
        raise ValueError("Invalid account data")

    if not _positive(account.get("equity")):
        raise ValueError("Invalid current account equity")

    if not _finite_number(account.get("buying_power")):
        raise ValueError("Invalid account buying power")

    if float(account["buying_power"]) < 0:
        raise ValueError("Negative account buying power")

    display_pnl = (
        daily_pnl_display
        if _finite_number(daily_pnl_display)
        else daily_pnl
    )

    display_pnl_valid = _finite_number(display_pnl)

    verified_pnl_valid = (
        bool(daily_pnl_verified)
        and bool(risk_usable)
        and _finite_number(daily_pnl)
    )

    risk_pnl = (
        float(daily_pnl)
        if verified_pnl_valid
        else None
    )

    risk_inputs_available = (
        session_available and verified_pnl_valid
    )

    open_position_count = len(positions)

    held_symbols = {
        str(position.get("symbol", "")).upper()
        for position in positions
        if isinstance(position, dict)
    }

    daily_guard = check_daily_loss_guard(
        session_start_equity=(
            session_start_equity
            if session_available
            else None
        ),
        current_daily_pnl=risk_pnl,
    )

    base_result = {
        "symbol": symbol,
        "timestamp": now.isoformat(),
        "market_timezone": "America/New_York",
        "data_feed": DATA_FEED,

        "current_account_equity": float(account["equity"]),

        "session_start_equity": (
            float(session_start_equity)
            if session_available
            else None
        ),

        "session_equity_available": session_available,

        "daily_pnl": (
            float(display_pnl)
            if display_pnl_valid
            else None
        ),

        "daily_pnl_available": display_pnl_valid,
        "daily_pnl_verified": verified_pnl_valid,
        "daily_pnl_risk_usable": verified_pnl_valid,
        "risk_inputs_available": risk_inputs_available,

        "open_positions": open_position_count,
        "daily_loss_guard": daily_guard,

        "execution_candidate": False,
        "order_submitted": False,
        "execution_mode": "READ_ONLY",
    }

    # ------------------------------------------------------
    # Market status
    # ------------------------------------------------------

    if not is_regular_session(now, market_clock):
        return _blocked_result(
            base_result,
            "MARKET_CLOSED",
            "Regular market session is not open or clock is invalid",
            "WAIT",
        )

    if is_closing_window(now, market_clock):
        return _blocked_result(
            base_result,
            "CLOSING_WINDOW",
            "No new entries near actual market close",
            "WAIT",
        )

    # ------------------------------------------------------
    # Position and account checks
    # ------------------------------------------------------

    if symbol in held_symbols:
        return _blocked_result(
            base_result,
            "POSITION_ALREADY_OPEN",
            "This symbol already has an open position",
            "WAIT",
        )

    if open_position_count >= MAX_OPEN_POSITIONS:
        return _blocked_result(
            base_result,
            "MAX_POSITIONS_REACHED",
            "Maximum of three open positions reached",
            "WAIT",
        )

    if account.get("trading_blocked", False):
        return _blocked_result(
            base_result,
            "ACCOUNT_BLOCKED",
            "Alpaca account is trading blocked",
        )

    # ------------------------------------------------------
    # Fetch market data
    # ------------------------------------------------------

    if market_data is not None:
        if market_data.get("error"):
            raise requests.RequestException(market_data["error"])
        bars_1m = market_data.get("bars_1m", pd.DataFrame())
        bars_5m = market_data.get("bars_5m", pd.DataFrame())
        bars_15m = market_data.get("bars_15m", pd.DataFrame())
        session_bars_5m = market_data.get("session_bars_5m", pd.DataFrame())
    else:
        # Standalone Analyze Stock keeps its single-symbol data path.
        bars_1m = get_historical_bars(symbol, "1Min", now)
        bars_5m = get_historical_bars(symbol, "5Min", now)
        bars_15m = get_historical_bars(symbol, "15Min", now)
        session_bars_5m = get_session_bars(symbol, "5Min", now)

    bars_1m = remove_unclosed_candle(
        bars_1m, "1Min", now
    )

    bars_5m = remove_unclosed_candle(
        bars_5m, "5Min", now
    )

    bars_15m = remove_unclosed_candle(
        bars_15m, "15Min", now
    )

    session_bars_5m = remove_unclosed_candle(
        session_bars_5m, "5Min", now
    )

    market_close = get_market_close_time(market_clock)

    session_bars_5m = filter_current_session_bars(
        session_bars_5m,
        now,
        market_close=market_close,
    )

    if len(session_bars_5m) < MIN_SESSION_BARS:
        return _blocked_result(
            base_result,
            "INSUFFICIENT_SESSION_DATA",
            "Not enough current-session 5m candles",
        )

    session_fresh, session_message = (
        validate_candle_freshness(
            session_bars_5m,
            "5Min",
            now,
        )
    )

    if not session_fresh:
        return _blocked_result(
            base_result,
            "STALE_SESSION_DATA",
            session_message,
        )

    allow_prior_session_15m = bool(
        is_opening_range_period(now)
        and not bars_15m.empty
        and bars_15m.index[-1].tz_convert(NY).date() < now.date()
    )

    # ------------------------------------------------------
    # Validate historical frames
    # ------------------------------------------------------

    frames = {
        "1Min": bars_1m,
        "5Min": bars_5m,
        "15Min": bars_15m,
    }

    freshness = {}

    for timeframe, frame in frames.items():
        valid, message = validate_candle_freshness(
            frame,
            timeframe,
            now,
            allow_prior_session_15m=(
                allow_prior_session_15m and timeframe == "15Min"
            ),
        )

        freshness[timeframe] = {
            "valid": valid,
            "message": message,
        }

        if not valid:
            result = _blocked_result(
                base_result,
                "STALE_OR_MISSING_DATA",
                message,
            )
            result["data_quality"] = freshness
            return result

    if any(
        frame is None or len(frame) < 25
        for frame in frames.values()
    ):
        result = _blocked_result(
            base_result,
            "INSUFFICIENT_HISTORY",
            "At least 25 closed candles per timeframe are required",
        )
        result["data_quality"] = freshness
        result["history_quality"] = {
            timeframe: {
                "valid": frame is not None and len(frame) >= 25,
                "bars": len(frame) if frame is not None else 0,
                "minimum_bars": 25,
                "message": (
                    "Sufficient closed candles"
                    if frame is not None and len(frame) >= 25
                    else f"Insufficient closed candles: {len(frame) if frame is not None else 0}/25"
                ),
            }
            for timeframe, frame in frames.items()
        }
        return result

    # ------------------------------------------------------
    # Synchronization
    # ------------------------------------------------------

    synchronized, sync_message = (
        validate_timeframe_synchronization(
            bars_1m,
            bars_5m,
            bars_15m,
            allow_prior_session_15m=allow_prior_session_15m,
        )
    )

    if not synchronized:
        result = _blocked_result(
            base_result,
            "TIMEFRAME_MISMATCH",
            sync_message,
        )
        result["data_quality"] = freshness
        return result

    # ------------------------------------------------------
    # Technical analysis
    # ------------------------------------------------------

    result = analyze_intraday_signal(
        bars_1m=bars_1m,
        bars_5m=bars_5m,
        bars_15m=bars_15m,
        session_bars_5m=session_bars_5m,
        allow_prior_session_15m=allow_prior_session_15m,
    )

    result.update(base_result)

    result["status"] = "ANALYZED"
    result["data_quality"] = freshness

    result["session_vwap_data"] = {
        "valid": True,
        "bars": len(session_bars_5m),
        "latest_timestamp": (
            session_bars_5m.index[-1].isoformat()
        ),
    }

    result["order_submitted"] = False
    result["execution_candidate"] = False
    result["execution_mode"] = "READ_ONLY"

    # ------------------------------------------------------
    # BUY-ONLY SIGNAL VALIDATION
    # ------------------------------------------------------

    direction = result.get("direction")

    if direction != "BUY":
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "No valid BUY direction. SELL signals are not tradable."
            ],
        }
        result["execution_candidate"] = False
        return result

    if result.get("signal") not in (
        "BUY",
        "STRONG BUY",
    ):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Signal is not BUY or STRONG BUY"
            ],
        }
        return result

    if not result.get("entry_ready", False):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "BUY entry timing is not confirmed"
            ],
        }
        return result

    # ------------------------------------------------------
    # VALIDATE ENTRY AND ATR
    # ------------------------------------------------------

    entry = result.get("entry_price")
    atr = result.get("atr")

    if not _positive(entry) or not _positive(atr):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Invalid confirmed BUY entry price or ATR"
            ],
        }
        return result

    # ------------------------------------------------------
    # ANALYTICAL TAKE PROFIT AND STOP LOSS
    # ------------------------------------------------------
    #
    # This calculation intentionally occurs BEFORE:
    # - Neon risk input approval.
    # - Verified daily P/L gate.
    # - Daily loss guard.
    # - Asset eligibility.
    # - Position sizing.
    #
    # These levels are analytical only.
    # They do not authorize or submit an order.
    # ------------------------------------------------------

    levels = calculate_trade_levels(
        direction="BUY",
        entry_price=entry,
        atr=atr,
        support=result.get("support"),
        resistance=result.get("resistance"),
        risk_reward=2.0,
        target_candidates=_target_resistance_candidates(
            bars_15m,
            entry,
        ),
        dynamic_target=True,
        volume_ratio=result.get("volume_ratio"),
        trend_aligned=result.get("trend_aligned", False),
        breakout=result.get("breakout", False),
        rsi=result.get("rsi"),
    )

    result["trade_levels"] = levels

    result["trade_levels_analytical_only"] = True
    result["trade_levels_execution_approved"] = False

    if not isinstance(levels, dict) or not levels.get("valid", False):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                (
                    levels.get(
                        "reason",
                        "Trade level calculation failed",
                    )
                    if isinstance(levels, dict)
                    else "Invalid trade level calculation response"
                )
            ],
        }
        return result

    # ------------------------------------------------------
    # RISK INPUT GATE
    # ------------------------------------------------------

    if not risk_inputs_available:
        reasons = _risk_unavailable_reasons(
            session_available,
            verified_pnl_valid,
        )

        result["status"] = "RISK_INPUTS_UNAVAILABLE"

        result["risk_check"] = {
            "approved": False,
            "reasons": reasons,
        }

        result["execution_candidate"] = False
        return result

    if daily_guard.get("blocked", True):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                daily_guard.get(
                    "reason",
                    "Daily loss guard blocked",
                )
            ],
        }
        return result

    # ------------------------------------------------------
    # CURRENT ACCOUNT VALUES
    # ------------------------------------------------------

    current_equity = float(account["equity"])
    buying_power = float(account["buying_power"])

    # ------------------------------------------------------
    # ASSET ELIGIBILITY
    # ------------------------------------------------------

    asset = get_asset_details(symbol)

    asset_valid, asset_reason = validate_asset_for_direction(
        asset=asset,
        account=account,
        direction="BUY",
    )

    result["asset_eligibility"] = {
        **asset,
        "valid": asset_valid,
        "reason": asset_reason,
    }

    if not asset_valid:
        result["risk_check"] = {
            "approved": False,
            "reasons": [asset_reason],
        }
        return result

    # ------------------------------------------------------
    # POSITION SIZING
    # ------------------------------------------------------

    size = calculate_position_size(
        account_equity=current_equity,
        entry_price=levels["entry"],
        stop_price=levels["stop_loss"],
        direction="BUY",
    )

    if not size.get("valid", False):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                size.get(
                    "reason",
                    "Position sizing failed",
                )
            ],
        }
        result["position_size"] = size
        return result

    # ------------------------------------------------------
    # BUYING POWER CAP
    # ------------------------------------------------------

    buying_power_shares = math.floor(
        buying_power / levels["entry"]
    )

    approved_shares = min(
        size["shares"],
        buying_power_shares,
    )

    size["shares_before_buying_power"] = int(size["shares"])
    size["buying_power_shares"] = int(buying_power_shares)
    size["shares"] = int(approved_shares)

    size["actual_risk"] = round(
        approved_shares * levels["risk_per_share"],
        4,
    )

    size["position_notional"] = round(
        approved_shares * levels["entry"],
        4,
    )

    size["buying_power_limited"] = bool(
        approved_shares < size["shares_before_buying_power"]
    )

    size["actual_risk_fraction"] = (
        round(size["actual_risk"] / current_equity, 6)
        if current_equity > 0
        else None
    )

    risk_limit = current_equity * RISK_PER_TRADE

    if size["actual_risk"] > risk_limit + 0.01:
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Actual position risk exceeds 0.5% limit"
            ],
        }
        result["position_size"] = size
        return result

    if size["shares"] <= 0:
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Insufficient buying power or calculated size is zero"
            ],
        }
        result["position_size"] = size
        return result

    # ------------------------------------------------------
    # FINAL RISK VALIDATION
    # ------------------------------------------------------

    risk_check = validate_trade(
        signal="BUY",
        account_equity=current_equity,
        open_positions=open_position_count,
        daily_pnl=risk_pnl,
        entry_price=levels["entry"],
        stop_price=levels["stop_loss"],
        target_price=levels["target"],
        session_start_equity=session_start_equity,
    )

    result["position_size"] = size
    result["risk_check"] = risk_check

    result["execution_candidate"] = bool(
        risk_check.get("approved", False)
        and size["shares"] > 0
        and not account.get("trading_blocked", False)
        and asset_valid
        and verified_pnl_valid
        and session_available
        and direction == "BUY"
    )

    result["trade_levels_execution_approved"] = (
        result["execution_candidate"]
    )

    result["order_submitted"] = False
    result["execution_mode"] = "READ_ONLY"

    return result


# ==========================================================
# WATCHLIST SCANNER
# ==========================================================

def summarize_scan_coverage(scan_result):
    """Summarize per-symbol coverage so empty signals cannot hide failed data fetches."""
    if not isinstance(scan_result, dict):
        return {
            "quality": "INVALID_RESULT",
            "symbols_attempted": 0,
            "symbols_returned": 0,
            "data_errors": 0,
            "analysis_errors": 0,
            "buy_signals": 0,
            "strong_buy_signals": 0,
        }

    rows = scan_result.get("results")
    rows = rows if isinstance(rows, list) else []
    try:
        attempted = max(0, int(scan_result.get("symbols_scanned") or len(rows)))
    except (TypeError, ValueError, OverflowError):
        attempted = len(rows)

    data_errors = sum(
        1 for row in rows
        if isinstance(row, dict) and str(row.get("status") or "").upper() == "DATA_ERROR"
    )
    analysis_errors = sum(
        1 for row in rows
        if isinstance(row, dict) and str(row.get("status") or "").upper() == "ANALYSIS_ERROR"
    )
    returned = len(rows)
    missing = max(0, attempted - returned)

    # A returned row is not proof that a symbol was successfully analyzed.
    # Keep legacy "OK" rows valid for compatibility with older tests/data,
    # while requiring production rows to reach ANALYZED (or the explicit
    # risk-inputs-unavailable state after technical analysis has completed).
    analysis_ready_statuses = {
        "OK",
        "ANALYZED",
        "RISK_INPUTS_UNAVAILABLE",
    }
    analysis_ready = sum(
        1 for row in rows
        if isinstance(row, dict)
        and str(row.get("status") or "").upper() in analysis_ready_statuses
    )
    analysis_blocked = max(0, returned - analysis_ready)

    buys = sum(
        1 for row in rows
        if isinstance(row, dict) and str(row.get("signal") or "").upper().replace("_", " ") == "BUY"
        and str(row.get("status") or "").upper() in analysis_ready_statuses
    )
    strong_buys = sum(
        1 for row in rows
        if isinstance(row, dict) and str(row.get("signal") or "").upper().replace("_", " ") == "STRONG BUY"
        and str(row.get("status") or "").upper() in analysis_ready_statuses
    )
    if attempted == 0:
        quality = "NO_SYMBOLS"
    elif data_errors or analysis_errors or missing or analysis_blocked:
        quality = "INCOMPLETE"
    else:
        quality = "COMPLETE"

    return {
        "quality": quality,
        "symbols_attempted": attempted,
        "symbols_returned": returned,
        "symbols_missing": missing,
        "symbols_analysis_ready": analysis_ready,
        "symbols_analysis_blocked": analysis_blocked,
        "data_errors": data_errors,
        "analysis_errors": analysis_errors,
        "buy_signals": buys,
        "strong_buy_signals": strong_buys,
        "coverage_pct": round(analysis_ready / attempted * 100, 1) if attempted else 0.0,
        "scan_timestamp": scan_result.get("timestamp"),
        "data_feed": scan_result.get("data_feed"),
    }


def summarize_scan_runtime(scan_result):
    """Summarize scan duration and per-timeframe freshness evidence."""
    if not isinstance(scan_result, dict):
        return {
            "scan_duration_seconds": None,
            "market_data_request_streams": 0,
            "analysis_workers": 0,
            "timeframes": {},
            "analysis_status_counts": {},
        }

    rows = scan_result.get("results")
    rows = rows if isinstance(rows, list) else []
    timeframes = {}
    history_timeframes = {}
    statuses = {}

    for row in rows:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "UNKNOWN").upper()
        statuses[status] = statuses.get(status, 0) + 1
        quality = row.get("data_quality")
        if isinstance(quality, dict):
            for timeframe, evidence in quality.items():
                bucket = timeframes.setdefault(
                    str(timeframe),
                    {"checked": 0, "valid": 0, "invalid": 0},
                )
                if not isinstance(evidence, dict) or not isinstance(evidence.get("valid"), bool):
                    continue
                bucket["checked"] += 1
                bucket["valid" if evidence["valid"] else "invalid"] += 1
        history = row.get("history_quality")
        if isinstance(history, dict):
            for timeframe, evidence in history.items():
                bucket = history_timeframes.setdefault(
                    str(timeframe),
                    {"checked": 0, "sufficient": 0, "insufficient": 0, "bars_total": 0},
                )
                if not isinstance(evidence, dict) or not isinstance(evidence.get("valid"), bool):
                    continue
                bucket["checked"] += 1
                bucket["sufficient" if evidence["valid"] else "insufficient"] += 1
                bars = evidence.get("bars")
                if isinstance(bars, int) and not isinstance(bars, bool) and bars >= 0:
                    bucket["bars_total"] += bars

    return {
        "scan_duration_seconds": scan_result.get("scan_duration_seconds"),
        "market_data_request_streams": scan_result.get("market_data_request_streams", 0),
        "market_data_batch_size": scan_result.get("market_data_batch_size", 0),
        "analysis_workers": scan_result.get("analysis_workers", 0),
        "timeframes": timeframes,
        "history_timeframes": history_timeframes,
        "analysis_status_counts": statuses,
    }

def scan_watchlist(
    symbols=None,
    session_start_equity=None,
    daily_pnl=None,
    now=None,
):
    """
    Scan and fully analyze up to 200 symbols.

    Production baseline and P/L are read from Neon.

    Legacy session_start_equity and daily_pnl arguments
    are retained for compatibility only and are ignored.

    No automatic baseline capture.
    No order submission.
    """

    if session_start_equity is not None or daily_pnl is not None:
        logger.warning(
            "Ignoring externally supplied session equity/daily P&L. "
            "Neon is the only production state source."
        )

    scan_started_monotonic = time.monotonic()
    fixed_time = now is not None
    scan_now = _as_ny(now)

    if symbols is None:
        symbols = DEFAULT_SYMBOLS

    clean_symbols = []

    for item in symbols:
        if not item:
            continue

        symbol = _valid_symbol(item)

        if symbol not in clean_symbols:
            clean_symbols.append(symbol)

    symbols = clean_symbols[:MAX_SYMBOLS]

    # ------------------------------------------------------
    # SHARED ALPACA ACCOUNT DATA
    # ------------------------------------------------------

    account = get_paper_account()
    positions = get_open_positions()
    market_clock = get_market_clock()

    # ------------------------------------------------------
    # READ BASELINE AND CALCULATE P/L ONCE PER SCAN
    # ------------------------------------------------------

    session_state = get_intraday_session_state(
        current_equity=account["equity"],
        now=scan_now,
    )

    session_start = (
        session_state["session_start_equity"]
        if session_state["session_equity_available"]
        else None
    )

    display_pnl = (
        session_state["daily_pnl"]
        if session_state["daily_pnl_available"]
        else None
    )

    verified_pnl = (
        display_pnl
        if session_state["daily_pnl_risk_usable"]
        else None
    )

    daily_guard = check_daily_loss_guard(
        session_start_equity=session_start,
        current_daily_pnl=verified_pnl,
    )

    positions_unrealized_pnl = (
        calculate_positions_unrealized_pnl(positions)
    )

    def analyze_one_symbol(symbol):
        try:
            symbol_now = (
                scan_now
                if fixed_time
                else _as_ny()
            )
            return analyze_stock(
                symbol=symbol,
                session_start_equity=session_start,
                daily_pnl=verified_pnl,
                daily_pnl_display=display_pnl,
                daily_pnl_verified=session_state["daily_pnl_verified"],
                risk_usable=session_state["daily_pnl_risk_usable"],
                now=symbol_now,
                account=account,
                positions=positions,
                market_clock=market_clock,
                market_data=market_data_by_symbol.get(symbol),
            )
        except requests.RequestException as exc:
            logger.exception("Alpaca request failed for %s", symbol)
            return {
                "symbol": symbol,
                "status": "DATA_ERROR",
                "signal": "AVOID",
                "execution_candidate": False,
                "order_submitted": False,
                "execution_mode": "READ_ONLY",
                "error": str(exc)[:300],
            }
        except Exception as exc:
            logger.exception("Analysis failed for %s", symbol)
            return {
                "symbol": symbol,
                "status": "ANALYSIS_ERROR",
                "signal": "AVOID",
                "execution_candidate": False,
                "order_submitted": False,
                "execution_mode": "READ_ONLY",
                "error": str(exc)[:300],
            }

    market_data_by_symbol = {}
    market_data_requests = 0
    if is_regular_session(scan_now, market_clock) and not is_closing_window(scan_now, market_clock):
        market_data_by_symbol, market_data_requests = fetch_watchlist_market_data(
            symbols,
            now=scan_now,
            market_clock=market_clock,
        )

    # Analyze symbols concurrently with a bounded worker count. Results are
    # reassembled in watchlist order so report ordering remains deterministic.
    if symbols:
        with ThreadPoolExecutor(
            max_workers=min(MAX_ANALYSIS_WORKERS, len(symbols))
        ) as executor:
            results = list(executor.map(analyze_one_symbol, symbols))
    else:
        results = []

    scan_duration_seconds = round(
        time.monotonic() - scan_started_monotonic,
        3,
    )

    close_time = get_market_close_time(market_clock)

    return {
        "timestamp": scan_now.isoformat(),
        "market_timezone": "America/New_York",
        "data_feed": DATA_FEED,

        "symbols_scanned": len(symbols),
        "scan_duration_seconds": scan_duration_seconds,
        "analysis_workers": min(MAX_ANALYSIS_WORKERS, len(symbols)) if symbols else 0,
        "market_data_request_streams": market_data_requests,
        "market_data_batch_size": MARKET_DATA_BATCH_SIZE,

        "current_account_equity": account["equity"],
        "session_start_equity": session_start,

        "session_equity_available": (
            session_state["session_equity_available"]
        ),

        "buying_power": account["buying_power"],
        "open_positions": len(positions),

        "positions_unrealized_pnl": positions_unrealized_pnl,

        "daily_pnl": display_pnl,
        "daily_pnl_available": (
            session_state["daily_pnl_available"]
        ),
        "daily_pnl_verified": (
            session_state["daily_pnl_verified"]
        ),
        "cash_flows_verified": (
            session_state["cash_flows_verified"]
        ),
        "daily_pnl_risk_usable": (
            session_state["daily_pnl_risk_usable"]
        ),
        "daily_pnl_message": (
            session_state["daily_pnl_message"]
        ),
        "daily_pnl_source": "NEON",
        "cash_flow_verification_saved": (
            session_state["cash_flow_verification_saved"]
        ),
        "cash_flow_verification_checked_at": (
            session_state["cash_flow_verification_checked_at"]
        ),
        "cash_flow_activity_count": (
            session_state["cash_flow_activity_count"]
        ),
        "cash_flow_page_count": (
            session_state["cash_flow_page_count"]
        ),

        "risk_inputs_available": (
            session_state["risk_inputs_available"]
        ),

        "state_available": session_state["state_available"],
        "state_message": session_state["state_message"],

        "daily_loss_guard": daily_guard,

        "short_execution_enabled": SHORT_EXECUTION_ENABLED,
        "execution_mode": "READ_ONLY",

        "market_open": bool(
            market_clock.get("is_open", False)
        ),

        "market_close": (
            close_time.isoformat()
            if close_time is not None
            else market_clock.get("next_close")
        ),

        "results": results,
        "orders_submitted": 0,
    }
