import unittest

import numpy as np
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


class EarlyOpportunityTests(unittest.TestCase):
    def test_rejects_fewer_than_fifteen_completed_bars(self):
        self.assertIsNone(analyze_early_opportunity("TEST", sample_bars(14), calculate_rsi))

    def test_accepts_fifteen_bars_for_early_assessment(self):
        result = analyze_early_opportunity("TEST", sample_bars(15), calculate_rsi)
        self.assertIsNotNone(result)
        self.assertEqual(result["signal"], "NO SIGNAL")

    def test_flat_price_history_never_becomes_early_opportunity(self):
        result = analyze_early_opportunity("TEST", sample_bars(30), calculate_rsi)
        self.assertIsNotNone(result)
        self.assertEqual(result["signal"], "NO SIGNAL")
        self.assertFalse(result["entry_allowed"])

    def test_ema50_is_not_claimed_before_fifty_bars(self):
        result = analyze_early_opportunity("TEST", sample_bars(30), calculate_rsi)
        self.assertIsNone(result["ema50"])

    def test_ema50_is_available_after_fifty_bars_but_signal_stays_separate(self):
        result = analyze_early_opportunity("TEST", sample_bars(55), calculate_rsi)
        self.assertIsNotNone(result["ema50"])
        self.assertEqual(result["recommendation_type"], "EARLY")

    def test_strong_early_setup_can_pass_without_sixty_bars(self):
        rng = np.random.default_rng(7)
        approved = None
        for _ in range(30):
            count = 35
            returns = rng.normal(0.001, 0.012, count - 1)
            close = 100 * np.exp(np.r_[0, np.cumsum(returns)])
            close[-1] = max(close[-1], max(close[-11:-1]) * 1.005)
            high = close * (1 + rng.uniform(0.001, 0.008, count))
            low = close * (1 - rng.uniform(0.001, 0.008, count))
            volume = np.full(count, 100000.0)
            volume[-1] = 160000.0
            frame = pd.DataFrame({
                "Close": close, "High": high, "Low": low, "Volume": volume
            })
            approved = analyze_early_opportunity("TEST", frame, calculate_rsi)
            if approved and approved["signal"] == "EARLY OPPORTUNITY":
                break
        self.assertIsNotNone(approved)
        self.assertEqual(approved["signal"], "EARLY OPPORTUNITY")
        self.assertTrue(approved["entry_allowed"])
        self.assertGreater(approved["target_price"], approved["price"])
        self.assertGreater(approved["price"], approved["stop_price"])


if __name__ == "__main__":
    unittest.main()
