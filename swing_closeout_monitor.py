"""Five-minute closeout scanner for active Swing recommendations.

This module is intentionally dependency-injected: callers provide market data,
a Neon connection factory, and active recommendation records. It never sends
Telegram messages and never changes recommendation status.
"""
from __future__ import annotations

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
        raise ValueError("bar timestamps must be timezone-aware")
    return stamp.to_pydatetime().astimezone(UTC)


def completed_regular_session_bars(frame: pd.DataFrame, now: datetime) -> list[tuple[datetime, Any]]:
    """Return only fully closed 5m bars inside the US regular session."""
    current = _utc(now)
    if frame is None or frame.empty:
        return []
    if isinstance(frame.columns, pd.MultiIndex):
        frame = frame.copy()
        frame.columns = [c[0] if isinstance(c, tuple) else c for c in frame.columns]
    required = {"High", "Low", "Close"}
    if not required.issubset(set(frame.columns)):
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


def classify_bar(row: Any, target: float, stop: float) -> str | None:
    """Classify a closed bar; never invent intrabar ordering."""
    high = float(row["High"])
    low = float(row["Low"])
    if high >= target and low <= stop:
        return "AMBIGUOUS"
    if high >= target:
        return "TARGET"
    if low <= stop:
        return "STOP"
    return None


def scan_active_recommendations(
    *,
    records: list[dict[str, Any]],
    download_history: Callable[..., pd.DataFrame | None],
    connect: Callable[[], Any],
    now: datetime | None = None,
) -> dict[str, int]:
    """Persist the first terminal event per ACTIVE recommendation.

    The caller must pass records loaded from Neon. Only ACTIVE records are
    queried. Unique recommendation/event constraints make repeated scheduler
    passes idempotent.
    """
    current = _utc(now or datetime.now(UTC))
    counts = {"active": 0, "bars": 0, "inserted": 0, "ambiguous": 0, "errors": 0}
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

            frame = download_history(symbol, period="5d", interval="5m", auto_adjust=True)
            bars = completed_regular_session_bars(frame, current)
            counts["bars"] += len(bars)
            with connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT 1 FROM public.swing_alert_outbox WHERE recommendation_id=%s LIMIT 1",
                        (rec_id,),
                    )
                    already_terminal = cur.fetchone() is not None
                if already_terminal:
                    continue

                for opened, row in bars:
                    if opened + BAR_INTERVAL <= created_utc:
                        continue
                    event_type = classify_bar(row, target, stop)
                    if not event_type:
                        continue
                    closed = opened + BAR_INTERVAL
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
                        "detected_at": current.isoformat(),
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
                            (key, rec_id, symbol, event_type, opened, closed,
                             __import__("json").dumps(payload)),
                        )
                        inserted = cur.fetchone() is not None
                    conn.commit()
                    if inserted:
                        counts["inserted"] += 1
                        if event_type == "AMBIGUOUS":
                            counts["ambiguous"] += 1
                    break
        except Exception:
            counts["errors"] += 1
    return counts


def _event_key(recommendation_id: str, symbol: str, event_type: str, bar_close: datetime) -> str:
    import hashlib
    stamp = _utc(bar_close).isoformat(timespec="seconds")
    raw = "|".join((recommendation_id, symbol, event_type, stamp))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
