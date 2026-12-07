"""Independent post-target continuation and re-entry intelligence.

This module is deliberately isolated from ODR and existing recommendation logic.
It is analytical only: no broker orders are created or submitted.
All evaluations require timezone-aware, closed Alpaca 1-minute bars.
"""
import json
import math
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import intraday_state as state

NY = ZoneInfo("America/New_York")


def post_target_reentry_enabled(value=None):
    """Return whether the opt-in IN-035 feature flag is explicitly enabled."""
    raw = os.getenv("ENABLE_POST_TARGET_REENTRY", "false") if value is None else value
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}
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
    elif previous_target_hit and pullback_zone and trend and higher_low:
        event, reason = "PULLBACK_WATCH", "Controlled pullback near VWAP with structure intact"
        if momentum and close > vw:
            event, reason = "REENTRY_FORMING", "Pullback is stabilizing; early momentum is returning, await full confirmation"
    elif previous_target_hit and trend and close > vw and not extended:
        event, reason = "CONTINUATION", "Uptrend remains intact after prior target"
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
        f"ALTER TABLE {TABLE_CYCLES} ADD COLUMN IF NOT EXISTS recommendation_id BIGINT",
        f"ALTER TABLE {TABLE_CYCLES} ADD COLUMN IF NOT EXISTS origin_signal TEXT",
        f"ALTER TABLE {TABLE_CYCLES} ADD COLUMN IF NOT EXISTS target_hit_at TIMESTAMPTZ",
        f"CREATE UNIQUE INDEX IF NOT EXISTS idx_reentry_cycle_recommendation ON {TABLE_CYCLES}(account_scope,recommendation_id) WHERE recommendation_id IS NOT NULL",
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


def start_post_target_cycle(recommendation):
    """Create exactly one re-entry cycle from a persisted TARGET_HIT recommendation."""
    if not isinstance(recommendation, dict):
        raise ValueError("recommendation must be a mapping")
    if str(recommendation.get("status", "")).upper() != "TARGET_HIT":
        raise ValueError("Only TARGET_HIT recommendations can start re-entry cycles")
    recommendation_id = recommendation.get("id")
    symbol = str(recommendation.get("symbol") or "").strip().upper()
    target_hit_at = recommendation.get("target_hit_at")
    if isinstance(target_hit_at, str):
        target_hit_at = datetime.fromisoformat(target_hit_at.replace("Z", "+00:00"))
    if not isinstance(recommendation_id, int) or isinstance(recommendation_id, bool):
        raise ValueError("Persisted recommendation id is required")
    if not symbol or len(symbol) > 20:
        raise ValueError("Invalid recommendation symbol")
    if not isinstance(target_hit_at, datetime) or target_hit_at.tzinfo is None:
        raise ValueError("Timezone-aware target_hit_at is required")
    stamp = pd.Timestamp(target_hit_at).tz_convert(NY)
    session_date = stamp.date()
    account_scope = state._account_scope()
    with state._connect() as conn:
        with conn.cursor() as cur:
            lock_key = f"{account_scope}:recommendation:{recommendation_id}"
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (lock_key,))
            cur.execute(
                f"SELECT id,cycle_no FROM {TABLE_CYCLES} WHERE account_scope=%s AND recommendation_id=%s",
                (account_scope, recommendation_id),
            )
            existing = cur.fetchone()
            if existing:
                return {"created": False, "cycle_id": int(existing["id"]),
                        "cycle_no": int(existing["cycle_no"]), "symbol": symbol}
            cur.execute(
                f"""SELECT COALESCE(MAX(cycle_no),0)+1 AS next_cycle_no
                FROM {TABLE_CYCLES}
                WHERE account_scope=%s AND symbol=%s AND session_date=%s""",
                (account_scope, symbol, session_date),
            )
            cycle_no = int(cur.fetchone()["next_cycle_no"])
            cur.execute(
                f"""INSERT INTO {TABLE_CYCLES}
                (account_scope,symbol,session_date,cycle_no,origin,
                 recommendation_id,origin_signal,target_hit_at,started_at)
                VALUES(%s,%s,%s,%s,'POST_TARGET',%s,%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING id""",
                (account_scope, symbol, session_date, cycle_no, recommendation_id,
                 str(recommendation.get("signal") or "").upper(),
                 stamp.to_pydatetime(), stamp.to_pydatetime()),
            )
            row = cur.fetchone()
            if row:
                return {"created": True, "cycle_id": int(row["id"]),
                        "cycle_no": cycle_no, "symbol": symbol}
            cur.execute(
                f"SELECT id,cycle_no FROM {TABLE_CYCLES} WHERE account_scope=%s AND recommendation_id=%s",
                (account_scope, recommendation_id),
            )
            row = cur.fetchone()
            if not row:
                raise RuntimeError("Unable to create or recover target-hit re-entry cycle")
            return {"created": False, "cycle_id": int(row["id"]),
                    "cycle_no": int(row["cycle_no"]), "symbol": symbol}


