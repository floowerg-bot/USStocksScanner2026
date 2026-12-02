
"""
INTRADAY SIGNALS V1.5

15m = trend direction
5m  = signal and candle confirmation
1m  = entry timing

Closed candles only.
Regular trading session only.
No orders are submitted.
"""

import math
import pandas as pd


# ==========================================================
# STRATEGY CONFIGURATION
# ==========================================================

STRONG_SIGNAL_SCORE = 85
SIGNAL_SCORE = 75
WAIT_SCORE = 60

MIN_VOLUME_RATIO = 0.80
STRONG_VOLUME_RATIO = 1.20

RESISTANCE_BUFFER_ATR = 0.25
MIN_1M_BODY_RATIO = 0.30

MIN_CANDLES = 25
BREAKOUT_LOOKBACK = 20

MAX_ENTRY_DEVIATION_ATR = 0.25

MAX_1M_AHEAD_OF_5M_SECONDS = 120
MAX_15M_AGE_SECONDS = 20 * 60

NY_TIMEZONE = "America/New_York"


# ==========================================================
# DATA PREPARATION
# ==========================================================

def _prepare_bars(data):
    if not isinstance(data, pd.DataFrame) or data.empty:
        return None

    df = data.copy()

    normalized = {}

    for col in df.columns:
        normalized[str(col).strip().lower()] = col

    aliases = {
        "open": "Open",
        "high": "High",
        "low": "Low",
        "close": "Close",
        "volume": "Volume",
    }

    rename = {
        original: target
        for key, target in aliases.items()
        if (original := normalized.get(key)) is not None
    }

    df = df.rename(columns=rename)

    required = [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
    ]

    if not all(col in df.columns for col in required):
        return None

    # A real timestamp index is mandatory.
    if isinstance(df.index, pd.RangeIndex):
        return None

    if pd.api.types.is_numeric_dtype(df.index.dtype):
        return None

    # ------------------------------------------------------
    # STRICT TIMEZONE VALIDATION
    # ------------------------------------------------------

    try:
        parsed_index = pd.to_datetime(
            df.index,
            errors="coerce",
        )

        if not isinstance(parsed_index, pd.DatetimeIndex):
            return None

        # Reject timestamps without an explicit timezone.
        if parsed_index.tz is None:
            return None

        # Convert timezone-aware timestamps to UTC.
        df.index = parsed_index.tz_convert("UTC")

    except Exception:
        return None

    df = df[~df.index.isna()]

    if df.empty:
        return None

    for col in required:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce",
        )

    df = df.dropna(subset=required)

    # Reject non-finite OHLCV values, including Infinity.
    finite_rows = df[required].apply(
        lambda column: column.map(math.isfinite)
    ).all(axis=1)

    df = df.loc[finite_rows]

    if df.empty:
        return None

    # Reject impossible OHLCV candles.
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

    if df.empty:
        return None

    df = df[
        ~df.index.duplicated(keep="last")
    ]

    df = df.sort_index()

    return df if not df.empty else None


def _regular_session_bars(data):
    """
    Keep regular-session candles across all dates.

    Premarket and after-hours data must not affect
    trend, volume, breakout, or entry calculations.
    """

    df = _prepare_bars(data)

    if df is None:
        return None

    ny_index = df.index.tz_convert(NY_TIMEZONE)

    minutes = (
        ny_index.hour * 60
        + ny_index.minute
    )

    regular = (
        (minutes >= 570)
        & (minutes < 960)
    )

    df = df.loc[regular]

    return df if not df.empty else None


# ==========================================================
# INDICATORS
# ==========================================================

def _ema(series, period):
    return series.ewm(
        span=period,
        adjust=False,
    ).mean()


def _rsi(series, period=14):
    delta = series.diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False,
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False,
    ).mean()

    rs = avg_gain / avg_loss.replace(
        0,
        float("nan"),
    )

    result = 100 - (100 / (1 + rs))

    result = result.mask(
        (avg_loss == 0) & (avg_gain > 0),
        100,
    )

    result = result.mask(
        (avg_gain == 0) & (avg_loss > 0),
        0,
    )

    result = result.mask(
        (avg_gain == 0) & (avg_loss == 0),
        50,
    )

    return result


