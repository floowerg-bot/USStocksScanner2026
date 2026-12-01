
"""
INTRADAY ENGINE V1.4

Alpaca IEX market data
Signals V1.4
Risk V1.4

Independent from Swing V10.
Read-only API access.
No orders are submitted.

IMPORTANT:
- No POST, PATCH or DELETE requests.
- BUY candidates require full risk validation.
- SELL signals are analytical only until short margin
  requirements are independently verified.
- Missing daily P/L blocks execution candidates.
"""

import os
import math
import logging
import requests
import pandas as pd

from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo

from intraday_signals import analyze_intraday_signal

from intraday_risk import (
    calculate_trade_levels,
    calculate_position_size,
    validate_trade,
    check_daily_loss_guard,
    should_close_before_market_close,
)


logger = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")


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

MAX_SYMBOLS = 30

DEFAULT_SYMBOLS = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL",
    "META", "AVGO", "TSLA", "COST", "NFLX",
    "AMD", "ADBE", "PEP", "CSCO", "QCOM",
    "INTC", "AMGN", "TXN", "INTU", "HON",
    "AMAT", "BKNG", "SBUX", "GILD", "ISRG",
    "MU", "LRCX", "ADI", "PANW", "VRTX",
]

MARKET_OPEN = dt_time(9, 30)
REGULAR_MARKET_CLOSE = dt_time(16, 0)

OPENING_RANGE_MINUTES = 15

HISTORY_LIMIT = 200
SESSION_LIMIT = 1000

CANDLE_CLOSE_BUFFER_SECONDS = 2

MAX_CANDLE_AGE_SECONDS = {
    "1Min": 180,
    "5Min": 480,
    "15Min": 1200,
}

MIN_SESSION_BARS = 2

CLOSE_BEFORE_MARKET_END_MINUTES = 10

MAX_CLOCK_DIFFERENCE_SECONDS = 300

RISK_PER_TRADE = 0.005
MAX_OPEN_POSITIONS = 3

# Short execution remains disabled pending margin verification.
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
            "true",
            "1",
            "yes",
        )

    return False


# ==========================================================
# HTTP SESSION
# ==========================================================

SESSION = requests.Session()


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
    """
    GET-only helper.

    No order-submission endpoint is used.
    """

    response = SESSION.get(
        url,
        headers=_headers(),
        params=params,
        timeout=timeout,
    )

    response.raise_for_status()

    return response.json()


# ==========================================================
# ACCOUNT
# ==========================================================

def get_paper_account():
    """
    Read-only account information.
    """

    payload = _get(
        f"{ALPACA_BASE_URL}/account"
    )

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
    """
    Read-only positions endpoint.
    """

    payload = _get(
        f"{ALPACA_BASE_URL}/positions"
    )

    if not isinstance(payload, list):
        raise ValueError(
            "Unexpected Alpaca positions response"
        )

    positions = []

    for item in payload:
        symbol = str(
            item.get("symbol", "")
        ).upper().strip()

        if not symbol:
            raise ValueError(
                "Position response contains an invalid symbol"
            )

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


# ==========================================================
# DAILY P/L VALIDATION
# ==========================================================

def validate_daily_pnl(daily_pnl):
    """
    Validate externally supplied session P/L.

    The caller must supply realized plus unrealized
    session P/L.

    Missing or invalid P/L is not treated as zero.
    """

    if daily_pnl is None:
        return False, None, "Daily P/L is unavailable"

    if not _finite_number(daily_pnl):
        return False, None, "Daily P/L is invalid"

    return True, float(daily_pnl), "Daily P/L available"


