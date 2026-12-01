
"""
INTRADAY SIGNALS V1.1
Technical analysis engine.

15m = trend
5m  = signal confirmation
1m  = entry timing

No orders are submitted by this module.
"""

import math
import pandas as pd


STRONG_SIGNAL_SCORE = 85
SIGNAL_SCORE = 75
WAIT_SCORE = 60

MIN_VOLUME_RATIO = 0.80
STRONG_VOLUME_RATIO = 1.20

MIN_RISK_REWARD = 2.0
RESISTANCE_BUFFER_ATR = 0.25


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

    required = ["Open", "High", "Low", "Close", "Volume"]

    if not all(col in df.columns for col in required):
        return None

    for col in required:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=required)

    df = df[
        (df["Close"] > 0) &
        (df["High"] >= df["Low"]) &
        (df["Volume"] >= 0)
    ]

    if df.empty:
        return None

    return df.sort_index()


# ==========================================================
# INDICATORS
# ==========================================================

def _ema(series, period):
    return series.ewm(
        span=period,
        adjust=False
    ).mean()


def _rsi(series, period=14):
    delta = series.diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    rs = avg_gain / avg_loss.replace(0, float("nan"))

    result = 100 - (100 / (1 + rs))

    result = result.mask(
        (avg_loss == 0) & (avg_gain > 0),
        100
    )

    result = result.mask(
        (avg_gain == 0) & (avg_loss > 0),
        0
    )

    result = result.mask(
        (avg_gain == 0) & (avg_loss == 0),
        50
    )

    return result


def _atr(df, period=14):
    previous_close = df["Close"].shift(1)

    ranges = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - previous_close).abs(),
            (df["Low"] - previous_close).abs()
        ],
        axis=1
    )

    true_range = ranges.max(axis=1)

    return true_range.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()


def _add_indicators(df):
    df = df.copy()

    df["EMA9"] = _ema(df["Close"], 9)
    df["EMA20"] = _ema(df["Close"], 20)
    df["RSI"] = _rsi(df["Close"], 14)
    df["ATR"] = _atr(df, 14)

    df["AVG_VOLUME"] = (
        df["Volume"].rolling(20).mean()
    )

    df["VOLUME_RATIO"] = (
        df["Volume"] /
        df["AVG_VOLUME"].replace(0, float("nan"))
    )

    return df


# ==========================================================
# SESSION VWAP
# ==========================================================

def calculate_session_vwap(session_bars):
    """
    VWAP must use current regular-session bars only.
    The caller must provide session-only data.
    """

    df = _prepare_bars(session_bars)

    if df is None:
        return None

    typical_price = (
        df["High"] + df["Low"] + df["Close"]
    ) / 3

    cumulative_volume = df["Volume"].cumsum()

    cumulative_value = (
        typical_price * df["Volume"]
    ).cumsum()

    vwap = (
        cumulative_value /
        cumulative_volume.replace(0, float("nan"))
    )

    if vwap.empty or pd.isna(vwap.iloc[-1]):
        return None

    return float(vwap.iloc[-1])


# ==========================================================
# 15-MINUTE TREND
# ==========================================================

def _trend_analysis(data):
    df = _prepare_bars(data)

    if df is None or len(df) < 25:
        return {
            "trend": "UNKNOWN",
            "bullish": False,
            "bearish": False,
            "valid": False
        }

    df = _add_indicators(df)

    last = df.iloc[-1]

    if pd.isna(last["EMA9"]) or pd.isna(last["EMA20"]):
        return {
            "trend": "UNKNOWN",
            "bullish": False,
            "bearish": False,
            "valid": False
        }

    bullish = (
        last["Close"] > last["EMA9"] >
        last["EMA20"]
    )

    bearish = (
        last["Close"] < last["EMA9"] <
        last["EMA20"]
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
        "ema20": float(last["EMA20"])
    }


# ==========================================================
# 5-MINUTE CANDLE CONFIRMATION
# ==========================================================