def scan_post_target_reentries(now=None, fetch_bars=None):
    """Create cycles from stored target hits and evaluate active cycles using closed Alpaca 1m bars."""
    stamp = pd.Timestamp(now or datetime.now(timezone.utc))
    if stamp.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    stamp = stamp.tz_convert("UTC")
    from intraday_recommendations import get_intraday_recommendations

    recommendations = get_intraday_recommendations(status="TARGET_HIT", limit=1000)
    created = []
    for row in recommendations:
        hit_at = row.get("target_hit_at")
        if isinstance(hit_at, str):
            try:
                hit_at = datetime.fromisoformat(hit_at.replace("Z", "+00:00"))
            except ValueError:
                continue
        if not isinstance(hit_at, datetime) or hit_at.tzinfo is None:
            continue
        # Re-entry monitoring is short-lived; old target hits are not revived.
        if stamp - pd.Timestamp(hit_at).tz_convert("UTC") > pd.Timedelta(days=5):
            continue
        try:
            created.append(start_post_target_cycle(row))
        except Exception:
            # A malformed historical record must not block other symbols.
            continue

    expire_stale_reentry_cycles(now=stamp.to_pydatetime(), max_age_days=5)
    cycles = get_reentry_cycles(status="MONITORING", limit=500)
    if not cycles:
        return {
            "success": True,
            "cycles_created": sum(bool(x.get("created")) for x in created),
            "cycles_existing": sum(not bool(x.get("created")) for x in created),
            "checked_symbols": [], "alerts": [], "errors": [],
            "orders_submitted": 0, "execution_mode": "READ_ONLY",
        }
    from intraday_engine import get_stock_bars, remove_unclosed_candle
    alerts = []
    checked = []
    errors = []
    fetcher = fetch_bars or get_stock_bars
    for cycle in cycles:
        symbol = str(cycle.get("symbol") or "").upper()
        started_at = cycle.get("started_at")
        if not symbol or not isinstance(started_at, datetime) or started_at.tzinfo is None:
            errors.append({"symbol": symbol or "UNKNOWN", "reason": "Invalid cycle metadata"})
            continue
        start_at = max(pd.Timestamp(started_at).tz_convert("UTC"), stamp - pd.Timedelta(days=3))
        if start_at >= stamp:
            continue
        try:
            frame = fetcher(
                symbol=symbol, timeframe="1Min", limit=1000,
                start=start_at.isoformat(), end=stamp.isoformat(),
            )
            frame = remove_unclosed_candle(frame, "1Min", now=stamp.to_pydatetime())
            result = evaluate_reentry(frame, now=stamp.to_pydatetime(), previous_target_hit=True)
            checked.append(symbol)
            if result.get("event") in EVENT_TYPES and result.get("event") != "NONE":
                saved = record_reentry_event(int(cycle["id"]), result)
                if saved.get("saved"):
                    alerts.append({"symbol": symbol, "cycle_id": int(cycle["id"]), **result})
        except Exception as exc:
            errors.append({"symbol": symbol, "reason": str(exc)[:300]})
    return {
        "success": not errors,
        "cycles_created": sum(bool(x.get("created")) for x in created),
        "cycles_existing": sum(not bool(x.get("created")) for x in created),
        "checked_symbols": sorted(set(checked)),
        "alerts": alerts,
        "errors": errors,
        "orders_submitted": 0,
        "execution_mode": "READ_ONLY",
    }


def format_reentry_alert(item):
    """Compact bilingual-safe Telegram alert; never presents a broker order."""
    labels = {
        "CONTINUATION": "🟢 CONTINUATION",
        "PULLBACK_WATCH": "🟡 PULLBACK WATCH",
        "REENTRY_FORMING": "🟠 RE-ENTRY FORMING",
        "REENTRY_CONFIRMED": "🔵 RE-ENTRY CONFIRMED",
        "STRONG_STRONG_BUY": "🏆 STRONG STRONG BUY RE-ENTRY",
        "CHASE_WARNING": "⚠️ CHASE WARNING",
    }
    event = str(item.get("event") or "NONE").upper()
    metrics = item.get("symbol_indicators") or {}
    lines = [
        labels.get(event, event),
        f"Symbol: {item.get('symbol', 'N/A')}",
        f"Price: {metrics.get('price', 'N/A')}",
        f"RSI: {metrics.get('rsi', 'N/A')} | RelVol: {metrics.get('relative_volume', 'N/A')}x",
        f"VWAP: {metrics.get('vwap', 'N/A')} | Score: {metrics.get('score', 'N/A')}",
        f"Reason: {item.get('reason', 'N/A')}",
    ]
    if item.get("entry_price") is not None:
        lines.extend([
            f"Analytical Entry: {item['entry_price']}",
            f"Stop: {item.get('stop_loss', 'N/A')} | Target: {item.get('target_price', 'N/A')}",
            f"Risk/Reward: {item.get('risk_reward', 'N/A')}",
        ])
    lines.extend(["Post-target cycle | Alpaca 1m closed bars", "READ_ONLY — No orders submitted"])
    return "\\n".join(lines)


