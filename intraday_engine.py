
"""
INTRADAY ENGINE V1.2

Alpaca IEX market data + Signals V1.2 + Risk V1.2.

Independent from Swing V10.
Read-only API access.
No orders are submitted.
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

DATA_FEED = os.getenv("ALPACA_DATA_FEED", "iex").lower()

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
OPENING_RANGE_MINUTES = 15

HISTORY_LIMIT = 200
SESSION_LIMIT = 1000

CANDLE_CLOSE_BUFFER_SECONDS = 2

# Maximum allowed age of the latest closed candle.
MAX_CANDLE_AGE_SECONDS = {
    "1Min": 180,
    "5Min": 480,
    "15Min": 1200,
}

MIN_SESSION_BARS = 2

CLOSE_BEFORE_MARKET_END_MINUTES = 10


# ==========================================================
# GENERAL HELPERS
# ==========================================================

def _positive(value):
    try:
        return math.isfinite(float(value)) and float(value) > 0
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
    symbol = str(symbol).upper().strip()

    if (
        not symbol
        or len(symbol) > 10
        or not symbol.replace(".", "").replace("-", "").isalnum()
    ):
        raise ValueError("Invalid stock symbol")

    return symbol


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
    response = SESSION.get(
        url,
        headers=_headers(),
        params=params,
        timeout=timeout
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

    account = {
        "status": payload.get("status"),
        "currency": payload.get("currency"),
        "equity": float(payload.get("equity", 0)),
        "cash": float(payload.get("cash", 0)),
        "buying_power": float(
            payload.get("buying_power", 0)
        ),
        "trading_blocked": bool(
            payload.get("trading_blocked", False)
        ),
    }

    if not _positive(account["equity"]):
        raise ValueError("Invalid current account equity")

    if account["buying_power"] < 0:
        raise ValueError("Invalid buying power")

    return account


# ==========================================================
# OPEN POSITIONS
# ==========================================================

def get_open_positions():
    """
    Read-only positions endpoint.

    Returns actual non-zero positions.
    """

    payload = _get(
        f"{ALPACA_BASE_URL}/positions"
    )

    if not isinstance(payload, list):
        raise ValueError("Unexpected Alpaca positions response")

    positions = []

    for item in payload:
        symbol = str(item.get("symbol", "")).upper().strip()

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

        positions.append({
            "symbol": symbol,
            "qty": quantity,
            "side": item.get("side"),
            "market_value": item.get("market_value"),
            "unrealized_pl": item.get("unrealized_pl"),
        })

    return positions


# ==========================================================
# MARKET CLOCK
# ==========================================================

def get_market_clock():
    """
    Alpaca clock handles holidays and early closes.
    """

    return _get(
        f"{ALPACA_BASE_URL}/clock"
    )


def _clock_datetime(value):
    if not value:
        raise ValueError("Missing market clock datetime")

    parsed = pd.Timestamp(value)

    if parsed.tzinfo is None:
        parsed = parsed.tz_localize("UTC")

    return parsed.to_pydatetime().astimezone(NY)


def is_regular_market_open(market_clock=None):
    if market_clock is None:
        market_clock = get_market_clock()

    return bool(market_clock.get("is_open", False))


def is_opening_range_period(now=None):
    now = _as_ny(now)

    start = datetime.combine(
        now.date(),
        MARKET_OPEN,
        tzinfo=NY
    )

    end = start + timedelta(
        minutes=OPENING_RANGE_MINUTES
    )

    return start <= now < end


def is_regular_session(now=None, market_clock=None):
    """
    Requires Alpaca's official market status.
    """

    now = _as_ny(now)

    if now.weekday() >= 5:
        return False

    if market_clock is None:
        market_clock = get_market_clock()

    if not market_clock.get("is_open", False):
        return False

    # Validate current time against the official clock timestamp.
    clock_timestamp = market_clock.get("timestamp")

    if clock_timestamp:
        clock_now = _clock_datetime(clock_timestamp)

        # Prevent accidentally using a clock response
        # that is significantly out of sync with supplied time.
        if abs((now - clock_now).total_seconds()) > 300:
            return False

    return True


def get_market_close_time(market_clock):
    """
    Returns the actual next market close in New York time.
    Supports early closing sessions.
    """

    if not market_clock.get("is_open", False):
        return None

    return _clock_datetime(
        market_clock.get("next_close")
    )


def is_closing_window(now, market_clock):
    close_time = get_market_close_time(market_clock)

    if close_time is None:
        return False

    if close_time.date() != now.date():
        return False

    current_minutes = now.hour * 60 + now.minute

    close_minutes = (
        close_time.hour * 60 + close_time.minute
    )

    return should_close_before_market_close(
        current_minutes=current_minutes,
        market_close_minutes=close_minutes,
        minutes_before_close=CLOSE_BEFORE_MARKET_END_MINUTES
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

    allowed = {"1Min", "5Min", "15Min"}

    if timeframe not in allowed:
        raise ValueError("Unsupported timeframe")

    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise ValueError("Invalid bar limit")

    if not 1 <= limit <= 1000:
        raise ValueError("Bar limit must be between 1 and 1000")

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

    payload = _get(url, params=params)

    bars = payload.get("bars") or []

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

    if not all(col in df.columns for col in required):
        raise ValueError("Unexpected Alpaca bar format")

    df["Timestamp"] = pd.to_datetime(
        df["Timestamp"],
        utc=True,
        errors="coerce"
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
            errors="coerce"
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
    ]

    df = df.sort_values("Timestamp")
    df = df.drop_duplicates("Timestamp")
    df = df.set_index("Timestamp")

    return df[numeric_columns]


# ==========================================================
# CLOSED CANDLE FILTER
# ==========================================================

def remove_unclosed_candle(
    df,
    timeframe,
    now=None
):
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

    result.index = result.index.tz_convert("UTC")

    candle_duration = timedelta(minutes=minutes)
    buffer = timedelta(
        seconds=CANDLE_CLOSE_BUFFER_SECONDS
    )

    candle_end = result.index + candle_duration + buffer

    result = result.loc[
        candle_end <= pd.Timestamp(now)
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
    if df is None or df.empty:
        return False, "No candles available"

    if timeframe not in MAX_CANDLE_AGE_SECONDS:
        return False, "Unsupported timeframe"

    if not isinstance(df.index, pd.DatetimeIndex):
        return False, "Invalid candle timestamps"

    if df.index.tz is None:
        return False, "Timezone missing from candle timestamps"

    now = _as_utc(now)

    latest = df.index[-1].to_pydatetime().astimezone(UTC)

    age = (now - latest).total_seconds()

    if age < 0:
        return False, "Candle timestamp is in the future"

    max_age = MAX_CANDLE_AGE_SECONDS[timeframe]

    if age > max_age:
        return False, (
            f"Stale {timeframe} data: "
            f"{int(age)} seconds old"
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
        tzinfo=NY
    )

    if now <= session_start:
        return pd.DataFrame()

    start_utc = session_start.astimezone(UTC)
    end_utc = now.astimezone(UTC)

    return get_stock_bars(
        symbol=symbol,
        timeframe=timeframe,
        limit=SESSION_LIMIT,
        start=start_utc.isoformat(),
        end=end_utc.isoformat()
    )


def filter_current_session_bars(
    df,
    now=None
):
    """
    Only today's New York regular-session bars are accepted.
    """

    if df is None or df.empty:
        return pd.DataFrame()

    now = _as_ny(now)

    if not isinstance(df.index, pd.DatetimeIndex):
        return pd.DataFrame()

    if df.index.tz is None:
        return pd.DataFrame()

    result = df.copy()

    result.index = result.index.tz_convert(NY)

    result = result[
        result.index.date == now.date()
    ]

    result = result[
        result.index.time >= MARKET_OPEN
    ]

    result = result[
        result.index.time < dt_time(16, 0)
    ]

    return result.sort_index().tz_convert(UTC)


# ==========================================================
# HISTORICAL DATA
# ==========================================================

def get_historical_bars(
    symbol,
    timeframe,
    now=None
):
    now = _as_utc(now)

    start = now - timedelta(days=30)

    return get_stock_bars(
        symbol=symbol,
        timeframe=timeframe,
        limit=HISTORY_LIMIT,
        start=start.isoformat(),
        end=now.isoformat()
    )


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

    session_start_equity is mandatory and must be the
    actual equity recorded at the beginning of this session.

    daily_pnl must include realized and unrealized session P/L.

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
        raise ValueError("Actual positions list is required")

    open_position_count = len(positions)

    held_symbols = {
        str(position.get("symbol", "")).upper()
        for position in positions
    }

    daily_guard = check_daily_loss_guard(
        session_start_equity=session_start_equity,
        current_daily_pnl=daily_pnl
    )

    base_result = {
        "symbol": symbol,
        "timestamp": now.isoformat(),
        "data_feed": DATA_FEED,
        "current_account_equity": account["equity"],
        "session_start_equity": float(session_start_equity),
        "open_positions": open_position_count,
        "daily_loss_guard": daily_guard,
        "execution_candidate": False,
        "order_submitted": False,
    }

    if not is_regular_session(now, market_clock):
        return {
            **base_result,
            "status": "MARKET_CLOSED",
            "signal": "WAIT",
            "reason": "Regular market session is not open"
        }

    if is_opening_range_period(now):
        return {
            **base_result,
            "status": "OPENING_RANGE",
            "signal": "WAIT",
            "reason": "First 15 minutes are observation only"
        }

    if is_closing_window(now, market_clock):
        return {
            **base_result,
            "status": "CLOSING_WINDOW",
            "signal": "WAIT",
            "reason": "No new entries near market close"
        }

    if symbol in held_symbols:
        return {
            **base_result,
            "status": "POSITION_ALREADY_OPEN",
            "signal": "WAIT",
            "reason": "This symbol already has an open position"
        }

    if account.get("trading_blocked", False):
        return {
            **base_result,
            "status": "ACCOUNT_BLOCKED",
            "signal": "AVOID",
            "reason": "Alpaca account is trading blocked"
        }

    # ------------------------------------------------------
    # Fetch historical bars.
    # ------------------------------------------------------

    bars_1m = get_historical_bars(
        symbol, "1Min", now
    )

    bars_5m = get_historical_bars(
        symbol, "5Min", now
    )

    bars_15m = get_historical_bars(
        symbol, "15Min", now
    )

    # ------------------------------------------------------
    # Fetch current session bars for VWAP.
    # ------------------------------------------------------

    session_bars_5m = get_session_bars(
        symbol, "5Min", now
    )

    # ------------------------------------------------------
    # Remove incomplete candles.
    # ------------------------------------------------------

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

    # ------------------------------------------------------
    # Enforce today's regular session for VWAP.
    # ------------------------------------------------------

    session_bars_5m = filter_current_session_bars(
        session_bars_5m, now
    )

    if len(session_bars_5m) < MIN_SESSION_BARS:
        return {
            **base_result,
            "status": "INSUFFICIENT_SESSION_DATA",
            "signal": "AVOID",
            "reason": "Not enough current-session 5m candles"
        }

    # ------------------------------------------------------
    # Validate data availability and freshness.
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
            now
        )

        freshness[timeframe] = {
            "valid": valid,
            "message": message
        }

        if not valid:
            return {
                **base_result,
                "status": "STALE_OR_MISSING_DATA",
                "signal": "AVOID",
                "data_quality": freshness,
                "reason": message
            }

    if any(
        frame is None or len(frame) < 25
        for frame in frames.values()
    ):
        return {
            **base_result,
            "status": "INSUFFICIENT_HISTORY",
            "signal": "AVOID",
            "reason": "At least 25 closed candles per timeframe are required"
        }

    # ------------------------------------------------------
    # Technical analysis.
    # ------------------------------------------------------

    result = analyze_intraday_signal(
        bars_1m=bars_1m,
        bars_5m=bars_5m,
        bars_15m=bars_15m,
        session_bars_5m=session_bars_5m
    )

    result.update(base_result)

    result["status"] = "ANALYZED"
    result["data_quality"] = freshness
    result["order_submitted"] = False
    result["execution_candidate"] = False

    # ------------------------------------------------------
    # Validate signal direction and readiness.
    # ------------------------------------------------------

    direction = result.get("direction")

    if direction not in ("BUY", "SELL"):
        result["risk_check"] = {
            "approved": False,
            "reasons": ["No valid trade direction"]
        }
        return result

    if result.get("signal") not in (
        "BUY",
        "SELL",
        "STRONG BUY",
        "STRONG SELL"
    ):
        result["risk_check"] = {
            "approved": False,
            "reasons": ["Signal score below entry threshold"]
        }
        return result

    if not result.get("entry_ready"):
        result["risk_check"] = {
            "approved": False,
            "reasons": ["Entry timing not confirmed"]
        }
        return result

    # ------------------------------------------------------
    # Daily loss protection.
    # ------------------------------------------------------

    if daily_guard["blocked"]:
        result["risk_check"] = {
            "approved": False,
            "reasons": [daily_guard["reason"]]
        }
        return result

    # ------------------------------------------------------
    # Current equity and buying power.
    # ------------------------------------------------------

    current_equity = float(account["equity"])
    buying_power = float(account["buying_power"])

    entry = result.get("price")
    atr = result.get("atr")

    if not _positive(entry) or not _positive(atr):
        result["risk_check"] = {
            "approved": False,
            "reasons": ["Invalid entry price or ATR"]
        }
        return result

    # ------------------------------------------------------
    # Calculate stop and target.
    # ------------------------------------------------------

    try:
        levels = calculate_trade_levels(
            direction=direction,
            entry_price=entry,
            atr=atr,
            support=result.get("support"),
            resistance=result.get("resistance"),
            risk_reward=2.0
        )

    except (ValueError, TypeError) as exc:
        result["risk_check"] = {
            "approved": False,
            "reasons": [f"Trade level calculation failed: {exc}"]
        }
        return result

    # ------------------------------------------------------
    # Calculate size from CURRENT equity.
    # Session-start equity is not used for position sizing.
    # ------------------------------------------------------

    try:
        size = calculate_position_size(
            account_equity=current_equity,
            entry_price=levels["entry"],
            stop_price=levels["stop_loss"],
            direction=direction
        )

    except (ValueError, TypeError) as exc:
        result["risk_check"] = {
            "approved": False,
            "reasons": [f"Position sizing failed: {exc}"]
        }
        return result

    # ------------------------------------------------------
    # Cap shares by available buying power.
    # ------------------------------------------------------

    buying_power_shares = math.floor(
        buying_power / levels["entry"]
    )

    approved_shares = min(
        size["shares"],
        buying_power_shares
    )

    size["shares_before_buying_power"] = size["shares"]
    size["buying_power_shares"] = buying_power_shares
    size["shares"] = int(approved_shares)

    size["actual_risk"] = round(
        approved_shares * levels["risk_per_share"],
        2
    )

    size["position_notional"] = round(
        approved_shares * levels["entry"],
        2
    )

    size["buying_power_limited"] = (
        approved_shares < size["shares_before_buying_power"]
    )

    # ------------------------------------------------------
    # Final risk validation.
    # ------------------------------------------------------

    risk_check = validate_trade(
        signal=direction,
        account_equity=current_equity,
        open_positions=open_position_count,
        daily_pnl=daily_pnl,
        entry_price=levels["entry"],
        stop_price=levels["stop_loss"],
        target_price=levels["target"],
        session_start_equity=session_start_equity
    )

    if size["shares"] <= 0:
        risk_check["approved"] = False
        risk_check["reasons"].append(
            "Insufficient buying power or position size is zero"
        )

    result["trade_levels"] = levels
    result["position_size"] = size
    result["risk_check"] = risk_check

    # This is an analytical candidate only.
    # It does not submit or prepare an order.
    result["execution_candidate"] = bool(
        risk_check["approved"]
        and size["shares"] > 0
        and not account.get("trading_blocked", False)
    )

    result["order_submitted"] = False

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

    session_start_equity must be supplied externally.
    daily_pnl must include realized and unrealized session P/L.

    Account, positions and market clock are fetched once
    and reused across the scan.

    No Telegram messages or orders are sent.
    """

    now = _as_ny(now)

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

    # Fetch shared account information once.
    account = get_paper_account()
    positions = get_open_positions()
    market_clock = get_market_clock()

    daily_guard = check_daily_loss_guard(
        session_start_equity=session_start_equity,
        current_daily_pnl=daily_pnl
    )

    results = []

    for symbol in symbols:
        try:
            result = analyze_stock(
                symbol=symbol,
                session_start_equity=session_start_equity,
                daily_pnl=daily_pnl,
                now=now,
                account=account,
                positions=positions,
                market_clock=market_clock
            )

            results.append(result)

        except requests.RequestException:
            logger.exception(
                "Alpaca request failed for %s",
                symbol
            )

            results.append({
                "symbol": symbol,
                "status": "DATA_ERROR",
                "signal": "AVOID",
                "execution_candidate": False,
                "order_submitted": False,
                "error": "Alpaca data request failed"
            })

        except Exception:
            logger.exception(
                "Analysis failed for %s",
                symbol
            )

            results.append({
                "symbol": symbol,
                "status": "ANALYSIS_ERROR",
                "signal": "AVOID",
                "execution_candidate": False,
                "order_submitted": False,
                "error": "Stock analysis failed"
            })

    return {
        "timestamp": now.isoformat(),
        "market_timezone": "America/New_York",
        "data_feed": DATA_FEED,
        "symbols_scanned": len(symbols),
        "current_account_equity": account["equity"],
        "session_start_equity": float(session_start_equity),
        "buying_power": account["buying_power"],
        "open_positions": len(positions),
        "daily_loss_guard": daily_guard,
        "market_open": bool(market_clock.get("is_open", False)),
        "market_close": market_clock.get("next_close"),
        "results": results,
        "orders_submitted": 0
    }
