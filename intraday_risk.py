"""
INTRADAY RISK V1.3

Position sizing, stop loss, targets,
breakeven, trailing stop and daily protection.

No orders are submitted.
"""

import math


# ==========================================================
# CONFIGURATION
# ==========================================================

RISK_PER_TRADE = 0.005
MAX_OPEN_POSITIONS = 3
MAX_DAILY_LOSS = 0.015
MIN_RISK_REWARD = 2.0

ATR_STOP_MULTIPLIER = 1.5
ATR_TRAILING_MULTIPLIER = 1.5

BREAKEVEN_TRIGGER_R = 1.0


# ==========================================================
# VALIDATION HELPERS
# ==========================================================

def _number(value):
    try:
        if isinstance(value, bool):
            return False

        return math.isfinite(float(value))

    except (TypeError, ValueError, OverflowError):
        return False


def _positive(value):
    return _number(value) and float(value) > 0


def _valid_direction(direction):
    return direction in ("BUY", "SELL")


def _valid_position_count(value):
    if not _number(value):
        return False

    number = float(value)

    return number >= 0 and number.is_integer()


def _valid_risk_fraction(value):
    if not _number(value):
        return False

    number = float(value)

    return 0 < number <= RISK_PER_TRADE


# ==========================================================
# POSITION SIZE
# ==========================================================

def calculate_position_size(
    account_equity,
    entry_price,
    stop_price,
    risk_fraction=RISK_PER_TRADE,
    direction=None
):
    """
    Calculate whole-share position size.

    BUY:
        Stop must be below entry.

    SELL:
        Stop must be above entry.

    If direction is omitted, it is inferred from stop location.

    The result is a sizing calculation only.
    It does not submit an order.
    """

    if not _positive(account_equity):
        raise ValueError("Invalid account equity")

    if not _positive(entry_price):
        raise ValueError("Invalid entry price")

    if not _positive(stop_price):
        raise ValueError("Invalid stop price")

    if not _valid_risk_fraction(risk_fraction):
        raise ValueError(
            "Risk fraction must be greater than zero "
            "and no greater than 0.5%"
        )

    equity = float(account_equity)
    entry = float(entry_price)
    stop = float(stop_price)
    risk_fraction = float(risk_fraction)

    if direction is None:
        if stop < entry:
            direction = "BUY"
        elif stop > entry:
            direction = "SELL"
        else:
            raise ValueError("Entry and stop cannot be equal")

    if not _valid_direction(direction):
        raise ValueError("Direction must be BUY or SELL")

    if direction == "BUY" and stop >= entry:
        raise ValueError(
            "BUY stop must be below entry"
        )

    if direction == "SELL" and stop <= entry:
        raise ValueError(
            "SELL stop must be above entry"
        )

    distance = abs(entry - stop)

    if not math.isfinite(distance) or distance <= 0:
        raise ValueError("Invalid stop distance")

    risk_amount = equity * risk_fraction

    if not _positive(risk_amount):
        raise ValueError("Invalid risk amount")

    shares = math.floor(
        risk_amount / distance
    )

    if shares < 0:
        raise ValueError("Invalid calculated share quantity")

    actual_risk = shares * distance
    position_notional = shares * entry

    # Defensive check: actual whole-share risk must not
    # exceed the configured risk amount.
    if actual_risk > risk_amount + 0.000001:
        raise ValueError(
            "Calculated position exceeds risk limit"
        )

    return {
        "shares": int(shares),
        "risk_amount": round(risk_amount, 2),
        "actual_risk": round(actual_risk, 2),
        "risk_fraction": risk_fraction,
        "risk_per_share": round(distance, 4),
        "position_notional": round(position_notional, 2),
        "direction": direction,
    }


# ==========================================================
# TRADE LEVELS
# ==========================================================

