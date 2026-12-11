"""Two-year, next-session-open replay: legacy Swing gate vs confirmed-entry gate.

Uses only daily OHLCV, enters at the following session's open, applies the
production 6-session validity and +10%/-5% levels, and deducts 10 bps round trip.
This is a research diagnostic, not a claim of executable intraday fills.
"""
import json
import sys
import warnings

import pandas as pd
import yfinance as yf

warnings.filterwarnings("ignore")

NASDAQ_FALLBACK = [
    "AAPL","MSFT","NVDA","AMZN","META","GOOGL","GOOG","AVGO","TSLA","COST",
    "NFLX","AMD","PEP","ADBE","CSCO","TMUS","LIN","QCOM","INTU","TXN",
    "AMGN","ISRG","BKNG","HON","AMAT","VRTX","PANW","ADP","GILD","SBUX"
]
DOW_FALLBACK = [
    "AAPL","AMGN","AMZN","AXP","BA","CAT","CRM","CSCO","CVX","DIS","GS","HD",
    "HON","IBM","JNJ","JPM","KO","MCD","MMM","MRK","MSFT","NKE","NVDA","PG",
    "SHW","TRV","UNH","V","VZ","WMT"
]
COST_BPS = 10


def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    return (100 - 100 / (1 + rs)).fillna(100)


def confirmation(close, high, low):
    if min(len(close), len(high), len(low)) < 7:
        return False
    higher_low = min(low[-3:-1]) > min(low[-6:-3])
    breakout = close[-1] > max(high[-6:-1])
    return bool(higher_low and breakout)


def legacy_gate(c, h, l, v):
    e20 = c.ewm(span=20, adjust=False).mean()
    e50 = c.ewm(span=50, adjust=False).mean()
    rv = float(rsi(c).iloc[-1])
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    signal = macd.ewm(span=9, adjust=False).mean()
    price = float(c.iloc[-1])
    ema20 = float(e20.iloc[-1])
    ema50 = float(e50.iloc[-1])
    volume_ratio = float(v.iloc[-1] / v.iloc[-21:-1].mean()) if v.iloc[-21:-1].mean() > 0 else 0
    resistance = float(h.iloc[-21:-1].max())
    dist_resistance = (resistance - price) / price
    dist_ema = (price - ema20) / ema20 if ema20 else 0
    trend = price > ema20 and ema20 > ema50
    bullish = float(macd.iloc[-1]) > float(signal.iloc[-1])
    score = (
        (25 if trend else 15 if price > ema20 and price > ema50 else 0)
        + (20 if bullish else 0)
        + (15 if 50 <= rv <= 68 else 8 if 45 <= rv < 50 or 68 < rv <= 70 else 4 if 40 <= rv < 45 else 0)
        + (15 if volume_ratio >= 1.20 else 10 if volume_ratio >= 0.80 else 5 if volume_ratio >= 0.50 else 0)
        + (15 if price > resistance or (dist_resistance >= 0.03 and dist_ema <= 0.08) else 8 if dist_resistance >= 0.015 and dist_ema <= 0.12 else 0)
        + (10 if price > resistance and volume_ratio >= 1.20 else 5 if price > resistance else 0)
    )
    near_resistance = price <= resistance and dist_resistance < 0.015
    extended = dist_ema > 0.12
    allowed = score >= 75 and trend and bullish and 50 <= rv <= 68 and volume_ratio >= 0.80 and not near_resistance and not extended
    return allowed, {
        "trend": trend, "bullish": bullish, "rsi": rv,
        "volume_ratio": volume_ratio, "near_resistance": near_resistance,
        "extended": extended, "score": int(score), "resistance": resistance,
        "ema20": ema20, "ema50": ema50,
    }


def evaluate_trade(frame, signal_idx):
    entry_idx = signal_idx + 1
    if entry_idx >= len(frame):
        return None
    entry = float(frame["Open"].iloc[entry_idx])
    reference = float(frame["Close"].iloc[signal_idx])
    if entry <= 0 or reference <= 0:
        return None
    target, stop = entry * 1.10, entry * 0.95
    end_idx = min(entry_idx + 6, len(frame) - 1)
    for j in range(entry_idx, end_idx + 1):
        high, low = float(frame["High"].iloc[j]), float(frame["Low"].iloc[j])
        hit_target, hit_stop = high >= target, low <= stop
        if hit_target and hit_stop:
            return {"status": "AMBIGUOUS", "return_pct": None, "gap_pct": abs(entry / reference - 1)}
        if hit_target:
            return {"status": "TARGET", "return_pct": 10.0 - COST_BPS / 100, "gap_pct": abs(entry / reference - 1)}
        if hit_stop:
            return {"status": "STOP", "return_pct": -5.0 - COST_BPS / 100, "gap_pct": abs(entry / reference - 1)}
    exit_price = float(frame["Close"].iloc[end_idx])
    return {"status": "EXPIRED", "return_pct": (exit_price / entry - 1) * 100 - COST_BPS / 100, "gap_pct": abs(entry / reference - 1)}


