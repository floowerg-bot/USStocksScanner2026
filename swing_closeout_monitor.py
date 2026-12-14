"""Five-minute closeout monitor and at-most-once Telegram outbox dispatcher."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pandas as pd

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
BAR_INTERVAL = timedelta(minutes=5)


def _utc(value: datetime) -> datetime:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return stamp.to_pydatetime().astimezone(UTC)


def completed_regular_session_bars(frame: pd.DataFrame, now: datetime) -> list[tuple[datetime, Any]]:
    """Return only fully closed 5m bars within 09:30-16:00 America/New_York."""
    current = _utc(now)
    if frame is None or frame.empty:
        return []
    if isinstance(frame.columns, pd.MultiIndex):
        frame = frame.copy()
        frame.columns = [c[0] if isinstance(c, tuple) else c for c in frame.columns]
    if not {"High", "Low", "Close"}.issubset(set(frame.columns)):
        raise ValueError("5m data missing High/Low/Close columns")

    completed = []
    for index, row in frame.iterrows():
        opened = _utc(pd.Timestamp(index).to_pydatetime())
        closed = opened + BAR_INTERVAL
        local_open = opened.astimezone(NY)
        local_close = closed.astimezone(NY)
        if local_open.weekday() >= 5:
            continue
        if (local_open.hour, local_open.minute) < (9, 30):
            continue
        if (local_close.hour, local_close.minute) > (16, 0):
            continue
        if closed <= current:
            completed.append((opened, row))
    completed.sort(key=lambda item: item[0])
    return completed


def bar_starts_after_recommendation(bar_open: datetime, created_at: datetime) -> bool:
    """Reject a five-minute candle that overlaps time before recommendation creation."""
    return _utc(bar_open) >= _utc(created_at)


def is_five_minute_slot(now: datetime) -> bool:
    """Return true only at five-minute scheduler boundaries."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Scheduler timestamp must be timezone-aware")
    return now.minute % 5 == 0


def should_replay_bar(bar_close: datetime, last_processed: datetime | None) -> bool:
    """Replay only the most recently processed completed bar for late provider updates."""
    return last_processed is None or _utc(bar_close) >= _utc(last_processed)


def classify_bar(row: Any, target: float, stop: float) -> str | None:
    """Classify a closed bar without assuming the order of intrabar extremes."""
    high, low = float(row["High"]), float(row["Low"])
    if high >= target and low <= stop:
        return "AMBIGUOUS"
    if high >= target:
        return "TARGET"
    if low <= stop:
        return "STOP"
    return None


