import unittest
import pandas as pd

from intraday_production_parity_portfolio import run


class ProductionParityPortfolioTests(unittest.TestCase):
    def test_applies_position_limits_and_risk_sizing(self):
        entry_time = pd.Timestamp("2026-12-01T14:31:00Z")
        next_time = pd.Timestamp("2026-12-01T14:32:00Z")
        frame = pd.DataFrame({
            "Open": [100.0, 100.0, 100.0],
            "High": [100.5, 106.0, 106.0],
            "Low": [99.5, 99.5, 99.5],
            "Close": [100.0, 105.0, 105.0],
            "Volume": [1000, 1000, 1000],
        }, index=pd.DatetimeIndex([
            pd.Timestamp("2026-12-01T14:30:00Z"),
            entry_time,
            next_time,
        ]))
        report = {"events": [{
            "symbol": "TEST", "entry_time": entry_time.isoformat(),
            "entry": 100.0, "stop_loss": 98.0, "target": 105.0,
            "signal": "BUY", "score": 85, "target_method": "TEST",
        }]}
        result = run(report, {"TEST": frame}, starting_equity=100000.0)
        self.assertEqual(result["closed_trades"], 1)
        self.assertEqual(result["exit_reasons"]["TARGET"], 1)
        self.assertGreater(result["net_pnl"], 0)
        self.assertLessEqual(result["max_open_positions_observed"], 3)

    def test_rejects_invalid_rr(self):
        entry_time = pd.Timestamp("2026-12-01T14:31:00Z")
        frame = pd.DataFrame({
            "Open": [100.0, 100.0], "High": [100.1, 100.1],
            "Low": [99.9, 99.9], "Close": [100.0, 100.0],
            "Volume": [1000, 1000],
        }, index=pd.DatetimeIndex([
            pd.Timestamp("2026-12-01T14:30:00Z"), entry_time,
        ]))
        report = {"events": [{
            "symbol": "TEST", "entry_time": entry_time.isoformat(),
            "entry": 100.0, "stop_loss": 99.0, "target": 101.0,
            "signal": "BUY", "score": 75,
        }]}
        result = run(report, {"TEST": frame}, starting_equity=100000.0)
        self.assertEqual(result["closed_trades"], 0)


    def test_uses_next_minute_fill_with_production_structural_levels(self):
        entry_time = pd.Timestamp("2026-12-01T14:31:00Z")
        exit_time = pd.Timestamp("2026-12-01T14:32:00Z")
        frame = pd.DataFrame({
            "Open": [100.0, 100.0, 100.1],
            "High": [100.2, 100.2, 102.3],
            "Low": [99.8, 99.8, 100.0],
            "Close": [100.0, 100.1, 102.0],
            "Volume": [1000, 1000, 1000],
        }, index=pd.DatetimeIndex([
            pd.Timestamp("2026-12-01T14:30:00Z"), entry_time, exit_time,
        ]))
        report = {"events": [{
            "symbol": "TEST",
            "entry_time": entry_time.isoformat(),
            "entry": 99.5,
            "entry_price_raw": 100.0,
            "stop_loss": 99.0,
            "target": 102.2,
            "target_method": "NEAREST_15M_SWING_RESISTANCE",
            "signal": "BUY",
            "score": 85,
        }]}
        result = run(report, {"TEST": frame}, starting_equity=100000.0)
        self.assertEqual(result["closed_trades"], 1)
        trade = result["trades"][0]
        self.assertAlmostEqual(trade["signal_entry"], 99.5)
        self.assertGreater(trade["entry"], 100.0)
        self.assertEqual(trade["exit_reason"], "TARGET")

if __name__ == "__main__":
    unittest.main()
