
"""
INTRADAY RECOMMENDATIONS V1.0

Independent Intraday recommendation storage using Neon PostgreSQL.

Features:
- Stores BUY and STRONG BUY recommendations only.
- Requires confirmed entry_ready.
- Requires valid analytical entry, target and stop-loss levels.
- Keeps BUY and STRONG BUY as separate classifications.
- Prevents duplicate recommendations for the same symbol,
  signal type and trading session.
- Stores risk approval separately from the recommendation.
- Does not submit trading orders.
- Does not use or modify Swing recommendation storage.
"""

import json
import logging
import math

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import intraday_state as state


logger = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")

TABLE_NAME = "intraday_recommendations"


# ==========================================================
# VALIDATION
# ==========================================================

def _positive_number(value, field_name):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Invalid {field_name}")

    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid {field_name}")

    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"Invalid {field_name}")

    return number


def _normalize_signal(signal):
    if not isinstance(signal, str):
        return None

    normalized = signal.strip().upper()

    if normalized == "STRONG_BUY":
        normalized = "STRONG BUY"

    if normalized not in ("BUY", "STRONG BUY"):
        return None

    return normalized


def _normalize_timestamp(value=None):
    if value is None:
        timestamp = datetime.now(NY)

    elif isinstance(value, datetime):
        timestamp = value

    elif isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )
        except ValueError:
            raise ValueError("Invalid recommendation timestamp")

    else:
        raise ValueError("Invalid recommendation timestamp")

    if timestamp.tzinfo is None:
        raise ValueError(
            "Recommendation timestamp must be timezone-aware"
        )

    return timestamp.astimezone(NY)


def _account_scope():
    return state._account_scope()


# ==========================================================
# DATABASE INITIALIZATION
# ==========================================================

def initialize_intraday_recommendations():
    """
    Create the independent Intraday recommendations table.

    Safe to call repeatedly.
    Does not modify existing Intraday session tables.
    """

    statements = [
        """
        CREATE TABLE IF NOT EXISTS intraday_recommendations (
            id BIGSERIAL PRIMARY KEY,

            account_scope TEXT NOT NULL,
            session_date DATE NOT NULL,

            symbol TEXT NOT NULL,
            signal TEXT NOT NULL
                CHECK (signal IN ('BUY', 'STRONG BUY')),

            signal_at TIMESTAMPTZ NOT NULL,

            observed_price NUMERIC(20, 6),

            entry_price NUMERIC(20, 6) NOT NULL,
            target_price NUMERIC(20, 6) NOT NULL,
            stop_loss NUMERIC(20, 6) NOT NULL,

            score NUMERIC(10, 4),
            atr NUMERIC(20, 6),
            vwap NUMERIC(20, 6),

            risk_approved BOOLEAN NOT NULL DEFAULT FALSE,
            risk_reasons TEXT,

            status TEXT NOT NULL DEFAULT 'ACTIVE'
                CHECK (
                    status IN (
                        'ACTIVE',
                        'TARGET_HIT',
                        'STOP_HIT',
                        'EXPIRED'
                    )
                ),

            highest_price NUMERIC(20, 6),
            lowest_price NUMERIC(20, 6),
            last_price NUMERIC(20, 6),

            target_hit_at TIMESTAMPTZ,
            stop_hit_at TIMESTAMPTZ,

            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CHECK (stop_loss < entry_price),
            CHECK (target_price > entry_price)
        )
        """,

        """
        ALTER TABLE intraday_recommendations
        ADD COLUMN IF NOT EXISTS exit_price NUMERIC(20, 6)
        """,
        """
        ALTER TABLE intraday_recommendations
        ADD COLUMN IF NOT EXISTS realized_return_pct NUMERIC(12, 6)
        """,
        """
        ALTER TABLE intraday_recommendations
        ADD COLUMN IF NOT EXISTS signal_reasons TEXT NOT NULL DEFAULT '[]'
        """,
        """
        ALTER TABLE intraday_recommendations
        ADD COLUMN IF NOT EXISTS signal_context JSONB NOT NULL DEFAULT '{}'::jsonb
        """,
        """ALTER TABLE intraday_recommendations ADD COLUMN IF NOT EXISTS event_type TEXT NOT NULL DEFAULT 'ENTRY'""",
        """ALTER TABLE intraday_recommendations ADD COLUMN IF NOT EXISTS parent_recommendation_id BIGINT REFERENCES intraday_recommendations(id)""",

        """
        CREATE UNIQUE INDEX IF NOT EXISTS
        idx_intraday_recommendations_alert_event
        ON intraday_recommendations (
            account_scope,
            session_date,
            symbol,
            signal,
            signal_at
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS
        idx_intraday_recommendations_session
        ON intraday_recommendations (
            account_scope,
            session_date,
            signal
        )
        """,

        """
        CREATE INDEX IF NOT EXISTS
        idx_intraday_recommendations_status
        ON intraday_recommendations (
            account_scope,
            status,
            signal_at
        )
        """,

        """
        CREATE TABLE IF NOT EXISTS intraday_recommendation_deliveries (
            id BIGSERIAL PRIMARY KEY,
            recommendation_id BIGINT NOT NULL
                REFERENCES intraday_recommendations(id) ON DELETE CASCADE,
            chat_id TEXT NOT NULL,
            telegram_message_ids TEXT NOT NULL DEFAULT '[]',
            delivery_status TEXT NOT NULL
                CHECK (delivery_status IN ('SENT', 'PARTIAL', 'FAILED')),
            sent_at TIMESTAMPTZ,
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (recommendation_id, chat_id)
        )
        """,

        """
        CREATE INDEX IF NOT EXISTS
        idx_intraday_recommendation_deliveries_chat_sent
        ON intraday_recommendation_deliveries (chat_id, sent_at DESC)
        """,
    ]

    with state._connect() as conn:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)

    logger.info(
        "Intraday recommendations database initialized."
    )

    return {
        "success": True,
        "table": TABLE_NAME,
    }