def expire_stale_reentry_cycles(now=None, max_age_days=5):
    """Close abandoned monitoring cycles after a bounded calendar-time window."""
    if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or not 1 <= max_age_days <= 30:
        raise ValueError("max_age_days must be between 1 and 30")
    stamp = pd.Timestamp(now or datetime.now(timezone.utc))
    if stamp.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    cutoff = (stamp - pd.Timedelta(days=max_age_days)).to_pydatetime()
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""UPDATE {TABLE_CYCLES}
                SET status='EXPIRED', ended_at=%s, updated_at=%s
                WHERE account_scope=%s AND status='MONITORING' AND started_at < %s""",
                (stamp.to_pydatetime(), stamp.to_pydatetime(), state._account_scope(), cutoff),
            )
            return {"expired": max(0, int(cur.rowcount or 0))}


def backtest_reentry_cycle(symbol, data, target_hit_at, slippage_bps=5.0, fee_bps=0.0, now=None):
    """Replay one post-target cycle; signal bar is never used as the entry fill."""
    symbol = str(symbol or "").strip().upper()
    if not symbol or len(symbol) > 20:
        raise ValueError("Invalid symbol")
    hit = pd.Timestamp(target_hit_at)
    if hit.tzinfo is None:
        raise ValueError("target_hit_at must be timezone-aware")
    for name, value in (("slippage_bps", slippage_bps), ("fee_bps", fee_bps)):
        number = _finite(value)
        if number is None or number < 0 or number > 500:
            raise ValueError(f"Invalid {name}")
    as_of = now or datetime.now(timezone.utc)
    if pd.Timestamp(as_of).tzinfo is None:
        raise ValueError("now must be timezone-aware")
    frame = _clean_closed_bars(data, now=as_of)
    if frame is None:
        return {"symbol": symbol, "status": "NO_DATA", "trades": 0}
    hit_utc = hit.tz_convert("UTC")
    frame = frame.loc[
        (frame.index > hit_utc)
        & (frame.index < hit_utc + pd.Timedelta(days=5))
    ]
    if len(frame) < 31:
        return {"symbol": symbol, "status": "INSUFFICIENT_POST_TARGET_BARS", "trades": 0}
    slip = float(slippage_bps) / 10000.0
    fee = float(fee_bps) / 10000.0
    signal_result = None
    signal_index = None
    for i in range(29, len(frame) - 1):
        snapshot = frame.iloc[:i + 1]
        as_of = snapshot.index[-1] + pd.Timedelta(minutes=1)
        candidate = evaluate_reentry(
            snapshot, now=as_of.to_pydatetime(), previous_target_hit=True
        )
        if candidate.get("event") in {"REENTRY_CONFIRMED", "STRONG_STRONG_BUY"}:
            signal_result, signal_index = candidate, i
            break
    if signal_result is None:
        return {"symbol": symbol, "status": "NO_SIGNAL", "trades": 0}
    entry_bar = frame.iloc[signal_index + 1]
    entry_at = frame.index[signal_index + 1]
    entry = float(entry_bar.Open) * (1 + slip)
    stop = _finite(signal_result.get("stop_loss"))
    target = _finite(signal_result.get("target_price"))
    if stop is None or target is None or not stop < entry < target:
        return {
            "symbol": symbol, "status": "INVALID_NEXT_BAR_FILL", "trades": 0,
            "signal_at": signal_result.get("signal_at"),
        }
    risk = entry - stop
    if risk <= 0 or (target - entry) / risk < 1.5:
        return {"symbol": symbol, "status": "INVALID_REWARD_RISK", "trades": 0}
    exit_status, exit_raw, exit_at = "OPEN", None, None
    for stamp, bar in frame.iloc[signal_index + 1:].iterrows():
        stop_hit = float(bar.Low) <= stop
        target_hit = float(bar.High) >= target
        if stop_hit or target_hit:
            # Conservative tie-break: stop wins if both levels trade in one bar.
            exit_status = "STOP_HIT" if stop_hit else "TARGET_HIT"
            exit_raw = stop if stop_hit else target
            exit_at = stamp
            break
    exit_fill = exit_raw * (1 - slip) if exit_raw is not None else None
    return_pct = (
        ((exit_fill / entry) - 1) * 100 - 2 * float(fee_bps) / 100
        if exit_fill is not None else None
    )
    return {
        "symbol": symbol, "status": exit_status, "trades": 1,
        "event": signal_result["event"],
        "target_hit_at": hit.isoformat(),
        "signal_bar_at": signal_result.get("bar_at"),
        "signal_at": signal_result.get("signal_at"),
        "entry_at": entry_at.isoformat(),
        "entry_price": round(entry, 6),
        "stop_loss": round(stop, 6), "target_price": round(target, 6),
        "exit_at": exit_at.isoformat() if exit_at is not None else None,
        "exit_price": round(exit_fill, 6) if exit_fill is not None else None,
        "return_pct": round(return_pct, 4) if return_pct is not None else None,
        "r_multiple": round((exit_fill - entry) / risk, 4) if exit_fill is not None else None,
        "execution_mode": "READ_ONLY", "orders_submitted": 0,
    }


def run_reentry_six_month_backtest(cycles, now=None, feed="sip", progress_callback=None):
    """Run six-month Alpaca 1m replay for supplied historical target-hit cycle records."""
    if not isinstance(cycles, list) or not cycles:
        raise ValueError("A non-empty list of historical target-hit cycles is required")
    if len(cycles) > 500:
        raise ValueError("At most 500 cycles can be replayed in one job")
    selected_feed = str(feed).strip().lower()
    if selected_feed not in {"sip", "iex"}:
        raise ValueError("feed must be sip or iex")
    stamp = pd.Timestamp(now or datetime.now(timezone.utc))
    if stamp.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    end = stamp.tz_convert("UTC")
    if selected_feed == "sip":
        end -= pd.Timedelta(minutes=16)
    start = end - pd.Timedelta(days=183)
    from intraday_odr import fetch_alpaca_bars
    symbols = sorted({str(item.get("symbol") or "").strip().upper() for item in cycles})
    if any(not symbol or len(symbol) > 20 for symbol in symbols):
        raise ValueError("Every cycle must include a valid symbol")
    frames, diagnostics = {}, {}
    for symbol in symbols:
        if progress_callback:
            progress_callback({"event": "fetch_started", "symbol": symbol})
        frame, diag = fetch_alpaca_bars(
            symbol, start, end, page_limit=10000, max_pages=200, feed=selected_feed
        )
        sessions = (
            int(pd.Index(frame.index.tz_convert(NY).date).nunique())
            if frame is not None and not frame.empty else 0
        )
        span_days = (
            int((frame.index[-1] - frame.index[0]).total_seconds() // 86400)
            if frame is not None and len(frame) > 1 else 0
        )
        coverage_complete = bool(
            len(frame) >= 20000 and sessions >= 80 and span_days >= 150
        )
        diag.update({
            "sessions_found": sessions,
            "span_days": span_days,
            "coverage_complete": coverage_complete,
            "minimum_bars_required": 20000,
            "minimum_sessions_required": 80,
            "minimum_span_days_required": 150,
        })
        frames[symbol], diagnostics[symbol] = frame, diag
    results = []
    for item in cycles:
        symbol = str(item["symbol"]).strip().upper()
        hit_at = item.get("target_hit_at")
        if hit_at is None:
            results.append({"symbol": symbol, "status": "MISSING_TARGET_HIT_TIME", "trades": 0})
            continue
        result = backtest_reentry_cycle(symbol, frames[symbol], hit_at, now=end.to_pydatetime())
        result["recommendation_id"] = item.get("recommendation_id")
        results.append(result)
        if progress_callback:
            progress_callback({"event": "cycle_replayed", "symbol": symbol, "status": result["status"]})
    traded = [x for x in results if x.get("trades") == 1]
    resolved = [x for x in traded if x.get("status") in {"TARGET_HIT", "STOP_HIT"}]
    wins = sum(x["status"] == "TARGET_HIT" for x in resolved)
    coverage_complete = bool(diagnostics) and all(
        bool(item.get("coverage_complete")) for item in diagnostics.values()
    )
    return {
        "success": coverage_complete, "feed": selected_feed,
        "data_coverage_complete": coverage_complete,
        "period_start": start.isoformat(), "period_end": end.isoformat(),
        "cycles_requested": len(cycles), "cycles_with_trades": len(traded),
        "resolved_trades": len(resolved), "target_hits": wins,
        "stop_hits": sum(x["status"] == "STOP_HIT" for x in resolved),
        "win_rate_pct": round(100 * wins / len(resolved), 2) if resolved else None,
        "data_diagnostics": diagnostics, "results": results,
        "execution_mode": "READ_ONLY", "orders_submitted": 0,
    }
