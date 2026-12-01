
"""
INTRADAY RISK V1.1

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
# VALIDATION
# ==========================================================

def _number(value):
    try:
        value = float(value)
        return math.isfinite(value)
    except (TypeError, ValueError):
        return False


def _positive(value):
    return _number(value) and float(value) > 0


# ==========================================================
# POSITION SIZE
# ==========================================================

def calculate_position_size(
    account_equity,
    entry_price,
    stop_price,
    risk_fraction=RISK_PER_TRADE
):
    if not _positive(account_equity):
        raise ValueError("Invalid account equity")

    if not _positive(entry_price):
        raise ValueError("Invalid entry price")

    if not _positive(stop_price):
        raise ValueError("Invalid stop price")

    if not _number(risk_fraction) or not (
        0 < float(risk_fraction) <= 0.02
    ):
        raise ValueError("Invalid risk fraction")

    equity = float(account_equity)
    entry = float(entry_price)
    stop = float(stop_price)

    distance = abs(entry - stop)

    if distance <= 0:
        raise ValueError("Entry and stop cannot be equal")

    risk_amount = equity * float(risk_fraction)

    shares = math.floor(risk_amount / distance)

    actual_risk = shares * distance

    return {
        "shares": shares,
        "risk_amount": round(risk_amount, 2),
        "actual_risk": round(actual_risk, 2),
        "risk_fraction": float(risk_fraction),
        "risk_per_share": round(distance, 4)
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
    if direction not in ("BUY", "SELL"):
        raise ValueError("Direction must be BUY or SELL")

    if not _positive(entry_price):
        raise ValueError("Invalid entry price")

    if not _positive(atr):
        raise ValueError("Invalid ATR")

    if not _positive(risk_reward):
        raise ValueError("Invalid risk/reward ratio")

    entry = float(entry_price)
    atr = float(atr)
    risk_reward = float(risk_reward)

    risk_distance = atr * ATR_STOP_MULTIPLIER

    if direction == "BUY":
        stop = entry - risk_distance

        if _positive(support):
            structural_stop = float(support) - atr * 0.15

            # Use a tighter valid structural stop only.
            if entry > structural_stop > stop:
                stop = structural_stop

        if stop <= 0 or stop >= entry:
            raise ValueError("Invalid BUY stop")

        risk = entry - stop
        target = entry + risk * risk_reward

    else:
        stop = entry + risk_distance

        if _positive(resistance):
            structural_stop = float(resistance) + atr * 0.15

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
# TRADE VALIDATION
# ==========================================================

def validate_trade(
    signal,
    account_equity,
    open_positions,
    daily_pnl,
    entry_price,
    stop_price,
    target_price
):
    reasons = []

    if signal not in ("BUY", "SELL"):
        reasons.append("Invalid trade direction")

    if not _positive(account_equity):
        reasons.append("Invalid account equity")

    if not _positive(entry_price):
        reasons.append("Invalid entry price")

    if not _positive(stop_price):
        reasons.append("Invalid stop price")

    if not _positive(target_price):
        reasons.append("Invalid target price")

    try:
        open_positions = int(open_positions)
        if open_positions < 0:
            raise ValueError
    except (TypeError, ValueError):
        open_positions = MAX_OPEN_POSITIONS
        reasons.append("Invalid open position count")

    if open_positions >= MAX_OPEN_POSITIONS:
        reasons.append("Maximum open positions reached")

    if not _number(daily_pnl):
        reasons.append("Invalid daily P/L")

    elif _positive(account_equity):
        loss_limit = float(account_equity) * MAX_DAILY_LOSS

        if float(daily_pnl) <= -loss_limit:
            reasons.append("Daily loss limit reached")

    rr = None

    if (
        signal in ("BUY", "SELL")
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
            reasons.append("Invalid entry/stop/target structure")

        elif rr < MIN_RISK_REWARD:
            reasons.append("Risk/reward below 2:1")

    return {
        "approved": len(reasons) == 0,
        "reasons": reasons,
        "risk_reward": round(rr, 2) if rr is not None else None,
        "max_open_positions": MAX_OPEN_POSITIONS,
        "risk_per_trade": RISK_PER_TRADE,
        "max_daily_loss": MAX_DAILY_LOSS
    }


# ==========================================================
# DAILY LOSS GUARD
# ==========================================================

def check_daily_loss_guard(
    session_start_equity,
    current_daily_pnl
):
    """
    session_start_equity must be the account equity
    recorded at the beginning of the current session.

    current_daily_pnl should include realized and
    unrealized P/L for this session.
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
# BREAKEVEN
# ==========================================================

def should_move_to_breakeven(
    direction,
    entry_price,
    current_price,
    stop_price
):
    if direction not in ("BUY", "SELL"):
        return False

    if not all(
        _positive(x)
        for x in (entry_price, current_price, stop_price)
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


def move_stop_to_breakeven(direction, entry_price, stop_price):
    if direction not in ("BUY", "SELL"):
        raise ValueError("Invalid direction")

    if not _positive(entry_price) or not _positive(stop_price):
        raise ValueError("Invalid price")

    entry = float(entry_price)
    stop = float(stop_price)

    if direction == "BUY":
        return round(max(stop, entry), 4)

    return round(min(stop, entry), 4)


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
    if direction not in ("BUY", "SELL"):
        raise ValueError("Invalid direction")

    if not all(
        _positive(x)
        for x in (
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

    distance = atr * ATR_TRAILING_MULTIPLIER

    if direction == "BUY":
        candidate = current - distance
        new_stop = max(previous, candidate)

    else:
        candidate = current + distance
        new_stop = min(previous, candidate)

    return round(new_stop, 4)


# ==========================================================
# SESSION EXIT
# ==========================================================

def should_close_before_market_close(
    current_minutes,
    market_close_minutes=16 * 60,
    minutes_before_close=10
):
    try:
        current = int(current_minutes)
        close = int(market_close_minutes)
        buffer = int(minutes_before_close)
    except (TypeError, ValueError):
        return False

    if not (0 <= current <= 24 * 60):
        return False

    if not (0 <= close <= 24 * 60):
        return False

    if buffer < 0:
        return False

    return current >= close - buffer