def finalize_intraday_recommendation_event_migration():
    """
    Remove the legacy daily symbol/signal uniqueness after the old app
    instance has drained during a zero-downtime Render rollout.
    """
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                ALTER TABLE intraday_recommendations
                DROP CONSTRAINT IF EXISTS
                intraday_recommendations_account_scope_session_date_symbol__key
                """
            )

    logger.info("Intraday recommendation event migration finalized.")
    return {
        "success": True,
        "legacy_unique_constraint_removed": True,
    }


# ==========================================================
# RECOMMENDATION VALIDATION
# ==========================================================

def _prepare_recommendation(item, timestamp):
    """
    Validate one scanner result.

    Only confirmed BUY / STRONG BUY recommendations
    with valid analytical trade levels are accepted.
    """

    if not isinstance(item, dict):
        return None

    signal = _normalize_signal(
        item.get("signal")
    )

    if signal is None:
        return None

    if item.get("direction") != "BUY":
        return None

    if item.get("entry_ready") is not True:
        return None

    levels = item.get("trade_levels")

    if not isinstance(levels, dict):
        return None

    if levels.get("valid") is not True:
        return None

    if levels.get("direction") != "BUY":
        return None

    symbol = item.get("symbol")

    if not isinstance(symbol, str):
        return None

    symbol = symbol.strip().upper()

    if not symbol or len(symbol) > 20:
        return None

    try:
        entry = _positive_number(
            levels.get("entry"),
            "entry price",
        )

        target = _positive_number(
            levels.get("target"),
            "target price",
        )

        stop = _positive_number(
            levels.get("stop_loss"),
            "stop loss",
        )

    except ValueError:
        return None

    if not stop < entry < target:
        return None

    observed_price = item.get(
        "price",
        item.get("current_price"),
    )

    if observed_price is not None:
        try:
            observed_price = _positive_number(
                observed_price,
                "observed price",
            )
        except ValueError:
            observed_price = None

    score = item.get("score")
    atr = item.get("atr")
    vwap = item.get("vwap")

    risk_check = item.get("risk_check")

    if not isinstance(risk_check, dict):
        risk_check = {}

    risk_approved = (
        risk_check.get("approved") is True
    )

    risk_reasons = risk_check.get("reasons", [])
    if not isinstance(risk_reasons, list):
        risk_reasons = []

    signal_reasons = item.get("reasons", [])
    if not isinstance(signal_reasons, list):
        signal_reasons = []

    context_keys = (
        "trend_15m", "trend_aligned", "breakout",
        "near_resistance", "near_support",
        "candle_confirmation", "volume_ratio", "rsi",
        "entry_deviation_atr", "max_entry_deviation_atr",
    )
    signal_context = {
        key: item.get(key)
        for key in context_keys
        if item.get(key) is not None
    }
    levels_context = {
        key: levels.get(key)
        for key in ("target_method", "target_resistance", "risk_reward", "atr")
        if levels.get(key) is not None
    }
    signal_context["trade_levels"] = levels_context

    event_timestamp = timestamp
    entry_timing = item.get("entry_timing")
    if isinstance(entry_timing, dict) and entry_timing.get("timestamp") is not None:
        raw_entry_timestamp = entry_timing.get("timestamp")
        if isinstance(raw_entry_timestamp, str):
            try:
                raw_entry_timestamp = datetime.fromisoformat(
                    raw_entry_timestamp.replace("Z", "+00:00")
                )
            except ValueError:
                return None
        if (
            not isinstance(raw_entry_timestamp, datetime)
            or raw_entry_timestamp.tzinfo is None
        ):
            return None
        # The 1m candle timestamp is its start; the signal is confirmed at
        # candle close. Outcome monitoring must begin after that close.
        event_timestamp = _normalize_timestamp(
            raw_entry_timestamp + timedelta(minutes=1)
        )

    return {
        "symbol": symbol,
        "signal": signal,
        "signal_at": event_timestamp,
        "session_date": event_timestamp.date(),

        "observed_price": observed_price,

        "entry_price": entry,
        "target_price": target,
        "stop_loss": stop,

        "score": score,
        "atr": atr,
        "vwap": vwap,

        "risk_approved": risk_approved,
        "risk_reasons": json.dumps(
            risk_reasons,
            ensure_ascii=False,
        ),
        "signal_reasons": json.dumps(
            signal_reasons,
            ensure_ascii=False,
        ),
        "signal_context": json.dumps(
            signal_context,
            ensure_ascii=False,
            allow_nan=False,
        ),
    }


# ==========================================================
# SAVE RECOMMENDATIONS
# ==========================================================

def save_intraday_recommendations(
    results,
    scan_timestamp=None,
):
    """
    Save eligible BUY and STRONG BUY recommendations.

    Each scan timestamp identifies an immutable alert event.
    Repeated writes for the exact same scan event are ignored;
    a later alert for the same symbol/signal is a separate event.

    Returns insertion statistics.
    """

    if not isinstance(results, list):
        raise ValueError("Results must be a list")

    timestamp = _normalize_timestamp(
        scan_timestamp
    )

    account_scope = _account_scope()

    prepared = []

    for item in results:
        recommendation = _prepare_recommendation(
            item,
            timestamp,
        )

        if recommendation is not None:
            prepared.append(recommendation)

    inserted = 0
    duplicates = 0
    suppressed = 0
    recommendation_ids = []

    if not prepared:
        return {
            "success": True,
            "inserted": 0,
            "duplicates": 0,
            "rejected": len(results),
        }

    sql = """
        INSERT INTO intraday_recommendations (
            account_scope,
            session_date,
            symbol,
            signal,
            signal_at,
            observed_price,
            entry_price,
            target_price,
            stop_loss,
            score,
            atr,
            vwap,
            risk_approved,
            risk_reasons,
            highest_price,
            lowest_price,
            last_price,
            signal_reasons,
            signal_context,
            event_type,
            parent_recommendation_id
        )
        VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s::jsonb, %s, %s
        )
        ON CONFLICT (
            account_scope,
            session_date,
            symbol,
            signal,
            signal_at
        )
        DO NOTHING
        RETURNING id
    """

    with state._connect() as conn:
        with conn.cursor() as cur:

            for item in prepared:
                observed_price = item["observed_price"]

                # One entry attempt per symbol per NY session. The
                # transaction-scoped advisory lock makes this safe across
                # concurrent workers and different BUY classifications.
                lock_key = (
                    f"{account_scope}:{item['session_date'].isoformat()}:{item['symbol']}"
                )
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (lock_key,),
                )
                cur.execute(
                    """
                    SELECT id, signal, status, signal_at, event_type
                    FROM intraday_recommendations
                    WHERE account_scope = %s
                      AND session_date = %s
                      AND symbol = %s
                    ORDER BY signal_at DESC, id DESC
                    LIMIT 1
                    """,
                    (account_scope, item["session_date"], item["symbol"]),
                )
                prior = cur.fetchone()
                event_type = "ENTRY"
                parent_recommendation_id = None
                if prior:
                    if prior.get("signal") == item["signal"] and prior.get("signal_at") == item["signal_at"]:
                        duplicates += 1
                        recommendation_ids.append(int(prior["id"]))
                        continue
                    if prior.get("signal") == "BUY" and item["signal"] == "STRONG BUY" and prior.get("event_type", "ENTRY") == "ENTRY":
                        event_type = "PROMOTION"
                        parent_recommendation_id = int(prior["id"])
                    else:
                        suppressed += 1
                        continue

                cur.execute(
                    sql,
                    (
                        account_scope,
                        item["session_date"],
                        item["symbol"],
                        item["signal"],
                        item["signal_at"],
                        observed_price,
                        item["entry_price"],
                        item["target_price"],
                        item["stop_loss"],
                        item["score"],
                        item["atr"],
                        item["vwap"],
                        item["risk_approved"],
                        item["risk_reasons"],
                        observed_price,
                        observed_price,
                        observed_price,
                        item["signal_reasons"],
                        item["signal_context"],
                        event_type,
                        parent_recommendation_id,
                    ),
                )

                row = cur.fetchone()

                if row:
                    inserted += 1
                    recommendation_ids.append(int(row["id"]))
                else:
                    duplicates += 1
                    cur.execute(
                        """
                        SELECT id
                        FROM intraday_recommendations
                        WHERE account_scope = %s
                          AND session_date = %s
                          AND symbol = %s
                          AND signal = %s
                          AND signal_at = %s
                        """,
                        (
                            account_scope,
                            item["session_date"],
                            item["symbol"],
                            item["signal"],
                            item["signal_at"],
                        ),
                    )
                    existing = cur.fetchone()
                    if existing:
                        recommendation_ids.append(int(existing["id"]))

    recommendation_ids = list(dict.fromkeys(recommendation_ids))

    return {
        "success": True,
        "inserted": inserted,
        "duplicates": duplicates,
        "suppressed_same_symbol_session": suppressed,
        "rejected": len(results) - len(prepared),
        "recommendation_ids": recommendation_ids,
    }


def save_intraday_recommendation_deliveries(
    recommendation_ids,
    chat_id,
    telegram_message_ids,
    delivery_status="SENT",
    sent_at=None,
    error=None,
):
    """Persist Telegram delivery evidence for each recommendation event."""
    ids = []
    for value in recommendation_ids or []:
        try:
            value = int(value)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in ids:
            ids.append(value)

    if not ids:
        return {"success": True, "saved": 0, "skipped": True}

    chat_id = str(chat_id or "").strip()
    if not chat_id:
        raise ValueError("Telegram chat_id is required")

    status = str(delivery_status or "").upper()
    if status not in ("SENT", "PARTIAL", "FAILED"):
        raise ValueError("Invalid Telegram delivery status")

    message_ids = []
    for value in telegram_message_ids or []:
        try:
            message_id = int(value)
        except (TypeError, ValueError):
            continue
        if message_id > 0 and message_id not in message_ids:
            message_ids.append(message_id)

    timestamp = _normalize_timestamp(sent_at) if sent_at is not None else None
    encoded_ids = json.dumps(message_ids)

    sql = """
        INSERT INTO intraday_recommendation_deliveries (
            recommendation_id,
            chat_id,
            telegram_message_ids,
            delivery_status,
            sent_at,
            error
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (recommendation_id, chat_id)
        DO UPDATE SET
            telegram_message_ids = EXCLUDED.telegram_message_ids,
            delivery_status = EXCLUDED.delivery_status,
            sent_at = EXCLUDED.sent_at,
            error = EXCLUDED.error,
            updated_at = NOW()
        RETURNING recommendation_id
    """

    saved = 0
    with state._connect() as conn:
        with conn.cursor() as cur:
            for recommendation_id in ids:
                cur.execute(
                    sql,
                    (
                        recommendation_id,
                        chat_id,
                        encoded_ids,
                        status,
                        timestamp,
                        str(error)[:1000] if error else None,
                    ),
                )
                if cur.fetchone():
                    saved += 1

    return {"success": True, "saved": saved, "status": status}


# ==========================================================
# GET RECOMMENDATIONS
# ==========================================================

def get_intraday_recommendations(
    signal=None,
    status=None,
    session_date=None,
    limit=100,
    event_type=None,
):
    """
    Retrieve recommendations for the current account scope.

    Optional filters:
    - signal: BUY or STRONG BUY
    - status: ACTIVE, TARGET_HIT, STOP_HIT, EXPIRED
    - session_date: Python date
    - limit: maximum number of records
    """

    account_scope = _account_scope()

    if signal is not None:
        signal = _normalize_signal(signal)

        if signal is None:
            raise ValueError("Invalid signal filter")

    allowed_statuses = (
        "ACTIVE",
        "TARGET_HIT",
        "STOP_HIT",
        "EXPIRED",
    )

    if status is not None:
        status = str(status).strip().upper()

        if status not in allowed_statuses:
            raise ValueError("Invalid status filter")

    if session_date is not None:
        if not isinstance(session_date, date):
            raise ValueError("Invalid session date")

    if event_type is not None:
        event_type = str(event_type).strip().upper()
        if event_type not in ("ENTRY", "PROMOTION"):
            raise ValueError("Invalid event type filter")

    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or limit < 1
        or limit > 1000
    ):
        raise ValueError("Limit must be between 1 and 1000")

    conditions = [
        "account_scope = %s"
    ]

    params = [account_scope]

    if signal is not None:
        conditions.append("signal = %s")
        params.append(signal)

    if status is not None:
        conditions.append("status = %s")
        params.append(status)

    if session_date is not None:
        conditions.append("session_date = %s")
        params.append(session_date)

    if event_type is not None:
        conditions.append("event_type = %s")
        params.append(event_type)

    params.append(limit)

    sql = f"""
        SELECT *
        FROM intraday_recommendations
        WHERE {" AND ".join(conditions)}
        ORDER BY signal_at DESC, id DESC
        LIMIT %s
    """

    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()

    return rows


# ==========================================================
# SUMMARY
# ==========================================================

def get_intraday_recommendation_summary(session_date=None):
    """
    Return performance only for risk-approved recommendations.
    Risk-blocked signal candidates remain visible in separate diagnostic counts.
    Historical records are never modified by this reporting filter.
    """
    if session_date is None:
        session_date = datetime.now(NY).date()
    if not isinstance(session_date, date):
        raise ValueError("Invalid session date")

    account_scope = _account_scope()
    sql = """
        SELECT signal, status, risk_approved, COUNT(*) AS total
        FROM intraday_recommendations
        WHERE account_scope = %s AND session_date = %s AND event_type = 'ENTRY'
        GROUP BY signal, status, risk_approved
        ORDER BY signal, status, risk_approved
    """
    summary = {
        "session_date": session_date.isoformat(),
        "BUY": {
            "total": 0, "ACTIVE": 0, "TARGET_HIT": 0, "STOP_HIT": 0, "EXPIRED": 0,
            "blocked": 0, "blocked_ACTIVE": 0, "blocked_TARGET_HIT": 0,
            "blocked_STOP_HIT": 0, "blocked_EXPIRED": 0,
        },
        "STRONG BUY": {
            "total": 0, "ACTIVE": 0, "TARGET_HIT": 0, "STOP_HIT": 0, "EXPIRED": 0,
            "blocked": 0, "blocked_ACTIVE": 0, "blocked_TARGET_HIT": 0,
            "blocked_STOP_HIT": 0, "blocked_EXPIRED": 0,
        },
    }
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (account_scope, session_date))
            rows = cur.fetchall()

    for row in rows:
        signal = row["signal"]
        status = row["status"]
        count = int(row["total"])
        if signal not in summary:
            continue
        if row["risk_approved"] is True:
            summary[signal]["total"] += count
            if status in ("ACTIVE", "TARGET_HIT", "STOP_HIT", "EXPIRED"):
                summary[signal][status] += count
        else:
            summary[signal]["blocked"] += count
            if status in ("ACTIVE", "TARGET_HIT", "STOP_HIT", "EXPIRED"):
                summary[signal][f"blocked_{status}"] += count
    return summary

# ==========================================================
# OUTCOME TRACKING
# ==========================================================

def backfill_missing_intraday_outcome_metrics():
    """
    Backfill modeled trigger prices/returns for already-resolved records.

    TARGET_HIT uses the recorded target_price; STOP_HIT uses stop_loss.
    These are strategy trigger levels, not broker execution fills.
    The update is deterministic and idempotent; it never changes status.
    """
    account_scope = _account_scope()
    sql = """
        UPDATE intraday_recommendations
        SET exit_price = COALESCE(
                exit_price,
                CASE
                    WHEN status = 'TARGET_HIT' THEN target_price
                    WHEN status = 'STOP_HIT' THEN stop_loss
                END
            ),
            realized_return_pct = COALESCE(
                realized_return_pct,
                (
                    COALESCE(
                        exit_price,
                        CASE
                            WHEN status = 'TARGET_HIT' THEN target_price
                            WHEN status = 'STOP_HIT' THEN stop_loss
                        END
                    ) / NULLIF(entry_price, 0) - 1
                ) * 100
            ),
            updated_at = NOW()
        WHERE account_scope = %s
          AND status IN ('TARGET_HIT', 'STOP_HIT')
          AND entry_price > 0
          AND (
              exit_price IS NULL
              OR realized_return_pct IS NULL
          )
    """

    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (account_scope,))
            return {
                "success": True,
                "backfilled": max(0, int(cur.rowcount or 0)),
            }



def update_intraday_recommendation_outcomes(
    bars_by_symbol,
    expire_symbols=None,
    session_date=None,
    expire_current_session=True,
):
    """
    Update BUY recommendation outcomes from chronological 1-minute bars.

    If target and stop are both touched in the same candle, STOP_HIT
    wins conservatively because the intrabar sequence is unknowable.
    Active recommendations are loaded across all sessions so stale records
    cannot become permanently invisible. Prior-session records are expired
    after a successful bar check when no target/stop event was found; current
    session records expire only when expire_current_session is True.
    """
    if not isinstance(bars_by_symbol, dict):
        raise ValueError("bars_by_symbol must be a dictionary")

    expire_symbols = {
        str(symbol).strip().upper()
        for symbol in (expire_symbols or [])
        if isinstance(symbol, str) and symbol.strip()
    }

    active_rows = get_intraday_recommendations(
        status="ACTIVE",
        limit=1000,
        event_type="ENTRY",
    )

    updated = {"TARGET_HIT": 0, "STOP_HIT": 0, "EXPIRED": 0, "observed": 0, "gap_stop_fills": 0}

    with state._connect() as conn:
        with conn.cursor() as cur:
            for row in active_rows:
                symbol = str(row["symbol"]).upper()
                bars = bars_by_symbol.get(symbol, [])
                signal_at = row["signal_at"]
                if isinstance(signal_at, str):
                    signal_at = datetime.fromisoformat(
                        signal_at.replace("Z", "+00:00")
                    )

                entry_high = row.get("highest_price")
                entry_low = row.get("lowest_price")
                last_price = row.get("last_price")
                status = None
                hit_at = None

                for bar in bars:
                    stamp = bar.get("timestamp")
                    if isinstance(stamp, str):
                        stamp = datetime.fromisoformat(
                            stamp.replace("Z", "+00:00")
                        )
                    if not isinstance(stamp, datetime) or stamp.tzinfo is None:
                        continue
                    if stamp <= signal_at:
                        continue

                    high = _positive_number(bar.get("high"), "bar high")
                    low = _positive_number(bar.get("low"), "bar low")
                    close = _positive_number(bar.get("close"), "bar close")

                    entry_high = high if entry_high is None else max(float(entry_high), high)
                    entry_low = low if entry_low is None else min(float(entry_low), low)
                    last_price = close

                    bar_open = _positive_number(
                        bar.get("open", bar.get("close")),
                        "bar open",
                    )
                    target_hit = high >= float(row["target_price"])
                    stop_hit = low <= float(row["stop_loss"])

                    if target_hit or stop_hit:
                        # Conservative tie-break when both levels fall in one bar.
                        status = "STOP_HIT" if stop_hit else "TARGET_HIT"
                        hit_at = stamp
                        if status == "STOP_HIT":
                            # A sell-stop is not guaranteed to fill at its
                            # trigger after a gap. Model the worse of the
                            # opening price and stop; never assume stop fill
                            # when the minute opens below it.
                            modeled_exit = min(bar_open, float(row["stop_loss"]))
                            if bar_open < float(row["stop_loss"]):
                                updated["gap_stop_fills"] += 1
                        else:
                            # Conservative target accounting: credit only the
                            # target level, not a favorable opening gap.
                            modeled_exit = float(row["target_price"])
                        break

                if status:
                    cur.execute(
                        """
                        UPDATE intraday_recommendations
                        SET status = %s,
                            highest_price = %s,
                            lowest_price = %s,
                            last_price = %s,
                            exit_price = %s,
                            realized_return_pct = %s,
                            target_hit_at = CASE WHEN %s = 'TARGET_HIT' THEN %s ELSE target_hit_at END,
                            stop_hit_at = CASE WHEN %s = 'STOP_HIT' THEN %s ELSE stop_hit_at END,
                            updated_at = NOW()
                        WHERE id = %s AND status = 'ACTIVE'
                        """,
                        (
                            status, entry_high, entry_low, last_price,
                            modeled_exit,
                            ((modeled_exit / float(row["entry_price"]) - 1.0) * 100.0),
                            status, hit_at, status, hit_at, row["id"],
                        ),
                    )
                    if cur.rowcount:
                        updated[status] += 1
                else:
                    if bars:
                        cur.execute(
                            """
                            UPDATE intraday_recommendations
                            SET highest_price = %s,
                                lowest_price = %s,
                                last_price = %s,
                                updated_at = NOW()
                            WHERE id = %s AND status = 'ACTIVE'
                            """,
                            (entry_high, entry_low, last_price, row["id"]),
                        )
                        if cur.rowcount:
                            updated["observed"] += 1

                    row_session_date = row.get("session_date")
                    if isinstance(row_session_date, str):
                        try:
                            row_session_date = date.fromisoformat(row_session_date)
                        except ValueError:
                            row_session_date = None
                    prior_session = (
                        isinstance(row_session_date, date)
                        and isinstance(session_date, date)
                        and row_session_date < session_date
                    )
                    should_expire = (
                        symbol in expire_symbols
                        and (prior_session or expire_current_session)
                    )
                    if should_expire:
                        cur.execute(
                            """
                            UPDATE intraday_recommendations
                            SET status = 'EXPIRED', updated_at = NOW()
                            WHERE id = %s AND status = 'ACTIVE'
                            """,
                            (row["id"],),
                        )
                        if cur.rowcount:
                            updated["EXPIRED"] += 1

    return {"success": True, **updated}


def get_intraday_recommendation_rolling_summary(
    trading_days,
    through_date=None,
):
    """Aggregate risk-approved outcomes and blocked diagnostics across recent sessions."""
    if (
        isinstance(trading_days, bool)
        or not isinstance(trading_days, int)
        or trading_days < 1
        or trading_days > 60
    ):
        raise ValueError("trading_days must be between 1 and 60")
    if through_date is None:
        through_date = datetime.now(NY).date()
    if not isinstance(through_date, date):
        raise ValueError("Invalid through_date")

    account_scope = _account_scope()
    sql = """
        WITH recent_sessions AS (
            SELECT DISTINCT session_date
            FROM intraday_recommendations
            WHERE account_scope = %s AND session_date <= %s AND event_type = 'ENTRY'
            ORDER BY session_date DESC
            LIMIT %s
        ),
        session_meta AS (
            SELECT COUNT(*) AS sessions_count,
                   MIN(session_date) AS from_date,
                   MAX(session_date) AS to_date
            FROM recent_sessions
        )
        SELECT r.signal, r.status, r.risk_approved, COUNT(*) AS total,
               m.from_date, m.to_date, m.sessions_count
        FROM intraday_recommendations r
        INNER JOIN recent_sessions s ON s.session_date = r.session_date
        CROSS JOIN session_meta m
        WHERE r.account_scope = %s AND r.event_type = 'ENTRY'
        GROUP BY r.signal, r.status, r.risk_approved,
                 m.from_date, m.to_date, m.sessions_count
    """
    result = {
        "trading_days_requested": trading_days,
        "sessions_count": 0,
        "from_date": None,
        "to_date": None,
        "BUY": {"total": 0, "ACTIVE": 0, "TARGET_HIT": 0, "STOP_HIT": 0, "EXPIRED": 0, "blocked_total": 0},
        "STRONG BUY": {"total": 0, "ACTIVE": 0, "TARGET_HIT": 0, "STOP_HIT": 0, "EXPIRED": 0, "blocked_total": 0},
    }
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (account_scope, through_date, trading_days, account_scope))
            rows = cur.fetchall()

    for row in rows:
        signal = row["signal"]
        status = row["status"]
        if signal not in result:
            continue
        count = int(row["total"])
        if row["risk_approved"] is True:
            result[signal]["total"] += count
            if status in ("ACTIVE", "TARGET_HIT", "STOP_HIT", "EXPIRED"):
                result[signal][status] += count
        else:
            result[signal]["blocked_total"] += count
        result["sessions_count"] = max(result["sessions_count"], int(row["sessions_count"]))
        if row["from_date"] is not None and (result["from_date"] is None or row["from_date"] < result["from_date"]):
            result["from_date"] = row["from_date"]
        if row["to_date"] is not None and (result["to_date"] is None or row["to_date"] > result["to_date"]):
            result["to_date"] = row["to_date"]

    for key in ("from_date", "to_date"):
        if result[key] is not None:
            result[key] = result[key].isoformat()
    return result