def calculate_positions_unrealized_pnl(positions):
    """
    Sum unrealized P/L from current Alpaca positions.

    This is NOT the full daily P/L.
    It does not include realized P/L from closed trades.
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
# ASSET ELIGIBILITY
# ==========================================================

def get_asset_details(symbol):
    """
    Read-only asset lookup.
    """

    symbol = _valid_symbol(symbol)

    payload = _get(
        f"{ALPACA_BASE_URL}/assets/{symbol}"
    )

    if not isinstance(payload, dict):
        raise ValueError(
            "Unexpected Alpaca asset response"
        )

    return {
        "symbol": symbol,
        "status": payload.get("status"),

        "tradable": _parse_bool(
            payload.get("tradable", False)
        ),

        "shortable": _parse_bool(
            payload.get("shortable", False)
        ),

        "easy_to_borrow": _parse_bool(
            payload.get("easy_to_borrow", False)
        ),

        "fractionable": _parse_bool(
            payload.get("fractionable", False)
        ),
    }


def validate_asset_for_direction(
    asset,
    account,
    direction
):
    """
    Conservative eligibility check.

    SELL represents opening a short position in this engine.
    """

    if direction not in ("BUY", "SELL"):
        return False, "Invalid trade direction"

    if not asset.get("tradable", False):
        return False, "Asset is not tradable"

    if asset.get("status") != "active":
        return False, "Asset is not active"

    if direction == "SELL":
        if not SHORT_EXECUTION_ENABLED:
            return False, (
                "Short execution is disabled pending margin verification"
            )

        if not account.get("shorting_enabled", False):
            return False, "Account short selling is not enabled"

        if not asset.get("shortable", False):
            return False, "Asset is not shortable"

        if not asset.get("easy_to_borrow", False):
            return False, "Asset is not marked easy to borrow"

    return True, "Asset eligible"


# ==========================================================
# MARKET CLOCK
# ==========================================================

def get_market_clock():
    """
    Alpaca clock handles holidays and early closes.
    """

    payload = _get(
        f"{ALPACA_BASE_URL}/clock"
    )

    if not isinstance(payload, dict):
        raise ValueError(
            "Invalid Alpaca market clock response"
        )

    return payload


def _clock_datetime(value):
    if not value:
        raise ValueError(
            "Missing market clock datetime"
        )

    parsed = pd.Timestamp(value)

    if pd.isna(parsed):
        raise ValueError(
            "Invalid market clock datetime"
        )

    if parsed.tzinfo is None:
        parsed = parsed.tz_localize("UTC")

    return parsed.to_pydatetime().astimezone(NY)


def is_regular_market_open(market_clock=None):
    if market_clock is None:
        market_clock = get_market_clock()

    return bool(
        market_clock.get("is_open", False)
    )


def is_opening_range_period(now=None):
    now = _as_ny(now)

    start = datetime.combine(
        now.date(),
        MARKET_OPEN,
        tzinfo=NY,
    )

    end = start + timedelta(
        minutes=OPENING_RANGE_MINUTES
    )

    return start <= now < end


def is_regular_session(now=None, market_clock=None):
    """
    Requires a valid Alpaca clock response.
    Missing or stale clock data fails closed.
    """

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
        logger.exception(
            "Invalid Alpaca market clock"
        )
        return False

    difference = abs(
        (now - clock_now).total_seconds()
    )

    if difference > MAX_CLOCK_DIFFERENCE_SECONDS:
        return False

    if now.date() != close_time.date():
        return False

    market_open = datetime.combine(
        now.date(),
        MARKET_OPEN,
        tzinfo=NY,
    )

    if not (market_open <= now < close_time):
        return False

    return True


def get_market_close_time(market_clock):
    """
    Returns actual next market close in New York time.
    Supports early closing sessions.
    """

    if not isinstance(market_clock, dict):
        return None

    if not market_clock.get("is_open", False):
        return None

    try:
        return _clock_datetime(
            market_clock.get("next_close")
        )

    except Exception:
        logger.exception(
            "Unable to parse market close time"
        )
        return None


def is_closing_window(now, market_clock):
    close_time = get_market_close_time(
        market_clock
    )

    if close_time is None:
        return True

    now = _as_ny(now)

    if close_time.date() != now.date():
        return True

    current_minutes = (
        now.hour * 60 + now.minute
    )

    close_minutes = (
        close_time.hour * 60 + close_time.minute
    )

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
    end=None
):
    symbol = _valid_symbol(symbol)

    allowed = {
        "1Min",
        "5Min",
        "15Min",
    }

    if timeframe not in allowed:
        raise ValueError(
            "Unsupported timeframe"
        )

    try:
        limit = int(limit)

    except (TypeError, ValueError):
        raise ValueError(
            "Invalid bar limit"
        )

    if not 1 <= limit <= 1000:
        raise ValueError(
            "Bar limit must be between 1 and 1000"
        )

    url = (
        f"{ALPACA_DATA_URL}/v2/stocks/"
        f"{symbol}/bars"
    )

    params = {
        "timeframe": timeframe,
        "limit": limit,
        "feed": DATA_FEED,
        "adjustment": "raw",
    }

    if start is not None:
        params["start"] = start

    if end is not None:
        params["end"] = end

    payload = _get(
        url,
        params=params,
    )

    bars = payload.get("bars") or []

    if not isinstance(bars, list):
        raise ValueError(
            "Unexpected Alpaca bars response"
        )

    if not bars:
        return pd.DataFrame()

    df = pd.DataFrame(bars)

    df = df.rename(
        columns={
            "o": "Open",
            "h": "High",
            "l": "Low",
            "c": "Close",
            "v": "Volume",
            "t": "Timestamp",
        }
    )

    required = [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
        "Timestamp",
    ]

    if not all(
        col in df.columns
        for col in required
    ):
        raise ValueError(
            "Unexpected Alpaca bar format"
        )

    df["Timestamp"] = pd.to_datetime(
        df["Timestamp"],
        utc=True,
        errors="coerce",
    )

    numeric_columns = [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
    ]

    for col in numeric_columns:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce",
        )

    df = df.dropna(
        subset=required
    )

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

    df = df.sort_values(
        "Timestamp"
    )

    df = df.drop_duplicates(
        "Timestamp",
        keep="last",
    )

    df = df.set_index(
        "Timestamp"
    )

    return df[numeric_columns]


# ==========================================================
# CLOSED CANDLE FILTER
# ==========================================================

def remove_unclosed_candle(
    df,
    timeframe,
    now=None
):
    """
    Alpaca timestamps identify candle start time.

    Accept only candles whose complete duration plus
    close buffer has elapsed.
    """

    if df is None or df.empty:
        return pd.DataFrame()

    now = _as_utc(now)

    minutes = {
        "1Min": 1,
        "5Min": 5,
        "15Min": 15,
    }.get(timeframe)

    if minutes is None:
        raise ValueError(
            "Unsupported timeframe"
        )

    result = df.copy()

    if not isinstance(
        result.index,
        pd.DatetimeIndex
    ):
        raise ValueError(
            "Bars must have a DatetimeIndex"
        )

    if result.index.tz is None:
        raise ValueError(
            "Bar timestamps must be timezone-aware"
        )

    result.index = result.index.tz_convert(
        UTC
    )

    duration = timedelta(
        minutes=minutes
    )

    buffer = timedelta(
        seconds=CANDLE_CLOSE_BUFFER_SECONDS
    )

    candle_close = (
        result.index + duration + buffer
    )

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
    now=None
):
    """
    Freshness is measured from candle close time.
    """

    if df is None or df.empty:
        return False, "No candles available"

    if timeframe not in MAX_CANDLE_AGE_SECONDS:
        return False, "Unsupported timeframe"

    if not isinstance(
        df.index,
        pd.DatetimeIndex
    ):
        return False, "Invalid candle timestamps"

    if df.index.tz is None:
        return False, "Timezone missing from candle timestamps"

    now = _as_utc(now)

    latest_start = df.index[-1].to_pydatetime().astimezone(
        UTC
    )

    duration_minutes = {
        "1Min": 1,
        "5Min": 5,
        "15Min": 15,
    }[timeframe]

    latest_close = (
        latest_start
        + timedelta(minutes=duration_minutes)
    )

    age = (
        now - latest_close
    ).total_seconds()

    if age < -CANDLE_CLOSE_BUFFER_SECONDS:
        return False, "Latest candle is not closed"

    age = max(0, age)

    max_age = MAX_CANDLE_AGE_SECONDS[
        timeframe
    ]

    if age > max_age:
        return False, (
            f"Stale {timeframe} data: "
            f"{int(age)} seconds since candle close"
        )

    return True, "Fresh data"


# ==========================================================
# SESSION DATA
# ==========================================================

def get_session_bars(
    symbol,
    timeframe,
    now=None
):
    now = _as_ny(now)

    session_start = datetime.combine(
        now.date(),
        MARKET_OPEN,
        tzinfo=NY,
    )

    if now <= session_start:
        return pd.DataFrame()

    start_utc = session_start.astimezone(
        UTC
    )

    end_utc = now.astimezone(
        UTC
    )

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
    market_close=None
):
    """
    Keeps today's New York regular-session bars only.
    """

    if df is None or df.empty:
        return pd.DataFrame()

    now = _as_ny(now)

    if not isinstance(
        df.index,
        pd.DatetimeIndex
    ):
        return pd.DataFrame()

    if df.index.tz is None:
        return pd.DataFrame()

    result = df.copy()

    result.index = result.index.tz_convert(
        NY
    )

    result = result[
        result.index.date == now.date()
    ]

    result = result[
        result.index.time >= MARKET_OPEN
    ]

    close_limit = (
        market_close.time()
        if isinstance(market_close, datetime)
        and market_close.date() == now.date()
        else REGULAR_MARKET_CLOSE
    )

    result = result[
        result.index.time < close_limit
    ]

    result = result[
        result.index <= now
    ]

    return result.sort_index().tz_convert(
        UTC
    )


def filter_regular_session_history(
    df,
    now=None
):
    """
    Keeps regular-session candles across historical dates.
    """

    if df is None or df.empty:
        return pd.DataFrame()

    if not isinstance(
        df.index,
        pd.DatetimeIndex
    ):
        return pd.DataFrame()

    if df.index.tz is None:
        return pd.DataFrame()

    now_utc = _as_utc(now)
    result = df.copy()

    result.index = result.index.tz_convert(
        NY
    )

    result = result[
        (result.index.time >= MARKET_OPEN)
        & (result.index.time < REGULAR_MARKET_CLOSE)
    ]

    result = result[
        result.index.tz_convert(UTC) <= now_utc
    ]

    return result.sort_index().tz_convert(
        UTC
    )


# ==========================================================
# HISTORICAL DATA
# ==========================================================

def get_historical_bars(
    symbol,
    timeframe,
    now=None
):
    now = _as_utc(now)

    start = now - timedelta(
        days=30
    )

    bars = get_stock_bars(
        symbol=symbol,
        timeframe=timeframe,
        limit=HISTORY_LIMIT,
        start=start.isoformat(),
        end=now.isoformat(),
    )

    return filter_regular_session_history(
        bars,
        now=now,
    )


# ==========================================================
# TIMEFRAME SYNCHRONIZATION
# ==========================================================

def validate_timeframe_synchronization(
    bars_1m,
    bars_5m,
    bars_15m
):
    """
    Must match intraday_signals.py V1.4.

    Compare candle close times, not start timestamps.
    """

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

        latest_start = frame.index[-1]

        close_times[name] = (
            latest_start
            + pd.Timedelta(minutes=minutes)
        )

    latest_1m = close_times["1m"]
    latest_5m = close_times["5m"]
    latest_15m = close_times["15m"]

    if latest_1m < latest_5m:
        return False, (
            "1m candle closes before 5m signal candle"
        )

    if latest_1m > latest_5m + pd.Timedelta(minutes=2):
        return False, (
            "1m and 5m data are not synchronized"
        )

    if latest_15m > latest_1m:
        return False, (
            "15m trend data is newer than entry data"
        )

    if latest_1m - latest_15m > pd.Timedelta(minutes=20):
        return False, (
            "15m trend data is too old"
        )

    return True, "Timeframes synchronized"


# ==========================================================
# ANALYSIS RESULT HELPERS
# ==========================================================

def _blocked_result(
    base_result,
    status,
    reason,
    signal="AVOID"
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


# ==========================================================
# ANALYZE ONE STOCK
# ==========================================================

def analyze_stock(
    symbol,
    session_start_equity,
    daily_pnl=None,
    now=None,
    account=None,
    positions=None,
    market_clock=None
):
    """
    Analyze one symbol.

    session_start_equity:
        Actual account equity recorded at session start.

    daily_pnl:
        Externally calculated realized + unrealized
        session P/L.

    Missing daily P/L blocks execution candidates.

    No orders are submitted.
    """

    now = _as_ny(now)
    symbol = _valid_symbol(symbol)

    if not _positive(session_start_equity):
        raise ValueError(
            "A valid session_start_equity is required"
        )

    if account is None:
        account = get_paper_account()

    if positions is None:
        positions = get_open_positions()

    if market_clock is None:
        market_clock = get_market_clock()

    if not isinstance(positions, list):
        raise ValueError(
            "Actual positions list is required"
        )

    if not isinstance(account, dict):
        raise ValueError(
            "Invalid account data"
        )

    if not _positive(account.get("equity")):
        raise ValueError(
            "Invalid current account equity"
        )

    if not _finite_number(account.get("buying_power")):
        raise ValueError(
            "Invalid account buying power"
        )

    if float(account["buying_power"]) < 0:
        raise ValueError(
            "Negative account buying power"
        )

    open_position_count = len(positions)

    held_symbols = {
        str(position.get("symbol", "")).upper()
        for position in positions
        if isinstance(position, dict)
    }

    daily_guard = check_daily_loss_guard(
        session_start_equity=session_start_equity,
        current_daily_pnl=daily_pnl,
    )

    daily_pnl_valid, normalized_daily_pnl, pnl_message = (
        validate_daily_pnl(daily_pnl)
    )

    base_result = {
        "symbol": symbol,
        "timestamp": now.isoformat(),
        "market_timezone": "America/New_York",
        "data_feed": DATA_FEED,

        "current_account_equity": float(
            account["equity"]
        ),

        "session_start_equity": float(
            session_start_equity
        ),

        "daily_pnl": normalized_daily_pnl,
        "daily_pnl_available": daily_pnl_valid,

        "open_positions": open_position_count,

        "daily_loss_guard": daily_guard,

        "execution_candidate": False,
        "order_submitted": False,

        "execution_mode": "READ_ONLY",
    }

    # ------------------------------------------------------
    # Market status
    # ------------------------------------------------------

    if not is_regular_session(
        now,
        market_clock,
    ):
        return _blocked_result(
            base_result,
            "MARKET_CLOSED",
            "Regular market session is not open or clock is invalid",
            "WAIT",
        )

    if is_opening_range_period(now):
        return _blocked_result(
            base_result,
            "OPENING_RANGE",
            "First 15 minutes are observation only",
            "WAIT",
        )

    if is_closing_window(
        now,
        market_clock,
    ):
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
    # Fetch historical bars
    # ------------------------------------------------------

    bars_1m = get_historical_bars(
        symbol,
        "1Min",
        now,
    )

    bars_5m = get_historical_bars(
        symbol,
        "5Min",
        now,
    )

    bars_15m = get_historical_bars(
        symbol,
        "15Min",
        now,
    )

    # ------------------------------------------------------
    # Fetch current-session VWAP bars
    # ------------------------------------------------------

    session_bars_5m = get_session_bars(
        symbol,
        "5Min",
        now,
    )

    # ------------------------------------------------------
    # Remove incomplete candles
    # ------------------------------------------------------

    bars_1m = remove_unclosed_candle(
        bars_1m,
        "1Min",
        now,
    )

    bars_5m = remove_unclosed_candle(
        bars_5m,
        "5Min",
        now,
    )

    bars_15m = remove_unclosed_candle(
        bars_15m,
        "15Min",
        now,
    )

    session_bars_5m = remove_unclosed_candle(
        session_bars_5m,
        "5Min",
        now,
    )

    # ------------------------------------------------------
    # Filter current-session VWAP bars
    # ------------------------------------------------------

    market_close = get_market_close_time(
        market_clock
    )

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
        return _blocked_result(
            base_result,
            "INSUFFICIENT_HISTORY",
            "At least 25 closed candles per timeframe are required",
        )

    # ------------------------------------------------------
    # Timeframe synchronization
    # ------------------------------------------------------

    synchronized, sync_message = (
        validate_timeframe_synchronization(
            bars_1m,
            bars_5m,
            bars_15m,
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

    # ------------------------------------------------------
    # Validate signal direction
    # ------------------------------------------------------

    direction = result.get("direction")

    if direction not in ("BUY", "SELL"):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "No valid trade direction"
            ],
        }

        return result

    if result.get("signal") not in (
        "BUY",
        "SELL",
        "STRONG BUY",
        "STRONG SELL",
    ):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Signal score below entry threshold"
            ],
        }

        return result

    if not result.get("entry_ready", False):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Entry timing not confirmed"
            ],
        }

        return result

    # ------------------------------------------------------
    # Short execution safety
    # ------------------------------------------------------

    if direction == "SELL":
        result["status"] = "SHORT_REVIEW_REQUIRED"

        result["short_execution"] = {
            "enabled": False,
            "asset_check_performed": False,
            "reason": (
                "Short execution is disabled pending "
                "independent margin and buying-power verification"
            ),
        }

        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Short margin and buying power requirements "
                "have not been independently verified"
            ],
        }

        result["execution_candidate"] = False
        result["order_submitted"] = False

        return result

    # ------------------------------------------------------
    # Daily loss protection
    # ------------------------------------------------------

    if not daily_pnl_valid:
        result["status"] = "DAILY_PNL_UNAVAILABLE"

        result["risk_check"] = {
            "approved": False,
            "reasons": [pnl_message],
        }

        return result

    if daily_guard["blocked"]:
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                daily_guard["reason"]
            ],
        }

        return result

    # ------------------------------------------------------
    # Current account values
    # ------------------------------------------------------

    current_equity = float(
        account["equity"]
    )

    buying_power = float(
        account["buying_power"]
    )

    # Use confirmed 1m entry price.
    entry = result.get("entry_price")

    atr = result.get("atr")

    if not _positive(entry) or not _positive(atr):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Invalid confirmed entry price or ATR"
            ],
        }

        return result

    # ------------------------------------------------------
    # Asset eligibility
    # ------------------------------------------------------

    asset = get_asset_details(symbol)

    asset_valid, asset_reason = (
        validate_asset_for_direction(
            asset=asset,
            account=account,
            direction=direction,
        )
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
    # Calculate stop and target
    # ------------------------------------------------------

    levels = calculate_trade_levels(
        direction=direction,
        entry_price=entry,
        atr=atr,
        support=result.get("support"),
        resistance=result.get("resistance"),
        risk_reward=2.0,
    )

    if not levels.get("valid", False):
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                levels.get(
                    "reason",
                    "Trade level calculation failed",
                )
            ],
        }

        result["trade_levels"] = levels

        return result

    # ------------------------------------------------------
    # Calculate position size
    # ------------------------------------------------------

    size = calculate_position_size(
        account_equity=current_equity,
        entry_price=levels["entry"],
        stop_price=levels["stop_loss"],
        direction=direction,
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

        result["trade_levels"] = levels
        result["position_size"] = size

        return result

    # ------------------------------------------------------
    # BUY buying-power cap
    # ------------------------------------------------------

    buying_power_shares = math.floor(
        buying_power / levels["entry"]
    )

    approved_shares = min(
        size["shares"],
        buying_power_shares,
    )

    size["shares_before_buying_power"] = int(
        size["shares"]
    )

    size["buying_power_shares"] = int(
        buying_power_shares
    )

    size["shares"] = int(
        approved_shares
    )

    size["actual_risk"] = round(
        approved_shares * levels["risk_per_share"],
        4,
    )

    size["position_notional"] = round(
        approved_shares * levels["entry"],
        4,
    )

    size["buying_power_limited"] = bool(
        approved_shares
        < size["shares_before_buying_power"]
    )

    size["actual_risk_fraction"] = (
        round(
            size["actual_risk"] / current_equity,
            6,
        )
        if current_equity > 0
        else None
    )

    # ------------------------------------------------------
    # Final actual-risk validation
    # ------------------------------------------------------

    risk_limit = (
        current_equity * RISK_PER_TRADE
    )

    if size["actual_risk"] > risk_limit + 0.01:
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Actual position risk exceeds 0.5% limit"
            ],
        }

        result["trade_levels"] = levels
        result["position_size"] = size

        return result

    if size["shares"] <= 0:
        result["risk_check"] = {
            "approved": False,
            "reasons": [
                "Insufficient buying power or calculated size is zero"
            ],
        }

        result["trade_levels"] = levels
        result["position_size"] = size

        return result

    # ------------------------------------------------------
    # Final risk validation
    # ------------------------------------------------------

    risk_check = validate_trade(
        signal=direction,
        account_equity=current_equity,
        open_positions=open_position_count,
        daily_pnl=normalized_daily_pnl,
        entry_price=levels["entry"],
        stop_price=levels["stop_loss"],
        target_price=levels["target"],
        session_start_equity=session_start_equity,
    )

    result["trade_levels"] = levels
    result["position_size"] = size
    result["risk_check"] = risk_check

    # ------------------------------------------------------
    # Execution candidate
    # ------------------------------------------------------

    result["execution_candidate"] = bool(
        risk_check["approved"]
        and size["shares"] > 0
        and not account.get("trading_blocked", False)
        and asset_valid
        and daily_pnl_valid
        and direction == "BUY"
    )

    result["order_submitted"] = False
    result["execution_mode"] = "READ_ONLY"

    return result


# ==========================================================
# WATCHLIST SCANNER
# ==========================================================

def scan_watchlist(
    symbols=None,
    session_start_equity=None,
    daily_pnl=None,
    now=None
):
    """
    Scan up to 30 symbols.

    session_start_equity:
        Must be the actual equity recorded at the
        beginning of the current trading session.

    daily_pnl:
        Must include realized and unrealized P/L
        for the current session.

    Neither value is automatically invented or
    replaced with current account equity.

    Account, positions and market clock are fetched once.

    No Telegram messages or orders are sent.
    """

    fixed_time = now is not None

    scan_now = _as_ny(now)

    if not _positive(session_start_equity):
        raise ValueError(
            "Actual session_start_equity is required. "
            "Current equity cannot be used as a substitute."
        )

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
    # Shared account information
    # ------------------------------------------------------

    account = get_paper_account()
    positions = get_open_positions()
    market_clock = get_market_clock()

    daily_guard = check_daily_loss_guard(
        session_start_equity=session_start_equity,
        current_daily_pnl=daily_pnl,
    )

    daily_pnl_valid, normalized_daily_pnl, pnl_message = (
        validate_daily_pnl(daily_pnl)
    )

    positions_unrealized_pnl = (
        calculate_positions_unrealized_pnl(
            positions
        )
    )

    results = []

    # ------------------------------------------------------
    # Scan each symbol
    # ------------------------------------------------------

    for symbol in symbols:
        try:
            # Use a fresh time for each symbol when
            # running a live scan.
            #
            # Explicit test time remains fixed.
            symbol_now = (
                scan_now
                if fixed_time
                else _as_ny()
            )

            result = analyze_stock(
                symbol=symbol,
                session_start_equity=session_start_equity,
                daily_pnl=normalized_daily_pnl,
                now=symbol_now,
                account=account,
                positions=positions,
                market_clock=market_clock,
            )

            results.append(result)

        except requests.RequestException:
            logger.exception(
                "Alpaca request failed for %s",
                symbol,
            )

            results.append({
                "symbol": symbol,
                "status": "DATA_ERROR",
                "signal": "AVOID",
                "execution_candidate": False,
                "order_submitted": False,
                "execution_mode": "READ_ONLY",
                "error": "Alpaca data request failed",
            })

        except Exception:
            logger.exception(
                "Analysis failed for %s",
                symbol,
            )

            results.append({
                "symbol": symbol,
                "status": "ANALYSIS_ERROR",
                "signal": "AVOID",
                "execution_candidate": False,
                "order_submitted": False,
                "execution_mode": "READ_ONLY",
                "error": "Stock analysis failed",
            })

    close_time = get_market_close_time(
        market_clock
    )

    return {
        "timestamp": scan_now.isoformat(),
        "market_timezone": "America/New_York",
        "data_feed": DATA_FEED,

        "symbols_scanned": len(symbols),

        "current_account_equity": account["equity"],
        "session_start_equity": float(
            session_start_equity
        ),

        "buying_power": account["buying_power"],

        "open_positions": len(positions),

        "positions_unrealized_pnl": (
            positions_unrealized_pnl
        ),

        "daily_pnl": normalized_daily_pnl,
        "daily_pnl_available": daily_pnl_valid,

        "daily_pnl_message": pnl_message,
        "daily_loss_guard": daily_guard,

        "session_equity_available": True,

        "short_execution_enabled": (
            SHORT_EXECUTION_ENABLED
        ),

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
