import pandas as pd

from swing_early_opportunity import analyze_early_opportunity


def calculate_rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    return (100 - 100 / (1 + rs)).fillna(100)


def sample_bars(count):
    index = pd.date_range("2026-01-01", periods=count, freq="B")
    close = [100.0] * count
    return pd.DataFrame({
        "Open": close,
        "High": [value + 1 for value in close],
        "Low": [value - 1 for value in close],
        "Close": close,
        "Volume": [100000] * count,
    }, index=index)


def test_rejects_fewer_than_twenty_completed_bars():
    assert analyze_early_opportunity("TEST", sample_bars(19), calculate_rsi) is None


def test_flat_price_history_never_becomes_early_opportunity():
    result = analyze_early_opportunity("TEST", sample_bars(30), calculate_rsi)
    assert result is not None
    assert result["signal"] == "NO SIGNAL"
    assert result["entry_allowed"] is False


def test_ema50_is_not_claimed_before_fifty_bars():
    result = analyze_early_opportunity("TEST", sample_bars(30), calculate_rsi)
    assert result["ema50"] is None


def test_ema50_is_available_after_fifty_bars_but_signal_stays_separate():
    result = analyze_early_opportunity("TEST", sample_bars(55), calculate_rsi)
    assert result["ema50"] is not None
    assert result["recommendation_type"] == "EARLY"
