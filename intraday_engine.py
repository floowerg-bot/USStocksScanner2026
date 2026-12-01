
"""
INTRADAY ENGINE V1
Independent intraday market-data and signal engine.

Alpaca IEX data + technical signals + risk validation.

IMPORTANT:
- Paper trading data/analysis only.
- This module does not submit orders.
- The caller is responsible for scheduling repeated scans.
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

DEFAULT_SYMBOLS = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL",
    "META", "AVGO", "TSLA", "COST", "NFLX",
    "AMD", "ADBE", "PEP", "CSCO", "QCOM",
    "INTC", "AMGN", "TXN", "INTU", "HON",
    "AMAT", "BKNG", "SBUX", "GILD", "ISRG",
    "MU", "LRCX", "ADI", "PANW", "VRTX",
]

MAX_SYMBOLS = 30

# Opening range: no new entries during first 15 minutes.
OPENING_RANGE_MINUTES = 15

# Regular US market hours in New York time.
MARKET_OPEN = dt_time(9, 30)
MARKET_CLOSE = dt_time(16, 0)

# ==========================================================
# ALPACA AUTHENTICATION
# ==========================================================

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


# ==========================================================
# ACCOUNT CHECK
# ==========================================================

def get_paper_account():
    """
    Read-only account check.
    No orders are submitted.
    """

    url = f"{ALPACA_BASE_URL}/account"

    response = requests.get(
        url,
        headers=_headers(),
        timeout=15
    )

    response.raise_for_status()

    account = response.json()

    return {
        "status": account.get("status"),
        "currency": account.get("currency"),
        "equity": float(account.get("equity", 0)),
        "cash": float(account.get("cash", 0)),
        "buying_power": float(
            account.get("buying_power", 0)
        ),
        "trading_blocked": account.get(
            "trading_blocked", False
        )
    }


# ==========================================================
# MARKET CLOCK
# ==========================================================

def get_market_clock():
    """
    Read the official Alpaca market clock.
    """

    url = f"{ALPACA_BASE_URL}/clock"

    response = requests.get(
        url,
        headers=_headers(),
        timeout=15
    )

    response.raise_for_status()

    return response.json()


def is_regular_market_open():
    clock = get_market_clock()

    return bool(clock.get("is_open", False))


def is_opening_range_period(now=None):
    """
    Block new entries during 09:30-09:45 New York time.
    """

    if now is None:
        now = datetime.now(NY)

    now = now.astimezone(NY)

    opening_start = datetime.combine(
        now.date(),
        MARKET_OPEN,
        tzinfo=NY
    )

    opening_end = opening_start + timedelta(
        minutes=OPENING_RANGE_MINUTES
    )

    return opening_start <= now < opening_end


def is_regular_session(now=None):
    if now is None:
        now = datetime.now(NY)

    now = now.astimezone(NY)

    if now.weekday() >= 5:
        return False

    current_time = now.time().replace(tzinfo=None)

    return (
        MARKET_OPEN <= current_time < MARKET_CLOSE
    )


# ==========================================================
# HISTORICAL MARKET DATA
# ==========================================================

def get_stock_bars(
    symbol,
    timeframe,
    limit=200,
    start=None,
    end=None
):
    """
    Fetch historical bars from Alpaca market data.

    Free Basic data uses IEX feed.
    IEX is not the complete US consolidated market feed.
    """

    symbol = str(symbol).upper().strip()

    if not symbol.isalnum() or len(symbol) > 10:
        raise ValueError("Invalid stock symbol")

    allowed_timeframes = {
        "1Min",
        "5Min",
        "15Min",
    }

    if timeframe not in allowed_timeframes:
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

    if start:
        params["start"] = start

    if end:
        params["end"] = end

    response = requests.get(
        url,
        headers=_headers(),
        params=params,
        timeout=20
    )

    response.raise_for_status()

    payload = response.json()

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

    df = df.sort_values("Timestamp")
    df = df.drop_duplicates("Timestamp")
    df = df.set_index("Timestamp")

    return df[required]


# ==========================================================
# CURRENT SESSION DATA
# ==========================================================

def get_session_bars(symbol, timeframe, now=None):
    """
    Fetch current New York trading-session bars.

    VWAP must be calculated from current-session bars.
    """

    if now is None:
        now = datetime.now(NY)

    now = now.astimezone(NY)

    session_start = datetime.combine(
        now.date(),
        MARKET_OPEN,
        tzinfo=NY
    )

    start_utc = session_start.astimezone(
        ZoneInfo("UTC")
    )

    end_utc = now.astimezone(ZoneInfo("UTC"))

    return get_stock_bars(
        symbol=symbol,
        timeframe=timeframe,
        limit=1000,
        start=start_utc.isoformat(),
        end=end_utc.isoformat()
    )


# ==========================================================
# CLOSED CANDLE FILTER
# ==========================================================

def remove_unclosed_candle(df, timeframe, now=None):
    """
    Remove the latest candle unless its full timeframe
    has elapsed.

    This prevents signals from incomplete candles.
    """

    if df is None or df.empty:
        return df

    if now is None:
        now = datetime.now(NY)

    now = now.astimezone(ZoneInfo("UTC"))

    minutes = {
        "1Min": 1,
        "5Min": 5,
        "15Min": 15,
    }.get(timeframe)

    if minutes is None:
        raise ValueError("Unsupported timeframe")

    df = df.copy()

    latest_start = df.index[-1]

    if latest_start.tzinfo is None:
        latest_start = latest_start.tz_localize("UTC")

    latest_end = (
        latest_start +
        timedelta(minutes=minutes)
    )

    if now < latest_end:
        df = df.iloc[:-1]

    return df


# ==========================================================
# ANALYZE ONE STOCK
# ==========================================================

def analyze_stock(
    symbol,
    account_equity,
    open_positions=0,
    daily_pnl=0,
    now=None
):
    """
    Analyze one stock using 15m trend, 5m signal,
    and 1m entry timing.

    No order is placed.
    """

    symbol = str(symbol).upper().strip()

    if now is None:
        now = datetime.now(NY)

    now = now.astimezone(NY)

    if not is_regular_session(now):
        return {
            "symbol": symbol,
            "status": "OUTSIDE_MARKET_HOURS",
            "signal": "WAIT",
        }

    if is_opening_range_period(now):
        return {
            "symbol": symbol,
            "status": "OPENING_RANGE",
            "signal": "WAIT",
            "reason": "First 15 minutes are observation only"
        }

    # Fetch data.
    bars_1m = get_session_bars(
        symbol, "1Min", now
    )

    bars_5m = get_session_bars(
        symbol, "5Min", now
    )

    # 15m history is required for trend indicators.
    bars_15m = get_stock_bars(
        symbol,
        "15Min",
        limit=200
    )

    # Remove incomplete candles.
    bars_1m = remove_unclosed_candle(
        bars_1m, "1Min", now
    )

    bars_5m = remove_unclosed_candle(
        bars_5m, "5Min", now
    )

    bars_15m = remove_unclosed_candle(
        bars_15m, "15Min", now
    )

    if (
        bars_1m.empty or
        bars_5m.empty or
        bars_15m.empty
    ):
        return {
            "symbol": symbol,
            "status": "NO_DATA",
            "signal": "AVOID"
        }

    # Analyze technical signal.
    result = analyze_intraday_signal(
        bars_1m=bars_1m,
        bars_5m=bars_5m,
        bars_15m=bars_15m
    )

    result["symbol"] = symbol

    result["status"] = "ANALYZED"

    result["data_feed"] = DATA_FEED

    # ------------------------------------------------------
    # Risk validation
    # ------------------------------------------------------

    if result.get("direction") not in ("BUY", "SELL"):
        result["risk_check"] = {
            "approved": False,
            "reasons": ["No valid trade direction"]
        }

        return result

    if result.get("signal") not in (
        "BUY", "SELL", "STRONG BUY", "STRONG SELL"
    ):
        result["risk_check"] = {
            "approved": False,
            "reasons": ["Signal score below entry threshold"]
        }

        return result

    if not result.get("entry_ready"):
        result["risk_check"] = {
            "approved": False,
            "reasons": ["1-minute entry timing not confirmed"]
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
        account_equity=account_equity,
        entry_price=entry,
        stop_price=levels["stop_loss"]
    )

    risk_check = validate_trade(
        signal=direction,
        account_equity=account_equity,
        open_positions=open_positions,
        daily_pnl=daily_pnl,
        entry_price=levels["entry"],
        stop_price=levels["stop_loss"],
        target_price=levels["target"]
    )

    result["trade_levels"] = levels
    result["position_size"] = size
    result["risk_check"] = risk_check

    # Final status is analytical, not execution authorization.
    result["execution_candidate"] = bool(
        risk_check["approved"] and
        size["shares"] > 0
    )

    result["order_submitted"] = False

    return result


# ==========================================================
# SCAN WATCHLIST
# ==========================================================

def scan_watchlist(
    symbols=None,
    account_equity=None,
    open_positions=0,
    daily_pnl=0,
    now=None
):
    """
    Scan up to 30 symbols.

    This function returns analysis results only.
    It does not send Telegram messages or place orders.
    """

    if symbols is None:
        symbols = DEFAULT_SYMBOLS

    symbols = list(dict.fromkeys(
        str(s).upper().strip()
        for s in symbols
        if s
    ))[:MAX_SYMBOLS]

    if not account_equity:
        account = get_paper_account()
        account_equity = account["equity"]

    daily_guard = check_daily_loss_guard(
        session_start_equity=account_equity,
        current_daily_pnl=daily_pnl
    )

    results = []

    for symbol in symbols:
        try:
            result = analyze_stock(
                symbol=symbol,
                account_equity=account_equity,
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
                "Alpaca data request failed for %s",
                symbol
            )

            results.append({
                "symbol": symbol,
                "status": "DATA_ERROR",
                "signal": "AVOID",
                "error": str(exc)
            })

        except Exception as exc:
            logger.exception(
                "Intraday analysis failed for %s",
                symbol
            )

            results.append({
                "symbol": symbol,
                "status": "ANALYSIS_ERROR",
                "signal": "AVOID",
                "error": str(exc)
            })

    return {
        "timestamp": (
            now or datetime.now(NY)
        ).isoformat(),
        "market_timezone": "America/New_York",
        "data_feed": DATA_FEED,
        "symbols_scanned": len(symbols),
        "daily_loss_guard": daily_guard,
        "results": results,
        "orders_submitted": 0,
    }