def _candle_confirmation(df):
    if df is None or len(df) < 2:
        return {
            "bullish": False,
            "bearish": False
        }

    previous = df.iloc[-2]
    last = df.iloc[-1]

    bullish = (
        last["Close"] > last["Open"] and
        last["Close"] > previous["High"]
    )

    bearish = (
        last["Close"] < last["Open"] and
        last["Close"] < previous["Low"]
    )

    return {
        "bullish": bool(bullish),
        "bearish": bool(bearish)
    }


# ==========================================================
# 1-MINUTE ENTRY TIMING
# ==========================================================

def _entry_timing(data, direction):
    df = _prepare_bars(data)

    if df is None or len(df) < 25:
        return {
            "ready": False,
            "reason": "Insufficient 1-minute history"
        }

    df = _add_indicators(df)

    last = df.iloc[-1]

    if pd.isna(last["EMA9"]):
        return {
            "ready": False,
            "reason": "1-minute EMA not ready"
        }

    if direction == "BUY":
        ready = (
            last["Close"] > last["EMA9"] and
            last["Close"] > last["Open"]
        )

    elif direction == "SELL":
        ready = (
            last["Close"] < last["EMA9"] and
            last["Close"] < last["Open"]
        )

    else:
        ready = False

    return {
        "ready": bool(ready),
        "price": float(last["Close"]),
        "reason": (
            "1-minute timing confirmed"
            if ready else
            "Waiting for 1-minute confirmation"
        )
    }


# ==========================================================
# MAIN ANALYSIS
# ==========================================================

