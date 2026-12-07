"""Fail-closed eligibility checks for Intraday Telegram recommendation images."""

from __future__ import annotations


BUY_SIGNALS = {"BUY", "STRONG BUY", "STRONG_BUY"}
REQUIRED_TIMEFRAMES = {"1Min", "5Min", "15Min"}


def is_ready_buy_image_candidate(item):
    """Return True only when every technical, data, and risk gate explicitly passes.

    Missing or contradictory fields fail closed. This is presentation gating only;
    it does not create, upgrade, or alter a trading signal.
    """
    if not isinstance(item, dict):
        return False

    signal = str(item.get("signal") or "").strip().upper()
    if signal not in BUY_SIGNALS:
        return False

    if item.get("direction") != "BUY":
        return False
    if item.get("entry_ready") is not True:
        return False
    if item.get("execution_candidate") is not True:
        return False
    if "execution_ready" in item and item.get("execution_ready") is not True:
        return False

    risk_check = item.get("risk_check")
    if not isinstance(risk_check, dict) or risk_check.get("approved") is not True:
        return False

    if item.get("trade_levels_execution_approved") is not True:
        return False
    levels = item.get("trade_levels")
    if not isinstance(levels, dict) or levels.get("valid") is not True:
        return False

    if item.get("execution_mode") != "READ_ONLY":
        return False
    if item.get("order_submitted") is not False:
        return False

    if item.get("risk_inputs_available") is not True:
        return False
    if item.get("daily_pnl_verified") is not True:
        return False
    if item.get("session_equity_available") is not True:
        return False

    daily_guard = item.get("daily_loss_guard")
    if not isinstance(daily_guard, dict) or daily_guard.get("blocked") is not False:
        return False

    asset = item.get("asset_eligibility")
    if not isinstance(asset, dict) or asset.get("valid") is not True:
        return False

    position_size = item.get("position_size")
    if not isinstance(position_size, dict):
        return False
    shares = position_size.get("shares")
    if isinstance(shares, bool):
        return False
    try:
        if int(shares) <= 0 or float(shares) != int(shares):
            return False
    except (TypeError, ValueError, OverflowError):
        return False

    quality = item.get("data_quality")
    if not isinstance(quality, dict) or not REQUIRED_TIMEFRAMES.issubset(quality):
        return False
    for timeframe in REQUIRED_TIMEFRAMES:
        details = quality.get(timeframe)
        if not isinstance(details, dict) or details.get("valid") is not True:
            return False

    return True
