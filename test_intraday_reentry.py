import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo
import pandas as pd
import intraday_reentry as reentry

NY = ZoneInfo("America/New_York")


def bars(prices, volumes=None):
    idx = pd.date_range("2026-12-02 09:30", periods=len(prices), freq="1min", tz=NY)
    volumes = volumes or [2000] * len(prices)
    return pd.DataFrame({
        "Open": prices,
        "High": [p + 0.04 for p in prices],
        "Low": [p - 0.04 for p in prices],
        "Close": prices,
        "Volume": volumes,
    }, index=idx)


class ReentryTests(unittest.TestCase):
    def test_feature_flag_is_disabled_for_missing_or_false_values(self):
        for value in (None, "", "false", "0", "no", "off"):
            with self.subTest(value=value):
                if value is None:
                    with mock.patch.dict("os.environ", {}, clear=True):
                        self.assertFalse(reentry.post_target_reentry_enabled())
                else:
                    self.assertFalse(reentry.post_target_reentry_enabled(value))

    def test_feature_flag_requires_explicit_truthy_value(self):
        for value in ("1", "true", "TRUE", "yes", "on"):
            with self.subTest(value=value):
                self.assertTrue(reentry.post_target_reentry_enabled(value))

    def test_requires_timezone_aware_index(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        frame.index = frame.index.tz_localize(None)
        result = reentry.evaluate_reentry(frame)
        self.assertEqual(result["event"], "NONE")
        self.assertFalse(result["order_submitted"])

    def test_requires_minimum_closed_bars(self):
        result = reentry.evaluate_reentry(bars([100 + i * 0.02 for i in range(20)]))
        self.assertEqual(result["event"], "NONE")
        self.assertIn("30", result["reason"])

    def test_now_excludes_unclosed_current_minute(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        now = frame.index[-1] + pd.Timedelta(seconds=30)
        result = reentry.evaluate_reentry(frame, now=now)
        self.assertNotEqual(result["bar_at"], frame.index[-1].isoformat())

    def test_signal_time_is_after_closed_bar_timestamp(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        result = reentry.evaluate_reentry(frame)
        self.assertEqual(
            pd.Timestamp(result["signal_at"]),
            pd.Timestamp(result["bar_at"]) + pd.Timedelta(minutes=1),
        )

    def test_all_results_are_read_only(self):
        result = reentry.evaluate_reentry(bars([100 + i * 0.02 for i in range(45)]))
        self.assertEqual(result["execution_mode"], "READ_ONLY")
        self.assertFalse(result["execution_candidate"])
        self.assertFalse(result["order_submitted"])

    def test_invalid_bar_ohlc_is_rejected(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        frame.iloc[-1, frame.columns.get_loc("High")] = 1
        result = reentry.evaluate_reentry(frame)
        self.assertNotEqual(result["event"], "STRONG_STRONG_BUY")

    def test_strong_strong_buy_requires_previous_target_hit(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        frame.iloc[-1, frame.columns.get_loc("Open")] = 101.15
        frame.iloc[-1, frame.columns.get_loc("High")] = 101.30
        frame.iloc[-1, frame.columns.get_loc("Low")] = 101.10
        frame.iloc[-1, frame.columns.get_loc("Close")] = 101.20
        n = len(frame)
        idx = frame.index
        atr = pd.Series([0.5] * n, index=idx)
        rsi = pd.Series([65.0] * (n - 1) + [66.0], index=idx)
        vwap = pd.Series([101.0] * n, index=idx)
        ema9 = pd.Series([101.10] * n, index=idx)
        ema20 = pd.Series([101.05] * n, index=idx)
        relvol = pd.Series([1.5] * n, index=idx)
        with unittest.mock.patch.object(
            reentry, "_indicators",
            return_value=(atr, rsi, vwap, ema9, ema20, relvol),
        ):
            without_target = reentry.evaluate_reentry(
                frame, now=idx[-1] + pd.Timedelta(minutes=2),
                previous_target_hit=False,
            )
            with_target = reentry.evaluate_reentry(
                frame, now=idx[-1] + pd.Timedelta(minutes=2),
                previous_target_hit=True,
            )
        self.assertNotEqual(without_target["event"], "STRONG_STRONG_BUY")
        self.assertEqual(with_target["event"], "STRONG_STRONG_BUY")
        self.assertEqual(with_target["execution_mode"], "READ_ONLY")
        self.assertFalse(with_target["order_submitted"])

    def test_reentry_confirmed_requires_previous_target_hit(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        frame.iloc[-1, frame.columns.get_loc("Open")] = 101.15
        frame.iloc[-1, frame.columns.get_loc("High")] = 101.30
        frame.iloc[-1, frame.columns.get_loc("Low")] = 101.10
        frame.iloc[-1, frame.columns.get_loc("Close")] = 101.20
        n = len(frame)
        idx = frame.index
        atr = pd.Series([0.5] * n, index=idx)
        rsi = pd.Series([65.0] * (n - 1) + [66.0], index=idx)
        vwap = pd.Series([101.0] * n, index=idx)
        ema9 = pd.Series([101.10] * n, index=idx)
        ema20 = pd.Series([101.05] * n, index=idx)
        relvol = pd.Series([1.5] * n, index=idx)
        with unittest.mock.patch.object(
            reentry, "_indicators",
            return_value=(atr, rsi, vwap, ema9, ema20, relvol),
        ):
            result = reentry.evaluate_reentry(
                frame, now=idx[-1] + pd.Timedelta(minutes=2),
                previous_target_hit=False,
            )
        self.assertNotIn(result["event"], {"REENTRY_CONFIRMED", "STRONG_STRONG_BUY"})

    def test_target_cycle_rejects_non_target_recommendation(self):
        with self.assertRaises(ValueError):
            reentry.start_post_target_cycle({
                "id": 7, "symbol": "IBM", "status": "ACTIVE",
                "target_hit_at": pd.Timestamp("2026-12-02T15:00:00Z").to_pydatetime(),
            })

    def test_target_cycle_requires_aware_target_timestamp(self):
        with self.assertRaises(ValueError):
            reentry.start_post_target_cycle({
                "id": 7, "symbol": "IBM", "status": "TARGET_HIT",
                "target_hit_at": pd.Timestamp("2026-12-02 10:00").to_pydatetime(),
            })

    def test_reentry_alert_discloses_read_only_and_no_orders(self):
        message = reentry.format_reentry_alert({
            "event": "STRONG_STRONG_BUY",
            "symbol": "IBM",
            "reason": "Exceptional post-target setup",
            "symbol_indicators": {"price": 250, "rsi": 66, "relative_volume": 1.5, "vwap": 249, "score": 95},
            "entry_price": 250, "stop_loss": 248, "target_price": 254, "risk_reward": 2,
        })
        self.assertIn("STRONG STRONG BUY RE-ENTRY", message)
        self.assertIn("READ_ONLY", message)
        self.assertIn("No orders submitted", message)

    def test_target_cycle_orchestration_is_read_only_when_no_target_hits(self):
        with mock.patch(
            "intraday_recommendations.get_intraday_recommendations",
            return_value=[],
        ), mock.patch.object(
            reentry, "expire_stale_reentry_cycles", return_value={"expired": 0}
        ), mock.patch.object(reentry, "get_reentry_cycles", return_value=[]):
            result = reentry.scan_post_target_reentries(
                now=pd.Timestamp("2026-12-02T16:00:00Z")
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["cycles_created"], 0)
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["orders_submitted"], 0)
        self.assertEqual(result["execution_mode"], "READ_ONLY")

    def test_active_target_cycle_fetches_bars_and_persists_new_event(self):
        cycle = {
            "id": 91, "symbol": "IBM",
            "started_at": pd.Timestamp("2026-12-02T15:00:00Z").to_pydatetime(),
        }
        expected = {
            "event": "STRONG_STRONG_BUY",
            "reason": "post-target confirmation",
            "symbol_indicators": {"price": 250.0, "score": 95},
            "bar_at": "2026-12-02T15:59:00+00:00",
            "signal_at": "2026-12-02T16:00:00+00:00",
            "execution_mode": "READ_ONLY",
            "order_submitted": False,
        }
        frame = bars([100 + i * 0.02 for i in range(40)])
        with mock.patch(
            "intraday_recommendations.get_intraday_recommendations",
            return_value=[],
        ), mock.patch.object(
            reentry, "expire_stale_reentry_cycles", return_value={"expired": 0}
        ), mock.patch.object(
            reentry, "get_reentry_cycles", return_value=[cycle]
        ), mock.patch(
            "intraday_engine.get_stock_bars", return_value=frame
        ) as fetch, mock.patch(
            "intraday_engine.remove_unclosed_candle", side_effect=lambda data, timeframe, now=None: data
        ), mock.patch.object(
            reentry, "evaluate_reentry", return_value=expected
        ), mock.patch.object(
            reentry, "record_reentry_event", return_value={"saved": True, "duplicate": False}
        ) as save:
            result = reentry.scan_post_target_reentries(
                now=pd.Timestamp("2026-12-02T16:01:00Z")
            )
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(save.call_count, 1)
        self.assertEqual(result["checked_symbols"], ["IBM"])
        self.assertEqual(result["alerts"][0]["event"], "STRONG_STRONG_BUY")
        self.assertEqual(result["orders_submitted"], 0)
        self.assertEqual(result["execution_mode"], "READ_ONLY")

    def test_stale_cycle_expiry_rejects_invalid_age(self):
        with self.assertRaises(ValueError):
            reentry.expire_stale_reentry_cycles(max_age_days=0)

    def test_controlled_pullback_can_emit_early_reentry_forming(self):
        prices = [100 + i * 0.001 for i in range(40)]
        frame = bars(prices)
        n, idx = len(frame), frame.index
        atr = pd.Series([0.5] * n, index=idx)
        rsi = pd.Series([59.0] * (n - 1) + [60.0], index=idx)
        vwap = pd.Series([100.03] * n, index=idx)
        ema9 = pd.Series([100.035] * n, index=idx)
        ema20 = pd.Series([100.034] * n, index=idx)
        relvol = pd.Series([0.9] * n, index=idx)
        with mock.patch.object(
            reentry, "_indicators",
            return_value=(atr, rsi, vwap, ema9, ema20, relvol),
        ):
            result = reentry.evaluate_reentry(
                frame, now=idx[-1] + pd.Timedelta(minutes=1),
                previous_target_hit=True,
            )
        self.assertEqual(result["event"], "REENTRY_FORMING")
        self.assertIsNone(result["entry_price"])
        self.assertFalse(result["order_submitted"])

    def test_replay_enters_on_next_bar_and_stop_wins_same_bar_tie(self):
        frame = bars([100.0] * 40)
        frame.iloc[30, frame.columns.get_loc("High")] = 102.2
        frame.iloc[30, frame.columns.get_loc("Low")] = 98.8
        candidate = {
            "event": "STRONG_STRONG_BUY",
            "bar_at": frame.index[29].isoformat(),
            "signal_at": (frame.index[29] + pd.Timedelta(minutes=1)).isoformat(),
            "stop_loss": 99.0, "target_price": 102.0,
        }
        with mock.patch.object(reentry, "evaluate_reentry", return_value=candidate):
            result = reentry.backtest_reentry_cycle(
                "IBM", frame,
                target_hit_at=frame.index[0] - pd.Timedelta(minutes=1),
                slippage_bps=0, fee_bps=0,
                now=frame.index[-1] + pd.Timedelta(minutes=1),
            )
        self.assertEqual(result["status"], "STOP_HIT")
        self.assertEqual(pd.Timestamp(result["entry_at"]), frame.index[30])
        self.assertEqual(result["orders_submitted"], 0)
        self.assertEqual(result["execution_mode"], "READ_ONLY")

    def test_replay_rejects_naive_as_of_time(self):
        frame = bars([100.0] * 40)
        with self.assertRaises(ValueError):
            reentry.backtest_reentry_cycle(
                "IBM", frame,
                target_hit_at=frame.index[0] - pd.Timedelta(minutes=1),
                now=datetime(2026, 12, 2, 11, 0),
            )


if __name__ == "__main__":
    unittest.main()
