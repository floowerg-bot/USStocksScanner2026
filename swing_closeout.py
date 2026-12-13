"""Isolated Swing V10 closeout primitives.

This module is deliberately not imported by bot.py in this branch.
It provides deterministic five-minute candle gating and a durable Neon/Postgres
alert outbox. Telegram delivery is at-most-one automatic attempt: an
interrupted/ambiguous send is marked UNKNOWN for reconciliation, never retried
blindly (Telegram does not provide an idempotency key for sendMessage).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

INTERVAL = timedelta(minutes=5)
ALLOWED_STATES = {"PENDING", "SENDING", "SENT", "UNKNOWN", "FAILED"}


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def completed_bar_close(bar_open: datetime, now: datetime, interval: timedelta = INTERVAL) -> datetime | None:
    """Return the UTC close timestamp only when the entire bar has elapsed."""
    opened = _aware_utc(bar_open)
    current = _aware_utc(now)
    closed = opened + interval
    return closed if closed <= current else None


def alert_event_key(recommendation_id: str, symbol: str, event_type: str, bar_close: datetime) -> str:
    if event_type not in {"TARGET", "STOP", "AMBIGUOUS"}:
        raise ValueError("event_type must be TARGET, STOP, or AMBIGUOUS")
    close_utc = _aware_utc(bar_close).isoformat(timespec="seconds")
    raw = "|".join((str(recommendation_id), symbol.upper(), event_type, close_utc))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def insert_alert_event(conn: Any, *, recommendation_id: str, symbol: str,
                       event_type: str, bar_open: datetime, now: datetime,
                       payload: dict[str, Any]) -> bool:
    """Insert event and PENDING outbox row atomically; False means duplicate."""
    close_at = completed_bar_close(bar_open, now)
    if close_at is None:
        raise ValueError("cannot create an alert from an incomplete five-minute bar")
    key = alert_event_key(recommendation_id, symbol, event_type, close_at)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO swing_alert_outbox
              (event_key, recommendation_id, symbol, event_type, bar_open_at,
               bar_close_at, state, payload, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, 'PENDING', %s::jsonb, NOW(), NOW())
            ON CONFLICT (event_key) DO NOTHING
            RETURNING event_key
            """,
            (key, str(recommendation_id), symbol.upper(), event_type,
             _aware_utc(bar_open), close_at, json.dumps(payload)),
        )
        inserted = cur.fetchone() is not None
    conn.commit()
    return inserted


def claim_next_alert(conn: Any) -> dict[str, Any] | None:
    """Atomically claim one PENDING event. SENDING rows are never auto-reclaimed."""
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH candidate AS (
              SELECT event_key FROM swing_alert_outbox
              WHERE state = 'PENDING'
              ORDER BY created_at
              FOR UPDATE SKIP LOCKED
              LIMIT 1
            )
            UPDATE swing_alert_outbox o
            SET state='SENDING', send_started_at=NOW(), updated_at=NOW()
            FROM candidate c
            WHERE o.event_key=c.event_key
            RETURNING o.event_key, o.recommendation_id, o.symbol,
                      o.event_type, o.payload
            """
        )
        row = cur.fetchone()
    conn.commit()
    if row is None:
        return None
    return {"event_key": row[0], "recommendation_id": row[1], "symbol": row[2],
            "event_type": row[3], "payload": row[4]}


def mark_alert_state(conn: Any, event_key: str, state: str,
                     telegram_message_id: str | None = None, error: str | None = None) -> None:
    if state not in ALLOWED_STATES - {"PENDING"}:
        raise ValueError("invalid terminal/in-flight state")
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE swing_alert_outbox
            SET state=%s, telegram_message_id=%s, last_error=%s, updated_at=NOW(),
                sent_at=CASE WHEN %s='SENT' THEN NOW() ELSE sent_at END
            WHERE event_key=%s
            """,
            (state, telegram_message_id, error, state, event_key),
        )
        if cur.rowcount != 1:
            raise LookupError("alert event not found")
    conn.commit()


def mark_orphaned_sends_unknown(conn: Any) -> int:
    """On process startup, quarantine sends interrupted in SENDING state."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE swing_alert_outbox
            SET state='UNKNOWN',
                last_error=COALESCE(last_error, 'process restarted during Telegram send; reconcile manually'),
                updated_at=NOW()
            WHERE state='SENDING'
            """
        )
        count = cur.rowcount
    conn.commit()
    return count
