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
