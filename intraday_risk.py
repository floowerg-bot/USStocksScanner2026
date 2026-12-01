
"""
INTRADAY RISK V1
Position sizing, stop loss, targets and account protection.

This module does not submit or execute orders.
"""

import math


# ==========================================================
# RISK CONFIGURATION
# ==========================================================

RISK_PER_TRADE = 0.005       # 0.5%
MAX_OPEN_POSITIONS = 3
MAX_DAILY_LOSS = 0.015       # 1.5%
MIN_RISK_REWARD = 2.0

ATR_STOP_MULTIPLIER = 1.5
ATR_TRAILING_MULTIPLIER = 1.5

BREAKEVEN_TRIGGER_R = 1.0


# ==========================================================
# VALIDATION
# ==========================================================

def _valid_positive(value):
    try:
        value = float(value)
        return math.isfinite(value) and value > 0
    except (TypeError, ValueError):
        return False


# ==========================================================
# POSITION SIZE
# ==========================================================

def calculate_position_size(
    account_equity,
    entry_price,
    stop_price,
    risk_fraction=RISK_PER_TRADE
):
    """
    Calculate maximum shares based on account risk.

    Returns:
        shares
        risk_amount
        actual_risk
    """

    if not _valid_positive(account_equity):
        raise ValueError("Invalid account equity")

    if not _valid_positive(entry_price):
        raise ValueError("Invalid entry price")

    if not _valid_positive(stop_price):
        raise ValueError("Invalid stop price")

    if not 0 < risk_fraction <= 0.02:
        raise ValueError("Invalid risk fraction")

    account_equity = float(account_equity)
    entry_price = float(entry_price)
    stop_price = float(stop_price)

    distance = abs(entry_price - stop_price)

    if distance <= 0:
        raise ValueError("Entry and stop cannot be equal")

    risk_amount = account_equity * risk_fraction

    shares = math.floor(risk_amount / distance)

    actual_risk = shares * distance

    return {
        "shares": shares,
        "risk_amount": round(risk_amount, 2),
        "actual_risk": round(actual_risk, 2),
        "risk_fraction": risk_fraction
    }