def _event_key(recommendation_id: str, symbol: str, event_type: str, bar_close: datetime) -> str:
    stamp = _utc(bar_close).isoformat(timespec="seconds")
    raw = "|".join((recommendation_id, symbol.upper(), event_type, stamp))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def scan_active_recommendations(
    *,
    records: list[dict[str, Any]],
    download_history: Callable[..., pd.DataFrame | None],
    connect: Callable[[], Any],
    now: datetime | None = None,
    recipients: list[str] | None = None,
) -> dict[str, int]:
    """Persist the first terminal event and a durable completed-bar watermark."""
    current = _utc(now or datetime.now(UTC))
    recipient_ids = sorted({str(value).strip() for value in (recipients or []) if str(value).strip()})
    counts = {"active": 0, "bars": 0, "inserted": 0, "ambiguous": 0, "data_gaps": 0, "errors": 0}

    for record in records:
        if str(record.get("status", "")).upper() != "ACTIVE":
            continue
        counts["active"] += 1
        symbol = str(record.get("symbol", "")).upper().strip()
        rec_id = str(record.get("id", "")).strip()
        if not symbol or not rec_id:
            counts["errors"] += 1
            continue

        try:
            entry = float(record.get("entry_price") or 0)
            target = float(record.get("target_price") or 0)
            stop = float(record.get("stop_price") or 0)
            if entry <= 0 or target <= 0 or stop <= 0:
                raise ValueError("invalid recommendation price levels")
            created = pd.Timestamp(record["created_at"])
            if created.tzinfo is None:
                created = created.tz_localize("UTC")
            created_utc = created.to_pydatetime().astimezone(UTC)

            # Match the adjusted-price basis used when Swing entry quotes and levels are created.
            frame = download_history(symbol, period="5d", interval="5m", auto_adjust=True)
            data_received_at = datetime.now(UTC)
            if frame is None or frame.empty:
                # Do not advance the watermark when the provider has no usable bars.
                counts["data_gaps"] += 1
                continue
            detection_time = max(current, data_received_at)
            bars = completed_regular_session_bars(frame, detection_time)
            counts["bars"] += len(bars)

            with connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT 1 FROM public.swing_alert_outbox WHERE recommendation_id=%s LIMIT 1",
                        (rec_id,),
                    )
                    already_terminal = cur.fetchone() is not None
                    cur.execute(
                        "SELECT last_bar_close_at FROM public.swing_closeout_scan_state WHERE recommendation_id=%s",
                        (rec_id,),
                    )
                    state_row = cur.fetchone()
                if already_terminal:
                    continue

                last_processed = _utc(state_row[0]) if state_row and state_row[0] else None
                latest_processed = last_processed
                inserted_event = False
                inserted_type = None

                for opened, row in bars:
                    closed = opened + BAR_INTERVAL
                    # Skip a candle that started before the recommendation existed:
                    # its high/low may have occurred before the entry was available.
                    if not bar_starts_after_recommendation(opened, created_utc):
                        continue
                    # Replay exactly the last processed bar to tolerate delayed provider updates.
                    if not should_replay_bar(closed, last_processed):
                        continue
                    latest_processed = max(latest_processed, closed) if latest_processed else closed
                    event_type = classify_bar(row, target, stop)
                    if event_type is None:
                        continue

                    key = _event_key(rec_id, symbol, event_type, closed)
                    payload = {
                        "symbol": symbol,
                        "entry_price": entry,
                        "target_price": target,
                        "stop_price": stop,
                        "bar_high": float(row["High"]),
                        "bar_low": float(row["Low"]),
                        "bar_close": float(row["Close"]),
                        "condition_at": closed.isoformat(),
                        "data_received_at": data_received_at.isoformat(),
                        "detected_at": detection_time.isoformat(),
                        "detection_latency_seconds": round((detection_time - closed).total_seconds(), 3),
                    }
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO public.swing_alert_outbox
                              (event_key,recommendation_id,symbol,event_type,bar_open_at,
                               bar_close_at,state,payload,created_at,updated_at)
                            VALUES (%s,%s,%s,%s,%s,%s,'PENDING',%s::jsonb,NOW(),NOW())
                            ON CONFLICT DO NOTHING RETURNING event_key
                            """,
                            (key, rec_id, symbol, event_type, opened, closed, json.dumps(payload)),
                        )
                        inserted_event = cur.fetchone() is not None

                    if inserted_event:
                        # Close the recommendation atomically with its durable event.
                        # This prevents the legacy daily updater from sending a duplicate.
                        closed_record = dict(record)
                        result_price = target if event_type == "TARGET" else stop if event_type == "STOP" else float(row["Close"])
                        pnl = round((result_price - entry) / entry * 100, 2)
                        status, result_name = {
                            "TARGET": ("TARGET_HIT", "WIN"),
                            "STOP": ("STOP_HIT", "LOSS"),
                            "AMBIGUOUS": ("AMBIGUOUS", "AMBIGUOUS"),
                        }[event_type]
                        closed_record.update({
                            "status": status,
                            "result": result_name,
                            "closed_at": closed.isoformat(),
                            "result_date": closed.astimezone(NY).date().isoformat(),
                            "result_price": result_price,
                            "result_high": float(row["High"]),
                            "result_low": float(row["Low"]),
                            "current_price": result_price if event_type in {"TARGET", "STOP"} else float(row["Close"]),
                            "price": result_price if event_type in {"TARGET", "STOP"} else float(row["Close"]),
                            "highest_price": max(float(record.get("highest_price") or entry), float(row["High"])),
                            "lowest_price": min(float(record.get("lowest_price") or entry), float(row["Low"])),
                            "last_checked_session": closed.astimezone(NY).date().isoformat(),
                            "profit_loss_pct": pnl,
                            "days_remaining": 0,
                            "closeout_event_key": key,
                            "closeout_detected_at": detection_time.isoformat(),
                            "alert_flags": dict(closed_record.get("alert_flags") or {}),
                        })
                        closed_record["alert_flags"].update({
                            "target": event_type == "TARGET",
                            "stop": event_type == "STOP",
                            "ambiguous": event_type == "AMBIGUOUS",
                        })
                        with conn.cursor() as cur:
                            cur.execute(
                                """
                                UPDATE public.recommendations
                                SET status=%s,record_data=%s::jsonb,updated_at=NOW()
                                WHERE id=%s AND status='ACTIVE'
                                """,
                                (status, json.dumps(closed_record), rec_id),
                            )
                            if cur.rowcount != 1:
                                raise RuntimeError("active recommendation changed during closeout transaction")
                        if recipient_ids:
                            with conn.cursor() as cur:
                                cur.executemany(
                                    """
                                    INSERT INTO public.swing_alert_deliveries
                                      (event_key,chat_id,state,created_at,updated_at)
                                    VALUES (%s,%s,'PENDING',NOW(),NOW())
                                    ON CONFLICT (event_key,chat_id) DO NOTHING
                                    """,
                                    [(key, chat_id) for chat_id in recipient_ids],
                                )
                        else:
                            with conn.cursor() as cur:
                                cur.execute(
                                    """UPDATE public.swing_alert_outbox
                                       SET state='FAILED',last_error='no Telegram recipients configured',updated_at=NOW()
                                       WHERE event_key=%s""",
                                    (key,),
                                )
                        inserted_type = event_type
                    break

                # Persist progress even when no level was touched; replay one bar next pass.
                if latest_processed is not None:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO public.swing_closeout_scan_state
                              (recommendation_id,symbol,last_bar_close_at,updated_at)
                            VALUES (%s,%s,%s,NOW())
                            ON CONFLICT (recommendation_id) DO UPDATE
                            SET symbol=EXCLUDED.symbol,
                                last_bar_close_at=GREATEST(
                                    public.swing_closeout_scan_state.last_bar_close_at,
                                    EXCLUDED.last_bar_close_at
                                ),
                                updated_at=NOW()
                            """,
                            (rec_id, symbol, latest_processed),
                        )
                conn.commit()

                if inserted_event:
                    counts["inserted"] += 1
                    if inserted_type == "AMBIGUOUS":
                        counts["ambiguous"] += 1
        except Exception:
            counts["errors"] += 1
    return counts


