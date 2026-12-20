"""Conservative early-listing Swing path for stocks with 15-59 completed daily bars."""
import math
import pandas as pd
from swing_signal_quality import (
    price_action_confirmation, reject_sharp_selloff_rebound,
    early_structural_trade_levels,
)


def analyze_early_opportunity(symbol, df, calculate_rsi):
    """Strict short-history gates; standard 60-bar strategy remains unchanged."""
    if df is None or len(df) < 15:
        return None
    try:
        data = df.copy()
        for column in ("Close", "High", "Low", "Volume"):
            data[column] = pd.to_numeric(data[column], errors="coerce")
        data = data.dropna(subset=["Close", "High", "Low", "Volume"])
        if len(data) < 15:
            return None
        close, high, low, volume = (data[c].astype(float) for c in ("Close", "High", "Low", "Volume"))
        price = float(close.iloc[-1])
        ema20 = close.ewm(span=20, adjust=False).mean()
        e20, e20_prior = float(ema20.iloc[-1]), float(ema20.iloc[-4])
        rv = float(calculate_rsi(close).iloc[-1])
        macd_line = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
        macd_signal = macd_line.ewm(span=9, adjust=False).mean()
        mv, sv = float(macd_line.iloc[-1]), float(macd_signal.iloc[-1])
        momentum_ok = (mv > sv) if len(data) >= 26 else (price > float(close.iloc[-6]) and e20 > e20_prior)
        volume_window = min(10, len(data) - 1)
        baseline_volume = volume.iloc[-(volume_window + 1):-1]
        typical_volume = float(baseline_volume.median())
        volume_ratio = float(volume.iloc[-1]) / typical_volume if typical_volume > 0 else 0.0
        lookback = min(10, len(data) - 1)
        resistance = float(high.iloc[-(lookback + 1):-1].max())
        support_window = min(5, len(data) - 1)
        support = float(low.iloc[-(support_window + 1):-1].min())
        price_action = price_action_confirmation(close, high, low)
        rebound_guard = reject_sharp_selloff_rebound(close)
        if not all(math.isfinite(v) and v > 0 for v in (price, e20, resistance, support)):
            return None
        if not all(math.isfinite(v) for v in (rv, mv, sv, volume_ratio)):
            return None
        trend_ok = price > e20 and e20 > e20_prior
        ema50_value = None
        if len(data) >= 50:
            ema50_value = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
            trend_ok = trend_ok and e20 > ema50_value
        distance_ema = (price - e20) / e20 if e20 else float("inf")
        breakout = price > resistance * 1.005
        levels = early_structural_trade_levels(price, high, low, close)
        stop = float(levels["stop_price"]) if levels else None
        target = float(levels["target_price"]) if levels else None
        risk_pct = float(levels["risk_pct"]) if levels else float("inf")
        details = {
            "trend": 20 if trend_ok else 0,
            "momentum": 20 if momentum_ok else 0,
            "rsi": 15 if 50 <= rv <= 72 else 0,
            "volume": 15 if volume_ratio >= 1.50 else 0,
            "breakout": 20 if breakout else 0,
            "price_action": 10 if price_action.get("confirmed") else 0,
        }
        score = int(sum(details.values()))
        allowed = (
            score >= 85 and trend_ok and momentum_ok and 50 <= rv <= 72
            and volume_ratio >= 1.50 and breakout and price_action.get("confirmed")
            and not rebound_guard.get("blocked") and 0.01 <= risk_pct <= 0.06
            and 0 < distance_ema <= 0.08 and levels is not None
        )
        result = {
            "symbol": symbol, "price": price, "candle_date": str(pd.Timestamp(data.index[-1]).date()), "score": score,
            "signal": "EARLY OPPORTUNITY" if allowed else "NO SIGNAL",
            "recommendation_type": "EARLY", "entry_allowed": bool(allowed),
            "rsi": rv, "rsi_status": "READY" if 50 <= rv <= 72 else "WEAK",
            "rsi_label": "فرصة مبكرة بشروط صارمة وتاريخ محدود" if allowed else "تقييم مبكر غير مكتمل",
            "ema20": e20, "ema50": ema50_value, "macd": mv, "macd_signal": sv,
            "volume_ratio": volume_ratio, "resistance": resistance, "support": support,
            "target_price": target if allowed else None, "stop_price": stop if allowed else None,
            "structural_levels": levels if allowed else None,
            "details": details, "distance_to_resistance": (resistance - price) / price,
            "distance_from_ema20": distance_ema, "trend_up": trend_ok,
            "trend_down": price < e20, "macd_bullish": momentum_ok,
            "near_resistance": not breakout, "extended": distance_ema > 0.08,
            "price_action": price_action, "rebound_guard": rebound_guard,
        }
        return result
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return None
