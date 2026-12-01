
"""
INTRADAY RISK V1.2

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
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _positive(value):
    return _number(value) and float(value) > 0


def _valid_direction(direction):
    return direction in ("BUY", "SELL")


def _valid_position_count(value):
    if isinstance(value, bool):
        return False

    if not _number(value):
        return False

    number = float(value)

    return number >= 0 and number.is_integer()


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
        stop must be below entry.

    SELL:
        stop must be above entry.

    If direction is omitted, it is inferred from stop location.
    """

    if not _positive(account_equity):
        raise ValueError("Invalid account equity")

    if not _positive(entry_price):
        raise ValueError("Invalid entry price")

    if not _positive(stop_price):
        raise ValueError("Invalid stop price")

    if not _number(risk_fraction):
        raise ValueError("Invalid risk fraction")

    risk_fraction = float(risk_fraction)

    if not (0 < risk_fraction <= RISK_PER_TRADE):
        raise ValueError(
            "Risk fraction exceeds configured per-trade limit"
        )

    entry = float(entry_price)
    stop = float(stop_price)
    equity = float(account_equity)

    if direction is None:
        direction = "BUY" if stop < entry else "SELL"

    if not _valid_direction(direction):
        raise ValueError("Invalid direction")

    if direction == "BUY" and stop >= entry:
        raise ValueError("BUY stop must be below entry")

    if direction == "SELL" and stop <= entry:
        raise ValueError("SELL stop must be above entry")

    distance = abs(entry - stop)

    if distance <= 0:
        raise ValueError("Invalid stop distance")

    risk_amount = equity * risk_fraction

    shares = math.floor(risk_amount / distance)

    actual_risk = shares * distance

    return {
        "shares": int(shares),
        "risk_amount": round(risk_amount, 2),
        "actual_risk": round(actual_risk, 2),
        "risk_fraction": risk_fraction,
        "risk_per_share": round(distance, 4),
        "position_notional": round(shares * entry, 2),
        "direction": direction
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
    ATR-based initial stop with an optional tighter
    structural stop.

    Target is calculated from actual stop distance.
    """

    if not _valid_direction(direction):
        raise ValueError("Direction must be BUY or SELL")

    if not _positive(entry_price):
        raise ValueError("Invalid entry price")

    if not _positive(atr):
        raise ValueError("Invalid ATR")

    if not _number(risk_reward):
        raise ValueError("Invalid risk/reward ratio")

    risk_reward = float(risk_reward)

    if risk_reward < MIN_RISK_REWARD:
        raise ValueError("Risk/reward must be at least 2:1")

    entry = float(entry_price)
    atr = float(atr)

    risk_distance = atr * ATR_STOP_MULTIPLIER

    if direction == "BUY":
        stop = entry - risk_distance

        if _positive(support):
            structural_stop = (
                float(support) - atr * 0.15
            )

            if entry > structural_stop > stop:
                stop = structural_stop

        if stop <= 0 or stop >= entry:
            raise ValueError("Invalid BUY stop")

        risk = entry - stop
        target = entry + risk * risk_reward

    else:
        stop = entry + risk_distance

        if _positive(resistance):
            structural_stop = (
                float(resistance) + atr * 0.15
            )

            if entry < structural_stop < stop:
                stop = structural_stop

        if stop <= entry:
            raise ValueError("Invalid SELL stop")

        risk = stop - entry
        target = entry - risk * risk_reward

        if target <= 0:
            raise ValueError("Invalid SELL target")

    reward = abs(target - entry)
    actual_rr = reward / risk

    if actual_rr < MIN_RISK_REWARD:
        raise ValueError("Risk/reward below minimum")

    return {
        "direction": direction,
        "entry": round(entry, 4),
        "stop_loss": round(stop, 4),
        "target": round(target, 4),
        "risk_per_share": round(risk, 4),
        "reward_per_share": round(reward, 4),
        "risk_reward": round(actual_rr, 2),
        "atr": round(atr, 4)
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
        Equity recorded at the beginning of the session.

    current_daily_pnl:
        Realized + unrealized P/L for the current session.

    Missing or invalid values block new entries.
    """

    if not _positive(session_start_equity):
        return {
            "blocked": True,
            "reason": "Invalid session starting equity"
        }

    if not _number(current_daily_pnl):
        return {
            "blocked": True,
            "reason": "Invalid daily P/L"
        }

    starting_equity = float(session_start_equity)
    pnl = float(current_daily_pnl)

    limit = starting_equity * MAX_DAILY_LOSS

    blocked = pnl <= -limit

    return {
        "blocked": bool(blocked),
        "session_start_equity": round(starting_equity, 2),
        "daily_loss_limit": round(limit, 2),
        "current_daily_pnl": round(pnl, 2),
        "reason": (
            "Daily loss limit reached"
            if blocked else
            "Daily loss limit not reached"
        )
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
    It must not be replaced by current account equity.
    """

    reasons = []

    if not _valid_direction(signal):
        reasons.append("Invalid trade direction")

    if not _positive(account_equity):
        reasons.append("Invalid account equity")

    if not _valid_position_count(open_positions):
        reasons.append("Invalid open position count")
        position_count = MAX_OPEN_POSITIONS
    else:
        position_count = int(open_positions)

    if position_count >= MAX_OPEN_POSITIONS:
        reasons.append("Maximum open positions reached")

    if not _positive(session_start_equity):
        reasons.append("Missing or invalid session starting equity")

    if not _number(daily_pnl):
        reasons.append("Invalid daily P/L")

    daily_guard = check_daily_loss_guard(
        session_start_equity=session_start_equity,
        current_daily_pnl=daily_pnl
    )

    if daily_guard["blocked"]:
        reasons.append(daily_guard["reason"])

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
            valid_structure = stop < entry < target

            if valid_structure:
                rr = (target - entry) / (entry - stop)

        else:
            valid_structure = target < entry < stop

            if valid_structure:
                rr = (entry - target) / (stop - entry)

        if not valid_structure:
            reasons.append(
                "Invalid entry/stop/target structure"
            )

        elif rr < MIN_RISK_REWARD:
            reasons.append("Risk/reward below 2:1")

    return {
        "approved": len(reasons) == 0,
        "reasons": reasons,
        "risk_reward": (
            round(rr, 2) if rr is not None else None
        ),
        "max_open_positions": MAX_OPEN_POSITIONS,
        "risk_per_trade": RISK_PER_TRADE,
        "max_daily_loss": MAX_DAILY_LOSS,
        "daily_loss_guard": daily_guard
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
            stop_price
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

    if not _positive(entry_price) or not _positive(stop_price):
        raise ValueError("Invalid price")

    entry = float(entry_price)
    stop = float(stop_price)

    if direction == "BUY":
        return round(max(stop, entry), 4)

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

    This reports an exit condition; it does not submit
    an order or guarantee the execution price.
    """

    if not _valid_direction(direction):
        return False

    if not _positive(current_price) or not _positive(stop_price):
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
            entry_price
        )
    ):
        raise ValueError("Invalid trailing stop inputs")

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

        return round(max(previous, candidate), 4)

    if previous <= current:
        return round(previous, 4)

    candidate = current + (
        atr * ATR_TRAILING_MULTIPLIER
    )

    return round(min(previous, candidate), 4)


# ==========================================================
# SESSION EXIT
# ==========================================================

def should_close_before_market_close(
    current_minutes,
    market_close_minutes=16 * 60,
    minutes_before_close=10
):
    if not all(
        _number(value)
        for value in (
            current_minutes,
            market_close_minutes,
            minutes_before_close
        )
    ):
        return False

    current = float(current_minutes)
    close = float(market_close_minutes)
    buffer = float(minutes_before_close)

    if not current.is_integer() or not close.is_integer():
        return False

    if not buffer.is_integer():
        return False

    current = int(current)
    close = int(close)
    buffer = int(buffer)

    if not (0 <= current <= 24 * 60):
        return False

    if not (0 <= close <= 24 * 60):
        return False

    if buffer < 0:
        return False

    return current >= close - buffer
