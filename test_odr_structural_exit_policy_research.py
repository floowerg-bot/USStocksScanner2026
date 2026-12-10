import unittest
import pandas as pd

from tools.odr_structural_exit_policy_research import simulate_structural_exit


class StructuralExitReplayTests(unittest.TestCase):
    def setUp(self):
        self.trade = {
            "symbol": "TEST",
            "session_date": "2026-12-01",
            "entry_at": "2026-12-01T14:30:00+00:00",
            "entry": 100.0,
            "target": 101.0,
            "stop": 99.0,
            "risk_reward": 1.0,
            "target_source": "confirmed_15m_resistance_zone",
        }
        self.index = pd.date_range("2026-12-01T14:30:00Z", periods=4, freq="min")

    def bars(self, highs, lows, closes):
        return pd.DataFrame(
            {"High": highs, "Low": lows, "Close": closes},
            index=self.index[:len(highs)],
        )

    def test_stop_wins_when_stop_and_target_touch_same_minute(self):
        result = simulate_structural_exit(
            self.trade, self.bars([102], [98], [100])
        )
        self.assertEqual(result["status"], "STOP_HIT")
        self.assertEqual(result["bars_held"], 1)

    def test_structural_target_is_used_without_replacing_it_with_fixed_percent(self):
        result = simulate_structural_exit(
            self.trade, self.bars([101.1], [99.5], [100.8])
        )
        self.assertEqual(result["status"], "TARGET_HIT")
        self.assertEqual(result["target"], 101.0)

    def test_time_exit_occurs_after_requested_closed_minute_bars(self):
        result = simulate_structural_exit(
            self.trade,
            self.bars([100.2, 100.3, 100.4], [99.8, 99.7, 99.6], [100.1, 100.2, 100.3]),
            max_bars=2,
        )
        self.assertEqual(result["status"], "TIME_EXIT")
        self.assertEqual(result["bars_held"], 2)

    def test_untriggered_structural_trade_expires_at_session_end(self):
        result = simulate_structural_exit(
            self.trade,
            self.bars([100.2, 100.3], [99.8, 99.7], [100.1, 100.2]),
        )
        self.assertEqual(result["status"], "EXPIRED")
        self.assertEqual(result["bars_held"], 2)


if __name__ == "__main__":
    unittest.main()