def _atr(df, period=14):
    previous_close = df["Close"].shift(1)

    ranges = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - previous_close).abs(),
            (df["Low"] - previous_close).abs(),
        ],
        axis=1,
    )

    true_range = ranges.max(axis=1)

    return true_range.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False,
    ).mean()


def _add_indicators(df):
    result = df.copy()

    result["EMA9"] = _ema(result["Close"], 9)
    result["EMA20"] = _ema(result["Close"], 20)
    result["RSI"] = _rsi(result["Close"], 14)
    result["ATR"] = _atr(result, 14)

    # Exclude the current candle from its own volume baseline.
    result["AVG_VOLUME"] = (
        result["Volume"]
        .rolling(20, min_periods=20)
        .mean()
        .shift(1)
    )

    result["VOLUME_RATIO"] = (
        result["Volume"]
        / result["AVG_VOLUME"].replace(
            0,
            float("nan"),
        )
    )

    return result


# ==========================================================
# SESSION VWAP
# ==========================================================

def calculate_session_vwap(session_bars):
    """
    Requires current regular-session bars only.

    The caller must filter the data to today's session.
    Historical fallback is prohibited.
    """

    df = _prepare_bars(session_bars)

    if df is None or df.empty:
        return None

    ny_index = df.index.tz_convert(
        NY_TIMEZONE
    )

    # All candles must belong to one session date.
    if len(set(ny_index.date)) != 1:
        return None

    session_minutes = (
        ny_index.hour * 60
        + ny_index.minute
    )

    regular_session = (
        (session_minutes >= 570)
        & (session_minutes < 960)
    )

    df = df.loc[regular_session]

    if df.empty:
        return None

    total_volume = float(
        df["Volume"].sum()
    )

    if (
        not math.isfinite(total_volume)
        or total_volume <= 0
    ):
        return None

    typical_price = (
        df["High"]
        + df["Low"]
        + df["Close"]
    ) / 3

    cumulative_value = (
        typical_price * df["Volume"]
    ).sum()

    value = float(
        cumulative_value / total_volume
    )

    if not math.isfinite(value) or value <= 0:
        return None

    return value


# ==========================================================
# DATA QUALITY
# ==========================================================

def _validate_history(df, name):
    if df is None or len(df) < MIN_CANDLES:
        return False, f"Insufficient {name} candles"

    if not isinstance(df.index, pd.DatetimeIndex):
        return False, f"Invalid {name} timestamp index"

    if df.index.tz is None:
        return False, f"{name} timezone is missing"

    if not df.index.is_monotonic_increasing:
        return False, f"{name} timestamps are not ordered"

    if df.index.has_duplicates:
        return False, f"{name} contains duplicate timestamps"

    return True, None


def _validate_timeframe_sync(df1, df5, df15):
    """
    Compare candle CLOSE timestamps, not candle start times.

    The engine is responsible for removing unclosed candles.
    """

    close_1m = (
        df1.index[-1]
        + pd.Timedelta(minutes=1)
    )

    close_5m = (
        df5.index[-1]
        + pd.Timedelta(minutes=5)
    )

    close_15m = (
        df15.index[-1]
        + pd.Timedelta(minutes=15)
    )

    if close_1m < close_5m:
        return False, (
            "Latest 1-minute candle closes before "
            "the latest 5-minute signal candle"
        )

    ahead_seconds = (
        close_1m - close_5m
    ).total_seconds()

    if ahead_seconds > MAX_1M_AHEAD_OF_5M_SECONDS:
        return False, (
            "1-minute and 5-minute candles are not synchronized"
        )

    if close_15m > close_1m:
        return False, (
            "15-minute trend candle is newer than entry data"
        )

    trend_age = (
        close_1m - close_15m
    ).total_seconds()

    if trend_age > MAX_15M_AGE_SECONDS:
        return False, (
            "15-minute trend data is too old"
        )

    return True, "Timeframes synchronized"


# ==========================================================
# 15-MINUTE TREND
# ==========================================================

