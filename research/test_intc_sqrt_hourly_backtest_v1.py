import unittest
from decimal import Decimal, ROUND_HALF_UP
import pandas as pd

from research.intc_sqrt_hourly_backtest_v1 import rounded_delta, resample_one_day_hourly, analyze


class IntcSqrtHourlyTests(unittest.TestCase):
    def test_delta_is_rounded_before_level_calculation(self):
        self.assertEqual(rounded_delta(60.0), 1.94)
        self.assertEqual(60.0 + rounded_delta(60.0), 61.94)
        self.assertEqual(60.0 + 2 * rounded_delta(60.0), 63.88)

    def test_digit_divisors(self):
        self.assertEqual(rounded_delta(60.0), float((Decimal("60").sqrt()/Decimal(4)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)))
        self.assertEqual(rounded_delta(150.0), float((Decimal("150").sqrt()/Decimal(3)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)))
        self.assertEqual(rounded_delta(1200.0), float((Decimal("1200").sqrt()/Decimal(4)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)))

    def test_unsupported_single_digit_price_is_flagged(self):
        with self.assertRaises(ValueError):
            rounded_delta(9.99)

    def test_hourly_bars_only_include_complete_60_minute_buckets(self):
        idx = pd.date_range("2026-12-01 14:30:00+00:00", periods=125, freq="min")
        values = [60.0] * len(idx)
        d = pd.DataFrame({"Open":values,"High":[61.0]*len(idx),"Low":[59.0]*len(idx),"Close":values,"Volume":[100]*len(idx)}, index=idx)
        hourly = resample_one_day_hourly(d)
        self.assertEqual(len(hourly), 2)
        self.assertEqual(list(hourly.index.tz_convert("America/New_York").strftime("%H:%M")), ["09:30","10:30"])

    def test_analyzer_emits_long_only_daily_records(self):
        idx = pd.date_range("2026-12-01 14:30:00+00:00", periods=390, freq="min")
        # P0=60 => Delta=1.94, release=61.94; first full hour opens/closes above it.
        opens = [60.0] + [62.0]*389
        closes = [62.0]*390
        highs = [62.2]*390
        lows = [59.9]*390
        frame = pd.DataFrame({"Open":opens,"High":highs,"Low":lows,"Close":closes,"Volume":[1000]*390}, index=idx)
        daily, trades = analyze(frame)
        self.assertEqual(len(daily), 1)
        self.assertIn("entry_triggered", daily.columns)
        self.assertTrue((trades.get("entry_price", pd.Series(dtype=float)) > 0).all())


if __name__ == "__main__":
    unittest.main()
