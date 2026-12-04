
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

from datetime import date, datetime, timezone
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

            UNIQUE (
                account_scope,
                session_date,
                symbol,
                signal
            ),

            CHECK (stop_loss < entry_price),
            CHECK (target_price > entry_price)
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

    return {
        "symbol": symbol,
        "signal": signal,
        "signal_at": timestamp,
        "session_date": timestamp.date(),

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

    Duplicate records for the same account, date, symbol
    and signal type are ignored.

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
            last_price
        )
        VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s
        )
        ON CONFLICT (
            account_scope,
            session_date,
            symbol,
            signal
        )
        DO NOTHING
        RETURNING id
    """

    with state._connect() as conn:
        with conn.cursor() as cur:

            for item in prepared:
                observed_price = item["observed_price"]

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
                    ),
                )

                row = cur.fetchone()

                if row:
                    inserted += 1
                else:
                    duplicates += 1

    return {
        "success": True,
        "inserted": inserted,
        "duplicates": duplicates,
        "rejected": len(results) - len(prepared),
    }


# ==========================================================
# GET RECOMMENDATIONS
# ==========================================================

def get_intraday_recommendations(
    signal=None,
    status=None,
    session_date=None,
    limit=100,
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

def refresh_intraday_recommendation_performance(
    session_date=None,
    now=None,
):
    """
    Refresh today's recommendation extremes and first target/stop event.

    Uses Alpaca market-data GET requests only. If target and stop are both
    touched in the same one-minute candle, the event is reported as ambiguous
    and the row remains ACTIVE rather than guessing the event order.
    """
    from intraday_engine import get_stock_bars

    if session_date is None:
        session_date = datetime.now(NY).date()
    if not isinstance(session_date, date):
        raise ValueError("Invalid session date")

    if now is None:
        now = datetime.now(NY)
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime")
    now_utc = now.astimezone(timezone.utc)

    rows = get_intraday_recommendations(
        session_date=session_date,
        limit=1000,
    )
    account_scope = _account_scope()

    updated = 0
    ambiguous_ids = []
    errors = []

    for row in rows:
        if row["status"] != "ACTIVE":
            continue

        symbol = str(row["symbol"]).upper()
        signal_at = row["signal_at"]
        if not isinstance(signal_at, datetime) or signal_at.tzinfo is None:
            errors.append({"id": row["id"], "symbol": symbol, "reason": "Invalid signal timestamp"})
            continue

        try:
            bars = get_stock_bars(
                symbol,
                "1Min",
                limit=1000,
                start=signal_at.astimezone(timezone.utc).isoformat(),
                end=now_utc.isoformat(),
            )
            if bars is None or bars.empty:
                continue

            bars = bars.loc[bars.index >= signal_at.astimezone(timezone.utc)]
            if bars.empty:
                continue

            entry = float(row["entry_price"])
            target = float(row["target_price"])
            stop = float(row["stop_loss"])

            previous_high = (
                float(row["highest_price"])
                if row["highest_price"] is not None else entry
            )
            previous_low = (
                float(row["lowest_price"])
                if row["lowest_price"] is not None else entry
            )

            highest = max(previous_high, float(bars["High"].max()))
            lowest = min(previous_low, float(bars["Low"].min()))
            last_price = float(bars["Close"].iloc[-1])

            new_status = "ACTIVE"
            target_hit_at = None
            stop_hit_at = None
            ambiguous = False

            for timestamp, candle in bars.iterrows():
                candle_high = float(candle["High"])
                candle_low = float(candle["Low"])
                hit_target = candle_high >= target
                hit_stop = candle_low <= stop

                if hit_target and hit_stop:
                    ambiguous = True
                    break
                if hit_target:
                    new_status = "TARGET_HIT"
                    target_hit_at = timestamp.to_pydatetime()
                    break
                if hit_stop:
                    new_status = "STOP_HIT"
                    stop_hit_at = timestamp.to_pydatetime()
                    break

            if ambiguous:
                ambiguous_ids.append(int(row["id"]))

            with state._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE intraday_recommendations
                        SET highest_price = %s,
                            lowest_price = %s,
                            last_price = %s,
                            status = %s,
                            target_hit_at = %s,
                            stop_hit_at = %s,
                            updated_at = NOW()
                        WHERE id = %s
                          AND account_scope = %s
                          AND status = 'ACTIVE'
                        """,
                        (
                            highest,
                            lowest,
                            last_price,
                            new_status,
                            target_hit_at,
                            stop_hit_at,
                            row["id"],
                            account_scope,
                        ),
                    )

            updated += 1

        except Exception as exc:
            logger.exception(
                "Intraday performance refresh failed for %s",
                symbol,
            )
            errors.append({
                "id": row["id"],
                "symbol": symbol,
                "reason": str(exc)[:200],
            })

    return {
        "session_date": session_date.isoformat(),
        "records_found": len(rows),
        "records_updated": updated,
        "ambiguous_ids": ambiguous_ids,
        "errors": errors,
    }


def get_intraday_recommendation_summary(
    session_date=None,
):
    """
    Return separate BUY and STRONG BUY counts.

    WAIT, AVOID and SELL are never included.
    """

    if session_date is None:
        session_date = datetime.now(NY).date()

    if not isinstance(session_date, date):
        raise ValueError("Invalid session date")

    account_scope = _account_scope()

    sql = """
        SELECT
            signal,
            status,
            COUNT(*) AS total
        FROM intraday_recommendations
        WHERE account_scope = %s
        AND session_date = %s
        GROUP BY signal, status
        ORDER BY signal, status
    """

    summary = {
        "session_date": session_date.isoformat(),

        "BUY": {
            "total": 0,
            "ACTIVE": 0,
            "TARGET_HIT": 0,
            "STOP_HIT": 0,
            "EXPIRED": 0,
        },

        "STRONG BUY": {
            "total": 0,
            "ACTIVE": 0,
            "TARGET_HIT": 0,
            "STOP_HIT": 0,
            "EXPIRED": 0,
        },
    }

    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (account_scope, session_date),
            )

            rows = cur.fetchall()

    for row in rows:
        signal = row["signal"]
        status = row["status"]
        total = int(row["total"])

        if signal not in summary:
            continue

        summary[signal]["total"] += total

        if status in summary[signal]:
            summary[signal][status] += total

    return summary