def _trend_analysis(data):
    df = _regular_session_bars(data)

    valid, reason = _validate_history(
        df,
        "15-minute",
    )

    if not valid:
        return {
            "trend": "UNKNOWN",
            "bullish": False,
            "bearish": False,
            "valid": False,
            "reason": reason,
        }

    df = _add_indicators(df)

    last = df.iloc[-1]

    if (
        pd.isna(last["EMA9"])
        or pd.isna(last["EMA20"])
    ):
        return {
            "trend": "UNKNOWN",
            "bullish": False,
            "bearish": False,
            "valid": False,
            "reason": "15-minute indicators unavailable",
        }

    bullish = (
        last["Close"] > last["EMA9"] > last["EMA20"]
    )

    bearish = (
        last["Close"] < last["EMA9"] < last["EMA20"]
    )

    if bullish:
        trend = "BULLISH"
    elif bearish:
        trend = "BEARISH"
    else:
        trend = "NEUTRAL"

    return {
        "trend": trend,
        "bullish": bool(bullish),
        "bearish": bool(bearish),
        "valid": True,
        "close": float(last["Close"]),
        "ema9": float(last["EMA9"]),
        "ema20": float(last["EMA20"]),
        "timestamp": last.name.isoformat(),
    }


# ==========================================================
# 5-MINUTE CANDLE CONFIRMATION
# ==========================================================

def _candle_confirmation(df):
    if df is None or len(df) < 2:
        return {
            "bullish": False,
            "bearish": False,
        }

    previous = df.iloc[-2]
    last = df.iloc[-1]

    bullish = (
        last["Close"] > last["Open"]
        and last["Close"] > previous["High"]
    )

    bearish = (
        last["Close"] < last["Open"]
        and last["Close"] < previous["Low"]
    )

    return {
        "bullish": bool(bullish),
        "bearish": bool(bearish),
    }


# ==========================================================
# 1-MINUTE ENTRY TIMING
# ==========================================================

def _entry_timing(data, direction):
    df = _regular_session_bars(data)

    valid, reason = _validate_history(
        df,
        "1-minute",
    )

    if not valid:
        return {
            "ready": False,
            "price": None,
            "timestamp": None,
            "body_ratio": None,
            "reason": reason,
        }

    df = _add_indicators(df)

    last = df.iloc[-1]
    previous = df.iloc[-2]

    if pd.isna(last["EMA9"]):
        return {
            "ready": False,
            "price": None,
            "timestamp": None,
            "body_ratio": None,
            "reason": "1-minute EMA unavailable",
        }

    candle_range = float(
        last["High"] - last["Low"]
    )

    if candle_range <= 0:
        return {
            "ready": False,
            "price": None,
            "timestamp": None,
            "body_ratio": None,
            "reason": "Invalid 1-minute candle range",
        }

    body_ratio = abs(
        float(last["Close"] - last["Open"])
    ) / candle_range

    if direction == "BUY":
        ready = (
            last["Close"] > last["EMA9"]
            and last["Close"] > last["Open"]
            and last["Close"] > previous["High"]
            and body_ratio >= MIN_1M_BODY_RATIO
        )

    elif direction == "SELL":
        ready = (
            last["Close"] < last["EMA9"]
            and last["Close"] < last["Open"]
            and last["Close"] < previous["Low"]
            and body_ratio >= MIN_1M_BODY_RATIO
        )

    else:
        ready = False

    return {
        "ready": bool(ready),
        "price": float(last["Close"]),
        "timestamp": last.name.isoformat(),
        "body_ratio": round(float(body_ratio), 3),
        "reason": (
            "1-minute momentum confirmed"
            if ready
            else "Waiting for stronger 1-minute confirmation"
        ),
    }


# ==========================================================
# STANDARD FAILURE RESPONSE
# ==========================================================

def _failure(reason):
    return {
        "signal": "AVOID",
        "direction": "NONE",
        "score": 0,
        "entry_ready": False,
        "entry_price": None,
        "reason": reason,
        "order_submitted": False,
    }


# ==========================================================
# MAIN ANALYSIS
# ==========================================================

