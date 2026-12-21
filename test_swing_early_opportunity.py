import unittest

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

    def test_strong_momentum_without_overhead_resistance_is_rejected(self):
        close = [
            100.0, 99.2901, 99.5807, 98.8254, 100.2894, 99.4525, 96.8739,
            96.1239, 93.9287, 93.9777, 95.275, 96.1145, 94.6788, 93.9105,
            96.0324, 96.4966, 96.598, 97.9278, 100.9538, 102.6394, 102.9142,
            103.4565, 104.3297, 103.6691, 102.4628, 102.6298, 101.5714,
            101.5981, 101.8171, 104.8227, 103.8615, 103.8136, 103.7127,
            104.3627, 106.7,
        ]
        high = [
            100.2127, 99.7212, 100.0232, 99.6087, 100.4507, 99.9076, 97.5908,
            96.4884, 94.1947, 94.4374, 95.5838, 96.8344, 94.8296, 94.1403,
            96.1849, 97.074, 96.8928, 98.6428, 101.6863, 103.4148, 103.2016,
            103.5605, 104.7171, 104.4713, 103.113, 102.7753, 102.1725,
            102.3519, 102.6086, 105.4529, 104.5928, 104.529, 104.0766,
            104.5395, 107.0,
        ]
        low = [
            99.8042, 98.9238, 98.7871, 98.3393, 99.8229, 98.6932, 96.5844,
            95.3553, 93.2352, 93.6443, 94.9615, 95.9333, 93.9772, 93.6945,
            95.9304, 95.7989, 96.0969, 97.3693, 100.3348, 102.5061, 102.7451,
            102.9911, 104.1887, 103.1994, 101.8322, 102.0549, 101.0314,
            101.4635, 101.5466, 104.0594, 103.668, 103.3223, 103.5727,
            103.5722, 105.5548,
        ]
        volume = [100000.0] * 34 + [160000.0]
        frame = pd.DataFrame({
            "Close": close, "High": high, "Low": low, "Volume": volume
        })
        approved = analyze_early_opportunity("TEST", frame, calculate_rsi)
        self.assertIsNotNone(approved)
        self.assertEqual(approved["signal"], "NO SIGNAL", msg=repr(approved))
        self.assertFalse(approved["entry_allowed"])
        self.assertIsNone(approved["target_price"])
        self.assertIsNone(approved["stop_price"])
        self.assertIsNone(approved["structural_levels"])


if __name__ == "__main__":
    unittest.main()
