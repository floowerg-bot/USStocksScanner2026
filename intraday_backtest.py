"""INTRADAY PRECISION V1 - HISTORICAL BACKTEST (READ ONLY)

Standalone research tool. It does not import or modify the live engine and
never submits, modifies, or cancels an order.

Strategy: long-only hybrid of Opening Range Breakout (ORB) and VWAP Pullback.
Optional Volume Profile filtering is a shadow-only comparison path; it is
disabled for baseline runs and never changes production signal generation.
Base data: Alpaca 1-minute bars; 5m/15m bars are resampled locally so all
signals share one clock and can be evaluated without future candles.

Execution assumptions are deliberately explicit and configurable. If a
single candle touches both stop and target, the stop is assumed first.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pandas_market_calendars as mcal

from intraday_volume_profile import calculate_session_volume_profile
import requests

LOG = logging.getLogger("intraday_backtest")
NY = ZoneInfo("America/New_York")
UTC = timezone.utc

ALPACA_DATA_URL = os.getenv(
    "ALPACA_DATA_URL", "https://data.alpaca.markets"
).rstrip("/")
ALPACA_API_KEY = os.getenv("ALPACA_API_KEY")
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")
DATA_FEED = os.getenv("ALPACA_DATA_FEED", "iex").strip().lower()

DEFAULT_SYMBOLS = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "COST", "NFLX",
    "AMD", "ADBE", "PEP", "CSCO", "QCOM", "INTC", "AMGN", "TXN", "INTU", "HON",
    "AMAT", "BKNG", "SBUX", "GILD", "ISRG", "MU", "LRCX", "ADI", "PANW", "VRTX",
]


@dataclass
class BacktestConfig:
    months: int = 6
    starting_equity: float = 100_000.0
    risk_per_trade: float = 0.005
    max_open_positions: int = 3
    max_daily_loss: float = 0.015
    max_position_notional_fraction: float = 1.0
    atr_stop_multiple: float = 1.5
    reward_risk: float = 2.0
    min_volume_ratio: float = 0.80
    strong_volume_ratio: float = 1.20
    min_rsi: float = 50.0
    max_rsi: float = 68.0
    vwap_pullback_atr: float = 0.25
    slippage_bps: float = 5.0
    commission_per_share: float = 0.0
    page_limit: int = 10_000
    request_timeout: int = 30
    max_rate_limit_retries: int = 8
    cache_dir: str = ".intraday_backtest_cache"
    output_dir: str = "intraday_backtest_output"


def _valid_symbol(symbol: str) -> str:
    value = str(symbol).strip().upper()
    if (
        not value
        or len(value) > 10
        or not value.replace(".", "").replace("-", "").isalnum()
    ):
        raise ValueError(f"Invalid ticker: {symbol!r}")
    return value


def _headers() -> dict:
    if not ALPACA_API_KEY or not ALPACA_SECRET_KEY:
        raise RuntimeError(
            "Set ALPACA_API_KEY and ALPACA_SECRET_KEY in environment variables."
        )
    return {
        "APCA-API-KEY-ID": ALPACA_API_KEY,
        "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY,
        "Accept": "application/json",
    }


def _normalize_bars(payload: list) -> pd.DataFrame:
    if not payload:
        return pd.DataFrame(
            columns=["Open", "High", "Low", "Close", "Volume"]
        )

    frame = pd.DataFrame(payload).rename(columns={
        "o": "Open",
        "h": "High",
        "l": "Low",
        "c": "Close",
        "v": "Volume",
        "t": "Timestamp",
    })

    required = ["Open", "High", "Low", "Close", "Volume", "Timestamp"]
    if any(column not in frame.columns for column in required):
        raise ValueError("Alpaca returned an unexpected bars payload.")

    frame["Timestamp"] = pd.to_datetime(
        frame["Timestamp"], utc=True, errors="coerce"
    )

    for column in ("Open", "High", "Low", "Close", "Volume"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")

    frame = frame.dropna(subset=required)
    frame = frame[
        (frame["Open"] > 0)
        & (frame["High"] > 0)
        & (frame["Low"] > 0)
        & (frame["Close"] > 0)
        & (frame["Volume"] >= 0)
        & (
            frame["High"]
            >= frame[["Open", "Close", "Low"]].max(axis=1)
        )
        & (
            frame["Low"]
            <= frame[["Open", "Close", "High"]].min(axis=1)
        )
    ]

    frame = frame.sort_values("Timestamp").drop_duplicates(
        "Timestamp", keep="last"
    )
    return frame.set_index("Timestamp")[
        ["Open", "High", "Low", "Close", "Volume"]
    ]


def fetch_alpaca_1m_bars(
    symbol: str,
    start: datetime,
    end: datetime,
    config: BacktestConfig,
    session: Optional[requests.Session] = None,
) -> pd.DataFrame:
    """Fetch all 1m pages using GET only. No account or order endpoints are used."""
    symbol = _valid_symbol(symbol)

    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise ValueError(
            "start/end must be timezone-aware and start must precede end"
        )

    client = session or requests.Session()
    url = f"{ALPACA_DATA_URL}/v2/stocks/{symbol}/bars"

    params = {
        "timeframe": "1Min",
        "start": start.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "end": end.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "limit": min(max(int(config.page_limit), 1), 10_000),
        "feed": DATA_FEED,
        "adjustment": "raw",
        "sort": "asc",
    }

    all_bars: List[dict] = []
    page_token = None
    rate_limit_retries = 0

    while True:
        request_params = dict(params)
        if page_token:
            request_params["page_token"] = page_token

        response = client.get(
            url,
            headers=_headers(),
            params=request_params,
            timeout=config.request_timeout,
        )

        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After", "2")

            try:
                delay = min(max(float(retry_after), 1.0), 30.0)
            except ValueError:
                delay = 2.0

            rate_limit_retries += 1
            if rate_limit_retries > max(
                0, int(config.max_rate_limit_retries)
            ):
                raise RuntimeError(
                    f"Alpaca rate limit persisted for {symbol} after "
                    f"{config.max_rate_limit_retries} retries."
                )

            delay = min(
                max(
                    delay,
                    float(2 ** min(rate_limit_retries - 1, 5)),
                ),
                30.0,
            )

            LOG.warning(
                "Rate limited for %s; retry %d/%d after %.1fs",
                symbol,
                rate_limit_retries,
                config.max_rate_limit_retries,
                delay,
            )
            time.sleep(delay)
            continue

        response.raise_for_status()
        rate_limit_retries = 0

        body = response.json()
        bars = body.get("bars") or []

        if not isinstance(bars, list):
            raise ValueError(f"Unexpected bars list for {symbol}")

        all_bars.extend(bars)
        page_token = body.get("next_page_token")

        if not page_token:
            break

    result = _normalize_bars(all_bars)
    return _regular_session_only(result)


def _regular_session_only(frame: pd.DataFrame) -> pd.DataFrame:
    """Keep bars inside actual NYSE sessions, including holidays and early closes."""
    empty = pd.DataFrame(
        columns=["Open", "High", "Low", "Close", "Volume"],
        index=pd.DatetimeIndex([], tz="UTC"),
    )
    if frame is None or frame.empty:
        return empty

    if (
        not isinstance(frame.index, pd.DatetimeIndex)
        or frame.index.tz is None
    ):
        raise ValueError("Bar index must be timezone-aware")

    local = frame.copy().sort_index()
    utc_index = local.index.tz_convert(UTC)
    ny = utc_index.tz_convert(NY)
    first_day = ny.min().date()
    last_day = ny.max().date()

    calendar = mcal.get_calendar("NYSE")
    schedule = calendar.schedule(
        start_date=first_day,
        end_date=last_day,
    )
    if schedule.empty:
        return empty

    session_dates = pd.Series(ny.date, index=local.index)
    keep = pd.Series(False, index=local.index)
    for session_label, session in schedule.iterrows():
        session_day = session_label.date()
        market_open = pd.Timestamp(session["market_open"]).tz_convert(UTC)
        market_close = pd.Timestamp(session["market_close"]).tz_convert(UTC)
        keep |= (
            (session_dates == session_day)
            & (utc_index >= market_open)
            & (utc_index < market_close)
        )

    result = local.loc[keep.to_numpy()].copy()
    result.index = utc_index[keep.to_numpy()]
    return result.loc[~result.index.duplicated(keep="last")]


def load_symbol_data(
    symbol: str,
    start: datetime,
    end: datetime,
    config: BacktestConfig,
) -> pd.DataFrame:
    cache = Path(config.cache_dir)
    cache.mkdir(parents=True, exist_ok=True)

    symbol = _valid_symbol(symbol)
    path = cache / f"{symbol}_{DATA_FEED}_1m.csv"
    meta_path = cache / f"{symbol}_{DATA_FEED}_1m.json"

    if path.exists() and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))

            requested_start = start.astimezone(UTC).isoformat()
            requested_end = end.astimezone(UTC).isoformat()

            if (
                meta.get("feed") == DATA_FEED
                and meta.get("start_utc") == requested_start
                and meta.get("end_utc") == requested_end
            ):
                cached = pd.read_csv(
                    path, index_col=0, parse_dates=True
                )
                cached.index = pd.to_datetime(
                    cached.index, utc=True
                )
                cached = _regular_session_only(cached)

                if not cached.empty:
                    LOG.info(
                        "Using cached %s bars (%s rows)",
                        symbol,
                        len(cached),
                    )
                    return cached

        except Exception as exc:
            LOG.warning(
                "Ignoring invalid cache for %s: %s", symbol, exc
            )

    LOG.info(
        "Downloading %s 1-minute bars (%s feed)",
        symbol,
        DATA_FEED.upper(),
    )

    frame = fetch_alpaca_1m_bars(
        symbol, start, end, config
    )

    frame.to_csv(path)

    meta_path.write_text(
        json.dumps(
            {
                "symbol": symbol,
                "feed": DATA_FEED,
                "start_utc": start.astimezone(UTC).isoformat(),
                "end_utc": end.astimezone(UTC).isoformat(),
                "rows": len(frame),
                "downloaded_at_utc": datetime.now(UTC).isoformat(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    return frame


def _ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(
        span=period, adjust=False, min_periods=period
    ).mean()


def _rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()

    gain = delta.clip(lower=0).ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False,
    ).mean()

    loss = (-delta.clip(upper=0)).ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False,
    ).mean()

    rs = gain / loss.replace(0, np.nan)
    result = 100 - (100 / (1 + rs))

    result = result.mask((loss == 0) & (gain > 0), 100)
    result = result.mask((gain == 0) & (loss > 0), 0)
    result = result.mask((gain == 0) & (loss == 0), 50)

    return result


def _atr(frame: pd.DataFrame, period: int = 14) -> pd.Series:
    previous = frame["Close"].shift(1)

    tr = pd.concat(
        [
            frame["High"] - frame["Low"],
            (frame["High"] - previous).abs(),
            (frame["Low"] - previous).abs(),
        ],
        axis=1,
    ).max(axis=1)

    return tr.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False,
    ).mean()


def _resample_session(
    frame: pd.DataFrame,
    minutes: int,
) -> pd.DataFrame:
    """Resample each NY session separately, anchored at 09:30; timestamps remain bar starts."""
    if frame.empty:
        return frame.copy()

    pieces = []
    local = frame.copy()
    local.index = local.index.tz_convert(NY)
    session_dates = pd.Index(local.index.date).unique()

    for day in session_dates:
        day_frame = local.loc[
            local.index.date == day
        ].copy()

        if day_frame.empty:
            continue

        grouped = day_frame.resample(
            f"{minutes}min",
            origin="start_day",
            offset="9h30min",
            label="left",
            closed="left",
        ).agg(
            {
                "Open": "first",
                "High": "max",
                "Low": "min",
                "Close": "last",
                "Volume": "sum",
            }
        )

        counts = day_frame["Close"].resample(
            f"{minutes}min",
            origin="start_day",
            offset="9h30min",
            label="left",
            closed="left",
        ).count()

        # IEX may omit quiet minutes; a bucket is usable once it has elapsed.
        grouped = grouped.loc[counts >= 1].dropna()

        if not grouped.empty:
            pieces.append(grouped)

    if not pieces:
        return pd.DataFrame(
            columns=frame.columns,
            index=pd.DatetimeIndex([], tz=NY),
        )

    combined = pd.concat(pieces).sort_index()
    return combined.tz_convert(UTC)


def _build_signal_frame(
    raw: pd.DataFrame,
    config: BacktestConfig,
    volume_profile_filter: bool = False,
) -> pd.DataFrame:
    """Create point-in-time BUY candidates using only fully closed candles."""
    bars = _regular_session_only(raw)

    if len(bars) < 100:
        return pd.DataFrame()

    one = bars.copy()
    if volume_profile_filter:
        # Cumulative levels use only bars available through each 1m close.
        one = one.join(calculate_session_volume_profile(one))
    one_ny = one.index.tz_convert(NY)

    day_key = pd.Series(one_ny.date, index=one.index)
    minute = pd.Series(
        one_ny.hour * 60 + one_ny.minute,
        index=one.index,
    )

    # 1m session VWAP.
    typical = (
        one["High"] + one["Low"] + one["Close"]
    ) / 3.0

    cum_pv = (
        typical * one["Volume"]
    ).groupby(day_key).cumsum()

    cum_vol = (
        one["Volume"]
        .groupby(day_key)
        .cumsum()
        .replace(0, np.nan)
    )

    one["VWAP"] = cum_pv / cum_vol

    # Opening range: first 15 minutes, usable only after 09:45.
    first15 = one.loc[minute < 585].copy()

    if not first15.empty:
        orb = first15.groupby(
            day_key.loc[first15.index]
        ).agg(
            ORB_HIGH=("High", "max"),
            ORB_LOW=("Low", "min"),
        )

        one["ORB_HIGH"] = day_key.map(orb["ORB_HIGH"])
        one["ORB_LOW"] = day_key.map(orb["ORB_LOW"])

    else:
        one["ORB_HIGH"] = np.nan
        one["ORB_LOW"] = np.nan

    five = _resample_session(bars, 5)
    fifteen = _resample_session(bars, 15)

    if len(five) < 25 or len(fifteen) < 25:
        return pd.DataFrame()

    five["EMA9"] = _ema(five["Close"], 9)
    five["EMA20"] = _ema(five["Close"], 20)
    five["RSI"] = _rsi(five["Close"], 14)
    five["ATR"] = _atr(five, 14)

    five["AVG_VOLUME"] = (
        five["Volume"]
        .rolling(20, min_periods=20)
        .mean()
        .shift(1)
    )

    five["VOLUME_RATIO"] = (
        five["Volume"]
        / five["AVG_VOLUME"].replace(0, np.nan)
    )

    fifteen["EMA9"] = _ema(fifteen["Close"], 9)
    fifteen["EMA20"] = _ema(fifteen["Close"], 20)

    # Merge by candle close time to avoid lookahead.
    left = one.reset_index().rename(
        columns={
            one.index.name or "index": "bar_start",
        }
    )

    if "bar_start" not in left.columns:
        left = left.rename(
            columns={left.columns[0]: "bar_start"}
        )

    left["available_at"] = (
        left["bar_start"] + pd.Timedelta(minutes=1)
    )

    f5 = five.reset_index().rename(
        columns={
            five.index.name or "index": "five_start",
        }
    )

    if "five_start" not in f5.columns:
        f5 = f5.rename(
            columns={f5.columns[0]: "five_start"}
        )

    f5["available_at"] = (
        f5["five_start"] + pd.Timedelta(minutes=5)
    )

    f15 = fifteen.reset_index().rename(
        columns={
            fifteen.index.name or "index": "fifteen_start",
        }
    )

    if "fifteen_start" not in f15.columns:
        f15 = f15.rename(
            columns={f15.columns[0]: "fifteen_start"}
        )

    f15["available_at"] = (
        f15["fifteen_start"] + pd.Timedelta(minutes=15)
    )

    left = left.sort_values("available_at")
    f5 = f5.sort_values("available_at")
    f15 = f15.sort_values("available_at")

    merged = pd.merge_asof(
        left,
        f5[
            [
                "available_at",
                "Close",
                "EMA9",
                "EMA20",
                "RSI",
                "ATR",
                "VOLUME_RATIO",
            ]
        ].rename(
            columns={
                "Close": "5M_CLOSE",
                "EMA9": "5M_EMA9",
                "EMA20": "5M_EMA20",
                "RSI": "5M_RSI",
                "ATR": "5M_ATR",
                "VOLUME_RATIO": "5M_VOLUME_RATIO",
            }
        ),
        on="available_at",
        direction="backward",
    )

    merged = pd.merge_asof(
        merged.sort_values("available_at"),
        f15[
            ["available_at", "Close", "EMA9", "EMA20"]
        ].rename(
            columns={
                "Close": "15M_CLOSE",
                "EMA9": "15M_EMA9",
                "EMA20": "15M_EMA20",
            }
        ),
        on="available_at",
        direction="backward",
    )

    merged = merged.set_index("bar_start").sort_index()

    # Session key aligned to the merged 1m index.
    session_key = pd.Series(
        merged.index.tz_convert(NY).date,
        index=merged.index,
    )

    merged["TREND_OK"] = (
        (merged["15M_CLOSE"] > merged["15M_EMA9"])
        & (merged["15M_EMA9"] > merged["15M_EMA20"])
        & (merged["5M_EMA9"] > merged["5M_EMA20"])
    )

    merged["MOMENTUM_OK"] = merged["5M_RSI"].between(
        config.min_rsi,
        config.max_rsi,
        inclusive="both",
    )

    merged["VOLUME_OK"] = (
        merged["5M_VOLUME_RATIO"] >= config.min_volume_ratio
    )

    merged["ABOVE_VWAP"] = (
        merged["Close"] > merged["VWAP"]
    )


    # ORB breakout comparison is reset at every NY session.
    previous_close = merged["Close"].groupby(
        session_key,
        sort=False,
    ).shift(1)

    merged["ORB_BREAKOUT"] = (
        (minute.reindex(merged.index) >= 585)
        & (merged["Close"] > merged["ORB_HIGH"])
        & (previous_close <= merged["ORB_HIGH"])
    )

    # VWAP pullback rolling window is reset at every NY session.
    above_vwap = merged["Close"] > merged["VWAP"]

    recent_above = above_vwap.groupby(
        session_key,
        sort=False,
    ).transform(
        lambda values: values.rolling(
            6, min_periods=2
        ).max().shift(1)
    ).fillna(False).astype(bool)

    near_vwap = (
        merged["Low"]
        <= merged["VWAP"]
        + merged["5M_ATR"] * config.vwap_pullback_atr
    )

    bullish_reclaim = (
        (merged["Close"] > merged["Open"])
        & (merged["Close"] > merged["VWAP"])
    )

    # Previous high must belong to the same NY session.
    previous_high = merged["High"].groupby(
        session_key,
        sort=False,
    ).shift(1)

    merged["VWAP_PULLBACK"] = (
        recent_above
        & near_vwap
        & bullish_reclaim
        & (merged["Close"] > previous_high)
    )

    common = (
        merged["TREND_OK"]
        & merged["MOMENTUM_OK"]
        & merged["VOLUME_OK"]
        & merged["ABOVE_VWAP"]
    )

    mins = minute.reindex(merged.index)
    eligible_time = (mins >= 585) & (mins < 950)

    merged["SETUP"] = np.select(
        [
            common & eligible_time & merged["ORB_BREAKOUT"],
            common & eligible_time & merged["VWAP_PULLBACK"],
        ],
        ["ORB", "VWAP_PULLBACK"],
        default="",
    )

    if volume_profile_filter:
        profile_breakout = (
            (merged["Close"] > merged["VAH"])
            & (merged["Close"] > merged["POC"])
        )
        profile_pullback = (
            (merged["Low"] <= merged["POC"] + merged["5M_ATR"] * 0.25)
            & (merged["Close"] > merged["POC"])
        )
        profile_ok = np.where(
            merged["SETUP"].eq("ORB"),
            profile_breakout,
            np.where(
                merged["SETUP"].eq("VWAP_PULLBACK"),
                profile_pullback,
                False,
            ),
        )
        merged.loc[~profile_ok, "SETUP"] = ""

    merged["SIGNAL"] = np.where(
        merged["SETUP"].ne("")
        & (
            merged["5M_VOLUME_RATIO"]
            >= config.strong_volume_ratio
        ),
        "STRONG BUY",
        np.where(
            merged["SETUP"].ne(""),
            "BUY",
            "",
        ),
    )

    merged["STOP_DISTANCE"] = (
        merged["5M_ATR"] * config.atr_stop_multiple
    )
    merged["SIGNAL_ATR"] = merged["5M_ATR"]

    return merged


@dataclass
class Position:
    symbol: str
    setup: str
    signal: str
    entry_time: pd.Timestamp
    entry_price: float
    stop_price: float
    target_price: float
    shares: int
    entry_fee: float
    entry_slippage: float
    entry_equity: float


@dataclass
class ClosedTrade:
    symbol: str
    setup: str
    signal: str
    entry_time: str
    exit_time: str
    entry_price: float
    exit_price: float
    stop_price: float
    target_price: float
    shares: int
    exit_reason: str
    gross_pnl: float
    fees: float
    slippage_cost: float
    net_pnl: float
    r_multiple: float
    holding_minutes: int


def _slipped_buy(price: float, bps: float) -> float:
    return price * (1.0 + bps / 10_000.0)


def _slipped_sell(price: float, bps: float) -> float:
    return price * (1.0 - bps / 10_000.0)


def _close_position(
    position: Position,
    timestamp: pd.Timestamp,
    raw_exit: float,
    reason: str,
    config: BacktestConfig,
) -> ClosedTrade:
    exit_price = _slipped_sell(
        float(raw_exit),
        config.slippage_bps,
    )

    gross = (
        exit_price - position.entry_price
    ) * position.shares

    exit_fee = (
        position.shares * config.commission_per_share
    )

    fees = position.entry_fee + exit_fee

    entry_reference = position.entry_price / (
        1.0 + config.slippage_bps / 10_000.0
    )

    slippage = (
        (position.entry_price - entry_reference)
        + (float(raw_exit) - exit_price)
    ) * position.shares

    net = gross - fees

    risk = max(
        position.entry_price - position.stop_price,
        1e-12,
    ) * position.shares

    held = max(
        0,
        int(
            (
                timestamp - position.entry_time
            ).total_seconds() // 60
        ),
    )

    return ClosedTrade(
        symbol=position.symbol,
        setup=position.setup,
        signal=position.signal,
        entry_time=position.entry_time.isoformat(),
        exit_time=timestamp.isoformat(),
        entry_price=round(position.entry_price, 4),
        exit_price=round(exit_price, 4),
        stop_price=round(position.stop_price, 4),
        target_price=round(position.target_price, 4),
        shares=position.shares,
        exit_reason=reason,
        gross_pnl=round(gross, 2),
        fees=round(fees, 2),
        slippage_cost=round(slippage, 2),
        net_pnl=round(net, 2),
        r_multiple=round(net / risk, 4) if risk else 0.0,
        holding_minutes=held,
    )


def _max_drawdown(equity_curve: pd.Series) -> float:
    if equity_curve.empty:
        return 0.0

    peak = equity_curve.cummax()
    drawdown = (
        equity_curve - peak
    ) / peak.replace(0, np.nan)

    return float(drawdown.min() * 100.0)


def _trade_metrics(
    trades: List[ClosedTrade],
    starting_equity: float,
    ending_equity: float,
    equity_curve: pd.Series,
) -> dict:
    if not trades:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": 0.0,
            "profit_factor": None,
            "expectancy_per_trade": 0.0,
            "net_pnl": round(
                ending_equity - starting_equity, 2
            ),
            "realized_net_pnl": 0.0,
            "net_return_pct": round(
                (ending_equity / starting_equity - 1) * 100,
                3,
            ),
            "max_drawdown_pct": round(
                _max_drawdown(equity_curve), 3
            ),
            "average_win": 0.0,
            "average_loss": 0.0,
            "average_r": 0.0,
        }

    pnls = np.array(
        [trade.net_pnl for trade in trades],
        dtype=float,
    )

    wins = pnls[pnls > 0]
    losses = pnls[pnls < 0]

    gross_profit = (
        float(wins.sum()) if len(wins) else 0.0
    )

    gross_loss = (
        abs(float(losses.sum())) if len(losses) else 0.0
    )

    return {
        "trades": len(trades),
        "wins": int(len(wins)),
        "losses": int(len(losses)),
        "win_rate_pct": round(
            float(len(wins) / len(trades) * 100), 2
        ),
        "profit_factor": (
            round(gross_profit / gross_loss, 3)
            if gross_loss
            else (None if not gross_profit else "inf")
        ),
        "expectancy_per_trade": round(
            float(pnls.mean()), 2
        ),
        "net_pnl": round(
            ending_equity - starting_equity, 2
        ),
        "realized_net_pnl": round(
            float(pnls.sum()), 2
        ),
        "net_return_pct": round(
            (ending_equity / starting_equity - 1) * 100,
            3,
        ),
        "max_drawdown_pct": round(
            _max_drawdown(equity_curve), 3
        ),
        "average_win": (
            round(float(wins.mean()), 2)
            if len(wins)
            else 0.0
        ),
        "average_loss": (
            round(float(losses.mean()), 2)
            if len(losses)
            else 0.0
        ),
        "average_r": round(
            float(
                np.mean(
                    [trade.r_multiple for trade in trades]
                )
            ),
            3,
        ),
    }
    
def _portfolio_equity_for_entries(
    timestamp: pd.Timestamp,
    cash: float,
    positions: Dict[str, Position],
    signals: Dict[str, pd.DataFrame],
) -> float:
    """
    Calculate portfolio equity at the beginning of the entry minute.

    Use the current bar Open when available, because entries execute
    at that Open. If no current bar exists for a held symbol, use
    its most recent available Close.
    """
    equity = float(cash)

    for symbol, position in positions.items():
        frame = signals[symbol]

        if timestamp in frame.index:
            mark_price = float(
                frame.at[timestamp, "Open"]
            )
        else:
            prior_rows = frame.loc[
                frame.index < timestamp
            ]

            mark_price = (
                float(prior_rows.iloc[-1]["Close"])
                if not prior_rows.empty
                else position.entry_price
            )

        equity += mark_price * position.shares

    return equity


def run_backtest(
    symbol_frames: Dict[str, pd.DataFrame],
    config: Optional[BacktestConfig] = None,
    session_policy: str = "close",
    volume_profile_filter: bool = False,
) -> dict:
    """Run one portfolio simulation. session_policy is 'close' or 'hold'."""
    config = config or BacktestConfig()

    policy = str(session_policy).strip().lower()

    if policy not in ("close", "hold"):
        raise ValueError(
            "session_policy must be 'close' or 'hold'"
        )

    if (
        config.starting_equity <= 0
        or not 0 < config.risk_per_trade <= 0.02
    ):
        raise ValueError(
            "Invalid starting equity or risk_per_trade"
        )

    if config.max_open_positions < 1:
        raise ValueError("max_open_positions must be at least 1")

    if config.max_position_notional_fraction <= 0:
        raise ValueError(
            "max_position_notional_fraction must be positive"
        )

    if config.atr_stop_multiple <= 0 or config.reward_risk <= 0:
        raise ValueError(
            "ATR stop multiple and reward/risk must be positive"
        )

    if config.max_daily_loss <= 0:
        raise ValueError("max_daily_loss must be positive")

    if config.slippage_bps < 0 or config.commission_per_share < 0:
        raise ValueError(
            "Slippage and commission cannot be negative"
        )

    signals: Dict[str, pd.DataFrame] = {}
    event_rows = []

    for raw_symbol, frame in symbol_frames.items():
        symbol = _valid_symbol(raw_symbol)

        if frame is None or frame.empty:
            LOG.warning(
                "No historical data for %s; skipping",
                symbol,
            )
            continue

        prepared = _build_signal_frame(
            frame, config, volume_profile_filter=volume_profile_filter
        )

        if prepared.empty:
            LOG.warning(
                "Not enough synchronized history to calculate signals for %s",
                symbol,
            )
            continue

        signals[symbol] = prepared
        candidates = prepared.loc[
            prepared["SIGNAL"].ne("")
        ]

        for timestamp, row in candidates.iterrows():
            event_rows.append(
                (timestamp, symbol, row)
            )

    if not signals:
        raise ValueError(
            "No symbols had enough valid historical data for the backtest"
        )

    events = sorted(
        event_rows,
        key=lambda item: (item[0], item[1]),
    )

    all_times = sorted(
        set().union(
            *(set(frame.index) for frame in signals.values())
        )
    )

    if not all_times:
        raise ValueError(
            "No timestamps available for portfolio simulation"
        )

    cash = float(config.starting_equity)
    positions: Dict[str, Position] = {}
    closed: List[ClosedTrade] = []
    equity_points: List[Tuple[pd.Timestamp, float]] = []
    daily_realized: Dict[object, float] = {}
    entries_by_time: Dict[
        pd.Timestamp,
        List[Tuple[str, pd.Series]],
    ] = {}

    # Schedule entries at the next actual available bar for that ticker.
    for signal_time, symbol, row in events:
        ticker_index = signals[symbol].index

        next_pos = ticker_index.searchsorted(
            signal_time,
            side="right",
        )

        if next_pos < len(ticker_index):
            entry_time = ticker_index[next_pos]

            entries_by_time.setdefault(
                entry_time, []
            ).append((symbol, row))

    last_bar_by_symbol_day = {}

    for symbol, frame in signals.items():
        for ts in frame.index:
            local_day = ts.tz_convert(NY).date()
            last_bar_by_symbol_day[
                (symbol, local_day)
            ] = ts

    day_start_equity_by_date = {}

    for timestamp in all_times:
        local_time = timestamp.tz_convert(NY)
        session_date = local_time.date()

        # Mark-to-market portfolio equity at the beginning of this minute.
        market_value = 0.0

        for sym, pos in positions.items():
            sym_frame = signals[sym]

            if timestamp in sym_frame.index:
                mark = float(
                    sym_frame.at[timestamp, "Open"]
                )
            else:
                prior = sym_frame.loc[
                    sym_frame.index < timestamp
                ]

                mark = (
                    float(prior.iloc[-1]["Close"])
                    if not prior.empty
                    else pos.entry_price
                )

            market_value += mark * pos.shares

        equity_now = cash + market_value

        if session_date not in day_start_equity_by_date:
            day_start_equity_by_date[
                session_date
            ] = equity_now

        day_start_equity = (
            day_start_equity_by_date[session_date]
        )

        # Manage open positions first. Stop wins if both levels are touched.
        for sym in list(positions.keys()):
            frame = signals[sym]

            if timestamp not in frame.index:
                continue

            bar = frame.loc[timestamp]
            pos = positions[sym]

            open_px, high_px, low_px, close_px = map(
                float,
                (
                    bar["Open"],
                    bar["High"],
                    bar["Low"],
                    bar["Close"],
                ),
            )

            exit_reason = None
            raw_exit = None

            if open_px <= pos.stop_price:
                exit_reason, raw_exit = (
                    "STOP_GAP",
                    open_px,
                )

            elif open_px >= pos.target_price:
                exit_reason, raw_exit = (
                    "TARGET_GAP",
                    open_px,
                )

            elif (
                low_px <= pos.stop_price
                and high_px >= pos.target_price
            ):
                exit_reason, raw_exit = (
                    "STOP_AND_TARGET_SAME_BAR_STOP_FIRST",
                    pos.stop_price,
                )

            elif low_px <= pos.stop_price:
                exit_reason, raw_exit = (
                    "STOP_LOSS",
                    pos.stop_price,
                )

            elif high_px >= pos.target_price:
                exit_reason, raw_exit = (
                    "TAKE_PROFIT",
                    pos.target_price,
                )

            elif (
                policy == "close"
                and last_bar_by_symbol_day.get(
                    (sym, session_date)
                ) == timestamp
            ):
                exit_reason, raw_exit = (
                    "SESSION_CLOSE_USER_POLICY",
                    close_px,
                )

            if exit_reason:
                trade = _close_position(
                    pos,
                    timestamp + pd.Timedelta(minutes=1),
                    raw_exit,
                    exit_reason,
                    config,
                )

                closed.append(trade)

                cash += (
                    trade.exit_price * pos.shares
                    - (
                        pos.shares
                        * config.commission_per_share
                    )
                )

                daily_realized[session_date] = (
                    daily_realized.get(session_date, 0.0)
                    + trade.net_pnl
                )

                del positions[sym]

        # Enter only BUY/STRONG BUY candidates, at next available bar open.
        for symbol, signal_row in entries_by_time.get(
            timestamp, []
        ):
            if symbol in positions or symbol not in signals:
                continue

            frame = signals[symbol]

            if timestamp not in frame.index:
                continue

            if len(positions) >= config.max_open_positions:
                continue

            # Recalculate after every candidate so simultaneous entries
            # use updated cash, open positions, fees, and marked equity.
            equity_for_entries = _portfolio_equity_for_entries(
                timestamp,
                cash,
                positions,
                signals,
            )

            # Daily loss limit includes realized and unrealized portfolio losses.
            if equity_for_entries <= (
                day_start_equity
                * (1.0 - config.max_daily_loss)
            ):
                continue

            entry_bar = frame.loc[timestamp]
            raw_entry = float(entry_bar["Open"])

            atr = float(
                signal_row.get("SIGNAL_ATR", np.nan)
            )

            if not math.isfinite(atr) or atr <= 0:
                continue

            entry = _slipped_buy(
                raw_entry,
                config.slippage_bps,
            )

            stop = (
                entry - atr * config.atr_stop_multiple
            )

            if stop <= 0 or stop >= entry:
                continue

            target = (
                entry
                + (entry - stop) * config.reward_risk
            )

            risk_budget = (
                equity_for_entries * config.risk_per_trade
            )

            risk_per_share = entry - stop

            shares_by_risk = math.floor(
                risk_budget / risk_per_share
            )

            max_notional = min(
                cash,
                equity_for_entries
                * config.max_position_notional_fraction,
            )

            shares_by_cash = math.floor(
                max_notional / entry
            )

            shares = int(
                min(shares_by_risk, shares_by_cash)
            )

            if shares <= 0:
                continue

            entry_fee = (
                shares * config.commission_per_share
            )

            notional = shares * entry

            if notional + entry_fee > cash:
                continue

            cash -= notional + entry_fee

            new_position = Position(
                symbol=symbol,
                setup=str(signal_row["SETUP"]),
                signal=str(signal_row["SIGNAL"]),
                entry_time=timestamp,
                entry_price=entry,
                stop_price=stop,
                target_price=target,
                shares=shares,
                entry_fee=entry_fee,
                entry_slippage=(
                    entry - raw_entry
                ) * shares,
                entry_equity=equity_for_entries,
            )

            positions[symbol] = new_position

            # Check stop/target on the entry bar using conservative stop-first logic.
            entry_high = float(entry_bar["High"])
            entry_low = float(entry_bar["Low"])

            immediate_reason = None
            immediate_price = None

            if raw_entry <= stop:
                immediate_reason, immediate_price = (
                    "STOP_GAP_ON_ENTRY",
                    raw_entry,
                )

            elif raw_entry >= target:
                immediate_reason, immediate_price = (
                    "TARGET_GAP_ON_ENTRY",
                    raw_entry,
                )

            elif (
                entry_low <= stop
                and entry_high >= target
            ):
                immediate_reason, immediate_price = (
                    "STOP_AND_TARGET_ENTRY_BAR_STOP_FIRST",
                    stop,
                )

            elif entry_low <= stop:
                immediate_reason, immediate_price = (
                    "STOP_LOSS_ENTRY_BAR",
                    stop,
                )

            elif entry_high >= target:
                immediate_reason, immediate_price = (
                    "TAKE_PROFIT_ENTRY_BAR",
                    target,
                )

            if immediate_reason:
                trade = _close_position(
                    new_position,
                    timestamp + pd.Timedelta(minutes=1),
                    immediate_price,
                    immediate_reason,
                    config,
                )

                closed.append(trade)

                cash += (
                    trade.exit_price * shares
                    - (
                        shares
                        * config.commission_per_share
                    )
                )

                daily_realized[session_date] = (
                    daily_realized.get(session_date, 0.0)
                    + trade.net_pnl
                )

                del positions[symbol]

        # End-of-minute equity, marking open positions at close.
        market_value = 0.0

        for sym, pos in positions.items():
            frame = signals[sym]

            if timestamp in frame.index:
                mark = float(
                    frame.at[timestamp, "Close"]
                )
            else:
                prior = frame.loc[
                    frame.index < timestamp
                ]

                mark = (
                    float(prior.iloc[-1]["Close"])
                    if not prior.empty
                    else pos.entry_price
                )

            market_value += mark * pos.shares

        equity_points.append(
            (
                timestamp + pd.Timedelta(minutes=1),
                cash + market_value,
            )
        )

    # Do not force-close positions at the end of the test.
    last_time = all_times[-1]
    unrealized = 0.0
    open_positions = []

    for symbol, pos in positions.items():
        frame = signals[symbol]
        last_row = frame.iloc[-1]
        mark = float(last_row["Close"])

        unrealized += (
            mark - pos.entry_price
        ) * pos.shares

        open_positions.append(
            {
                "symbol": symbol,
                "setup": pos.setup,
                "signal": pos.signal,
                "entry_time": pos.entry_time.isoformat(),
                "entry_price": round(pos.entry_price, 4),
                "mark_price": round(mark, 4),
                "shares": pos.shares,
                "unrealized_pnl_before_exit_costs": round(
                    (mark - pos.entry_price) * pos.shares,
                    2,
                ),
                "stop_price": round(pos.stop_price, 4),
                "target_price": round(pos.target_price, 4),
            }
        )

    curve = pd.Series(
        [config.starting_equity]
        + [value for _, value in equity_points],
        index=pd.DatetimeIndex(
            [all_times[0]]
            + [ts for ts, _ in equity_points]
        ),
        dtype=float,
    )

    ending_equity = cash + sum(
        float(signals[sym].iloc[-1]["Close"])
        * pos.shares
        for sym, pos in positions.items()
    )

    metrics = _trade_metrics(
        closed,
        config.starting_equity,
        ending_equity,
        curve,
    )

    metrics["open_positions_at_test_end"] = len(
        open_positions
    )

    metrics["unrealized_pnl_before_exit_costs"] = round(
        unrealized, 2
    )

    metrics["net_pnl_including_unrealized"] = round(
        ending_equity - config.starting_equity,
        2,
    )

    metrics["ending_equity_including_unrealized"] = round(
        ending_equity, 2
    )

    def subset_metrics(subset):
        subset_curve = pd.Series(
            [config.starting_equity]
            + [
                config.starting_equity
                + sum(
                    trade.net_pnl
                    for trade in subset[:i + 1]
                )
                for i in range(len(subset))
            ],
            dtype=float,
        )

        subset_end = config.starting_equity + sum(
            trade.net_pnl for trade in subset
        )

        return _trade_metrics(
            subset,
            config.starting_equity,
            subset_end,
            subset_curve,
        )

    by_signal = {}

    for label in ("STRONG BUY", "BUY"):
        subset = [
            trade
            for trade in closed
            if trade.signal == label
        ]

        by_signal[label] = subset_metrics(subset)

    by_setup = {}

    for label in ("ORB", "VWAP_PULLBACK"):
        subset = [
            trade
            for trade in closed
            if trade.setup == label
        ]

        by_setup[label] = subset_metrics(subset)

    return {
        "session_policy": policy,
        "data_feed": DATA_FEED.upper(),
        "symbols_with_data": sorted(signals.keys()),
        "first_bar": all_times[0].isoformat(),
        "last_bar": last_time.isoformat(),
        "metrics": metrics,
        "by_signal": by_signal,
        "by_setup": by_setup,
        "trades": [
            asdict(trade)
            for trade in closed
        ],
        "open_positions": open_positions,
        "assumptions": {
            "direction": "LONG_ONLY",
            "entry": (
                "Next available 1-minute bar open "
                "after the signal candle has closed"
            ),
            "stop": (
                f"{config.atr_stop_multiple} x 5-minute ATR"
            ),
            "target": (
                f"{config.reward_risk}:1 reward/risk"
            ),
            "same_bar_stop_and_target": (
                "STOP_FIRST (conservative)"
            ),
            "slippage_bps_each_side": config.slippage_bps,
            "commission_per_share_each_side": (
                config.commission_per_share
            ),
            "max_open_positions": config.max_open_positions,
            "risk_per_trade": config.risk_per_trade,
            "daily_loss_limit": config.max_daily_loss,
            "session_end_policy": policy,
            "unclosed_at_test_end": (
                "Marked to market; not force-closed"
            ),
        },
    }


def run_comparison(
    symbol_frames: Dict[str, pd.DataFrame],
    config: Optional[BacktestConfig] = None,
) -> dict:
    """Compare baseline and Volume Profile filter under identical execution rules."""
    config = config or BacktestConfig()

    return {
        "baseline_close_at_session_end": run_backtest(
            symbol_frames, config, "close", volume_profile_filter=False
        ),
        "baseline_hold_overnight": run_backtest(
            symbol_frames, config, "hold", volume_profile_filter=False
        ),
        "volume_profile_close_at_session_end": run_backtest(
            symbol_frames, config, "close", volume_profile_filter=True
        ),
        "volume_profile_hold_overnight": run_backtest(
            symbol_frames, config, "hold", volume_profile_filter=True
        ),
    }


def save_results(
    results: dict,
    config: BacktestConfig,
) -> Tuple[Path, Path]:
    output = Path(config.output_dir)
    output.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(UTC).strftime(
        "%Y%m%d_%H%M%S"
    )

    json_path = output / (
        f"intraday_backtest_{stamp}.json"
    )

    trades_path = output / (
        f"intraday_backtest_trades_{stamp}.csv"
    )

    json_path.write_text(
        json.dumps(
            results,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    rows = []

    for policy_key, report in results.items():
        for trade in report.get("trades", []):
            rows.append(
                {
                    "scenario": policy_key,
                    **trade,
                }
            )

    pd.DataFrame(rows).to_csv(
        trades_path,
        index=False,
    )

    return json_path, trades_path


def _print_report(results: dict) -> None:
    for scenario, report in results.items():
        print("\n" + "=" * 68)
        print(f"SCENARIO: {scenario}")
        print("=" * 68)

        print(
            json.dumps(
                report["metrics"],
                indent=2,
            )
        )

        print("By signal:")
        print(
            json.dumps(
                report["by_signal"],
                indent=2,
            )
        )

        print("By setup:")
        print(
            json.dumps(
                report["by_setup"],
                indent=2,
            )
        )

        print(
            "Open positions at test end: "
            f"{len(report['open_positions'])}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Long-only Intraday Precision 6-month "
            "backtest (Alpaca IEX by default)."
        )
    )

    parser.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
        help="Comma-separated US tickers",
    )

    parser.add_argument(
        "--months",
        type=int,
        default=6,
    )

    parser.add_argument(
        "--equity",
        type=float,
        default=100000.0,
    )

    parser.add_argument(
        "--feed",
        default=None,
        help="Optional Alpaca feed override, e.g. iex",
    )

    parser.add_argument(
        "--slippage-bps",
        type=float,
        default=5.0,
    )

    parser.add_argument(
        "--commission-per-share",
        type=float,
        default=0.0,
    )

    args = parser.parse_args()

    global DATA_FEED

    if args.feed:
        DATA_FEED = args.feed.strip().lower()

    config = BacktestConfig(
        months=max(1, int(args.months)),
        starting_equity=float(args.equity),
        slippage_bps=max(
            0.0,
            float(args.slippage_bps),
        ),
        commission_per_share=max(
            0.0,
            float(args.commission_per_share),
        ),
    )

    end = datetime.now(UTC)

    start = end - timedelta(
        days=round(30.4375 * config.months)
    )

    symbols = list(
        dict.fromkeys(
            _valid_symbol(item)
            for item in args.symbols.split(",")
            if item.strip()
        )
    )

    if not symbols:
        parser.error(
            "At least one ticker is required"
        )

    frames = {}

    for symbol in symbols:
        try:
            frames[symbol] = load_symbol_data(
                symbol,
                start,
                end,
                config,
            )

        except Exception as exc:
            LOG.exception(
                "Failed to load %s: %s",
                symbol,
                exc,
            )

    if not frames:
        raise RuntimeError(
            "No symbol data could be loaded"
        )

    results = run_comparison(
        frames,
        config,
    )

    _print_report(results)

    json_path, trades_path = save_results(
        results,
        config,
    )

    print(f"\nSaved report: {json_path}")
    print(f"Saved trades: {trades_path}")

    print(
        "NOTE: Alpaca IEX is a partial-market feed; results are not "
        "consolidated US-market volume/trade history."
    )

    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    raise SystemExit(main())
