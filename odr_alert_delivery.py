"""Fail-closed Telegram delivery policy for ODR alerts."""
import math


def odr_user_alert_signal(obs):
    """Return BUY/STRONG BUY only for fully confirmed, risk-valid ODR setups."""
    if not isinstance(obs, dict) or str(obs.get("status") or "").upper() != "CONFIRMED":
        return None
    required = ("higher_low", "vwap_reclaimed", "breakout", "momentum_up")
    if any(obs.get(key) is not True for key in required):
        return None
    try:
        entry = float(obs.get("entry_price"))
        target = float(obs.get("target_price"))
        stop = float(obs.get("stop_loss"))
        rr = float(obs.get("risk_reward"))
        score = float(obs.get("score"))
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(x) for x in (entry, target, stop, rr, score)):
        return None
    if not (0 < stop < entry < target) or rr < 2.0:
        return None
    if score >= 90 and obs.get("trend_bullish_5m") is True and obs.get("ifvg_reclaimed") is True:
        return "STRONG BUY"
    return "BUY"