def mark_orphaned_deliveries_unknown(connect: Callable[[], Any]) -> int:
    """Quarantine any in-flight recipient send after process restart."""
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE public.swing_alert_deliveries
                SET state='UNKNOWN',
                    last_error=COALESCE(last_error,'process restarted during Telegram send; reconcile manually'),
                    updated_at=NOW()
                WHERE state='SENDING'
                """
            )
            count = cur.rowcount
            cur.execute(
                """
                UPDATE public.swing_alert_outbox o
                SET state='UNKNOWN', updated_at=NOW(),
                    last_error=COALESCE(o.last_error,'one or more recipient sends require reconciliation')
                WHERE o.state='SENDING'
                  AND EXISTS (
                    SELECT 1 FROM public.swing_alert_deliveries d
                    WHERE d.event_key=o.event_key AND d.state='UNKNOWN'
                  )
                """
            )
        conn.commit()
    return count


def dispatch_pending_deliveries(
    *,
    connect: Callable[[], Any],
    send_message: Callable[[str, str], Any],
    limit: int = 20,
) -> dict[str, int]:
    """One automatic send attempt per recipient/event; ambiguous results become UNKNOWN."""
    result = {"claimed": 0, "sent": 0, "unknown": 0, "failed": 0}
    for _ in range(max(0, int(limit))):
        with connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    WITH candidate AS (
                      SELECT d.event_key,d.chat_id
                      FROM public.swing_alert_deliveries d
                      WHERE d.state='PENDING'
                      ORDER BY d.created_at
                      FOR UPDATE SKIP LOCKED LIMIT 1
                    )
                    UPDATE public.swing_alert_deliveries d
                    SET state='SENDING',send_started_at=NOW(),updated_at=NOW()
                    FROM candidate c
                    WHERE d.event_key=c.event_key AND d.chat_id=c.chat_id
                    RETURNING d.event_key,d.chat_id
                    """
                )
                claimed = cur.fetchone()
                if claimed is None:
                    conn.commit()
                    break
                event_key, chat_id = claimed
                cur.execute(
                    "SELECT symbol,event_type,payload FROM public.swing_alert_outbox WHERE event_key=%s",
                    (event_key,),
                )
                event = cur.fetchone()
                cur.execute(
                    "UPDATE public.swing_alert_outbox SET state='SENDING',updated_at=NOW() WHERE event_key=%s",
                    (event_key,),
                )
            conn.commit()

        result["claimed"] += 1
        if event is None:
            state, message_id, error = "FAILED", None, "outbox event missing"
        else:
            symbol, event_type, payload = event
            payload = payload if isinstance(payload, dict) else json.loads(payload)
            try:
                response = send_message(chat_id, _format_closeout_message(symbol, event_type, payload))
                if response and response.get("ok") is True:
                    raw_message_id = response.get("result", {}).get("message_id")
                    if raw_message_id is None:
                        state, message_id, error = "UNKNOWN", None, "Telegram accepted response without a message_id"
                    else:
                        state, message_id, error = "SENT", str(raw_message_id), None
                else:
                    state, message_id, error = "UNKNOWN", None, "Telegram acceptance could not be confirmed"
            except Exception as exc:
                state, message_id, error = "UNKNOWN", None, str(exc)[:500]

        with connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE public.swing_alert_deliveries
                    SET state=%s,telegram_message_id=%s,last_error=%s,updated_at=NOW(),
                        sent_at=CASE WHEN %s='SENT' THEN NOW() ELSE sent_at END
                    WHERE event_key=%s AND chat_id=%s
                    """,
                    (state, message_id, error, state, event_key, chat_id),
                )
                cur.execute(
                    """
                    SELECT COUNT(*),COUNT(*) FILTER (WHERE state='SENT'),
                           COUNT(*) FILTER (WHERE state='UNKNOWN'),
                           COUNT(*) FILTER (WHERE state='FAILED'),
                           COUNT(*) FILTER (WHERE state IN ('PENDING','SENDING'))
                    FROM public.swing_alert_deliveries WHERE event_key=%s
                    """,
                    (event_key,),
                )
                total, sent, unknown, failed, outstanding = cur.fetchone()
                if total and outstanding == 0:
                    aggregate = "SENT" if sent == total else "UNKNOWN" if unknown else "FAILED"
                    cur.execute(
                        """
                        UPDATE public.swing_alert_outbox SET state=%s,updated_at=NOW(),
                            sent_at=CASE WHEN %s='SENT' THEN NOW() ELSE sent_at END
                        WHERE event_key=%s
                        """,
                        (aggregate, aggregate, event_key),
                    )
            conn.commit()
        result[state.lower()] += 1
    return result


def _format_closeout_message(symbol: str, event_type: str, payload: dict[str, Any]) -> str:
    title = {
        "TARGET": "🎯 تحقق الهدف",
        "STOP": "🛑 تحقق وقف الخسارة",
        "AMBIGUOUS": "⚠️ نتيجة ملتبسة",
    }.get(event_type, "تنبيه متابعة")
    return (
        f"{title}: {symbol}\n"
        f"الدخول: ${float(payload.get('entry_price') or 0):.2f}\n"
        f"الهدف: ${float(payload.get('target_price') or 0):.2f}\n"
        f"الوقف: ${float(payload.get('stop_price') or 0):.2f}\n"
        f"إغلاق الشمعة: {payload.get('condition_at','غير متاح')}\n"
        "متابعة افتراضية فقط — لم يتم إرسال أي أمر تداول."
    )