def calculate_trade_levels(
    direction,
    entry_price,
    atr,
    support=None,
    resistance=None,
    risk_reward=MIN_RISK_REWARD
):
    """
    ATR-based initial stop with an optional structural stop.

    The structural stop may tighten the ATR stop,
    but it cannot invalidate the trade direction.

    Target is calculated from the final stop distance.
    """

    if not _valid_direction(direction):
        raise ValueError("Direction must be BUY or SELL")

    if not _positive(entry_price):
        raise ValueError("Invalid entry price")

    if not _positive(atr):
        raise ValueError("Invalid ATR")

    if not _number(risk_reward):
        raise ValueError("Invalid risk/reward ratio")

    entry = float(entry_price)
    atr = float(atr)
    risk_reward = float(risk_reward)

    if risk_reward < MIN_RISK_REWARD:
        raise ValueError(
            "Risk/reward must be at least 2:1"
        )

    if risk_reward > 10:
        raise ValueError(
            "Risk/reward exceeds the permitted calculation range"
        )

    risk_distance = atr * ATR_STOP_MULTIPLIER

    if not _positive(risk_distance):
        raise ValueError("Invalid ATR stop distance")

    if direction == "BUY":
        stop = entry - risk_distance

        if _positive(support):
            support_value = float(support)

            structural_stop = (
                support_value - atr * 0.15
            )

            # Only use a structural stop that tightens
            # the ATR stop while remaining below entry.
            if entry > structural_stop > stop:
                stop = structural_stop

        if not (0 < stop < entry):
            raise ValueError("Invalid BUY stop")

        risk = entry - stop
        target = entry + risk * risk_reward

    else:
        stop = entry + risk_distance

        if _positive(resistance):
            resistance_value = float(resistance)

            structural_stop = (
                resistance_value + atr * 0.15
            )

            # Only use a structural stop that tightens
            # the ATR stop while remaining above entry.
            if entry < structural_stop < stop:
                stop = structural_stop

        if not stop > entry:
            raise ValueError("Invalid SELL stop")

        risk = stop - entry
        target = entry - risk * risk_reward

        if target <= 0:
            raise ValueError("Invalid SELL target")

    reward = abs(target - entry)

    if not _positive(risk) or not _positive(reward):
        raise ValueError("Invalid trade risk or reward")

    actual_rr = reward / risk

    if not math.isfinite(actual_rr):
        raise ValueError("Invalid risk/reward calculation")

    if actual_rr < MIN_RISK_REWARD:
        raise ValueError(
            "Risk/reward below minimum 2:1"
        )

    return {
        "direction": direction,
        "entry": round(entry, 4),
        "stop_loss": round(stop, 4),
        "target": round(target, 4),
        "risk_per_share": round(risk, 4),
        "reward_per_share": round(reward, 4),
        "risk_reward": round(actual_rr, 2),
        "atr": round(atr, 4),
    }


# ==========================================================
# DAILY LOSS GUARD
# ==========================================================

def check_daily_loss_guard(
    session_start_equity,
    current_daily_pnl
):
    """
    session_start_equity:
        Actual equity recorded at the beginning of the session.

    current_daily_pnl:
        Realized + unrealized P/L for the current session.

    Missing or invalid values block new entries.
    """

    if not _positive(session_start_equity):
        return {
            "blocked": True,
            "reason": "Invalid session starting equity",
            "session_start_equity": None,
            "daily_loss_limit": None,
            "current_daily_pnl": None,
        }

    if not _number(current_daily_pnl):
        return {
            "blocked": True,
            "reason": "Invalid or missing daily P/L",
            "session_start_equity": round(
                float(session_start_equity), 2
            ),
            "daily_loss_limit": round(
                float(session_start_equity) * MAX_DAILY_LOSS,
                2
            ),
            "current_daily_pnl": None,
        }

    starting_equity = float(session_start_equity)
    pnl = float(current_daily_pnl)

    limit = starting_equity * MAX_DAILY_LOSS

    if not _positive(limit):
        return {
            "blocked": True,
            "reason": "Invalid daily loss limit",
            "session_start_equity": round(starting_equity, 2),
            "daily_loss_limit": None,
            "current_daily_pnl": round(pnl, 2),
        }

    blocked = pnl <= -limit

    return {
        "blocked": bool(blocked),
        "session_start_equity": round(starting_equity, 2),
        "daily_loss_limit": round(limit, 2),
        "current_daily_pnl": round(pnl, 2),
        "daily_loss_fraction": MAX_DAILY_LOSS,
        "reason": (
            "Daily loss limit reached"
            if blocked
            else "Daily loss limit not reached"
        ),
    }


# ==========================================================
# TRADE VALIDATION
# ==========================================================

def validate_trade(
    signal,
    account_equity,
    open_positions,
    daily_pnl,
    entry_price,
    stop_price,
    target_price,
    session_start_equity=None
):
    """
    Validate a proposed trade.

    session_start_equity is mandatory.
    It must never be replaced by current account equity.

    This function validates analytical risk conditions only.
    """

    reasons = []

    # Direction.
    if not _valid_direction(signal):
        reasons.append("Invalid trade direction")

    # Current account equity.
    if not _positive(account_equity):
        reasons.append("Invalid account equity")

    # Open positions.
    if not _valid_position_count(open_positions):
        reasons.append("Invalid open position count")
        position_count = MAX_OPEN_POSITIONS
    else:
        position_count = int(float(open_positions))

    if position_count >= MAX_OPEN_POSITIONS:
        reasons.append(
            "Maximum open positions reached"
        )

    # Session starting equity.
    if not _positive(session_start_equity):
        reasons.append(
            "Missing or invalid session starting equity"
        )

    # Daily P/L.
    if not _number(daily_pnl):
        reasons.append("Invalid or missing daily P/L")

    daily_guard = check_daily_loss_guard(
        session_start_equity=session_start_equity,
        current_daily_pnl=daily_pnl
    )

    if daily_guard["blocked"]:
        if daily_guard["reason"] not in reasons:
            reasons.append(daily_guard["reason"])

    # Price validation.
    if not _positive(entry_price):
        reasons.append("Invalid entry price")

    if not _positive(stop_price):
        reasons.append("Invalid stop price")

    if not _positive(target_price):
        reasons.append("Invalid target price")

    rr = None

    if (
        _valid_direction(signal)
        and _positive(entry_price)
        and _positive(stop_price)
        and _positive(target_price)
    ):
        entry = float(entry_price)
        stop = float(stop_price)
        target = float(target_price)

        if signal == "BUY":
            valid_structure = (
                stop < entry < target
            )

            if valid_structure:
                rr = (
                    (target - entry)
                    / (entry - stop)
                )

        else:
            valid_structure = (
                target < entry < stop
            )

            if valid_structure:
                rr = (
                    (entry - target)
                    / (stop - entry)
                )

        if not valid_structure:
            reasons.append(
                "Invalid entry/stop/target structure"
            )

        elif not math.isfinite(rr):
            reasons.append(
                "Invalid risk/reward calculation"
            )

        elif rr < MIN_RISK_REWARD:
            reasons.append(
                "Risk/reward below 2:1"
            )

    return {
        "approved": len(reasons) == 0,
        "reasons": reasons,
        "risk_reward": (
            round(rr, 2)
            if rr is not None and math.isfinite(rr)
            else None
        ),
        "max_open_positions": MAX_OPEN_POSITIONS,
        "risk_per_trade": RISK_PER_TRADE,
        "max_daily_loss": MAX_DAILY_LOSS,
        "daily_loss_guard": daily_guard,
    }


