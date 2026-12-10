"""Swing trade planning from confirmed daily price structure.

Only completed OHLCV bars are accepted. A plan is returned only when a
confirmed overhead resistance, structural invalidation stop, and >=2R
reward/risk are all present. No percentage-based fallback targets/stops.
"""
import math

import pandas as pd


MIN_RR = 2.0
MIN_STOP_RISK_PCT = 0.0075
MAX_STOP_RISK_PCT = 0.06
MAX_EMA_EXTENSION = 0.08
MIN_RESISTANCE_CLEARANCE = 0.020


def _finite(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _confirmed_pivots(values, start, end, kind):
    """Return pivot values confirmed by two bars on both sides."""
    result = []
    for i in range(max(start, 2), min(end, len(values) - 2)):
        window = values[i - 2:i + 3]
        center = values[i]
        if kind == "high" and center >= max(window[:2]) and center > max(window[3:]):
            result.append(float(center))
        elif kind == "low" and center <= min(window[:2]) and center < min(window[3:]):
            result.append(float(center))
    return result


def build_trade_plan(frame, entry_price=None):
    """Return metrics and a structural trade plan, or a fail-closed reason."""
    required = {"High", "Low", "Close", "Volume"}
    if frame is None or len(frame) < 65 or not required.issubset(frame.columns):
        return {"entry_allowed": False, "plan_reason": "INSUFFICIENT_DATA"}

    data = frame.dropna(subset=list(required)).copy()
    if len(data) < 65:
        return {"entry_allowed": False, "plan_reason": "INSUFFICIENT_DATA"}

    high = pd.to_numeric(data["High"], errors="coerce")
    low = pd.to_numeric(data["Low"], errors="coerce")
    close = pd.to_numeric(data["Close"], errors="coerce")
    volume = pd.to_numeric(data["Volume"], errors="coerce")
    if not all(series.map(_finite).all() for series in (high, low, close, volume)):
        return {"entry_allowed": False, "plan_reason": "INVALID_OHLCV"}

    price = float(entry_price) if entry_price is not None else float(close.iloc[-1])
    if not _finite(price) or price <= 0:
        return {"entry_allowed": False, "plan_reason": "INVALID_PRICE"}

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi = (100 - 100 / (1 + rs)).fillna(100)
    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    macd_signal = macd.ewm(span=9, adjust=False).mean()

    previous_close = float(close.iloc[-2])
    e20 = float(ema20.iloc[-1])
    e50 = float(ema50.iloc[-1])
    rsi_value = float(rsi.iloc[-1])
    macd_value = float(macd.iloc[-1])
    signal_value = float(macd_signal.iloc[-1])

    true_range = pd.concat(
        [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
        axis=1,
    ).max(axis=1)
    atr = float(true_range.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean().iloc[-1])
    if not _finite(atr) or atr <= 0:
        return {"entry_allowed": False, "plan_reason": "INVALID_ATR"}

    average_volume = float(volume.iloc[-21:-1].mean())
    volume_ratio = float(volume.iloc[-1] / average_volume) if average_volume > 0 else 0.0

    start = max(2, len(data) - 92)
    pivot_highs = _confirmed_pivots(high.tolist(), start, len(data) - 2, "high")
    pivot_lows = _confirmed_pivots(low.tolist(), start, len(data) - 2, "low")

    overhead = [value for value in pivot_highs if value > price * 1.002]
    for lookback in (20, 50, 90):
        # Exclude the signal bar itself: its high is not a confirmed overhead
        # resistance for a close-based entry or the next session's breakout.
        window = high.iloc[max(0, len(high) - lookback - 1):-1]
        if window.empty:
            continue
        rolling_resistance = float(window.max())
        if rolling_resistance > price * 1.002:
            overhead.append(rolling_resistance)
    overhead = sorted(set(overhead))

    supports = [value for value in pivot_lows if value < price * 0.998]
    for lookback in (10, 20, 50, 90):
        rolling_support = float(low.iloc[-lookback:].min())
        if rolling_support < price * 0.998:
            supports.append(rolling_support)

    resistance = overhead[0] if overhead else None
    support = max(supports) if supports else None
    if resistance is None:
        return {
            "entry_allowed": False, "plan_reason": "NO_CONFIRMED_RESISTANCE",
            "price": price, "ema20": e20, "ema50": e50, "rsi": rsi_value,
            "macd": macd_value, "macd_signal": signal_value,
            "volume_ratio": volume_ratio, "atr": atr, "support": support,
            "resistance": None, "target_price": None, "stop_price": None,
            "risk_reward": 0.0,
        }
    if support is None or support >= price:
        return {
            "entry_allowed": False, "plan_reason": "NO_STRUCTURAL_SUPPORT",
            "price": price, "ema20": e20, "ema50": e50, "rsi": rsi_value,
            "macd": macd_value, "macd_signal": signal_value,
            "volume_ratio": volume_ratio, "atr": atr, "support": support,
            "resistance": resistance, "target_price": None, "stop_price": None,
            "risk_reward": 0.0,
        }

    support_stop = support - 0.25 * atr
    atr_stop = price - 1.50 * atr
    stop = max(support_stop, atr_stop)
    stop_method = "SUPPORT" if support_stop >= atr_stop else "ATR_1_5"
    target = resistance - 0.15 * atr
    risk = price - stop
    reward = target - price
    risk_pct = risk / price if price > 0 else float("inf")
    rr = reward / risk if risk > 0 else 0.0
    clearance = (resistance - price) / price
    ema_extension = (price - e20) / e20 if e20 > 0 else float("inf")

    trend = price > e50 and e20 > e50 and float(ema20.iloc[-1]) > float(ema20.iloc[-4])
    momentum = macd_value > signal_value and 45 <= rsi_value <= 72
    breakout_level = float(high.iloc[-21:-1].max())
    completed_close = float(close.iloc[-1])
    breakout = (
        completed_close > breakout_level * 1.002
        and price > breakout_level * 1.002
        and volume_ratio >= 1.20
    )
    pullback = (
        trend and -0.02 <= ema_extension <= 0.06
        and float(low.iloc[-1]) <= e20 * 1.03
        and price >= previous_close * 0.995
        and volume_ratio >= 0.60
        and clearance >= MIN_RESISTANCE_CLEARANCE
    )
    setup = "BREAKOUT" if breakout else "PULLBACK" if pullback else None

    checks = {
        "trend": trend,
        "momentum": momentum,
        "volume": volume_ratio >= (1.20 if breakout else 0.60),
        "confirmed_setup": setup is not None,
        "not_extended": ema_extension <= MAX_EMA_EXTENSION,
        "resistance_clearance": clearance >= MIN_RESISTANCE_CLEARANCE,
        "structural_stop": stop > 0 and stop < price,
        "target_above_entry": target > price,
        "risk_within_limit": MIN_STOP_RISK_PCT <= risk_pct <= MAX_STOP_RISK_PCT,
        "minimum_reward_risk": rr >= MIN_RR,
    }
    entry_allowed = all(checks.values())

    score = (
        (25 if trend else 0)
        + (20 if momentum else 0)
        + (15 if volume_ratio >= 1.20 else 10 if volume_ratio >= 0.60 else 0)
        + (15 if setup else 0)
        + (10 if clearance >= 0.05 else 5 if clearance >= MIN_RESISTANCE_CLEARANCE else 0)
        + (15 if rr >= 2.5 else 10 if rr >= MIN_RR else 0)
    )
    reason = "QUALIFIED" if entry_allowed else next(
        (name.upper() for name, passed in checks.items() if not passed),
        "NOT_QUALIFIED",
    )
    return {
        "price": price, "ema20": e20, "ema50": e50, "rsi": rsi_value,
        "macd": macd_value, "macd_signal": signal_value,
        "volume_ratio": volume_ratio, "atr": atr,
        "support": support, "resistance": resistance,
        "entry_price": price, "target_price": round(target, 4) if target > price else None,
        "stop_price": round(stop, 4) if 0 < stop < price else None,
        "risk_reward": round(rr, 3) if _finite(rr) else 0.0,
        "risk_pct": round(risk_pct * 100, 3) if _finite(risk_pct) else None,
        "target_pct": round((target / price - 1) * 100, 3) if target > price else None,
        "stop_pct": round((price - stop) / price * 100, 3) if 0 < stop < price else None,
        "distance_to_resistance": clearance,
        "distance_from_ema20": ema_extension,
        "trend_up": trend, "macd_bullish": macd_value > signal_value,
        "near_resistance": clearance < MIN_RESISTANCE_CLEARANCE,
        "extended": ema_extension > MAX_EMA_EXTENSION,
        "setup_type": setup, "stop_method": stop_method,
        "checks": checks, "score": int(score),
        "entry_allowed": entry_allowed, "plan_reason": reason,
    }


def validate_trade_plan(entry, target, stop, minimum_rr=MIN_RR):
    try:
        entry, target, stop = float(entry), float(target), float(stop)
        if not all(math.isfinite(x) and x > 0 for x in (entry, target, stop)):
            return False
        risk = entry - stop
        reward = target - entry
        risk_pct = risk / entry
        return (
            reward > 0
            and MIN_STOP_RISK_PCT <= risk_pct <= MAX_STOP_RISK_PCT
            and reward / risk >= minimum_rr
        )
    except (TypeError, ValueError, ZeroDivisionError):
        return False