def analyze_intraday_signal(
    bars_1m,
    bars_5m,
    bars_15m,
    session_bars_5m=None,
):
    """
    bars_1m:
        Historical closed 1-minute candles.

    bars_5m:
        Historical closed 5-minute candles.

    bars_15m:
        Historical closed 15-minute candles.

    session_bars_5m:
        Today's closed regular-session 5-minute candles.

    All timestamps must be timezone-aware.
    All candles must be closed before being passed here.
    """

    if session_bars_5m is None:
        return _failure(
            "Current-session VWAP data is required"
        )

    df1 = _regular_session_bars(bars_1m)
    df5 = _regular_session_bars(bars_5m)
    df15 = _regular_session_bars(bars_15m)
    session5 = _prepare_bars(session_bars_5m)

    for df, name in (
        (df1, "1-minute"),
        (df5, "5-minute"),
        (df15, "15-minute"),
        (session5, "session VWAP"),
    ):
        if df is None or df.empty:
            return _failure(f"Missing {name} data")

    for df, name in (
        (df1, "1-minute"),
        (df5, "5-minute"),
        (df15, "15-minute"),
    ):
        valid, reason = _validate_history(
            df,
            name,
        )

        if not valid:
            return _failure(reason)

    # Session VWAP data must belong to one NY session date.
    session_ny_index = session5.index.tz_convert(
        NY_TIMEZONE
    )

    if len(set(session_ny_index.date)) != 1:
        return _failure(
            "Session VWAP data contains multiple trading dates"
        )

    session_minutes = (
        session_ny_index.hour * 60
        + session_ny_index.minute
    )

    session5 = session5.loc[
        (session_minutes >= 570)
        & (session_minutes < 960)
    ]

    if session5.empty:
        return _failure(
            "No regular-session VWAP candles"
        )

    latest_session_date = (
        session5.index[-1]
        .tz_convert(NY_TIMEZONE)
        .date()
    )

    latest_5m_date = (
        df5.index[-1]
        .tz_convert(NY_TIMEZONE)
        .date()
    )

    if latest_session_date != latest_5m_date:
        return _failure(
            "VWAP session date does not match latest 5-minute data"
        )

    # ------------------------------------------------------
    # PREVENT FUTURE VWAP DATA
    # ------------------------------------------------------

    if session5.index[-1] > df5.index[-1]:
        return _failure(
            "VWAP contains candles newer than the latest "
            "5-minute signal"
        )

    # ------------------------------------------------------
    # TIMEFRAME SYNCHRONIZATION
    # ------------------------------------------------------

    synchronized, sync_reason = _validate_timeframe_sync(
        df1,
        df5,
        df15,
    )

    if not synchronized:
        return _failure(sync_reason)

    # ------------------------------------------------------
    # INDICATORS
    # ------------------------------------------------------

    df1 = _add_indicators(df1)
    df5 = _add_indicators(df5)

    last = df5.iloc[-1]

    price = float(last["Close"])
    rsi = last["RSI"]
    atr = last["ATR"]
    volume_ratio = last["VOLUME_RATIO"]

    if (
        pd.isna(rsi)
        or pd.isna(atr)
        or pd.isna(last["EMA9"])
        or pd.isna(last["EMA20"])
    ):
        return _failure(
            "5-minute indicators unavailable"
        )

    rsi = float(rsi)
    atr = float(atr)

    volume_ratio = (
        0.0
        if pd.isna(volume_ratio)
        else float(volume_ratio)
    )

    if not all(
        math.isfinite(value)
        for value in (
            price,
            rsi,
            atr,
            volume_ratio,
        )
    ):
        return _failure(
            "Non-finite technical indicator value"
        )

    if atr <= 0:
        return _failure("Invalid ATR")

    if not 0 <= rsi <= 100:
        return _failure("Invalid RSI value")

    # ------------------------------------------------------
    # VWAP AND TREND
    # ------------------------------------------------------

    vwap = calculate_session_vwap(session5)

    if vwap is None:
        return _failure(
            "Valid session VWAP unavailable"
        )

    trend = _trend_analysis(df15)

    if not trend["valid"]:
        return _failure(
            trend.get(
                "reason",
                "15-minute trend unavailable",
            )
        )

    candle = _candle_confirmation(df5)

    # ------------------------------------------------------
    # SUPPORT, RESISTANCE AND BREAKOUT
    # ------------------------------------------------------

    previous_bars = df5.iloc[
        -(BREAKOUT_LOOKBACK + 1):-1
    ]

    if len(previous_bars) < BREAKOUT_LOOKBACK:
        return _failure(
            "Insufficient breakout history"
        )

    resistance = float(
        previous_bars["High"].max()
    )

    support = float(
        previous_bars["Low"].min()
    )

    bullish_breakout = price > resistance
    bearish_breakout = price < support

    resistance_distance = resistance - price
    support_distance = price - support

    near_resistance = (
        not bullish_breakout
        and 0 <= resistance_distance
        <= atr * RESISTANCE_BUFFER_ATR
    )

    near_support = (
        not bearish_breakout
        and 0 <= support_distance
        <= atr * RESISTANCE_BUFFER_ATR
    )

    # ------------------------------------------------------
    # BUY SCORE
    # ------------------------------------------------------

    buy_score = 0
    buy_reasons = []

    if trend["bullish"]:
        buy_score += 20
        buy_reasons.append("15m bullish trend")

    if price > vwap:
        buy_score += 15
        buy_reasons.append("Price above session VWAP")

    if last["EMA9"] > last["EMA20"]:
        buy_score += 10
        buy_reasons.append("5m EMA9 above EMA20")

    if volume_ratio >= STRONG_VOLUME_RATIO:
        buy_score += 20
        buy_reasons.append("Strong volume")

    elif volume_ratio >= MIN_VOLUME_RATIO:
        buy_score += 10
        buy_reasons.append("Acceptable volume")

    if bullish_breakout:
        buy_score += 15
        buy_reasons.append(
            "20-candle resistance breakout"
        )

    if 50 <= rsi <= 68:
        buy_score += 10
        buy_reasons.append(
            "Positive RSI momentum"
        )

    elif 45 <= rsi < 50:
        buy_score += 5

    if candle["bullish"]:
        buy_score += 10
        buy_reasons.append(
            "5m bullish candle confirmation"
        )

    # ------------------------------------------------------
    # SELL SCORE
    # ------------------------------------------------------

    sell_score = 0
    sell_reasons = []

    if trend["bearish"]:
        sell_score += 20
        sell_reasons.append("15m bearish trend")

    if price < vwap:
        sell_score += 15
        sell_reasons.append("Price below session VWAP")

    if last["EMA9"] < last["EMA20"]:
        sell_score += 10
        sell_reasons.append("5m EMA9 below EMA20")

    if volume_ratio >= STRONG_VOLUME_RATIO:
        sell_score += 20
        sell_reasons.append("Strong volume")

    elif volume_ratio >= MIN_VOLUME_RATIO:
        sell_score += 10
        sell_reasons.append("Acceptable volume")

    if bearish_breakout:
        sell_score += 15
        sell_reasons.append(
            "20-candle support breakdown"
        )

    if 32 <= rsi <= 50:
        sell_score += 10
        sell_reasons.append(
            "Negative RSI momentum"
        )

    elif 50 < rsi <= 55:
        sell_score += 5

    if candle["bearish"]:
        sell_score += 10
        sell_reasons.append(
            "5m bearish candle confirmation"
        )

    # ------------------------------------------------------
    # DIRECTION SELECTION
    # ------------------------------------------------------

    if buy_score > sell_score:
        direction = "BUY"
        score = buy_score
        reasons = buy_reasons

    elif sell_score > buy_score:
        direction = "SELL"
        score = sell_score
        reasons = sell_reasons

    else:
        direction = "NONE"
        score = buy_score
        reasons = []

    trend_aligned = (
        (direction == "BUY" and trend["bullish"])
        or (
            direction == "SELL"
            and trend["bearish"]
        )
    )

    if direction != "NONE" and not trend_aligned:
        score = min(
            score,
            WAIT_SCORE - 1,
        )

    if direction == "BUY" and near_resistance:
        score = min(
            score,
            SIGNAL_SCORE - 1,
        )

    if direction == "SELL" and near_support:
        score = min(
            score,
            SIGNAL_SCORE - 1,
        )

    # ------------------------------------------------------
    # CLASSIFICATION
    # ------------------------------------------------------

    if direction == "NONE":
        signal = "WAIT"

    elif score >= STRONG_SIGNAL_SCORE:
        signal = (
            "STRONG BUY"
            if direction == "BUY"
            else "STRONG SELL"
        )

    elif score >= SIGNAL_SCORE:
        signal = (
            "BUY"
            if direction == "BUY"
            else "SELL"
        )

    elif score >= WAIT_SCORE:
        signal = "WAIT"

    else:
        signal = "AVOID"

    # ------------------------------------------------------
    # ENTRY TIMING
    # ------------------------------------------------------

    if direction != "NONE":
        timing = _entry_timing(
            df1,
            direction,
        )
    else:
        timing = {
            "ready": False,
            "price": None,
            "timestamp": None,
            "body_ratio": None,
            "reason": "No clear direction",
        }

    volume_confirmed = (
        volume_ratio >= MIN_VOLUME_RATIO
    )

    # ------------------------------------------------------
    # ENTRY PRICE DEVIATION CONTROL
    # ------------------------------------------------------

    entry_deviation = None
    entry_deviation_atr = None
    entry_price_valid = False

    if (
        timing.get("price") is not None
        and _is_finite_positive(timing["price"])
    ):
        entry_deviation = abs(
            float(timing["price"]) - price
        )

        entry_deviation_atr = (
            entry_deviation / atr
        )

        entry_price_valid = (
            entry_deviation_atr
            <= MAX_ENTRY_DEVIATION_ATR
        )

    if (
        timing["ready"]
        and not entry_price_valid
    ):
        timing["reason"] = (
            "1-minute entry price deviates too far "
            "from the 5-minute signal price"
        )

    entry_ready = bool(
        signal in (
            "STRONG BUY",
            "BUY",
            "STRONG SELL",
            "SELL",
        )
        and trend_aligned
        and timing["ready"]
        and volume_confirmed
        and entry_price_valid
        and not (
            direction == "BUY"
            and near_resistance
        )
        and not (
            direction == "SELL"
            and near_support
        )
    )

    entry_price = (
        float(timing["price"])
        if entry_ready
        else None
    )

    # ------------------------------------------------------
    # RESULT
    # ------------------------------------------------------

    return {
        "signal": signal,
        "direction": direction,
        "score": int(score),

        "entry_ready": entry_ready,

        "entry_price": (
            round(entry_price, 4)
            if entry_price is not None
            else None
        ),

        "price": round(price, 4),

        "vwap": round(vwap, 4),

        "rsi": round(rsi, 2),
        "atr": round(atr, 4),

        "volume_ratio": round(volume_ratio, 2),

        "trend_15m": trend["trend"],
        "trend_aligned": bool(trend_aligned),

        "ema9_5m": round(float(last["EMA9"]), 4),
        "ema20_5m": round(float(last["EMA20"]), 4),

        "resistance": round(resistance, 4),
        "support": round(support, 4),

        "near_resistance": bool(near_resistance),
        "near_support": bool(near_support),

        "breakout": bool(
            bullish_breakout
            if direction == "BUY"
            else bearish_breakout
            if direction == "SELL"
            else False
        ),

        "candle_confirmation": bool(
            candle["bullish"]
            if direction == "BUY"
            else candle["bearish"]
            if direction == "SELL"
            else False
        ),

        "entry_timing": timing,

        "entry_deviation": (
            round(entry_deviation, 4)
            if entry_deviation is not None
            else None
        ),

        "entry_deviation_atr": (
            round(entry_deviation_atr, 3)
            if entry_deviation_atr is not None
            else None
        ),

        "max_entry_deviation_atr": (
            MAX_ENTRY_DEVIATION_ATR
        ),

        "reasons": reasons,

        "data_timeframes": [
            "1m",
            "5m",
            "15m",
        ],

        "note": (
            "Analytical signal only. No order is placed. "
            "Risk validation is required before considering "
            "any trade."
        ),

        "order_submitted": False,
    }


# ==========================================================
# NUMERIC VALIDATION
# ==========================================================

def _is_finite_positive(value):
    try:
        if isinstance(value, bool):
            return False

        number = float(value)

        return (
            math.isfinite(number)
            and number > 0
        )

    except (TypeError, ValueError, OverflowError):
        return False
