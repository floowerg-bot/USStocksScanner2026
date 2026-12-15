"""Research-only structural target selection for ODR; not wired into production."""
from __future__ import annotations

import math
import pandas as pd


def select_structural_target(
    bars_15m: pd.DataFrame,
    signal_at,
    entry: float,
    stop: float,
    *,
    min_rr: float = 1.5,
    lookback_sessions: int = 20,
    pivot_left: int = 2,
    pivot_right: int = 2,
    cluster_pct: float = 0.0008,
):
    """Select the nearest confirmed overhead resistance known at signal time.

    Inputs are 15-minute OHLC bars indexed by their UTC start timestamp.
    A bar is usable only after its full 15-minute interval has completed.
    Candidate levels are confirmed 15m pivot highs and the previous completed
    regular-session high. No percentage-based target or opening-price fallback
    is used. If the nearest resistance does not meet min_rr, reject the setup.
    """
    if not isinstance(bars_15m, pd.DataFrame) or bars_15m.empty:
        return {"accepted": False, "target": None, "risk_reward": None, "reason": "No historical resistance data"}
    if not isinstance(bars_15m.index, pd.DatetimeIndex) or bars_15m.index.tz is None:
        raise ValueError("bars_15m must have a timezone-aware DatetimeIndex")
    entry, stop = float(entry), float(stop)
    if not (math.isfinite(entry) and math.isfinite(stop) and entry > stop > 0):
        raise ValueError("Require finite prices with entry > stop > 0")
    if min_rr <= 0 or lookback_sessions < 1 or pivot_left < 1 or pivot_right < 1:
        raise ValueError("Invalid structural target parameters")

    signal = pd.Timestamp(signal_at)
    if signal.tzinfo is None:
        raise ValueError("signal_at must be timezone-aware")
    signal = signal.tz_convert("UTC")
    frame = bars_15m.sort_index()
    completed = frame.loc[frame.index + pd.Timedelta(minutes=15) <= signal]
    if completed.empty:
        return {"accepted": False, "target": None, "risk_reward": None, "reason": "No completed 15m bars"}

    ny_dates = completed.index.tz_convert("America/New_York").date
    sessions = list(pd.Index(ny_dates).unique())
    selected_sessions = set(sessions[-lookback_sessions:])
    completed = completed.loc[[d in selected_sessions for d in ny_dates]]
    ny_dates = completed.index.tz_convert("America/New_York").date
    highs = pd.to_numeric(completed["high"], errors="coerce").to_numpy()
    candidates = []

    # A pivot is usable only after pivot_right subsequent 15m bars completed.
    for i in range(pivot_left, len(completed) - pivot_right):
        level = highs[i]
        left = highs[i-pivot_left:i]
        right = highs[i+1:i+pivot_right+1]
        if not math.isfinite(float(level)):
            continue
        if level >= max(left) and level > max(right) and level > entry:
            zone_top = max(float(completed["open"].iloc[i]), float(completed["close"].iloc[i]))
            if zone_top > entry:
                candidates.append((zone_top, "confirmed_15m_resistance_zone"))

    signal_date = signal.tz_convert("America/New_York").date()
    prior_mask = [d < signal_date for d in ny_dates]
    prior = completed.loc[prior_mask]
    if not prior.empty:
        prior_dates = prior.index.tz_convert("America/New_York").date
        previous_date = prior_dates[-1]
        previous = prior.loc[[d == previous_date for d in prior_dates]]
        peak_index = pd.to_numeric(previous["high"], errors="coerce").idxmax()
        previous_zone_top = max(float(previous.loc[peak_index, "open"]), float(previous.loc[peak_index, "close"]))
        if math.isfinite(previous_zone_top) and previous_zone_top > entry:
            candidates.append((previous_zone_top, "previous_session_resistance_zone"))

    if not candidates:
        return {"accepted": False, "target": None, "risk_reward": None, "reason": "No overhead structural resistance"}

    candidates.sort(key=lambda item: item[0])
    clustered = []
    for level, source in candidates:
        if not clustered or (level - clustered[-1][0]) / clustered[-1][0] > cluster_pct:
            clustered.append([level, source])
        elif level > clustered[-1][0]:
            clustered[-1] = [level, source]

    target, source = clustered[0]
    rr = (target - entry) / (entry - stop)
    if rr < min_rr:
        return {
            "accepted": False, "target": round(target, 6),
            "risk_reward": round(rr, 4), "source": source,
            "reason": "Nearest structural resistance has insufficient reward/risk",
        }
    return {
        "accepted": True, "target": round(target, 6),
        "risk_reward": round(rr, 4), "source": source,
        "reason": "Nearest confirmed overhead structural resistance",
    }
