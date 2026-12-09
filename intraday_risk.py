
"""
INTRADAY RISK V1.5

Risk management module.

- 0.5% maximum risk per trade
- 3 maximum open positions
- 1.5% maximum daily loss
- Minimum 2:1 risk/reward
- ATR-based stop loss
- Breakeven at +1R
- ATR trailing stop
- Missing session baseline blocks risk approval
- No order execution
"""

import math


# ==========================================================
# RISK CONFIGURATION
# ==========================================================

RISK_PER_TRADE = 0.005
MAX_OPEN_POSITIONS = 3
MAX_DAILY_LOSS = 0.015

MIN_RISK_REWARD = 2.0
MAX_RISK_REWARD = 10.0

ATR_STOP_MULTIPLIER = 1.5
ATR_TRAILING_MULTIPLIER = 1.5

BREAKEVEN_TRIGGER_R = 1.0

STRUCTURE_BUFFER_ATR = 0.10

EPSILON = 1e-9


# ==========================================================
# VALIDATION HELPERS
# ==========================================================

def _number(value):
    try:
        if isinstance(value, bool):
            return None

        result = float(value)

        if not math.isfinite(result):
            return None

        return result

    except (TypeError, ValueError, OverflowError):
        return None


def _positive(value):
    result = _number(value)

    if result is None or result <= 0:
        return None

    return result


def _valid_direction(direction):
    return (
        isinstance(direction, str)
        and direction.upper() in ("BUY", "SELL")
    )


def _valid_position_count(value):
    if isinstance(value, bool):
        return None

    try:
        count = int(value)

        if count < 0 or count != value:
            return None

        return count

    except (TypeError, ValueError, OverflowError):
        return None


def _valid_risk_fraction(value):
    result = _positive(value)

    if result is None or result > RISK_PER_TRADE:
        return None

    return result


def _round_price(value):
    return round(float(value), 4)


# ==========================================================
# POSITION SIZING
# ==========================================================

def calculate_position_size(
    account_equity,
    entry_price,
    stop_price,
    risk_fraction=RISK_PER_TRADE,
    direction=None,
):
    """
    Calculate position size using fixed fractional risk.

    BUY:
        Stop must be below entry.

    SELL:
        Stop must be above entry.

    Returns whole shares only.
    Does not submit orders.
    """

    equity = _positive(account_equity)
    entry = _positive(entry_price)
    stop = _positive(stop_price)
    risk_pct = _valid_risk_fraction(risk_fraction)

    if any(
        value is None
        for value in (equity, entry, stop, risk_pct)
    ):
        return {
            "valid": False,
            "shares": 0,
            "reason": "Invalid equity, price, stop or risk fraction",
        }

    if direction is not None:
        if not _valid_direction(direction):
            return {
                "valid": False,
                "shares": 0,
                "reason": "Invalid trade direction",
            }

        direction = direction.upper()

    else:
        direction = (
            "BUY"
            if stop < entry
            else "SELL"
        )

    if direction == "BUY" and stop >= entry:
        return {
            "valid": False,
            "shares": 0,
            "reason": "BUY stop must be below entry",
        }

    if direction == "SELL" and stop <= entry:
        return {
            "valid": False,
            "shares": 0,
            "reason": "SELL stop must be above entry",
        }

    risk_per_share = abs(entry - stop)

    if risk_per_share <= EPSILON:
        return {
            "valid": False,
            "shares": 0,
            "reason": "Risk per share is zero",
        }

    risk_amount = equity * risk_pct

    shares = math.floor(
        risk_amount / risk_per_share
    )

    if shares <= 0:
        return {
            "valid": False,
            "shares": 0,
            "reason": "Position size is below one share",
        }

    actual_risk = shares * risk_per_share

    position_notional = shares * entry

    actual_risk_fraction = (
        actual_risk / equity
    )

    if actual_risk > risk_amount + EPSILON:
        return {
            "valid": False,
            "shares": 0,
            "reason": "Calculated risk exceeds allowed risk",
        }

    return {
        "valid": True,
        "shares": int(shares),

        "risk_amount": round(risk_amount, 4),
        "actual_risk": round(actual_risk, 4),

        "risk_fraction": round(
            actual_risk_fraction,
            6,
        ),

        "risk_per_share": round(
            risk_per_share,
            4,
        ),

        "position_notional": round(
            position_notional,
            4,
        ),

        "direction": direction,

        "reason": "Position size calculated",
    }


# ==========================================================
# STOP LOSS AND TARGET CALCULATION
# ==========================================================

