
"""
INTRADAY ENGINE V1.1

Alpaca IEX market data + signals + risk validation.

Independent from the Swing V10 bot.
No orders are submitted by this module.
"""

import os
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

DATA_FEED = os.getenv("ALPACA_DATA_FEED", "iex")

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
MARKET_CLOSE = dt_time(16, 0)

OPENING_RANGE_MINUTES = 15

# Historical candles needed for indicators.
HISTORY_LIMIT = 200

# A small buffer to avoid using the candle still being formed.
CANDLE_CLOSE_BUFFER_SECONDS = 2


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

    return {
        "status": payload.get("status"),
        "currency": payload.get("currency"),
        "equity": float(payload.get("equity", 0)),
        "cash": float(payload.get("cash", 0)),
        "buying_power": float(
            payload.get("buying_power", 0)
        ),
        "trading_blocked": bool(
            payload.get("trading_blocked", False)
        )
    }


# ==========================================================
# MARKET CLOCK
# ==========================================================

def get_market_clock():
    """
    Alpaca clock accounts for market holidays and early closes.
    """

    return _get(
        f"{ALPACA_BASE_URL}/clock"
    )


def is_regular_market_open():
    clock = get_market_clock()
    return bool(clock.get("is_open", False))


def _clock_datetime(value):
    parsed = pd.Timestamp(value)

    if parsed.tzinfo is None:
        parsed = parsed.tz_localize("UTC")

    return parsed.to_pydatetime().astimezone(NY)


def is_opening_range_period(now=None):
    if now is None:
        now = datetime.now(NY)

    now = now.astimezone(NY)

    start = datetime.combine(
        now.date(),
        MARKET_OPEN,
        tzinfo=NY
    )

    end = start + timedelta(
        minutes=OPENING_RANGE_MINUTES
    )

    return start <= now < end


def is_regular_session(now=None):
    """
    First use Alpaca's official clock for holidays,
    early closes and market status.
    """

    if now is None:
        now = datetime.now(NY)

    now = now.astimezone(NY)

    if now.weekday() >= 5:
        return False

    clock = get_market_clock()

    if not clock.get("is_open", False):
        return False

    current_time = now.time().replace(tzinfo=None)

    return MARKET_OPEN <= current_time < MARKET_CLOSE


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
    symbol = str(symbol).upper().strip()

    if not symbol.isalnum() or len(symbol) > 10:
        raise ValueError("Invalid stock symbol")

    allowed = {"1Min", "5Min", "15Min"}

    if timeframe not in allowed:
        raise ValueError("Unsupported timeframe")

    url = (
        f"{ALPACA_DATA_URL}/v2/stocks/"
        f"{symbol}/bars"
    )

    params = {
        "timeframe": timeframe,
        "limit": min(max(int(limit), 1), 1000),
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
        "Open", "High", "Low", "Close", "Volume"
    ]

    if not all(col in df.columns for col in required):
        raise ValueError("Unexpected Alpaca bar format")

    df["Timestamp"] = pd.to_datetime(
        df["Timestamp"],
        utc=True
    )

    for col in required:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    df = df.dropna(subset=required)
    df = df.sort_values("Timestamp")
    df = df.drop_duplicates("Timestamp")
    df = df.set_index("Timestamp")

    return df[required]


# ==========================================================
# CLOSED CANDLE FILTER
# ==========================================================

def remove_unclosed_candle(
    df,
    timeframe,
    now=None
):
    if df is None or df.empty:
        return df

    if now is None:
        now = datetime.now(UTC)

    now = now.astimezone(UTC)

    minutes = {
        "1Min": 1,
        "5Min": 5,
        "15Min": 15,
    }.get(timeframe)

    if minutes is None:
        raise ValueError("Unsupported timeframe")

    result = df.copy()

    if result.index.tz is None:
        result.index = result.index.tz_localize("UTC")

    while not result.empty:
        candle_start = result.index[-1].to_pydatetime()

        candle_end = candle_start + timedelta(
            minutes=minutes
        )

        candle_end += timedelta(
            seconds=CANDLE_CLOSE_BUFFER_SECONDS
        )

        if now >= candle_end:
            break

        result = result.iloc[:-1]

    return result


# ==========================================================
# SESSION DATA
# ==========================================================

def get_session_bars(
    symbol,
    timeframe,
    now=None
):
    if now is None:
        now = datetime.now(NY)

    now = now.astimezone(NY)

    session_start = datetime.combine(
        now.date(),
        MARKET_OPEN,
        tzinfo=NY
    )

    start_utc = session_start.astimezone(UTC)
    end_utc = now.astimezone(UTC)

    return get_stock_bars(
        symbol=symbol,
        timeframe=timeframe,
        limit=1000,
        start=start_utc.isoformat(),
        end=end_utc.isoformat()
    )


# ==========================================================
# HISTORICAL DATA
# ==========================================================

def get_historical_bars(
    symbol,
    timeframe,
    now=None
):
    if now is None:
        now = datetime.now(UTC)

    end = now.astimezone(UTC)
    start = end - timedelta(days=30)

    return get_stock_bars(
        symbol=symbol,
        timeframe=timeframe,
        limit=HISTORY_LIMIT,
        start=start.isoformat(),
        end=end.isoformat()
    )