# ==========================================================
# BREAKEVEN
# ==========================================================

def should_move_to_breakeven(
    direction,
    entry_price,
    current_price,
    stop_price
):
    if not _valid_direction(direction):
        return False

    if not all(
        _positive(value)
        for value in (
            entry_price,
            current_price,
            stop_price,
        )
    ):
        return False

    entry = float(entry_price)
    current = float(current_price)
    stop = float(stop_price)

    if direction == "BUY":
        risk = entry - stop

        if risk <= 0:
            return False

        return current >= (
            entry + risk * BREAKEVEN_TRIGGER_R
        )

    risk = stop - entry

    if risk <= 0:
        return False

    return current <= (
        entry - risk * BREAKEVEN_TRIGGER_R
    )


def move_stop_to_breakeven(
    direction,
    entry_price,
    stop_price
):
    if not _valid_direction(direction):
        raise ValueError("Invalid direction")

    if (
        not _positive(entry_price)
        or not _positive(stop_price)
    ):
        raise ValueError("Invalid price")

    entry = float(entry_price)
    stop = float(stop_price)

    if direction == "BUY":
        if stop >= entry:
            return round(stop, 4)

        return round(max(stop, entry), 4)

    if stop <= entry:
        return round(stop, 4)

    return round(min(stop, entry), 4)


# ==========================================================
# STOP TRIGGER CHECK
# ==========================================================

def is_stop_triggered(
    direction,
    current_price,
    stop_price
):
    """
    Detect whether price has reached or crossed the stop.

    This reports an exit condition only.
    It does not submit an order or guarantee execution price.
    """

    if not _valid_direction(direction):
        return False

    if (
        not _positive(current_price)
        or not _positive(stop_price)
    ):
        return False

    current = float(current_price)
    stop = float(stop_price)

    if direction == "BUY":
        return current <= stop

    return current >= stop


# ==========================================================
# ATR TRAILING STOP
# ==========================================================

def calculate_trailing_stop(
    direction,
    current_price,
    atr,
    previous_stop,
    entry_price
):
    """
    Only tightens the stop.

    Never moves the stop in the direction of greater risk.

    If the existing stop has already been crossed,
    use is_stop_triggered() to detect the exit condition.
    """

    if not _valid_direction(direction):
        raise ValueError("Invalid direction")

    if not all(
        _positive(value)
        for value in (
            current_price,
            atr,
            previous_stop,
            entry_price,
        )
    ):
        raise ValueError(
            "Invalid trailing stop inputs"
        )

    current = float(current_price)
    atr = float(atr)
    previous = float(previous_stop)
    entry = float(entry_price)

    if direction == "BUY":
        if previous >= current:
            return round(previous, 4)

        candidate = current - (
            atr * ATR_TRAILING_MULTIPLIER
        )

        # A trailing stop must never loosen.
        return round(
            max(previous, candidate),
            4
        )

    if previous <= current:
        return round(previous, 4)

    candidate = current + (
        atr * ATR_TRAILING_MULTIPLIER
    )

    return round(
        min(previous, candidate),
        4
    )


# ==========================================================
# SESSION EXIT
# ==========================================================

def should_close_before_market_close(
    current_minutes,
    market_close_minutes=16 * 60,
    minutes_before_close=10
):
    """
    Returns True when the current time has reached
    the configured pre-close window.

    Uses actual market close minutes supplied by Engine,
    including early-close sessions.
    """

    if not all(
        _number(value)
        for value in (
            current_minutes,
            market_close_minutes,
            minutes_before_close,
        )
    ):
        return False

    current = float(current_minutes)
    close = float(market_close_minutes)
    buffer = float(minutes_before_close)

    if not current.is_integer():
        return False

    if not close.is_integer():
        return False

    if not buffer.is_integer():
        return False

    current = int(current)
    close = int(close)
    buffer = int(buffer)

    if not (0 <= current < 24 * 60):
        return False

    if not (0 < close <= 24 * 60):
        return False

    if buffer < 0:
        return False

    return current >= close - buffer
