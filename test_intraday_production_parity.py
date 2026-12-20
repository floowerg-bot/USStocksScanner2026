import unittest
from unittest.mock import patch

import pandas as pd

import intraday_production_parity as parity


class ProductionParityReplayTests(unittest.TestCase):
    def test_resample_excludes_unclosed_bucket(self):
        idx = pd.date_range("2026-12-01T14:30:00Z", periods=10, freq="min")
        raw = pd.DataFrame({
            "Open": [10.0] * 10, "High": [10.2] * 10,
            "Low": [9.8] * 10, "Close": [10.1] * 10,
            "Volume": [100] * 10,
        }, index=idx)
        closed = parity._closed_resample(raw, 5, idx[4] + pd.Timedelta(minutes=1))
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed.index[0], idx[0])
        later = parity._closed_resample(raw, 5, idx[9] + pd.Timedelta(minutes=1))
        self.assertEqual(len(later), 2)

    def test_replay_calls_live_analyzer_and_only_uses_closed_buckets(self):
        idx = pd.date_range("2026-12-01T14:30:00Z", periods=800, freq="min")
        close = pd.Series(range(100, 900), index=idx, dtype=float)
        raw = pd.DataFrame({
            "Open": close - 0.1, "High": close + 0.2,
            "Low": close - 0.2, "Close": close,
            "Volume": [1000] * len(idx),
        }, index=idx)
        observed = []

        def fake_analyzer(bars_1m, bars_5m, bars_15m, session_bars_5m=None,
                          allow_prior_session_15m=False):
            observed.append((bars_1m.index[-1], bars_5m.index[-1], bars_15m.index[-1],
                             session_bars_5m.index[-1]))
            one_close = bars_1m.index[-1] + pd.Timedelta(minutes=1)
            five_close = bars_5m.index[-1] + pd.Timedelta(minutes=5)
            fifteen_close = bars_15m.index[-1] + pd.Timedelta(minutes=15)
            self.assertLessEqual(five_close, one_close)
            self.assertLessEqual(fifteen_close, one_close)
            self.assertLessEqual(session_bars_5m.index[-1], bars_5m.index[-1])
            return {"entry_ready": False}

        with patch.object(parity.live, "analyze_intraday_signal", side_effect=fake_analyzer):
            parity.replay_symbol(raw, "TEST")
        self.assertGreater(len(observed), 0)


if __name__ == "__main__":
    unittest.main()