def calculate_trade_levels(
    direction,
    entry_price,
    atr,
    support=None,
    resistance=None,
    risk_reward=MIN_RISK_REWARD,
    target_candidates=None,
    dynamic_target=False,
    volume_ratio=None,
    trend_aligned=False,
    breakout=False,
    rsi=None,
):
    """
    Calculate ATR stop and reward target.

    Structural levels may tighten the ATR stop.
    They must never reverse the stop direction.

    Fixed mode preserves the legacy risk_reward argument.

    Dynamic mode selects the nearest confirmed overhead resistance
    that leaves at least 2R after a front-run buffer. If no usable
    resistance exists, it projects a variable ATR/R target from
    trend, relative volume, breakout and RSI context.
    Published prices are validated after four-decimal rounding.
    """

    if not _valid_direction(direction):
        return {
            "valid": False,
            "reason": "Invalid direction",
        }

    direction = direction.upper()

    entry = _positive(entry_price)
    atr_value = _positive(atr)
    rr = _positive(risk_reward)

    if any(
        value is None
        for value in (entry, atr_value, rr)
    ):
        return {
            "valid": False,
            "reason": "Invalid entry, ATR or risk/reward",
        }

    if rr < MIN_RISK_REWARD:
        return {
            "valid": False,
            "reason": "Risk/reward below minimum 2:1",
        }

    if rr > MAX_RISK_REWARD:
        return {
            "valid": False,
            "reason": "Risk/reward exceeds maximum allowed",
        }

    support_value = _positive(support)
    resistance_value = _positive(resistance)

    atr_distance = (
        atr_value * ATR_STOP_MULTIPLIER
    )

    if direction == "BUY":
        stop = entry - atr_distance

        if (
            support_value is not None
            and support_value < entry
        ):
            structural_stop = (
                support_value
                - atr_value * STRUCTURE_BUFFER_ATR
            )

            if (
                structural_stop > stop
                and structural_stop < entry
            ):
                stop = structural_stop

        if stop <= 0 or stop >= entry:
            return {
                "valid": False,
                "reason": "Invalid BUY stop level",
            }

    else:
        stop = entry + atr_distance

        if (
            resistance_value is not None
            and resistance_value > entry
        ):
            structural_stop = (
                resistance_value
                + atr_value * STRUCTURE_BUFFER_ATR
            )

            if (
                structural_stop < stop
                and structural_stop > entry
            ):
                stop = structural_stop

        if stop <= entry:
            return {
                "valid": False,
                "reason": "Invalid SELL stop level",
            }

    # Validate the levels that will actually be published. Rounding
    # stop/target independently to nearest can turn an exact 2R setup
    # into less than 2R. All checks below use the published prices.
    rounded_entry = _round_price(entry)
    rounded_stop = _round_price(stop)

    if direction == "BUY" and (
        rounded_stop <= 0 or rounded_stop >= rounded_entry
    ):
        return {
            "valid": False,
            "reason": "Rounded BUY stop level is invalid",
        }

    if direction == "SELL" and rounded_stop <= rounded_entry:
        return {
            "valid": False,
            "reason": "Rounded SELL stop level is invalid",
        }

    risk_per_share = abs(rounded_entry - rounded_stop)
    if risk_per_share <= EPSILON:
        return {
            "valid": False,
            "reason": "Rounded risk per share is zero",
        }

    target_method = "FIXED_RISK_REWARD"
    target_resistance = None
    effective_rr = rr

    if dynamic_target:
        candidates = []
        if isinstance(target_candidates, (list, tuple, set)):
            for candidate in target_candidates:
                candidate_value = _positive(candidate)
                if candidate_value is None:
                    continue
                if direction == "BUY" and candidate_value > rounded_entry + EPSILON:
                    candidates.append(candidate_value)
                elif direction == "SELL" and candidate_value < rounded_entry - EPSILON:
                    candidates.append(candidate_value)

        candidates = sorted(set(candidates), reverse=(direction == "SELL"))
        nearest_resistance = candidates[0] if candidates else None

        minimum_reward = risk_per_share * MIN_RISK_REWARD
        maximum_reward = risk_per_share * MAX_RISK_REWARD

        if nearest_resistance is not None:
            # Front-run the resistance instead of placing the target
            # exactly on a level where supply may appear.
            resistance_buffer = max(
                atr_value * 0.05,
                rounded_entry * 0.0005,
            )
            structural_target = (
                nearest_resistance - resistance_buffer
                if direction == "BUY"
                else nearest_resistance + resistance_buffer
            )
            structural_reward = (
                structural_target - rounded_entry
                if direction == "BUY"
                else rounded_entry - structural_target
            )

            if structural_reward + EPSILON < minimum_reward:
                return {
                    "valid": False,
                    "reason": (
                        "Nearest structural target level is inside the minimum "
                        "2:1 reward/risk distance"
                    ),
                    "target_method": (
                        "NEAREST_15M_SWING_RESISTANCE"
                        if direction == "BUY"
                        else "NEAREST_15M_SWING_SUPPORT"
                    ),
                    "nearest_resistance": _round_price(nearest_resistance),
                    "minimum_target": _round_price(
                        rounded_entry + minimum_reward
                        if direction == "BUY"
                        else rounded_entry - minimum_reward
                    ),
                }

            if structural_reward <= maximum_reward + EPSILON:
                raw_target = structural_target
                effective_rr = structural_reward / risk_per_share
                target_method = (
                    "NEAREST_15M_SWING_RESISTANCE"
                    if direction == "BUY"
                    else "NEAREST_15M_SWING_SUPPORT"
                )
                target_resistance = nearest_resistance
            else:
                nearest_resistance = None

        if target_method == "FIXED_RISK_REWARD":
            # The fallback is intentionally variable, not a fixed
            # percentage. Stronger confirmation earns a wider projection.
            momentum_rr = MIN_RISK_REWARD

            if trend_aligned is True:
                momentum_rr += 0.50

            volume_value = _number(volume_ratio)
            if volume_value is not None:
                if volume_value >= 1.50:
                    momentum_rr += 0.50
                elif volume_value >= 1.20:
                    momentum_rr += 0.25

            if breakout is True:
                momentum_rr += 0.50

            rsi_value = _number(rsi)
            if rsi_value is not None and 55.0 <= rsi_value <= 68.0:
                momentum_rr += 0.25

            effective_rr = min(4.0, momentum_rr)
            raw_target = (
                rounded_entry + risk_per_share * effective_rr
                if direction == "BUY"
                else rounded_entry - risk_per_share * effective_rr
            )
            target_method = "ATR_MOMENTUM_PROJECTION"
    else:
        raw_target = (
            rounded_entry + risk_per_share * rr
            if direction == "BUY"
            else rounded_entry - risk_per_share * rr
        )

    # Four-decimal precision: round away from entry so the published
    # target cannot fall below the calculated reward/risk requirement.
    price_scale = 10000
    if direction == "BUY":
        target = math.ceil(raw_target * price_scale - 1e-9) / price_scale
    else:
        target = math.floor(raw_target * price_scale + 1e-9) / price_scale

    if target <= 0:
        return {
            "valid": False,
            "reason": "Calculated target is invalid",
        }

    reward_per_share = abs(target - rounded_entry)
    calculated_rr = reward_per_share / risk_per_share

    # If outward rounding crosses the configured maximum, move one
    # tick toward entry; still enforce the minimum below.
    if calculated_rr > MAX_RISK_REWARD + EPSILON:
        if direction == "BUY":
            target = math.floor(raw_target * price_scale + 1e-9) / price_scale
        else:
            target = math.ceil(raw_target * price_scale - 1e-9) / price_scale
        reward_per_share = abs(target - rounded_entry)
        calculated_rr = reward_per_share / risk_per_share

    if (
        reward_per_share + EPSILON
        < risk_per_share * MIN_RISK_REWARD
    ):
        return {
            "valid": False,
            "reason": "Calculated reward/risk is insufficient",
        }

    if (
        reward_per_share - EPSILON
        > risk_per_share * MAX_RISK_REWARD
    ):
        return {
            "valid": False,
            "reason": "Calculated reward/risk exceeds maximum",
        }

    return {
        "valid": True,

        "direction": direction,

        "entry": rounded_entry,

        "stop_loss": rounded_stop,

        "target": _round_price(target),

        "risk_per_share": round(
            risk_per_share,
            4,
        ),

        "reward_per_share": round(
            reward_per_share,
            4,
        ),

        "risk_reward": round(
            calculated_rr,
            4,
        ),

        "target_method": target_method,
        "target_resistance": (
            _round_price(target_resistance)
            if target_resistance is not None
            else None
        ),

        "atr": round(
            atr_value,
            4,
        ),

        "reason": "Trade levels calculated",
    }


