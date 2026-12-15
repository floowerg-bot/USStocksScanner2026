"""Per-chat Intraday alert preferences and durable alert de-duplication."""
from datetime import datetime, timedelta
import logging
import math

import intraday_state as state

logger = logging.getLogger(__name__)
NY = state.NY


def _valid_levels(item):
    levels = item.get("trade_levels")
    if not isinstance(levels, dict) or levels.get("valid") is not True:
        return False
    try:
        entry = float(levels.get("entry"))
        target = float(levels.get("target"))
        stop = float(levels.get("stop_loss"))
    except (TypeError, ValueError, OverflowError):
        return False
    return all(math.isfinite(x) and x > 0 for x in (entry, target, stop)) and stop < entry < target


def is_alert_ready(item):
    """Fail-closed alert gate; does not calculate or alter a trading signal."""
    if not isinstance(item, dict):
        return False
    signal = str(item.get("signal") or "").strip().upper().replace("_", " ")
    if signal not in ("BUY", "STRONG BUY") or item.get("direction") != "BUY":
        return False
    if item.get("entry_ready") is not True:
        return False
    if not (item.get("execution_ready") is True or item.get("execution_candidate") is True):
        return False
    risk = item.get("risk_check")
    if not isinstance(risk, dict) or risk.get("approved") is not True:
        return False
    if not _valid_levels(item):
        return False
    quality = item.get("data_quality")
    if not isinstance(quality, dict) or not quality:
        return False
    for frame in quality.values():
        if not isinstance(frame, dict) or frame.get("valid") is not True:
            return False
    return True


def initialize_alert_controls():
    statements = [
        """CREATE TABLE IF NOT EXISTS intraday_telegram_preferences (
            chat_id TEXT PRIMARY KEY,
            show_indicators BOOLEAN NOT NULL DEFAULT TRUE,
            language TEXT NOT NULL DEFAULT 'ar' CHECK (language IN ('ar', 'en')),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""",
        "ALTER TABLE intraday_telegram_preferences ADD COLUMN IF NOT EXISTS language TEXT NOT NULL DEFAULT 'ar'",
        """CREATE TABLE IF NOT EXISTS intraday_telegram_alert_state (
            chat_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            signal TEXT NOT NULL CHECK (signal IN ('BUY', 'STRONG BUY')),
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            last_alert_at TIMESTAMPTZ NOT NULL,
            inactive_since TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (chat_id, symbol)
        )""",
    ]
    with state._connect() as conn:
        with conn.cursor() as cur:
            for sql in statements:
                cur.execute(sql)
    return {"success": True, "tables": 2, "language_preference": True}


def get_preferences(chat_id, default_show_indicators=True):
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT show_indicators, language FROM intraday_telegram_preferences WHERE chat_id=%s",
                (str(chat_id),),
            )
            row = cur.fetchone()
    if row is None:
        return {"show_indicators": bool(default_show_indicators), "language": "ar"}
    return {
        "show_indicators": bool(row["show_indicators"]),
        "language": row.get("language", "ar") or "ar",
    }


def set_show_indicators(chat_id, enabled):
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be boolean")
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO intraday_telegram_preferences(chat_id, show_indicators)
                   VALUES (%s, %s)
                   ON CONFLICT(chat_id) DO UPDATE SET
                     show_indicators=EXCLUDED.show_indicators,
                     updated_at=NOW()""",
                (str(chat_id), enabled),
            )
    return {"saved": True, "show_indicators": enabled}


def set_language(chat_id, language):
    language = str(language or "").strip().lower()
    if language not in ("ar", "en"):
        raise ValueError("language must be 'ar' or 'en'")
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO intraday_telegram_preferences(chat_id, language)
                   VALUES (%s, %s)
                   ON CONFLICT(chat_id) DO UPDATE SET
                     language=EXCLUDED.language,
                     updated_at=NOW()""",
                (str(chat_id), language),
            )
    return {"saved": True, "language": language}

def should_emit_alert(previous, signal, now, rearm_minutes=15):
    """Pure state transition rule used by durable Telegram de-duplication."""
    signal = str(signal or "").strip().upper().replace("_", " ")
    if signal not in ("BUY", "STRONG BUY"):
        return False
    if previous is None:
        return True
    if previous.get("is_active"):
        return previous.get("signal") == "BUY" and signal == "STRONG BUY"
    last_alert_at = previous.get("last_alert_at")
    # Do not re-arm a symbol after temporary loss of readiness in the same
    # New York session. Only a BUY -> STRONG BUY promotion is allowed.
    if last_alert_at:
        previous_day = last_alert_at.astimezone(NY).date() if last_alert_at.tzinfo else last_alert_at.date()
        if previous_day == now.date():
            return False
    return True


def filter_new_alerts(chat_id, items, now=None, rearm_minutes=15):
    """Return only fresh entries/promotions; DB errors intentionally propagate (fail closed)."""
    now = now or datetime.now(NY)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(NY)
    items = [x for x in (items or []) if isinstance(x, dict)]
    ready = [x for x in items if is_alert_ready(x)]
    ready_symbols = {str(x.get("symbol") or "").upper() for x in ready}
    all_symbols = {str(x.get("symbol") or "").upper() for x in items if x.get("symbol")}

    with state._connect() as conn:
        with conn.cursor() as cur:
            # Signals that disappeared or failed readiness are marked inactive.
            for symbol in all_symbols - ready_symbols:
                cur.execute(
                    """UPDATE intraday_telegram_alert_state
                       SET is_active=FALSE, inactive_since=COALESCE(inactive_since,%s), updated_at=%s
                       WHERE chat_id=%s AND symbol=%s""",
                    (now, now, str(chat_id), symbol),
                )
            cur.execute(
                """SELECT symbol, signal, is_active, last_alert_at
                   FROM intraday_telegram_alert_state WHERE chat_id=%s""",
                (str(chat_id),),
            )
            rows = {r["symbol"]: r for r in cur.fetchall()}

    selected = []
    for item in ready:
        symbol = str(item.get("symbol") or "").strip().upper()
        signal = str(item.get("signal") or "").strip().upper().replace("_", " ")
        if not symbol:
            continue
        previous = rows.get(symbol)
        if should_emit_alert(previous, signal, now, rearm_minutes=rearm_minutes):
            selected.append(item)
    return selected


def record_alerts_sent(chat_id, items, now=None):
    now = now or datetime.now(NY)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    with state._connect() as conn:
        with conn.cursor() as cur:
            for item in items or []:
                symbol = str(item.get("symbol") or "").strip().upper()
                signal = str(item.get("signal") or "").strip().upper().replace("_", " ")
                if not symbol or signal not in ("BUY", "STRONG BUY"):
                    continue
                cur.execute(
                    """INSERT INTO intraday_telegram_alert_state
                       (chat_id,symbol,signal,is_active,last_alert_at,inactive_since,updated_at)
                       VALUES (%s,%s,%s,TRUE,%s,NULL,%s)
                       ON CONFLICT(chat_id,symbol) DO UPDATE SET
                         signal=EXCLUDED.signal, is_active=TRUE,
                         last_alert_at=EXCLUDED.last_alert_at,
                         inactive_since=NULL, updated_at=EXCLUDED.updated_at""",
                    (str(chat_id), symbol, signal, now, now),
                )
    return {"saved": True, "count": len(items or [])}
