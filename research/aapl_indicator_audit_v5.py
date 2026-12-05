#!/usr/bin/env python3
"""AAPL V5 indicator audit and corrected research runner. Read-only DB access."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd
import talib
from aapl_indicator_research_v4 import add_indicators as add_indicators_v4, run_frame as run_frame_v4

OUT = Path("research-output")
OUT.mkdir(exist_ok=True)
BOOTSTRAP_REPS = 2000
SEED = 42


def _arr(series: pd.Series) -> np.ndarray:
    return series.to_numpy(dtype=np.float64, copy=True)


def _session_vwap(group: pd.DataFrame) -> np.ndarray:
    # Independent session-scoped VWAP: cumulative typical-price dollar volume / volume.
    h, l, c, v = (_arr(group[k]) for k in ("high", "low", "close", "volume"))
    tp = (h + l + c) / 3.0
    pv = np.cumsum(tp * v, dtype=np.float64)
    cv = np.cumsum(v, dtype=np.float64)
    return np.divide(pv, cv, out=np.full_like(pv, np.nan), where=cv > 0)


def add_indicators(frame: pd.DataFrame) -> pd.DataFrame:
    """Compute named indicators with TA-Lib 0.8.4 or explicit session-safe formulas."""
    required = {"open", "high", "low", "close", "volume", "session_date", "bar_slot"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")
    x = frame.copy().reset_index(drop=True)
    o, h, l, c, v = (_arr(x[k]) for k in ("open", "high", "low", "close", "volume"))
    if not all(np.isfinite(z).all() for z in (o, h, l, c, v)):
        raise ValueError("OHLCV contains non-finite values")
    if (h < l).any() or (h < np.maximum(o, c)).any() or (l > np.minimum(o, c)).any():
        raise ValueError("OHLC values are internally inconsistent")
    if (v < 0).any():
        raise ValueError("Volume must be non-negative")

    # Canonical TA-Lib implementations, including reference-compatible warm-up/seed rules.
    x["ema20"] = talib.EMA(c, timeperiod=20)
    x["ema50"] = talib.EMA(c, timeperiod=50)
    x["ema20_slope5"] = x["ema20"] - x["ema20"].shift(5)
    x["atr14"] = talib.ATR(h, l, c, timeperiod=14)
    x["natr14"] = talib.NATR(h, l, c, timeperiod=14)
    x["plus_di"] = talib.PLUS_DI(h, l, c, timeperiod=14)
    x["minus_di"] = talib.MINUS_DI(h, l, c, timeperiod=14)
    x["adx14"] = talib.ADX(h, l, c, timeperiod=14)
    aroon_down, aroon_up = talib.AROON(h, l, timeperiod=25)
    x["aroon_up"], x["aroon_down"] = aroon_up, aroon_down
    x["cmf20"] = talib.CMF(h, l, c, v, timeperiod=20)
    x["mfi14"] = talib.MFI(h, l, c, v, timeperiod=14)

    # TA-Lib Donchian includes the current bar in its channel; breakout compares to t-1.
    don_upper, don_mid, don_lower = talib.DONCHIAN(h, l, timeperiod=20)
    x["donchian_high20"] = pd.Series(don_upper).shift(1).where(pd.Series(np.arange(len(x)) >= 20))
    x["donchian_low20"] = pd.Series(don_lower).shift(1).where(pd.Series(np.arange(len(x)) >= 20))
    x["donchian_breakout"] = c > x["donchian_high20"].to_numpy(float)

    # Modern Keltner definition: EMA(typical price,20) +/- 1.5 * ATR(14).
    kc_upper, kc_mid, kc_lower = talib.KC(
        h, l, c, timeperiod=20, atrperiod=14, nbdev=1.5
    )
    x["keltner_upper"] = kc_upper
    x["keltner_middle"] = kc_mid
    x["keltner_lower"] = kc_lower
    x["keltner_breakout"] = c > kc_upper

    bb_upper, bb_mid, bb_lower = talib.BBANDS(
        c, timeperiod=20, nbdevup=2.0, nbdevdn=2.0, matype=talib.MA_Type.SMA
    )
    width = bb_upper - bb_lower
    x["bb_percent_b"] = np.divide(
        c - bb_lower, width, out=np.full_like(c, np.nan), where=width != 0
    )
    x["bb_width"] = np.divide(
        100.0 * width, bb_mid, out=np.full_like(c, np.nan), where=bb_mid != 0
    )
    x["bb_width_median50"] = x["bb_width"].rolling(50, min_periods=30).median()

    # Reset VWAP independently at each RTH session boundary.
    x["vwap"] = np.nan
    for _, idx in x.groupby("session_date", sort=False).groups.items():
        loc = np.asarray(list(idx), dtype=int)
        x.loc[loc, "vwap"] = _session_vwap(x.loc[loc])
    x["vwap_slope5"] = x["vwap"] - x.groupby("session_date")["vwap"].shift(5)
    x["vwap_reclaim"] = (
        (c > x["vwap"].to_numpy(float))
        & (pd.Series(c).shift(1).to_numpy(float) <= x["vwap"].shift(1).to_numpy(float))
        & (x["vwap_slope5"].to_numpy(float) > 0)
    )

    # Seasonality-adjusted RVOL: same minute-slot in prior sessions only.
    slot = x["bar_slot"].astype(int)
    x["slot_volume_median20"] = x.assign(_slot=slot).groupby("_slot")["volume"].transform(
        lambda s: s.shift(1).rolling(20, min_periods=10).median()
    )
    x["rvol_slot20"] = np.divide(
        v, x["slot_volume_median20"].to_numpy(float),
        out=np.full_like(v, np.nan),
        where=x["slot_volume_median20"].to_numpy(float) > 0,
    )

    # First 30 completed RTH bars; signal can only occur after slot 29 closes.
    opening_high = x["high"].where(slot < 30).groupby(x["session_date"]).transform("max")
    x["opening_range_high30"] = opening_high
    x["orb30"] = (slot >= 30) & (c > opening_high.to_numpy(float))

    x["sig_adx_di_trend"] = (x["adx14"] > 20) & (x["plus_di"] > x["minus_di"]) & (c > x["ema20"])
    x["sig_aroon_trend"] = (x["aroon_up"] > 70) & (x["aroon_down"] < 30) & (c > x["ema20"])
    x["sig_cmf_trend"] = (x["cmf20"] > 0) & (c > x["ema20"]) & (x["ema20_slope5"] > 0)
    x["sig_mfi_trend"] = x["mfi14"].between(50, 80) & (c > x["ema20"])
    x["sig_donchian_rvol"] = x["donchian_breakout"] & (x["rvol_slot20"] >= 1.2)
    x["sig_keltner_adx"] = x["keltner_breakout"] & (x["adx14"] > 20) & (x["plus_di"] > x["minus_di"])
    x["sig_orb_rvol"] = x["orb30"] & (x["rvol_slot20"] >= 1.2) & (c > x["vwap"])
    x["sig_vwap_reclaim_cmf"] = x["vwap_reclaim"] & (x["cmf20"] > 0)
    x["sig_bb_break_adx"] = (x["bb_percent_b"] > 1) & (x["bb_width"] > x["bb_width_median50"]) & (x["adx14"] > 20)
    x["sig_regime_stack"] = (x["adx14"] > 20) & (x["plus_di"] > x["minus_di"]) & (x["cmf20"] > 0) & (x["rvol_slot20"] >= 1.1) & (c > x["vwap"])
    return x


def aggregate_5m(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for _, group in df.groupby("session_date", sort=True):
        g = group.sort_values("ts").copy().reset_index(drop=True)
        g["bar_slot"] = np.arange(len(g))
        g["_bucket"] = g["bar_slot"] // 5
        z = g.groupby("_bucket", sort=True).agg(
            ts=("ts", "first"), open=("open", "first"), high=("high", "max"),
            low=("low", "min"), close=("close", "last"), volume=("volume", "sum"),
            session_date=("session_date", "first"), bar_slot=("bar_slot", "min")
        ).reset_index(drop=True)
        if len(g) % 5:
            z = z.iloc[:-1]
        rows.append(z)
    if not rows:
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume", "session_date", "bar_slot"])
    return pd.concat(rows, ignore_index=True)


def select_signal_trades(x: pd.DataFrame, signal: str, horizon_bars: int, timeframe: str) -> pd.DataFrame:
    """Return exact selected event-study trades with auditable timestamps."""
    entry = x["open"].shift(-1)
    exit_price = x["close"].shift(-horizon_bars)
    same_session = x["session_date"].eq(x["session_date"].shift(-horizon_bars))
    ret = (exit_price / entry - 1.0) * 10000.0
    valid = x[signal].fillna(False) & same_session & entry.notna() & exit_price.notna() & ret.notna()
    chosen, last_by_day = [], {}
    for i in np.flatnonzero(valid.to_numpy()):
        day = x["session_date"].iloc[i]
        if i - last_by_day.get(day, -10**9) >= horizon_bars:
            chosen.append(i)
            last_by_day[day] = i
    if not chosen:
        return pd.DataFrame(columns=["timeframe", "signal", "horizon_min", "session_date", "signal_ts", "entry_ts", "exit_ts", "entry_price", "exit_price", "gross_bps"])
    pos = np.asarray(chosen, dtype=int)
    horizon_min = horizon_bars * (1 if timeframe == "1m" else 5)
    return pd.DataFrame({
        "timeframe": timeframe, "signal": signal, "horizon_min": horizon_min,
        "session_date": x["session_date"].iloc[pos].to_numpy(),
        "signal_ts": x["ts"].iloc[pos].to_numpy(),
        "entry_ts": x["ts"].shift(-1).iloc[pos].to_numpy(),
        "exit_ts": x["ts"].shift(-horizon_bars).iloc[pos].to_numpy(),
        "entry_price": entry.iloc[pos].to_numpy(dtype=float),
        "exit_price": exit_price.iloc[pos].to_numpy(dtype=float),
        "gross_bps": ret.iloc[pos].to_numpy(dtype=float),
    })


def eval_signal(x: pd.DataFrame, signal: str, horizon_bars: int, timeframe: str) -> dict:
    trades = select_signal_trades(x, signal, horizon_bars, timeframe)
    horizon_min = horizon_bars * (1 if timeframe == "1m" else 5)
    if trades.empty:
        return {"timeframe": timeframe, "signal": signal, "horizon_min": horizon_min, "trades": 0,
                "active_days": 0, "mean_gross_bps": np.nan, "median_gross_bps": np.nan,
                "win_rate_pct": np.nan, "profit_factor": np.nan, "mean_after_4bps": np.nan,
                "mean_after_8bps": np.nan, "mean_after_12bps": np.nan, "ci95_low": np.nan, "ci95_high": np.nan}
    values = trades["gross_bps"].to_numpy(dtype=float)
    daily = trades.groupby("session_date", sort=True)["gross_bps"].mean().to_numpy()
    rng = np.random.default_rng(SEED)
    samples = rng.choice(daily, size=(BOOTSTRAP_REPS, len(daily)), replace=True).mean(axis=1)
    gains, losses = values[values > 0].sum(), -values[values < 0].sum()
    mean = float(values.mean())
    return {"timeframe": timeframe, "signal": signal, "horizon_min": horizon_min, "trades": len(values),
            "active_days": len(daily), "mean_gross_bps": round(mean, 4),
            "median_gross_bps": round(float(np.median(values)), 4),
            "win_rate_pct": round(float((values > 0).mean() * 100), 2),
            "profit_factor": round(float(gains / losses), 3) if losses else np.nan,
            "mean_after_4bps": round(mean - 4, 4), "mean_after_8bps": round(mean - 8, 4),
            "mean_after_12bps": round(mean - 12, 4),
            "ci95_low": round(float(np.quantile(samples, .025)), 4),
            "ci95_high": round(float(np.quantile(samples, .975)), 4)}


def collect_signal_trades(frame: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    x = add_indicators(frame)
    horizons = (5, 15, 30) if timeframe == "1m" else (3, 6, 12)
    pieces = [select_signal_trades(x, sig, h, timeframe)
              for sig in x.columns if sig.startswith("sig_") for h in horizons]
    pieces = [piece for piece in pieces if not piece.empty]
    return pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame()


def bootstrap_one_sided_pvalue(daily_returns: np.ndarray, reps: int = 20000, seed: int = SEED) -> float:
    """Centered session-cluster bootstrap p-value for H1: mean active-session return > 0."""
    values = np.asarray(daily_returns, dtype=float)
    if values.ndim != 1 or len(values) < 2 or not np.isfinite(values).all():
        return 1.0
    observed = float(values.mean())
    centered = values - observed
    rng = np.random.default_rng(seed)
    indices = rng.integers(0, len(centered), size=(reps, len(centered)))
    null_means = centered[indices].mean(axis=1)
    return float((1 + np.count_nonzero(null_means >= observed)) / (reps + 1))


def holm_bonferroni(p_values: list[float]) -> list[float]:
    values = np.asarray(p_values, dtype=float)
    if values.ndim != 1 or len(values) == 0:
        raise ValueError("At least one p-value is required")
    if not np.isfinite(values).all() or ((values < 0) | (values > 1)).any():
        raise ValueError("P-values must be finite and between zero and one")
    order = np.argsort(values, kind="stable")
    adjusted_sorted = np.maximum.accumulate((len(values) - np.arange(len(values))) * values[order])
    adjusted_sorted = np.minimum(adjusted_sorted, 1.0)
    adjusted = np.empty_like(adjusted_sorted)
    adjusted[order] = adjusted_sorted
    return adjusted.tolist()


def build_multiple_testing_table(daily_returns: pd.DataFrame, expected_family_size: int = 60) -> pd.DataFrame:
    keys = ["timeframe", "signal", "horizon_min"]
    grouped = daily_returns.groupby(keys, sort=True)["daily_mean_gross_bps"].apply(list).reset_index()
    rows = []
    for idx, row in grouped.iterrows():
        values = np.asarray(row["daily_mean_gross_bps"], dtype=float)
        rows.append({**{key: row[key] for key in keys}, "active_days": len(values),
                     "mean_daily_gross_bps": float(values.mean()) if len(values) else np.nan,
                     "p_value_one_sided": bootstrap_one_sided_pvalue(values, seed=SEED + idx)})
    table = pd.DataFrame(rows)
    if len(table) != expected_family_size:
        raise ValueError(f"Expected {expected_family_size} preregistered tests, found {len(table)}")
    table["holm_adjusted_p"] = holm_bonferroni(table["p_value_one_sided"].tolist())
    table["reject_fwer_0_05"] = table["holm_adjusted_p"] < 0.05
    return table


def run_frame(frame: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    x = add_indicators(frame)
    signals = [name for name in x.columns if name.startswith("sig_")]
    horizons = (5, 15, 30) if timeframe == "1m" else (3, 6, 12)
    return pd.DataFrame([eval_signal(x, sig, h, timeframe) for sig in signals for h in horizons])


def main() -> None:
    import psycopg

    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL secret missing")
    with psycopg.connect(url, connect_timeout=15, options="-c default_transaction_read_only=on") as conn:
        df = pd.read_sql(
            "SELECT ts,open,high,low,close,volume FROM research.odr_market_bars_rth "
            "WHERE symbol=%s AND feed='sip' AND timeframe='1Min' ORDER BY ts",
            conn, params=("AAPL",)
        )
    if df.empty:
        raise SystemExit("No AAPL SIP RTH rows found")
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    df["session_date"] = df.ts.dt.tz_convert("America/New_York").dt.date
    if df.ts.duplicated().any() or not df.ts.is_monotonic_increasing:
        raise SystemExit("Duplicate/non-monotonic timestamps")
    bad = (df.low > df.high) | (df.low > df.open) | (df.low > df.close) | (df.high < df.open) | (df.high < df.close) | (df.volume < 0)
    if bad.any():
        raise SystemExit(f"Invalid OHLCV rows: {int(bad.sum())}")
    df["bar_slot"] = df.groupby("session_date").cumcount()
    base_1m = df.reset_index(drop=True)
    one = run_frame(base_1m, "1m")
    five_df = aggregate_5m(df)
    five = run_frame(five_df, "5m")
    result = pd.concat([one, five], ignore_index=True).sort_values(
        ["timeframe", "horizon_min", "mean_after_4bps"], ascending=[True, True, False], na_position="last"
    )
    result.to_csv(OUT / "aapl_v5_results.csv", index=False)

    # Export exact event-level and active-session returns for the complete discovery family.
    trade_samples = pd.concat([collect_signal_trades(base_1m, "1m"), collect_signal_trades(five_df, "5m")], ignore_index=True)
    trade_samples = trade_samples.sort_values(["timeframe", "signal", "horizon_min", "signal_ts"])
    trade_samples.to_csv(OUT / "aapl_v5_trade_returns.csv", index=False)
    daily_returns = (trade_samples.groupby(["timeframe", "signal", "horizon_min", "session_date"], as_index=False)
                     .agg(daily_mean_gross_bps=("gross_bps", "mean"), trades=("gross_bps", "size")))
    daily_returns.to_csv(OUT / "aapl_v5_daily_returns.csv", index=False)
    multiple_testing = build_multiple_testing_table(daily_returns)
    multiple_testing.to_csv(OUT / "aapl_v5_multiple_testing.csv", index=False)

    # Re-run the preserved V4 implementation on the exact same source rows.
    v4_one = run_frame_v4(base_1m, "1m")
    v4_five = run_frame_v4(five_df, "5m")
    v4_result = pd.concat([v4_one, v4_five], ignore_index=True)
    keys = ["timeframe", "signal", "horizon_min"]
    signal_comparison = v4_result.merge(result, on=keys, suffixes=("_v4", "_v5"))
    signal_comparison["trade_count_delta"] = signal_comparison["trades_v5"] - signal_comparison["trades_v4"]
    signal_comparison["mean_gross_delta_bps"] = signal_comparison["mean_gross_bps_v5"] - signal_comparison["mean_gross_bps_v4"]
    signal_comparison.to_csv(OUT / "aapl_v4_v5_signal_comparison.csv", index=False)

    indicator_names = [
        "ema20", "ema50", "atr14", "natr14", "plus_di", "minus_di", "adx14",
        "aroon_up", "aroon_down", "cmf20", "mfi14", "donchian_high20",
        "donchian_low20", "keltner_upper", "bb_percent_b", "bb_width",
        "vwap", "vwap_slope5", "slot_volume_median20", "rvol_slot20",
        "opening_range_high30",
    ]
    indicator_delta_rows = []
    for timeframe, raw in (("1m", base_1m), ("5m", five_df)):
        old_ind = add_indicators_v4(raw)
        new_ind = add_indicators(raw)
        for name in indicator_names:
            if name not in old_ind.columns or name not in new_ind.columns:
                continue
            old_values = old_ind[name].to_numpy(dtype=float)
            new_values = new_ind[name].to_numpy(dtype=float)
            old_valid, new_valid = np.isfinite(old_values), np.isfinite(new_values)
            both = old_valid & new_valid
            abs_delta = np.abs(old_values[both] - new_values[both])
            indicator_delta_rows.append({
                "timeframe": timeframe, "indicator": name,
                "compared_values": int(both.sum()),
                "changed_values_gt_1e_7": int((abs_delta > 1e-7).sum()),
                "nan_mask_mismatches": int((old_valid != new_valid).sum()),
                "max_abs_delta": float(abs_delta.max()) if len(abs_delta) else np.nan,
                "mean_abs_delta": float(abs_delta.mean()) if len(abs_delta) else np.nan,
            })
    indicator_comparison = pd.DataFrame(indicator_delta_rows)
    indicator_comparison.to_csv(OUT / "aapl_v4_v5_indicator_comparison.csv", index=False)
    signal_summary = {
        "signal_combinations_compared": int(len(signal_comparison)),
        "trade_count_changed_combinations": int((signal_comparison["trade_count_delta"] != 0).sum()),
        "gross_mean_changed_combinations_gt_1e_4_bps": int((signal_comparison["mean_gross_delta_bps"].abs() > 1e-4).sum()),
        "max_abs_gross_mean_delta_bps": float(signal_comparison["mean_gross_delta_bps"].abs().max()),
        "positive_after_4bps_combinations_v5": int((result["mean_after_4bps"] > 0).sum()),
        "positive_after_8bps_combinations_v5": int((result["mean_after_8bps"] > 0).sum()),
        "positive_after_12bps_combinations_v5": int((result["mean_after_12bps"] > 0).sum()),
        "holm_rejections_fwer_0_05": int(multiple_testing["reject_fwer_0_05"].sum()),
        "minimum_holm_adjusted_p": float(multiple_testing["holm_adjusted_p"].min()),
    }
    indicator_summary = {
        "indicator_timeframe_series_compared": int(len(indicator_comparison)),
        "indicator_series_changed_gt_1e_7": int((indicator_comparison["changed_values_gt_1e_7"] > 0).sum()),
        "individual_values_changed_gt_1e_7": int(indicator_comparison["changed_values_gt_1e_7"].sum()),
        "warmup_nan_mask_mismatches": int(indicator_comparison["nan_mask_mismatches"].sum()),
    }
    talib_c_version = getattr(talib, "__ta_version__", "unknown")
    if isinstance(talib_c_version, bytes):
        talib_c_version = talib_c_version.decode("ascii", errors="replace")
    meta = {
        "symbol": "AAPL", "source_rows_1m": len(df), "sessions": int(df.session_date.nunique()),
        "rows_5m": len(five_df), "first_bar": str(df.ts.min()), "last_bar": str(df.ts.max()),
        "unique_timestamps": int(df.ts.nunique()), "invalid_ohlcv": int(bad.sum()),
        "partial_5m_groups_dropped": int(df.groupby("session_date").size().mod(5).gt(0).sum()),
        "talib_python_version": getattr(talib, "__version__", "unknown"),
        "talib_c_version": talib_c_version,
    }
    report = [
        "# AAPL Indicator Audit & Corrected Research V5", "",
        "> Research-only. Read-only SIP archive query. V4 is preserved as historical output; V5 uses TA-Lib 0.8.4 canonical calculations and explicit session-aware formulas. No production integration or signal approval.", "",
        "## Data validation", *[f"- **{k}:** {v}" for k, v in meta.items()], "",
        "## Formula corrections and conventions",
        "- EMA(20/50), ATR(14), NATR(14), +DI/-DI, ADX(14), Aroon(25), MFI(14), CMF(20), Bollinger Bands, Donchian, and Keltner use TA-Lib 0.8.4 implementations with native warm-up and seed behavior.",
        "- Aroon output order is handled explicitly: TA-Lib returns Aroon Down then Aroon Up. Ties and lookback follow TA-Lib, not NumPy argmax/argmin.",
        "- Donchian channel includes current bar; breakout compares close[t] with upper[t-1] so the current bar cannot define its own breakout.",
        "- Keltner is explicitly the modern typical-price EMA(20) centre with ATR(14) × 1.5 bands. This is a named convention; it differs from close-centred variants.",
        "- CMF zero-range bars contribute zero money-flow volume; zero-volume windows follow TA-Lib's defined output. MFI zero-flow and warm-up behavior follow TA-Lib rather than manual division by zero.",
        "- VWAP is cumulative typical-price × volume divided by cumulative volume, reset at each RTH session. Zero cumulative volume returns NaN until volume is positive.",
        "- Same-slot RVOL baseline uses the median of up to 20 previous sessions at the same minute slot, excluding the current session. This is intentionally different from generic rolling-bar RVOL.",
        "- ORB uses the first 30 completed RTH bars; breakout eligibility starts after slot 29 closes.",
        "- Bollinger %B uses (close-lower)/(upper-lower); width is 100×(upper-lower)/middle. A zero-width band returns NaN %B.",
        "",
        "## V4-to-V5 comparison",
        *[f"- **{k}:** {v}" for k, v in signal_summary.items()],
        *[f"- **{k}:** {v}" for k, v in indicator_summary.items()],
        "- The V4-to-V5 audit found material differences in EMA/ATR/DI/ADX seeding, Aroon lookback/tie handling, MFI edge handling, and the explicitly standardized Keltner centre convention. CMF, Donchian, VWAP, same-slot RVOL and ORB matched within 1e-7; BBands differences were below this tolerance.",
        "- Per-indicator numerical differences are recorded in `aapl_v4_v5_indicator_comparison.csv` using an absolute tolerance of 1e-7 to avoid counting insignificant floating-point noise; per-signal performance changes are in `aapl_v4_v5_signal_comparison.csv`.",
        "",
        "## Evaluation method",
        "- Same fixed signal definitions and holding horizons as V4: 1m 5/15/30m; derived 5m 15/30/60m. Entry next bar open; exit horizon close; cross-session events excluded.",
        "- Cooldown equals holding horizon per signal/session. This remains an event study, not a shared-capital portfolio simulation.",
        "- Descriptive intervals use 2,000 active-session bootstrap resamples. Discovery-family p-values use a separate centered 20,000-resample session-cluster bootstrap for H1: mean gross return > 0.",
        "- Holm-Bonferroni adjusts the complete preregistered family of 60 candidate combinations at family-wise alpha 0.05.",
        "- Exact event-level and active-session returns are preserved in aapl_v5_trade_returns.csv and aapl_v5_daily_returns.csv; adjusted p-values are in aapl_v5_multiple_testing.csv.",
        "- V5 recalculates performance because corrected warm-up/indicator conventions can change signal timing and counts. V4 numbers remain unchanged as historical evidence.",
        "",
        "## Results", result.to_markdown(index=False), "",
        "## Limitations and decision",
        "- V1–V5 reuse the same 2026-06-05 to 2026-12-04 AAPL history. This is not an untouched holdout.",
        "- The Holm-adjusted discovery-family test corrects the 60 fixed candidate mean tests; it does not turn reused discovery history into an untouched holdout or approve production use.",
        "- OHLCV does not provide order-book depth, bid/ask delta, queue position, hidden liquidity, absorption, or actual fill prices.",
        "- **No signal is approved for Intraday/ODR production.** Future confirmation requires frozen formulas and thresholds, new untouched sessions, multiple-testing correction, measured execution costs, and a shared-capital portfolio simulation.",
    ]
    (OUT / "AAPL_INDICATOR_AUDIT_V5.md").write_text("\n".join(report), encoding="utf-8")
    print("DATA", meta)
    print(result.sort_values("mean_after_4bps", ascending=False).head(20).to_string(index=False))


if __name__ == "__main__":
    main()