# ==========================================================
# ANALYZE ONE STOCK
# ==========================================================

def analyze_stock(
    symbol,
    session_start_equity,
    open_positions=0,
    daily_pnl=0,
    now=None
):
    if now is None:
        now = datetime.now(NY)

    now = now.astimezone(NY)

    symbol = str(symbol).upper().strip()

    if not is_regular_session(now):
        return {
            "symbol": symbol,
            "status": "MARKET_CLOSED",
            "signal": "WAIT",
            "execution_candidate": False
        }

    if is_opening_range_period(now):
        return {
            "symbol": symbol,
            "status": "OPENING_RANGE",
            "signal": "WAIT",
            "execution_candidate": False,
            "reason": "First 15 minutes are observation only"
        }

    # ------------------------------------------------------
    # Fetch historical candles for indicators.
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
    # Fetch today's 5m candles separately for VWAP.
    # ------------------------------------------------------

    session_bars_5m = get_session_bars(
        symbol, "5Min", now
    )

    # ------------------------------------------------------
    # Remove incomplete candles from all inputs.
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

    if any(
        df is None or df.empty
        for df in (
            bars_1m,
            bars_5m,
            bars_15m,
            session_bars_5m
        )
    ):
        return {
            "symbol": symbol,
            "status": "NO_DATA",
            "signal": "AVOID",
            "execution_candidate": False
        }

    # ------------------------------------------------------
    # Technical signal.
    # ------------------------------------------------------

    result = analyze_intraday_signal(
        bars_1m=bars_1m,
        bars_5m=bars_5m,
        bars_15m=bars_15m,
        session_bars_5m=session_bars_5m
    )

    result["symbol"] = symbol
    result["status"] = "ANALYZED"
    result["data_feed"] = DATA_FEED

    result["execution_candidate"] = False
    result["order_submitted"] = False

    # ------------------------------------------------------
    # Risk checks.
    # ------------------------------------------------------

    if result.get("direction") not in ("BUY", "SELL"):
        result["risk_check"] = {
            "approved": False,
            "reasons": ["No valid direction"]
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

    direction = result["direction"]
    entry = result["price"]
    atr = result["atr"]

    levels = calculate_trade_levels(
        direction=direction,
        entry_price=entry,
        atr=atr,
        support=result.get("support"),
        resistance=result.get("resistance"),
        risk_reward=2.0
    )

    size = calculate_position_size(
        account_equity=session_start_equity,
        entry_price=entry,
        stop_price=levels["stop_loss"]
    )

    daily_guard = check_daily_loss_guard(
        session_start_equity=session_start_equity,
        current_daily_pnl=daily_pnl
    )

    risk_check = validate_trade(
        signal=direction,
        account_equity=session_start_equity,
        open_positions=open_positions,
        daily_pnl=daily_pnl,
        entry_price=levels["entry"],
        stop_price=levels["stop_loss"],
        target_price=levels["target"]
    )

    result["trade_levels"] = levels
    result["position_size"] = size
    result["daily_loss_guard"] = daily_guard
    result["risk_check"] = risk_check

    result["execution_candidate"] = bool(
        risk_check["approved"]
        and not daily_guard["blocked"]
        and size["shares"] > 0
    )

    return result


# ==========================================================
# WATCHLIST SCANNER
# ==========================================================

def scan_watchlist(
    symbols=None,
    session_start_equity=None,
    open_positions=0,
    daily_pnl=0,
    now=None
):
    """
    Scan up to 30 symbols.

    No Telegram messages or orders are sent.
    """

    if symbols is None:
        symbols = DEFAULT_SYMBOLS

    symbols = list(dict.fromkeys(
        str(symbol).upper().strip()
        for symbol in symbols
        if symbol
    ))[:MAX_SYMBOLS]

    if session_start_equity is None:
        account = get_paper_account()
        session_start_equity = account["equity"]

    if not session_start_equity or session_start_equity <= 0:
        raise ValueError("Invalid session starting equity")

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
                open_positions=open_positions,
                daily_pnl=daily_pnl,
                now=now
            )

            if daily_guard["blocked"]:
                result["execution_candidate"] = False
                result["daily_loss_guard"] = daily_guard

            results.append(result)

        except requests.RequestException as exc:
            logger.exception(
                "Alpaca request failed for %s",
                symbol
            )

            results.append({
                "symbol": symbol,
                "status": "DATA_ERROR",
                "signal": "AVOID",
                "execution_candidate": False,
                "error": str(exc)
            })

        except Exception as exc:
            logger.exception(
                "Analysis failed for %s",
                symbol
            )

            results.append({
                "symbol": symbol,
                "status": "ANALYSIS_ERROR",
                "signal": "AVOID",
                "execution_candidate": False,
                "error": str(exc)
            })

    timestamp = (
        now.astimezone(NY)
        if now is not None
        else datetime.now(NY)
    )

    return {
        "timestamp": timestamp.isoformat(),
        "market_timezone": "America/New_York",
        "data_feed": DATA_FEED,
        "symbols_scanned": len(symbols),
        "session_start_equity": float(session_start_equity),
        "daily_loss_guard": daily_guard,
        "results": results,
        "orders_submitted": 0
    }
