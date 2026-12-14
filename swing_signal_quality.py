"""Conservative quality gates for Swing V10 entries.

These pure functions are deliberately independent of the bot and database so
that price-action and quote-freshness rules can be regression-tested.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def price_action_confirmation(close, high, low):
    """Require a higher short-term base and a close above the prior 5-day high."""
    if min(len(close), len(high), len(low)) < 7:
        return {
            "confirmed": False,
            "higher_low": False,
            "breakout": False,
            "prior_swing_high": None,
            "recent_base_low": None,
            "prior_base_low": None,
        }

    closes = [float(value) for value in close]
    highs = [float(value) for value in high]
    lows = [float(value) for value in low]

    prior_swing_high = max(highs[-6:-1])
    prior_base_low = min(lows[-6:-3])
    recent_base_low = min(lows[-3:-1])
    higher_low = recent_base_low > prior_base_low
    breakout = closes[-1] > prior_swing_high

    return {
        "confirmed": bool(higher_low and breakout),
        "higher_low": bool(higher_low),
        "breakout": bool(breakout),
        "prior_swing_high": prior_swing_high,
        "recent_base_low": recent_base_low,
        "prior_base_low": prior_base_low,
    }


def validate_entry_quote(reference_price, quote_price, quote_timestamp, now=None,
                         max_gap_pct=0.015, max_age_minutes=10):
    """Fail closed unless a same-session, fresh quote is within the gap limit."""
    now = now or datetime.now(NY)
    if now.tzinfo is None:
        return False, "NAIVE_CLOCK", None

    try:
        reference = float(reference_price)
        quote = float(quote_price)
        timestamp = quote_timestamp
        if not isinstance(timestamp, datetime):
            timestamp = timestamp.to_pydatetime()
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=NY)
        timestamp = timestamp.astimezone(NY)
    except (TypeError, ValueError, AttributeError, OverflowError):
        return False, "INVALID_QUOTE", None

    now_ny = now.astimezone(NY)
    if reference <= 0 or quote <= 0:
        return False, "INVALID_PRICE", None
    if now_ny.weekday() >= 5 or not (9 * 60 + 30 <= now_ny.hour * 60 + now_ny.minute < 16 * 60):
        return False, "OUTSIDE_REGULAR_SESSION", None
    if timestamp.date() != now_ny.date():
        return False, "QUOTE_NOT_FROM_TODAY", None
    quote_minute = timestamp.hour * 60 + timestamp.minute
    if not (9 * 60 + 30 <= quote_minute < 16 * 60):
        return False, "QUOTE_OUTSIDE_REGULAR_SESSION", None
    age = now_ny - timestamp
    if age < timedelta(seconds=-60) or age > timedelta(minutes=max_age_minutes):
        return False, "STALE_QUOTE", None

    gap_pct = abs(quote - reference) / reference
    if gap_pct > max_gap_pct:
        return False, "OPENING_GAP_TOO_LARGE", gap_pct

    return True, "OK", gap_pct



def reject_sharp_selloff_rebound(close, selloff_pct=0.06, rebound_pct=0.03):
    """Reject a one-session bounce immediately after a sharp prior-session selloff."""
    if len(close) < 3:
        return {
            "blocked": False,
            "prior_day_return": None,
            "rebound_return": None,
            "reason": "INSUFFICIENT_HISTORY",
        }

    values = [float(value) for value in close[-3:]]
    if min(values) <= 0:
        return {
            "blocked": False,
            "prior_day_return": None,
            "rebound_return": None,
            "reason": "INVALID_PRICE",
        }

    prior_day_return = (values[-2] - values[-3]) / values[-3]
    rebound_return = (values[-1] - values[-2]) / values[-2]
    blocked = prior_day_return <= -abs(selloff_pct) and rebound_return >= abs(rebound_pct)

    return {
        "blocked": bool(blocked),
        "prior_day_return": prior_day_return,
        "rebound_return": rebound_return,
        "reason": "SHARP_SELLOFF_ONE_DAY_REBOUND" if blocked else "OK",
    }


def location_score(price, resistance, distance_ema):
    """Award location points only for a confirmed resistance breakout, not empty room below it."""
    try:
        price = float(price)
        resistance = float(resistance)
        distance_ema = float(distance_ema)
    except (TypeError, ValueError):
        return 0
    return 15 if price > resistance and distance_ema <= 0.08 else 0


def recommendation_card_levels(record, fallback_price):
    """Return Telegram entry/target/stop from the persisted virtual position."""
    fallback = float(fallback_price or 0)
    entry = float(record.get("entry_price") or record.get("entry") or fallback)
    target = float(record.get("target_price") or record.get("target") or entry * 1.10)
    stop = float(record.get("stop_price") or record.get("stop") or entry * 0.95)
    return {"entry_price": entry, "target_price": target, "stop_price": stop}



def standard_entry_allowed(score, trend, bullish, rsi, volume_ratio,
                           near_resistance, extended, rebound_blocked,
                           price_action):
    """Fail closed unless standard Swing momentum and price-action gates agree."""
    try:
        score = float(score)
        rsi = float(rsi)
        volume_ratio = float(volume_ratio)
    except (TypeError, ValueError, OverflowError):
        return False
    return bool(
        score >= 75
        and trend is True
        and bullish is True
        and 50 <= rsi <= 68
        and volume_ratio >= 0.80
        and near_resistance is False
        and extended is False
        and rebound_blocked is False
        and isinstance(price_action, dict)
        and price_action.get("confirmed") is True
    )
