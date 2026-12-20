import unittest
import json
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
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

    def test_replay_uses_live_analyzer_closed_buckets_and_bounded_windows(self):
        idx = pd.date_range("2026-12-01T14:30:00Z", periods=800, freq="min")
        close = pd.Series(range(100, 900), index=idx, dtype=float)
        raw = pd.DataFrame({
            "Open": close - 0.1, "High": close + 0.2,
            "Low": close - 0.2, "Close": close,
            "Volume": [1000] * len(idx),
        }, index=idx)
        observed = []
        full = parity._ORIGINAL_ADD_INDICATORS(parity.bt._regular_session_only(raw))

        def fake_analyzer(bars_1m, bars_5m, bars_15m, session_bars_5m=None,
                          allow_prior_session_15m=False):
            observed.append((bars_1m.copy(), bars_5m.copy(), bars_15m.copy(), session_bars_5m.copy()))
            self.assertEqual(len(bars_1m), parity.WINDOW_BARS)
            self.assertLessEqual(len(bars_5m), parity.WINDOW_BARS)
            self.assertLessEqual(len(bars_15m), parity.WINDOW_BARS)
            for frame in (bars_1m, bars_5m, bars_15m):
                for column in parity.INDICATOR_COLUMNS:
                    self.assertIn(column, frame.columns)
            one_close = bars_1m.index[-1] + pd.Timedelta(minutes=1)
            five_close = bars_5m.index[-1] + pd.Timedelta(minutes=5)
            fifteen_close = bars_15m.index[-1] + pd.Timedelta(minutes=15)
            self.assertLessEqual(five_close, one_close)
            self.assertLessEqual(fifteen_close, one_close)
            self.assertLessEqual(session_bars_5m.index[-1], bars_5m.index[-1])
            self.assertEqual(set(session_bars_5m.index.tz_convert(parity.NY).date), {one_close.tz_convert(parity.NY).date()})
            expected = full.loc[bars_1m.index[-1], "EMA9"]
            self.assertAlmostEqual(float(bars_1m.iloc[-1]["EMA9"]), float(expected), places=10)
            return {"entry_ready": False}

        with patch.object(parity.live, "analyze_intraday_signal", side_effect=fake_analyzer):
            parity.replay_symbol(raw, "TEST")
        self.assertGreater(len(observed), 0)

    def test_symbol_progress_stats_are_returned(self):
        idx = pd.date_range("2026-12-01T14:30:00Z", periods=800, freq="min")
        close = pd.Series(range(100, 900), index=idx, dtype=float)
        raw = pd.DataFrame({
            "Open": close - 0.1, "High": close + 0.2,
            "Low": close - 0.2, "Close": close,
            "Volume": [1000] * len(idx),
        }, index=idx)
        stats = {}
        with patch.object(parity.live, "analyze_intraday_signal", return_value={"entry_ready": False}):
            events = parity.replay_symbol(raw, "TEST", stats=stats)
        self.assertEqual(events, [])
        self.assertGreater(stats["evaluations"], 0)
        self.assertEqual(stats["candidate_count"], 0)
        self.assertGreaterEqual(stats["elapsed_seconds"], 0)


    def test_bounded_precomputed_input_matches_full_history_analyzer(self):
        import numpy as np

        days = []
        for day in ("2026-12-01", "2026-12-02"):
            start = pd.Timestamp(f"{day}T14:30:00Z")
            days.append(pd.date_range(start, periods=390, freq="min"))
        idx = days[0].append(days[1])
        values = [100 + i * 0.012 + 1.5 * np.sin(i / 17.0) for i in range(len(idx))]
        close = pd.Series(values, index=idx, dtype=float)
        raw = pd.DataFrame({
            "Open": close - 0.04,
            "High": close + 0.18,
            "Low": close - 0.18,
            "Close": close,
            "Volume": [1000 + (i % 17) * 25 for i in range(len(idx))],
        }, index=idx)

        bars = parity.bt._regular_session_only(raw)
        one_full = parity._ORIGINAL_ADD_INDICATORS(bars)
        five_full = parity._ORIGINAL_ADD_INDICATORS(parity.bt._resample_session(bars, 5))
        session_keys = pd.Series(five_full.index.tz_convert(parity.NY).date, index=five_full.index)
        typical = (five_full["High"] + five_full["Low"] + five_full["Close"]) / 3
        five_full["SESSION_VWAP"] = (
            (typical * five_full["Volume"]).groupby(session_keys).cumsum()
            / five_full["Volume"].groupby(session_keys).cumsum().replace(0, float("nan"))
        )
        fifteen_full = parity._ORIGINAL_ADD_INDICATORS(parity.bt._resample_session(bars, 15))

        # Compare several completed 5m evaluation points late in the second session.
        for pos in (len(bars) - 30, len(bars) - 20, len(bars) - 10):
            asof = bars.index[pos] + pd.Timedelta(minutes=1)
            five_ends = five_full.index + pd.Timedelta(minutes=5)
            fifteen_ends = fifteen_full.index + pd.Timedelta(minutes=15)
            five_pos = five_ends.searchsorted(asof, side="right") - 1
            fifteen_pos = fifteen_ends.searchsorted(asof, side="right") - 1
            if five_pos < 24 or fifteen_pos < 24:
                continue
            five_closed = five_full.iloc[:five_pos + 1]
            fifteen_closed = fifteen_full.iloc[:fifteen_pos + 1]
            day = asof.tz_convert(parity.NY).date()
            session_mask = five_closed.index.tz_convert(parity.NY).date == day
            session5 = five_closed.loc[session_mask]

            # Original/reference path: full history at the same point in time.
            with (
                patch.object(parity.live, "_add_indicators", parity._ORIGINAL_ADD_INDICATORS),
                patch.object(parity.live, "calculate_session_vwap", parity._ORIGINAL_SESSION_VWAP),
            ):
                reference = parity.live.analyze_intraday_signal(
                    bars_1m=bars.iloc[:pos + 1],
                    bars_5m=five_closed,
                    bars_15m=fifteen_closed,
                    session_bars_5m=session5,
                )
            # Optimized path: precomputed indicator columns and bounded tails.
            with (
                patch.object(parity.live, "_add_indicators", parity._reuse_precomputed_indicators),
                patch.object(parity.live, "calculate_session_vwap", parity._reuse_precomputed_session_vwap),
            ):
                optimized = parity.live.analyze_intraday_signal(
                    bars_1m=one_full.iloc[max(0, pos - 24):pos + 1],
                    bars_5m=five_closed.iloc[-25:],
                    bars_15m=fifteen_closed.iloc[-25:],
                    session_bars_5m=session5,
                )
            for key in (
                "signal", "direction", "score", "entry_ready", "entry_price",
                "atr", "rsi", "volume_ratio", "vwap", "resistance", "support",
                "near_resistance", "breakout", "entry_deviation_atr",
            ):
                self.assertEqual(reference.get(key), optimized.get(key), msg=f"Mismatch in {key} at {asof}")


    def test_replay_uses_production_dynamic_levels_and_records_rejections(self):
        idx = pd.date_range("2026-12-01T14:30:00Z", periods=800, freq="min")
        close = pd.Series(range(100, 900), index=idx, dtype=float)
        raw = pd.DataFrame({
            "Open": close - 0.1, "High": close + 0.2,
            "Low": close - 0.2, "Close": close,
            "Volume": [1000] * len(idx),
        }, index=idx)
        calls = {"analyzer": 0, "levels": 0}

        def fake_analyzer(**kwargs):
            calls["analyzer"] += 1
            if calls["analyzer"] != 1:
                return {"entry_ready": False}
            return {
                "entry_ready": True, "signal": "BUY", "score": 80,
                "entry_price": 500.0, "atr": 1.0, "support": 495.0,
                "resistance": 510.0, "volume_ratio": 1.2, "rsi": 55.0,
                "vwap": 499.0, "near_resistance": False,
                "entry_deviation_atr": 0.1, "breakout": True,
            }

        levels = {
            "valid": True, "entry": 500.0, "stop_loss": 497.0,
            "target": 506.0, "target_method": "NEAREST_15M_SWING_RESISTANCE",
            "target_resistance": 506.0, "risk_reward": 2.0,
            "risk_per_share": 3.0, "reward_per_share": 6.0,
        }

        def fake_levels(**kwargs):
            calls["levels"] += 1
            self.assertTrue(kwargs["dynamic_target"])
            self.assertEqual(kwargs["target_candidates"], [506.0])
            return levels

        stats = {}
        with (
            patch.object(parity.live, "analyze_intraday_signal", side_effect=fake_analyzer),
            patch.object(parity.engine, "_target_resistance_candidates", return_value=[506.0]),
            patch.object(parity, "calculate_trade_levels", side_effect=fake_levels),
        ):
            events = parity.replay_symbol(raw, "TEST", stats=stats)

        self.assertEqual(calls["levels"], 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["target_method"], "NEAREST_15M_SWING_RESISTANCE")
        self.assertEqual(events[0]["stop_loss"], 497.0)
        self.assertEqual(events[0]["target"], 506.0)
        self.assertEqual(stats["signal_candidates"], 1)
        self.assertEqual(stats["level_rejected_count"], 0)

    def test_real_production_level_helper_uses_confirmed_15m_resistance(self):
        idx = pd.date_range("2026-12-01T14:30:00Z", periods=7, freq="15min")
        bars_15m = pd.DataFrame({
            "Open": [99, 101, 103, 102, 100, 101, 100],
            "High": [100, 102, 105, 103, 101, 102, 101],
            "Low": [98, 100, 102, 100, 99, 100, 99],
            "Close": [99, 101, 104, 101, 100, 101, 100],
            "Volume": [1000] * 7,
        }, index=idx)
        candidates = parity.engine._target_resistance_candidates(bars_15m, 100.0)
        cached_all = parity.engine._target_resistance_candidates(bars_15m, 0.000001)
        self.assertEqual([x for x in cached_all if x > 100.0], candidates)
        self.assertEqual(candidates, [105.0])
        levels = parity.calculate_trade_levels(
            direction="BUY", entry_price=100.0, atr=1.0,
            support=95.0, resistance=None, risk_reward=2.0,
            target_candidates=candidates, dynamic_target=True,
            volume_ratio=1.2, trend_aligned=True, breakout=True, rsi=55.0,
        )
        self.assertTrue(levels["valid"])
        self.assertEqual(levels["target_method"], "NEAREST_15M_SWING_RESISTANCE")
        self.assertEqual(levels["target_resistance"], 105.0)
        self.assertGreaterEqual(levels["risk_reward"], 2.0)

    def test_cache_worker_loads_one_symbol_and_returns_isolated_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            idx = pd.date_range("2026-12-01T14:30:00Z", periods=120, freq="min")
            frame = pd.DataFrame({
                "Open": [100.0] * 120, "High": [101.0] * 120,
                "Low": [99.0] * 120, "Close": [100.5] * 120,
                "Volume": [1000] * 120,
            }, index=idx)
            csv_path = Path(tmp) / "TEST_iex_1m.csv"
            meta_path = Path(tmp) / "TEST_iex_1m.json"
            frame.to_csv(csv_path)
            meta_path.write_text(json.dumps({"symbol": "TEST", "feed": "iex"}), encoding="utf-8")

            def fake_replay(data, symbol, allow_prior_session_15m=False, stats=None):
                stats.update({"evaluations": 12, "signal_candidates": 1, "level_rejections": []})
                return [{"symbol": symbol, "entry_time": idx[-1].isoformat()}]

            with patch.object(parity, "replay_symbol", side_effect=fake_replay):
                symbol, events, stats, status = parity._replay_cached_symbol(
                    "TEST", str(csv_path), str(meta_path), "iex", False
                )
            self.assertEqual(symbol, "TEST")
            self.assertEqual(status, "COMPLETE")
            self.assertEqual(len(events), 1)
            self.assertEqual(stats["evaluations"], 12)

    def test_symbol_checkpoint_is_written_independently(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = parity._write_symbol_checkpoint(
                tmp, "TEST", "COMPLETE",
                [{"symbol": "TEST", "signal": "BUY"}],
                {"evaluations": 25},
            )
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["symbol"], "TEST")
            self.assertEqual(payload["status"], "COMPLETE")
            self.assertEqual(payload["stats"]["evaluations"], 25)
            self.assertEqual(len(payload["events"]), 1)

    def test_process_pool_can_run_cache_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            with ProcessPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    parity._replay_cached_symbol,
                    "MISSING",
                    str(Path(tmp) / "missing.csv"),
                    str(Path(tmp) / "missing.json"),
                    "iex",
                    False,
                )
                result = future.result(timeout=15)
        self.assertEqual(result[0], "MISSING")
        self.assertEqual(result[3], "CACHE_MISSING")

if __name__ == "__main__":
    unittest.main()