def summarize(trades):
    valid = [t for t in trades if t["status"] != "AMBIGUOUS" and t["return_pct"] is not None]
    returns = [t["return_pct"] for t in valid]
    wins = [x for x in returns if x > 0]
    losses = [x for x in returns if x < 0]
    gross_loss = abs(sum(losses))
    return {
        "trades": len(valid),
        "ambiguous": len(trades) - len(valid),
        "target_hits": sum(t["status"] == "TARGET" for t in valid),
        "stop_hits": sum(t["status"] == "STOP" for t in valid),
        "expired": sum(t["status"] == "EXPIRED" for t in valid),
        "win_rate_pct": round(100 * len(wins) / len(valid), 2) if valid else 0,
        "average_return_pct": round(sum(returns) / len(valid), 3) if valid else 0,
        "expectancy_R": round((sum(returns) / len(valid)) / 5.0, 4) if valid else 0,
        "profit_factor": round(sum(wins) / gross_loss, 3) if gross_loss else None,
        "average_entry_gap_pct": round(100 * sum(t["gap_pct"] for t in valid) / len(valid), 3) if valid else 0,
    }


def download_universe():
    symbols = sorted(set(NASDAQ_FALLBACK + DOW_FALLBACK))
    raw = yf.download(
        tickers=symbols, period="2y", interval="1d", auto_adjust=True,
        group_by="ticker", threads=True, progress=False, timeout=30
    )
    frames = {}
    for symbol in symbols:
        try:
            if isinstance(raw.columns, pd.MultiIndex):
                frame = raw[symbol].copy()
            else:
                frame = raw.copy()
            frame = frame.dropna(subset=["Open", "High", "Low", "Close", "Volume"])
            if len(frame) >= 120:
                frames[symbol] = frame
        except Exception:
            continue
    return symbols, frames


def run():
    requested, frames = download_universe()
    coverage = len(frames) / len(requested) if requested else 0
    if coverage < 0.80:
        print(json.dumps({"error": "INSUFFICIENT_DATA_COVERAGE", "requested": len(requested), "covered": len(frames), "coverage_pct": round(coverage * 100, 2)}, indent=2))
        return 2

    legacy_trades, revised_trades = [], []
    symbols_tested = 0
    for symbol, frame in frames.items():
        frame = frame.sort_index()
        c, h, l, v = frame["Close"], frame["High"], frame["Low"], frame["Volume"]
        if len(frame) < 130:
            continue
        symbols_tested += 1
        legacy_next, revised_next = 60, 60
        for idx in range(60, len(frame) - 7):
            allowed, metrics = legacy_gate(c.iloc[:idx+1], h.iloc[:idx+1], l.iloc[:idx+1], v.iloc[:idx+1])
            if allowed and idx >= legacy_next:
                trade = evaluate_trade(frame, idx)
                if trade:
                    legacy_trades.append(trade)
                    legacy_next = idx + 7

            confirmed = confirmation(
                c.iloc[:idx+1].tolist(), h.iloc[:idx+1].tolist(), l.iloc[:idx+1].tolist()
            )
            revised_allowed = (
                allowed and confirmed
                and abs(float(frame["Open"].iloc[idx+1]) / float(c.iloc[idx]) - 1) <= 0.015
            )
            if revised_allowed and idx >= revised_next:
                trade = evaluate_trade(frame, idx)
                if trade:
                    revised_trades.append(trade)
                    revised_next = idx + 7

    result = {
        "period": "2y",
        "symbols_requested": len(requested),
        "symbols_covered": len(frames),
        "symbols_tested": symbols_tested,
        "coverage_pct": round(coverage * 100, 2),
        "cost_round_trip_bps": COST_BPS,
        "entry_model": "next_session_open; revised additionally rejects >1.5% gap",
        "legacy": summarize(legacy_trades),
        "revised": summarize(revised_trades),
        "note": "Daily-bar proxy. Intraday 10:00 entry prices are unavailable in this replay; no look-ahead is used."
    }
    print(json.dumps(result, indent=2))
    if result["legacy"]["trades"] < 30 or result["revised"]["trades"] < 30:
        print("WARNING: fewer than 30 valid trades in one arm; evidence is weak.")
    return 0


if __name__ == "__main__":
    sys.exit(run())