def analyze_intraday_signal(
    bars_1m,
    bars_5m,
    bars_15m,
    session_bars_5m=None
):
    """
    bars_1m:
        Historical closed 1-minute candles.

    bars_5m:
        Historical closed 5-minute candles.

    bars_15m:
        Historical closed 15-minute candles.

    session_bars_5m:
        Current session's closed 5-minute candles only.
        Used for VWAP.

    All inputs must exclude incomplete candles.
    """

    df1 = _prepare_bars(bars_1m)
    df5 = _prepare_bars(bars_5m)
    df15 = _prepare_bars(bars_15m)

    session5 = _prepare_bars(
        session_bars_5m if session_bars_5m is not None
        else bars_5m
    )

    if any(x is None for x in (df1, df5, df15, session5)):
        return {
            "signal": "AVOID",
            "direction": "NONE",
            "score": 0,
            "entry_ready": False,
            "reason": "Missing market data"
        }

    if len(df1) < 25 or len(df5) < 25 or len(df15) < 25:
        return {
            "signal": "AVOID",
            "direction": "NONE",
            "score": 0,
            "entry_ready": False,
            "reason": "Insufficient historical candles"
        }

    df1 = _add_indicators(df1)
    df5 = _add_indicators(df5)

    last = df5.iloc[-1]

    price = float(last["Close"])
    rsi = last["RSI"]
    atr = last["ATR"]
    volume_ratio = last["VOLUME_RATIO"]

    if any(pd.isna(x) for x in (rsi, atr)):
        return {
            "signal": "AVOID",
            "direction": "NONE",
            "score": 0,
            "entry_ready": False,
            "reason": "Indicators not ready"
        }

    rsi = float(rsi)
    atr = float(atr)

    volume_ratio = (
        0.0 if pd.isna(volume_ratio)
        else float(volume_ratio)
    )

    if atr <= 0:
        return {
            "signal": "AVOID",
            "direction": "NONE",
            "score": 0,
            "entry_ready": False,
            "reason": "Invalid ATR"
        }

    vwap = calculate_session_vwap(session5)

    if vwap is None:
        return {
            "signal": "AVOID",
            "direction": "NONE",
            "score": 0,
            "entry_ready": False,
            "reason": "Session VWAP unavailable"
        }

    trend = _trend_analysis(df15)

    if not trend["valid"]:
        return {
            "signal": "AVOID",
            "direction": "NONE",
            "score": 0,
            "entry_ready": False,
            "reason": "15-minute trend unavailable"
        }

    candle = _candle_confirmation(df5)

    previous_bars = df5.iloc[-21:-1]

    if len(previous_bars) < 20:
        return {
            "signal": "AVOID",
            "direction": "NONE",
            "score": 0,
            "entry_ready": False,
            "reason": "Insufficient breakout history"
        }

    resistance = float(previous_bars["High"].max())
    support = float(previous_bars["Low"].min())

    bullish_breakout = price > resistance
    bearish_breakout = price < support

    # Distance to the nearest previous range boundary.
    resistance_distance = resistance - price
    support_distance = price - support

    near_resistance = (
        not bullish_breakout and
        resistance_distance >= 0 and
        resistance_distance <= atr * RESISTANCE_BUFFER_ATR
    )

    near_support = (
        not bearish_breakout and
        support_distance >= 0 and
        support_distance <= atr * RESISTANCE_BUFFER_ATR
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
        buy_reasons.append("Resistance breakout")

    if 50 <= rsi <= 68:
        buy_score += 10
        buy_reasons.append("Positive RSI momentum")

    elif 45 <= rsi < 50:
        buy_score += 5

    if candle["bullish"]:
        buy_score += 10
        buy_reasons.append("5m bullish candle confirmation")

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
        sell_reasons.append("Support breakdown")

    if 32 <= rsi <= 50:
        sell_score += 10
        sell_reasons.append("Negative RSI momentum")

    elif 50 < rsi <= 55:
        sell_score += 5

    if candle["bearish"]:
        sell_score += 10
        sell_reasons.append("5m bearish candle confirmation")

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

    # Never allow a trade against the 15m trend.
    trend_aligned = (
        (direction == "BUY" and trend["bullish"]) or
        (direction == "SELL" and trend["bearish"])
    )

    if direction != "NONE" and not trend_aligned:
        score = min(score, WAIT_SCORE - 1)

    # Prevent strong signals too close to a nearby boundary.
    if direction == "BUY" and near_resistance:
        score = min(score, SIGNAL_SCORE - 1)

    if direction == "SELL" and near_support:
        score = min(score, SIGNAL_SCORE - 1)

    # ------------------------------------------------------
    # CLASSIFICATION
    # ------------------------------------------------------

    if direction == "NONE":
        signal = "WAIT"

    elif score >= STRONG_SIGNAL_SCORE:
        signal = (
            "STRONG BUY" if direction == "BUY"
            else "STRONG SELL"
        )

    elif score >= SIGNAL_SCORE:
        signal = (
            "BUY" if direction == "BUY"
            else "SELL"
        )

    elif score >= WAIT_SCORE:
        signal = "WAIT"

    else:
        signal = "AVOID"

    # ------------------------------------------------------
    # 1m TIMING
    # ------------------------------------------------------

    timing = (
        _entry_timing(df1, direction)
        if direction != "NONE"
        else {
            "ready": False,
            "reason": "No clear direction"
        }
    )

    volume_confirmed = volume_ratio >= MIN_VOLUME_RATIO

    entry_ready = bool(
        signal in (
            "STRONG BUY",
            "BUY",
            "STRONG SELL",
            "SELL"
        )
        and trend_aligned
        and timing["ready"]
        and volume_confirmed
        and not (
            direction == "BUY" and near_resistance
        )
        and not (
            direction == "SELL" and near_support
        )
    )

    return {
        "signal": signal,
        "direction": direction,
        "score": int(score),

        "entry_ready": entry_ready,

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
            bullish_breakout if direction == "BUY"
            else bearish_breakout if direction == "SELL"
            else False
        ),

        "candle_confirmation": bool(
            candle["bullish"] if direction == "BUY"
            else candle["bearish"] if direction == "SELL"
            else False
        ),

        "entry_timing": timing,
        "reasons": reasons,

        "data_timeframes": ["1m", "5m", "15m"],

        "note": (
            "Analytical signal only. No order is placed. "
            "Risk validation is required before considering "
            "any trade."
        )
    }
