"""Independent post-target continuation and re-entry intelligence.

This module is deliberately isolated from ODR and existing recommendation logic.
It is analytical only: no broker orders are created or submitted.
All evaluations require timezone-aware, closed Alpaca 1-minute bars.
"""
import json
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import intraday_state as state

NY = ZoneInfo("America/New_York")
TABLE_CYCLES = "intraday_reentry_cycles"
TABLE_EVENTS = "intraday_reentry_events"

EVENT_TYPES = {
    "CONTINUATION", "PULLBACK_WATCH", "REENTRY_FORMING",
    "REENTRY_CONFIRMED", "STRONG_STRONG_BUY", "CHASE_WARNING",
    "INVALIDATED", "EXPIRED",
}


def _finite(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _clean_closed_bars(data, now=None):
    if not isinstance(data, pd.DataFrame) or data.empty:
        return None
    required = ["Open", "High", "Low", "Close", "Volume"]
    if not all(col in data.columns for col in required):
        return None
    if not isinstance(data.index, pd.DatetimeIndex) or data.index.tz is None:
        return None
    frame = data[required].copy()
    frame.index = frame.index.tz_convert("UTC")
    for col in required:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.dropna().sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    frame = frame[
        (frame.Open > 0) & (frame.High >= frame.Low) &
        (frame.High >= frame.Open) & (frame.High >= frame.Close) &
        (frame.Low <= frame.Open) & (frame.Low <= frame.Close) &
        (frame.Volume >= 0)
    ]
    ny = frame.index.tz_convert(NY)
    minute = ny.hour * 60 + ny.minute
    frame = frame.loc[(minute >= 570) & (minute < 960)]
    if now is not None:
        stamp = pd.Timestamp(now)
        if stamp.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        # Alpaca timestamps mark the start of a minute. A bar is closed only
        # once its end time is no later than now.
        cutoff = stamp.tz_convert("UTC") - pd.Timedelta(minutes=1)
        frame = frame.loc[frame.index <= cutoff]
    return frame if len(frame) else None


def _indicators(frame):
    prev_close = frame.Close.shift(1)
    tr = pd.concat([
        frame.High - frame.Low,
        (frame.High - prev_close).abs(),
        (frame.Low - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    delta = frame.Close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    rsi = (100 - 100 / (1 + rs)).mask((loss == 0) & (gain > 0), 100)
    typical = (frame.High + frame.Low + frame.Close) / 3
    session_key = frame.index.tz_convert(NY).date
    pv = typical * frame.Volume
    cumulative_pv = pv.groupby(session_key).cumsum()
    cumulative_volume = frame.Volume.groupby(session_key).cumsum()
    vwap = cumulative_pv / cumulative_volume.replace(0, float("nan"))
    ema9 = frame.Close.ewm(span=9, adjust=False).mean()
    ema20 = frame.Close.ewm(span=20, adjust=False).mean()
    average_volume = frame.Volume.shift(1).rolling(20, min_periods=10).mean()
    relative_volume = frame.Volume / average_volume.replace(0, float("nan"))
    return atr, rsi, vwap, ema9, ema20, relative_volume


def evaluate_reentry(data, now=None, previous_target_hit=False):
    """Evaluate one closed-bar snapshot; returns an event candidate, never an order."""
    # Never assume the final row is closed: Alpaca minute timestamps
    # identify bar start times. Use wall-clock UTC unless a historical
    # replay supplies its explicit as-of timestamp.
    if now is None:
        now = datetime.now(timezone.utc)
    if pd.Timestamp(now).tzinfo is None:
        raise ValueError("now must be timezone-aware")
    frame = _clean_closed_bars(data, now=now)
    base = {
        "execution_mode": "READ_ONLY",
        "execution_candidate": False,
        "order_submitted": False,
        "signal_at": None,
        "bar_at": None,
    }
    if frame is None or len(frame) < 30:
        return {**base, "event": "NONE", "reason": "Need at least 30 closed 1-minute bars"}
    atr, rsi, vwap, ema9, ema20, relvol = _indicators(frame)
    close = _finite(frame.Close.iloc[-1])
    a = _finite(atr.iloc[-1])
    rv = _finite(relvol.iloc[-1])
    r = _finite(rsi.iloc[-1])
    vw = _finite(vwap.iloc[-1])
    e9, e20 = _finite(ema9.iloc[-1]), _finite(ema20.iloc[-1])
    if not all(x is not None for x in (close, a, rv, r, vw, e9, e20)) or a <= 0:
        return {**base, "event": "NONE", "reason": "Indicators unavailable"}
    prior_high = float(frame.High.iloc[-6:-1].max())
    prior_low = float(frame.Low.iloc[-6:-1].min())
    prev_close = float(frame.Close.iloc[-2])
    distance_atr = (close - vw) / a
    trend = close > e9 > e20
    momentum = close > prev_close and r >= 55 and r > float(rsi.iloc[-2])
    volume_ok = rv >= 1.20
    breakout = close > prior_high
    reclaim = prev_close <= vw and close > vw
    pullback_zone = close >= vw - 0.35 * a and close <= vw + 0.45 * a
    higher_low = float(frame.Low.tail(3).min()) > float(frame.Low.iloc[-6:-3].min())
    extended = distance_atr > 1.20
    score = (
        20 * int(trend) + 15 * int(momentum) + 15 * int(volume_ok) +
        15 * int(breakout or reclaim) + 15 * int(close > vw and higher_low) +
        10 * int(distance_atr <= 1.20) + 10 * int(r < 75)
    )
    event = "NONE"
    reason = "No qualified continuation or re-entry event"
    if extended and momentum:
        event, reason = "CHASE_WARNING", "Price is extended from VWAP; do not chase"
    elif previous_target_hit and trend and close > vw and not extended:
        event, reason = "CONTINUATION", "Uptrend remains intact after prior target"
    elif previous_target_hit and pullback_zone and trend and higher_low:
        event, reason = "PULLBACK_WATCH", "Controlled pullback near VWAP with structure intact"
    # Re-entry classifications are valid only inside a cycle that was
    # explicitly started after the original recommendation target was hit.
    # This prevents an ordinary first-entry setup from being mislabeled as
    # a post-target STRONG STRONG BUY re-entry.
    if previous_target_hit and trend and momentum and (breakout or reclaim) and volume_ok and not extended:
        event, reason = "REENTRY_CONFIRMED", "Post-target trend, momentum, volume and reclaim/breakout confirmed"
    if previous_target_hit and score >= 90 and trend and momentum and volume_ok and breakout and close > vw and not extended and r < 75:
        event, reason = "STRONG_STRONG_BUY", "Exceptional post-target multi-factor confirmation with no chase extension"
    entry = close if event in {"REENTRY_CONFIRMED", "STRONG_STRONG_BUY"} else None
    stop = min(prior_low, float(frame.Low.tail(3).min())) - 0.25 * a if entry else None
    target = entry + 2 * (entry - stop) if entry and stop and entry > stop else None
    rr = (target - entry) / (entry - stop) if target and stop and entry > stop else None
    if entry and (not stop or stop <= 0 or rr < 1.5):
        event, reason, entry, stop, target, rr = "REENTRY_FORMING", "Setup lacks a valid minimum reward/risk level", None, None, None, None
    bar_at = frame.index[-1]
    signal_at = bar_at + pd.Timedelta(minutes=1)
    return {
        **base, "event": event, "reason": reason,
        "symbol_indicators": {
            "price": round(close, 4), "vwap": round(vw, 4),
            "atr": round(a, 4), "rsi": round(r, 2),
            "relative_volume": round(rv, 2), "distance_from_vwap_atr": round(distance_atr, 2),
            "trend_bullish": trend, "momentum_bullish": momentum,
            "breakout": breakout, "vwap_reclaim": reclaim,
            "higher_low": higher_low, "score": int(score),
        },
        "entry_price": round(entry, 4) if entry else None,
        "stop_loss": round(stop, 4) if stop else None,
        "target_price": round(target, 4) if target else None,
        "risk_reward": round(rr, 2) if rr else None,
        "bar_at": bar_at.isoformat(),
        "signal_at": signal_at.isoformat(),
    }


def initialize_reentry_storage():
    statements = [
        f"""CREATE TABLE IF NOT EXISTS {TABLE_CYCLES} (
            id BIGSERIAL PRIMARY KEY, account_scope TEXT NOT NULL,
            symbol TEXT NOT NULL, session_date DATE NOT NULL,
            cycle_no INTEGER NOT NULL, origin TEXT NOT NULL DEFAULT 'POST_TARGET',
            status TEXT NOT NULL DEFAULT 'MONITORING',
            started_at TIMESTAMPTZ NOT NULL, ended_at TIMESTAMPTZ,
            latest_price NUMERIC(20,6), metrics JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(account_scope,symbol,session_date,cycle_no))""",
        f"""CREATE TABLE IF NOT EXISTS {TABLE_EVENTS} (
            id BIGSERIAL PRIMARY KEY, account_scope TEXT NOT NULL,
            cycle_id BIGINT NOT NULL REFERENCES {TABLE_CYCLES}(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL, bar_at TIMESTAMPTZ NOT NULL,
            signal_at TIMESTAMPTZ NOT NULL, price NUMERIC(20,6) NOT NULL,
            score INTEGER, payload JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(cycle_id,event_type,bar_at))""",
        f"CREATE INDEX IF NOT EXISTS idx_reentry_cycles_monitor ON {TABLE_CYCLES}(account_scope,status,symbol)",
        f"CREATE INDEX IF NOT EXISTS idx_reentry_events_cycle ON {TABLE_EVENTS}(cycle_id,signal_at DESC)",
    ]
    with state._connect() as conn:
        with conn.cursor() as cur:
            for sql in statements:
                cur.execute(sql)
    return {"success": True, "tables": [TABLE_CYCLES, TABLE_EVENTS]}


def start_reentry_cycle(symbol, started_at=None, origin="POST_TARGET"):
    stamp = pd.Timestamp(started_at or datetime.now(NY))
    if stamp.tzinfo is None:
        raise ValueError("started_at must be timezone-aware")
    symbol = str(symbol).strip().upper()
    if not symbol or len(symbol) > 20:
        raise ValueError("Invalid symbol")
    origin = str(origin).strip().upper()
    if origin not in {"POST_TARGET", "ODR", "RECOMMENDATION"}:
        raise ValueError("Invalid cycle origin")
    with state._connect() as conn:
        with conn.cursor() as cur:
            account_scope = state._account_scope()
            session_date = stamp.tz_convert(NY).date()
            # Serialize cycle numbering per account/symbol/session to avoid
            # concurrent workers allocating the same cycle number.
            lock_key = f"{account_scope}:{symbol}:{session_date.isoformat()}"
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (lock_key,))
            cur.execute(
                f"""SELECT COALESCE(MAX(cycle_no),0)+1 AS next_cycle_no
                FROM {TABLE_CYCLES}
                WHERE account_scope=%s AND symbol=%s AND session_date=%s""",
                (account_scope, symbol, session_date),
            )
            cycle_no = int(cur.fetchone()["next_cycle_no"])
            cur.execute(
                f"""INSERT INTO {TABLE_CYCLES}
                (account_scope,symbol,session_date,cycle_no,origin,started_at)
                VALUES(%s,%s,%s,%s,%s,%s) RETURNING id""",
                (account_scope, symbol, session_date, cycle_no, origin, stamp.to_pydatetime()),
            )
            cycle_id = int(cur.fetchone()["id"])
    return {"cycle_id": cycle_id, "cycle_no": cycle_no, "symbol": symbol}


def record_reentry_event(cycle_id, result):
    if not isinstance(result, dict):
        raise ValueError("result must be a dictionary")
    event = str(result.get("event", "")).upper()
    if event not in EVENT_TYPES:
        raise ValueError("Unsupported re-entry event")
    metrics = result.get("symbol_indicators") or {}
    price = _finite(metrics.get("price"))
    bar_at = pd.Timestamp(result.get("bar_at"))
    signal_at = pd.Timestamp(result.get("signal_at"))
    if price is None or bar_at.tzinfo is None or signal_at.tzinfo is None:
        raise ValueError("Valid price and timezone-aware bar/signal timestamps required")
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT id FROM {TABLE_CYCLES} WHERE id=%s AND account_scope=%s AND status='MONITORING'",
                (int(cycle_id), state._account_scope()),
            )
            if cur.fetchone() is None:
                raise LookupError("Monitoring re-entry cycle was not found for this account")
            cur.execute(
                f"""INSERT INTO {TABLE_EVENTS}
                (account_scope,cycle_id,event_type,bar_at,signal_at,price,score,payload)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                ON CONFLICT(cycle_id,event_type,bar_at) DO NOTHING
                RETURNING id""",
                (state._account_scope(), int(cycle_id), event, bar_at.to_pydatetime(),
                 signal_at.to_pydatetime(), price, metrics.get("score"),
                 json.dumps(result, ensure_ascii=False, default=str)),
            )
            row = cur.fetchone()
            inserted = bool(row)
            if inserted:
                cur.execute(
                    f"UPDATE {TABLE_CYCLES} SET latest_price=%s,metrics=%s::jsonb,updated_at=NOW() WHERE id=%s AND account_scope=%s",
                    (price, json.dumps(metrics, ensure_ascii=False, default=str),
                     int(cycle_id), state._account_scope()),
                )
    return {"saved": inserted, "duplicate": not inserted, "event": event}


def get_reentry_cycles(status="MONITORING", limit=100):
    if status not in {"MONITORING", "CLOSED", "INVALIDATED", "EXPIRED"}:
        raise ValueError("Invalid cycle status")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT * FROM {TABLE_CYCLES}
                WHERE account_scope=%s AND status=%s
                ORDER BY started_at DESC LIMIT %s""",
                (state._account_scope(), status, limit),
            )
            return cur.fetchall()