# ==========================================================
# DAILY LOSS PROTECTION
# ==========================================================

def check_daily_loss_guard(
    session_start_equity,
    current_daily_pnl,
):
    """
    Block new entries when daily loss reaches 1.5%
    of session-start equity.

    Missing or invalid data blocks trading.
    """

    equity = _positive(
        session_start_equity
    )

    pnl = _number(
        current_daily_pnl
    )

    if equity is None:
        return {
            "blocked": True,
            "reason": "Session-start equity is unavailable",
            "session_start_equity": None,
            "daily_loss_limit": None,
            "current_daily_pnl": pnl,
            "daily_loss_fraction": None,
        }

    if pnl is None:
        return {
            "blocked": True,
            "reason": "Current daily P/L is unavailable",
            "session_start_equity": equity,
            "daily_loss_limit": round(
                equity * MAX_DAILY_LOSS,
                4,
            ),
            "current_daily_pnl": None,
            "daily_loss_fraction": None,
        }

    daily_loss_limit = (
        equity * MAX_DAILY_LOSS
    )

    daily_loss_fraction = (
        max(0.0, -pnl) / equity
    )

    blocked = (
        pnl <= -daily_loss_limit
    )

    return {
        "blocked": bool(blocked),

        "reason": (
            "Daily loss limit reached"
            if blocked
            else "Daily loss guard passed"
        ),

        "session_start_equity": round(
            equity,
            4,
        ),

        "daily_loss_limit": round(
            daily_loss_limit,
            4,
        ),

        "current_daily_pnl": round(
            pnl,
            4,
        ),

        "daily_loss_fraction": round(
            daily_loss_fraction,
            6,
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
    session_start_equity=None,
):
    """
    Final risk validation before a trade candidate
    can be considered execution-ready.

    A valid session-start baseline is mandatory.
    Missing baseline always blocks approval.

    This function does not submit orders.
    """

    reasons = []

    direction = (
        signal.upper()
        if isinstance(signal, str)
        else None
    )

    equity = _positive(account_equity)
    entry = _positive(entry_price)
    stop = _positive(stop_price)
    target = _positive(target_price)

    position_count = _valid_position_count(
        open_positions
    )

    if not _valid_direction(direction):
        reasons.append("Invalid trade direction")

    if equity is None:
        reasons.append("Invalid account equity")

    if entry is None:
        reasons.append("Invalid entry price")

    if stop is None:
        reasons.append("Invalid stop price")

    if target is None:
        reasons.append("Invalid target price")

    if position_count is None:
        reasons.append("Invalid open position count")

    if (
        direction == "BUY"
        and entry is not None
        and stop is not None
        and stop >= entry
    ):
        reasons.append(
            "BUY stop must be below entry"
        )

    if (
        direction == "SELL"
        and entry is not None
        and stop is not None
        and stop <= entry
    ):
        reasons.append(
            "SELL stop must be above entry"
        )

    if (
        direction == "BUY"
        and entry is not None
        and target is not None
        and target <= entry
    ):
        reasons.append(
            "BUY target must be above entry"
        )

    if (
        direction == "SELL"
        and entry is not None
        and target is not None
        and target >= entry
    ):
        reasons.append(
            "SELL target must be below entry"
        )

    risk_reward = None

    if all(
        value is not None
        for value in (entry, stop, target)
    ):
        risk = abs(entry - stop)
        reward = abs(target - entry)

        if risk <= EPSILON:
            reasons.append("Invalid zero trade risk")

        else:
            risk_reward = reward / risk

            # Tolerate only floating-point representation noise. This
            # is many orders smaller than one published price tick and
            # does not relax the actual 2:1 threshold.
            if risk_reward + EPSILON < MIN_RISK_REWARD:
                reasons.append(
                    "Risk/reward below minimum 2:1"
                )

            if risk_reward - EPSILON > MAX_RISK_REWARD:
                reasons.append(
                    "Risk/reward exceeds maximum allowed"
                )

    if (
        position_count is not None
        and position_count >= MAX_OPEN_POSITIONS
    ):
        reasons.append(
            "Maximum open positions reached"
        )

    # ------------------------------------------------------
    # DAILY LOSS GUARD
    # ------------------------------------------------------

    # IMPORTANT:
    # Never replace missing session baseline
    # with current account equity.
    #
    # Missing baseline must block approval.

    daily_guard = check_daily_loss_guard(
        session_start_equity=session_start_equity,
        current_daily_pnl=daily_pnl,
    )

    if daily_guard["blocked"]:
        reasons.append(
            daily_guard["reason"]
        )

    # ------------------------------------------------------
    # PER-TRADE RISK CHECK
    # ------------------------------------------------------

    risk_amount = None
    risk_fraction = None

    if (
        equity is not None
        and entry is not None
        and stop is not None
        and abs(entry - stop) > EPSILON
    ):
        risk_amount = (
            equity * RISK_PER_TRADE
        )

        risk_fraction = RISK_PER_TRADE

    approved = len(reasons) == 0

    return {
        "approved": bool(approved),

        "reasons": reasons,

        "risk_reward": (
            round(risk_reward, 4)
            if risk_reward is not None
            else None
        ),

        "max_open_positions": MAX_OPEN_POSITIONS,

        "risk_per_trade": RISK_PER_TRADE,

        "max_daily_loss": MAX_DAILY_LOSS,

        "daily_loss_guard": daily_guard,

        "risk_amount": (
            round(risk_amount, 4)
            if risk_amount is not None
            else None
        ),

        "risk_fraction": risk_fraction,
    }


# ==========================================================
# BREAKEVEN MANAGEMENT
# ==========================================================

def should_move_to_breakeven(
    direction,
    entry_price,
    current_price,
    stop_price,
):
    """
    Move stop to entry after price reaches +1R.
    """

    if not _valid_direction(direction):
        return False

    direction = direction.upper()

    entry = _positive(entry_price)
    current = _positive(current_price)
    stop = _positive(stop_price)

    if any(
        value is None
        for value in (entry, current, stop)
    ):
        return False

    if direction == "BUY":
        risk = entry - stop

        if risk <= 0:
            return False

        return (
            current >= entry + risk * BREAKEVEN_TRIGGER_R
            and stop < entry
        )

    risk = stop - entry

    if risk <= 0:
        return False

    return (
        current <= entry - risk * BREAKEVEN_TRIGGER_R
        and stop > entry
    )


def move_stop_to_breakeven(
    direction,
    entry_price,
    stop_price,
):
    """
    Move stop to entry only if this reduces risk.
    """

    if not _valid_direction(direction):
        return None

    direction = direction.upper()

    entry = _positive(entry_price)
    stop = _positive(stop_price)

    if entry is None or stop is None:
        return None

    if direction == "BUY":
        if stop >= entry:
            return _round_price(stop)

        return _round_price(entry)

    if stop <= entry:
        return _round_price(stop)

    return _round_price(entry)


# ==========================================================
# STOP TRIGGER
# ==========================================================

def is_stop_triggered(
    direction,
    current_price,
    stop_price,
):
    if not _valid_direction(direction):
        return False

    direction = direction.upper()

    current = _positive(current_price)
    stop = _positive(stop_price)

    if current is None or stop is None:
        return False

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
    entry_price,
):
    """
    Calculate a trailing stop.

    The stop may tighten but must never widen risk.

    BUY:
        New stop cannot be lower than previous stop.

    SELL:
        New stop cannot be higher than previous stop.
    """

    if not _valid_direction(direction):
        return None

    direction = direction.upper()

    current = _positive(current_price)
    atr_value = _positive(atr)
    previous = _positive(previous_stop)
    entry = _positive(entry_price)

    if any(
        value is None
        for value in (
            current,
            atr_value,
            previous,
            entry,
        )
    ):
        return None

    distance = (
        atr_value * ATR_TRAILING_MULTIPLIER
    )

    if direction == "BUY":
        candidate = current - distance

        if previous >= entry:
            candidate = max(
                candidate,
                entry,
            )

        new_stop = max(
            previous,
            candidate,
        )

        if new_stop >= current:
            return _round_price(previous)

    else:
        candidate = current + distance

        if previous <= entry:
            candidate = min(
                candidate,
                entry,
            )

        new_stop = min(
            previous,
            candidate,
        )

        if new_stop <= current:
            return _round_price(previous)

    return _round_price(new_stop)


# ==========================================================
# MARKET CLOSE PROTECTION
# ==========================================================

def should_close_before_market_close(
    current_minutes,
    market_close_minutes=16 * 60,
    minutes_before_close=10,
):
    """
    Return True when the current time reaches
    the configured pre-close window.

    The caller must provide NY local minutes.
    """

    current = _number(current_minutes)
    market_close = _number(
        market_close_minutes
    )
    buffer_minutes = _number(
        minutes_before_close
    )

    if any(
        value is None
        for value in (
            current,
            market_close,
            buffer_minutes,
        )
    ):
        return False

    if buffer_minutes < 0:
        return False

    if current < 0 or current >= 24 * 60:
        return False

    if market_close <= 0 or market_close > 24 * 60:
        return False

    return (
        current >= market_close - buffer_minutes
    )
