"""Fail-closed Telegram delivery policy for ODR alerts."""
import math

# Full-universe SIP validation is negative; keep user-facing ODR alerts fail-closed.
ODR_USER_ALERTS_ENABLED = False


def odr_report_visible_rows(rows):
    """Keep WATCH/PRE-BUY and every non-confirmed state out of user-facing reports."""
    allowed = {"CONFIRMED", "TARGET_HIT", "STOP_HIT", "EXPIRED"}
    visible = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").strip().upper()
        if status not in allowed:
            continue
        if any(row.get(key) is None for key in ("entry_price", "target_price", "stop_loss")):
            continue
        visible.append(row)
    return visible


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


def process_odr_alert_delivery(
    alert, session_date, *, format_message, send_message,
    claim_delivery, finish_delivery, record_sent, logger,
):
    """Run one fail-closed ODR alert delivery with correlated stage telemetry."""
    from datetime import date as _date
    symbol = str(alert.get("symbol") or "").strip().upper()
    signal_at = alert.get("signal_at") or alert.get("observed_at") or "unknown"
    session = session_date.isoformat() if hasattr(session_date, "isoformat") else str(session_date)
    correlation_id = f"{session}:{symbol}:{signal_at}"
    if not ODR_USER_ALERTS_ENABLED:
        logger.warning(
            "ODR alert decision correlation_id=%s eligible=false reason=release_gate_closed",
            correlation_id,
        )
        return {"state": "SUPPRESSED", "correlation_id": correlation_id}
    signal = odr_user_alert_signal(alert)
    if signal is None:
        logger.info(
            "ODR alert decision correlation_id=%s eligible=false status=%s reason=policy_suppressed",
            correlation_id, alert.get("status"),
        )
        return {"state": "SUPPRESSED", "correlation_id": correlation_id}
    logger.info(
        "ODR alert decision correlation_id=%s eligible=true signal=%s score=%s",
        correlation_id, signal, alert.get("score"),
    )
    message = format_message(alert, signal=signal)
    if not symbol or not message:
        logger.warning("ODR alert suppressed correlation_id=%s reason=missing_symbol_or_message", correlation_id)
        return {"state": "SUPPRESSED", "correlation_id": correlation_id}
    try:
        claimed = claim_delivery(symbol)
    except Exception:
        logger.exception("ODR alert claim failed correlation_id=%s; Telegram delivery suppressed", correlation_id)
        return {"state": "CLAIM_ERROR", "correlation_id": correlation_id}
    if not claimed:
        logger.info("ODR alert claim rejected correlation_id=%s reason=already_claimed_or_duplicate", correlation_id)
        return {"state": "DUPLICATE", "correlation_id": correlation_id}
    logger.info("ODR alert claim acquired correlation_id=%s", correlation_id)
    try:
        sent = bool(send_message(message))
        logger.info("ODR Telegram send result correlation_id=%s sent=%s", correlation_id, sent)
    except Exception:
        sent = False
        logger.exception("ODR Telegram send raised correlation_id=%s", correlation_id)
    if sent:
        try:
            finalized = bool(finish_delivery(symbol, "SENT"))
            logger.info("ODR delivery finalization correlation_id=%s state=SENT finalized=%s", correlation_id, finalized)
            if not finalized:
                logger.error("ODR alert sent but delivery claim could not be finalized correlation_id=%s", correlation_id)
            recorded = record_sent(symbol)
            saved = bool(recorded.get("saved"))
            logger.info("ODR observation marker correlation_id=%s saved=%s", correlation_id, saved)
            if not saved:
                logger.error("ODR alert sent but observation delivery marker was not updated correlation_id=%s result=%s", correlation_id, recorded)
            return {"state": "SENT" if finalized and saved else "SENT_UNRECORDED", "correlation_id": correlation_id}
        except Exception:
            logger.exception("ODR Telegram delivery state could not be persisted correlation_id=%s", correlation_id)
            return {"state": "SENT_UNRECORDED", "correlation_id": correlation_id}
    try:
        finalized = bool(finish_delivery(
            symbol, "UNKNOWN",
            error="Telegram did not confirm delivery; automatic retry suppressed",
        ))
        logger.warning("ODR delivery finalization correlation_id=%s state=UNKNOWN finalized=%s", correlation_id, finalized)
    except Exception:
        logger.exception("ODR failed-delivery claim could not be finalized correlation_id=%s", correlation_id)
    return {"state": "UNKNOWN", "correlation_id": correlation_id}