# ==========================================================
# STOP LOSS AND TARGET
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
    Calculate ATR-based stop and target.

    BUY:
        Stop below entry.
        Target above entry.

    SELL:
        Stop above entry.
        Target below entry.
    """

    if direction not in ("BUY", "SELL"):
        raise ValueError("Direction must be BUY or SELL")

    if not _valid_positive(entry_price):
        raise ValueError("Invalid entry price")

    if not _valid_positive(atr):
        raise ValueError("Invalid ATR")

    if not _valid_positive(risk_reward):
        raise ValueError("Invalid risk/reward ratio")

    entry_price = float(entry_price)
    atr = float(atr)

    risk_distance = atr * ATR_STOP_MULTIPLIER

    if direction == "BUY":
        stop_price = entry_price - risk_distance

        if _valid_positive(support):
            support_stop = float(support) - (atr * 0.15)

            if entry_price > support_stop > stop_price:
                stop_price = support_stop

        if stop_price <= 0:
            raise ValueError("Calculated stop price is invalid")

        actual_risk = entry_price - stop_price
        target_price = entry_price + (
            actual_risk * float(risk_reward)
        )

    else:
        stop_price = entry_price + risk_distance

        if _valid_positive(resistance):
            resistance_stop = float(resistance) + (atr * 0.15)

            if entry_price < resistance_stop < stop_price:
                stop_price = resistance_stop

        actual_risk = stop_price - entry_price
        target_price = entry_price - (
            actual_risk * float(risk_reward)
        )

        if target_price <= 0:
            raise ValueError("Calculated target price is invalid")

    return {
        "direction": direction,
        "entry": round(entry_price, 4),
        "stop_loss": round(stop_price, 4),
        "target": round(target_price, 4),
        "risk_per_share": round(actual_risk, 4),
        "reward_per_share": round(
            abs(target_price - entry_price), 4
        ),
        "risk_reward": float(risk_reward),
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
    """
    Validate whether a proposed trade passes risk rules.

    daily_pnl must be the realized + unrealized P/L
    for the current trading session.
    """

    reasons = []

    if signal not in ("BUY", "SELL"):
        reasons.append("No valid BUY or SELL signal")

    if not _valid_positive(account_equity):
        reasons.append("Invalid account equity")

    if not _valid_positive(entry_price):
        reasons.append("Invalid entry price")

    if not _valid_positive(stop_price):
        reasons.append("Invalid stop price")

    if not _valid_positive(target_price):
        reasons.append("Invalid target price")

    try:
        open_positions = int(open_positions)
    except (TypeError, ValueError):
        open_positions = MAX_OPEN_POSITIONS

    if open_positions >= MAX_OPEN_POSITIONS:
        reasons.append("Maximum open positions reached")

    if _valid_positive(account_equity):
        daily_loss_limit = (
            float(account_equity) * MAX_DAILY_LOSS
        )

        if float(daily_pnl) <= -daily_loss_limit:
            reasons.append("Daily loss limit reached")

    if (
        _valid_positive(entry_price)
        and _valid_positive(stop_price)
        and _valid_positive(target_price)
        and signal in ("BUY", "SELL")
    ):
        entry = float(entry_price)
        stop = float(stop_price)
        target = float(target_price)

        if signal == "BUY":
            if not stop < entry < target:
                reasons.append("Invalid BUY price structure")
            else:
                rr = (target - entry) / (entry - stop)

        else:
            if not target < entry < stop:
                reasons.append("Invalid SELL price structure")
            else:
                rr = (entry - target) / (stop - entry)

        if "rr" in locals() and rr < MIN_RISK_REWARD:
            reasons.append("Risk/reward below 2:1")

    return {
        "approved": len(reasons) == 0,
        "reasons": reasons,
        "max_open_positions": MAX_OPEN_POSITIONS,
        "risk_per_trade": RISK_PER_TRADE,
        "max_daily_loss": MAX_DAILY_LOSS
    }


# ==========================================================
# BREAKEVEN MANAGEMENT
# ==========================================================

def should_move_to_breakeven(
    direction,
    entry_price,
    current_price,
    stop_price
):
    """
    Move stop to entry after price reaches +1R.
    """

    if direction not in ("BUY", "SELL"):
        return False

    if not all(
        _valid_positive(x)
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

        return current >= entry + (
            risk * BREAKEVEN_TRIGGER_R
        )

    risk = stop - entry

    if risk <= 0:
        return False

    return current <= entry - (
        risk * BREAKEVEN_TRIGGER_R
    )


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
    Calculate a protective ATR trailing stop.

    The stop is never moved in a direction that increases risk.
    """

    if direction not in ("BUY", "SELL"):
        raise ValueError("Invalid direction")

    if not all(
        _valid_positive(x)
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

        # Never move the stop down.
        # After breakeven, never move it below entry.
        new_stop = max(previous, candidate)

        if previous >= entry:
            new_stop = max(new_stop, entry)

    else:
        candidate = current + distance

        # Never move the stop up.
        new_stop = min(previous, candidate)

        if previous <= entry:
            new_stop = min(new_stop, entry)

    return round(new_stop, 4)


# ==========================================================
# DAILY LOSS GUARD
# ==========================================================

def check_daily_loss_guard(
    session_start_equity,
    current_daily_pnl
):
    """
    Stop new entries after daily loss reaches 1.5%.

    Existing positions must still be managed.
    """

    if not _valid_positive(session_start_equity):
        return {
            "blocked": True,
            "reason": "Invalid session starting equity"
        }

    limit = (
        float(session_start_equity) * MAX_DAILY_LOSS
    )

    blocked = float(current_daily_pnl) <= -limit

    return {
        "blocked": blocked,
        "daily_loss_limit": round(limit, 2),
        "current_daily_pnl": round(
            float(current_daily_pnl), 2
        ),
        "reason": (
            "Daily loss limit reached"
            if blocked else
            "Daily loss limit not reached"
        )
    }


# ==========================================================
# SESSION EXIT
# ==========================================================

def should_close_before_market_close(
    current_minutes,
    market_close_minutes=16 * 60,
    minutes_before_close=10
):
    """
    Returns True when the regular trading session
    is within the configured closing window.

    Times must be supplied in New York local minutes.
    """

    try:
        current_minutes = int(current_minutes)
        market_close_minutes = int(market_close_minutes)
        minutes_before_close = int(minutes_before_close)
    except (TypeError, ValueError):
        return False

    return (
        current_minutes >= (
            market_close_minutes - minutes_before_close
        )
    )
