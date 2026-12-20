"""Point-in-time session Volume Profile for research backtests.

Uses only bars available through each row timestamp. Volume is assigned to
the bar's typical-price bucket; this is an approximation, not exchange-level
trade-at-price data. Intended for shadow research only.
"""
from __future__ import annotations

import math
from collections import defaultdict

import pandas as pd


def calculate_session_volume_profile(
    bars: pd.DataFrame,
    value_area_fraction: float = 0.70,
) -> pd.DataFrame:
    """Return cumulative POC/VAH/VAL for each bar without future leakage."""
    required = {"Open", "High", "Low", "Close", "Volume"}
    if not isinstance(bars, pd.DataFrame) or bars.empty:
        return pd.DataFrame(columns=["POC", "VAH", "VAL"], index=getattr(bars, "index", None))
    if not required.issubset(bars.columns):
        raise ValueError("Volume Profile requires OHLCV columns")
    if not 0 < float(value_area_fraction) <= 1:
        raise ValueError("value_area_fraction must be in (0, 1]")
    if not isinstance(bars.index, pd.DatetimeIndex) or bars.index.tz is None:
        raise ValueError("Volume Profile requires timezone-aware timestamps")
    if not bars.index.is_monotonic_increasing or bars.index.has_duplicates:
        raise ValueError("Volume Profile timestamps must be ordered and unique")

    frame = bars.copy()
    for col in required:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    if frame[list(required)].isna().any().any():
        raise ValueError("Volume Profile received non-numeric OHLCV data")
    if (frame["Volume"] < 0).any() or (frame["High"] < frame["Low"]).any():
        raise ValueError("Volume Profile received invalid OHLCV data")

    ny_dates = frame.index.tz_convert("America/New_York").date
    rows = []
    current_day = None
    volume_by_bin = defaultdict(float)
    bin_size = None

    for stamp, row, session_day in zip(frame.index, frame.itertuples(), ny_dates):
        if session_day != current_day:
            current_day = session_day
            volume_by_bin = defaultdict(float)
            # Anchor the price grid using information known at the open.
            bin_size = max(abs(float(row.Open)) * 0.001, 0.01)

        typical = (float(row.High) + float(row.Low) + float(row.Close)) / 3.0
        bucket = int(math.floor(typical / bin_size + 0.5))
        volume_by_bin[bucket] += float(row.Volume)

        total = sum(volume_by_bin.values())
        if total <= 0:
            rows.append((float("nan"), float("nan"), float("nan")))
            continue

        # Deterministic POC: highest-volume bucket, then nearest to last price.
        poc_bucket = max(
            volume_by_bin,
            key=lambda key: (volume_by_bin[key], -abs(key * bin_size - float(row.Close)), -key),
        )
        low_bucket = high_bucket = poc_bucket
        covered = volume_by_bin[poc_bucket]
        target = total * float(value_area_fraction)

        while covered < target:
            lower_candidates = [key for key in volume_by_bin if key < low_bucket]
            upper_candidates = [key for key in volume_by_bin if key > high_bucket]
            lower = max(lower_candidates) if lower_candidates else None
            upper = min(upper_candidates) if upper_candidates else None
            lower_volume = volume_by_bin.get(lower, 0.0) if lower is not None else -1.0
            upper_volume = volume_by_bin.get(upper, 0.0) if upper is not None else -1.0
            if lower is None and upper is None:
                break
            if upper_volume > lower_volume:
                high_bucket = upper
                covered += upper_volume
            else:
                low_bucket = lower
                covered += lower_volume

        rows.append((
            poc_bucket * bin_size,
            high_bucket * bin_size,
            low_bucket * bin_size,
        ))

    return pd.DataFrame(rows, index=frame.index, columns=["POC", "VAH", "VAL"])
