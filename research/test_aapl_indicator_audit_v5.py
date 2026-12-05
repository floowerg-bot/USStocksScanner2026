import unittest

import numpy as np
import pandas as pd
import talib

from aapl_indicator_audit_v5 import (add_indicators, aggregate_5m, select_signal_trades, bootstrap_one_sided_pvalue, holm_bonferroni, build_multiple_testing_table)


class V5AuditTests(unittest.TestCase):
    @staticmethod
    def sample(days=28, bars=60):
        rows = []
        start = pd.Timestamp("2026-01-05 14:30:00+00:00")
        for d in range(days):
            day = (start + pd.Timedelta(days=d)).date()
            for i in range(bars):
                k = d * bars + i
                close = 100 + d * 0.035 + i * 0.012 + np.sin(k / 7.0) * 0.09
                rows.append({
                    "ts": start + pd.Timedelta(days=d, minutes=i),
                    "open": close - 0.015,
                    "high": close + 0.065 + (i % 3) * 0.002,
                    "low": close - 0.065 - (i % 4) * 0.002,
                    "close": close,
                    "volume": float(1000 + d * 13 + i * 7),
                    "session_date": day,
                    "bar_slot": i,
                })
        return pd.DataFrame(rows)


    def test_selected_trade_export_preserves_cooldown_and_timestamps(self):
        x = self.sample(days=2, bars=12)
        x["sig_test"] = False
        x.loc[[0, 1, 2, 4, 6, 10, 12, 13, 16, 20], "sig_test"] = True
        trades = select_signal_trades(x, "sig_test", 3, "1m")
        self.assertEqual(len(trades), 5)
        self.assertTrue((trades["entry_ts"] > trades["signal_ts"]).all())
        self.assertTrue((trades["exit_ts"] > trades["entry_ts"]).all())
        self.assertTrue(trades["gross_bps"].notna().all())
        self.assertEqual(trades["session_date"].nunique(), 2)

    def test_holm_bonferroni_adjustment(self):
        np.testing.assert_allclose(holm_bonferroni([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06], rtol=0, atol=1e-12)

    def test_holm_rejects_invalid_pvalues(self):
        with self.assertRaisesRegex(ValueError, "between zero and one"):
            holm_bonferroni([0.01, 1.1])

    def test_centered_session_bootstrap_is_deterministic(self):
        values = np.asarray([1.0, 1.2, 0.8, 1.1, 0.9, 1.3, 0.7, 1.0])
        p1 = bootstrap_one_sided_pvalue(values, reps=2000, seed=17)
        self.assertEqual(p1, bootstrap_one_sided_pvalue(values, reps=2000, seed=17))
        self.assertLess(p1, 0.05)

    def test_multiple_testing_requires_all_60_candidates(self):
        rows = [{"timeframe": "1m", "signal": f"sig_{i}", "horizon_min": 5,
                 "session_date": f"2026-01-{(i % 28) + 1:02d}",
                 "daily_mean_gross_bps": float(i % 5 - 2), "trades": 1} for i in range(60)]
        daily = pd.DataFrame(rows)
        self.assertEqual(len(build_multiple_testing_table(daily)), 60)
        with self.assertRaisesRegex(ValueError, "Expected 60"):
            build_multiple_testing_table(daily.iloc[:-1])

    def test_standard_indicators_match_talib_reference_exactly(self):
        x = self.sample()
        out = add_indicators(x)
        h, l, c, v = (x[k].to_numpy(float) for k in ("high", "low", "close", "volume"))
        comparisons = {
            "ema20": talib.EMA(c, timeperiod=20),
            "ema50": talib.EMA(c, timeperiod=50),
            "atr14": talib.ATR(h, l, c, timeperiod=14),
            "natr14": talib.NATR(h, l, c, timeperiod=14),
            "plus_di": talib.PLUS_DI(h, l, c, timeperiod=14),
            "minus_di": talib.MINUS_DI(h, l, c, timeperiod=14),
            "adx14": talib.ADX(h, l, c, timeperiod=14),
            "aroon_up": talib.AROON(h, l, timeperiod=25)[1],
            "aroon_down": talib.AROON(h, l, timeperiod=25)[0],
            "cmf20": talib.CMF(h, l, c, v, timeperiod=20),
            "mfi14": talib.MFI(h, l, c, v, timeperiod=14),
        }
        for name, expected in comparisons.items():
            np.testing.assert_allclose(out[name], expected, rtol=0, atol=1e-12, equal_nan=True, err_msg=name)

    def test_bollinger_and_keltner_reference_and_parameters(self):
        x = self.sample()
        out = add_indicators(x)
        h, l, c = (x[k].to_numpy(float) for k in ("high", "low", "close"))
        upper, middle, lower = talib.BBANDS(c, timeperiod=20, nbdevup=2, nbdevdn=2, matype=talib.MA_Type.SMA)
        np.testing.assert_allclose(out["bb_percent_b"], (c - lower) / (upper - lower), rtol=0, atol=1e-12, equal_nan=True)
        kc_u, kc_m, kc_l = talib.KC(h, l, c, timeperiod=20, atrperiod=14, nbdev=1.5)
        np.testing.assert_allclose(out["keltner_upper"], kc_u, rtol=0, atol=1e-12, equal_nan=True)
        np.testing.assert_allclose(out["keltner_middle"], kc_m, rtol=0, atol=1e-12, equal_nan=True)
        np.testing.assert_allclose(out["keltner_lower"], kc_l, rtol=0, atol=1e-12, equal_nan=True)

    def test_cmf_matches_independent_hand_calculation_and_flat_ranges(self):
        x = self.sample(days=2, bars=45)
        x.loc[5, ["open", "high", "low", "close"]] = [101.0, 101.0, 101.0, 101.0]
        out = add_indicators(x)
        h, l, c, v = (x[k].to_numpy(float) for k in ("high", "low", "close", "volume"))
        spread = h - l
        mfm = np.divide((c - l) - (h - c), spread, out=np.zeros_like(c), where=spread > 0)
        mfv = mfm * v
        expected = np.full(len(x), np.nan)
        for i in range(19, len(x)):
            vol_sum = v[i - 19:i + 1].sum()
            expected[i] = mfv[i - 19:i + 1].sum() / vol_sum if vol_sum > 0 else 0.0
        np.testing.assert_allclose(out["cmf20"], expected, rtol=0, atol=1e-12, equal_nan=True)

    def test_vwap_matches_talib_and_resets_each_session(self):
        x = self.sample(days=3, bars=40)
        out = add_indicators(x)
        for _, group in x.groupby("session_date", sort=False):
            idx = group.index
            expected = talib.VWAP(
                group["high"].to_numpy(float), group["low"].to_numpy(float),
                group["close"].to_numpy(float), group["volume"].to_numpy(float)
            )
            np.testing.assert_allclose(out.loc[idx, "vwap"], expected, rtol=0, atol=1e-10, equal_nan=True)
            first = idx[0]
            tp = (x.loc[first, "high"] + x.loc[first, "low"] + x.loc[first, "close"]) / 3
            self.assertAlmostEqual(out.loc[first, "vwap"], tp, places=10)

    def test_same_slot_rvol_excludes_current_session_and_uses_prior_20(self):
        x = self.sample(days=25, bars=40)
        out = add_indicators(x)
        day_index, slot = 22, 7
        idx = day_index * 40 + slot
        prior = [x.iloc[d * 40 + slot]["volume"] for d in range(day_index - 20, day_index)]
        self.assertAlmostEqual(out.loc[idx, "slot_volume_median20"], float(np.median(prior)))
        self.assertAlmostEqual(out.loc[idx, "rvol_slot20"], x.iloc[idx]["volume"] / np.median(prior))
        # Changing the current session's volume must not change its own baseline.
        changed = x.copy()
        changed.loc[idx, "volume"] *= 100
        changed_out = add_indicators(changed)
        self.assertAlmostEqual(changed_out.loc[idx, "slot_volume_median20"], out.loc[idx, "slot_volume_median20"])

    def test_donchian_breakout_compares_to_prior_channel(self):
        x = self.sample(days=1, bars=50)
        out = add_indicators(x)
        h = x["high"].to_numpy(float)
        expected = pd.Series(h).rolling(20, min_periods=20).max().shift(1)
        np.testing.assert_allclose(out["donchian_high20"], expected, rtol=0, atol=1e-12, equal_nan=True)
        # A bar cannot raise its own threshold and suppress its own breakout.
        self.assertFalse(np.isnan(out.loc[20, "donchian_high20"]))

    def test_orb_is_unavailable_until_first_30_bars_complete(self):
        x = self.sample(days=2, bars=45)
        out = add_indicators(x)
        self.assertFalse(out.loc[0:29, "orb30"].astype(bool).any())
        self.assertFalse(out.loc[30:44, "opening_range_high30"].isna().any())

    def test_mfi_zero_flow_and_zero_volume_windows_never_emit_infinity(self):
        x = self.sample(days=1, bars=80)
        x["close"] = 100.0
        x["open"] = 100.0
        x["high"] = 100.0
        x["low"] = 100.0
        x["volume"] = 0.0
        out = add_indicators(x)
        self.assertFalse(np.isinf(out["mfi14"].to_numpy(float)).any())
        self.assertFalse(np.isinf(out["cmf20"].to_numpy(float)).any())
        self.assertFalse(np.isinf(out["natr14"].to_numpy(float)).any())

    def test_prefix_invariance(self):
        x = self.sample(days=25, bars=50)
        full = add_indicators(x)
        prefix = add_indicators(x.iloc[:900].copy())
        columns = [
            "ema20", "ema50", "atr14", "natr14", "plus_di", "minus_di",
            "adx14", "aroon_up", "aroon_down", "cmf20", "mfi14",
            "donchian_high20", "keltner_upper", "bb_percent_b", "rvol_slot20",
        ]
        for name in columns:
            np.testing.assert_allclose(full.loc[:899, name], prefix[name], rtol=0, atol=1e-12, equal_nan=True, err_msg=name)

    def test_5m_aggregation_preserves_ohlcv_and_session_boundaries(self):
        x = self.sample(days=2, bars=60)
        y = aggregate_5m(x)
        self.assertEqual(len(y), 24)
        self.assertEqual(y.iloc[0]["volume"], x.iloc[:5]["volume"].sum())
        self.assertEqual(y.iloc[0]["open"], x.iloc[0]["open"])
        self.assertEqual(y.iloc[0]["high"], x.iloc[:5]["high"].max())
        self.assertEqual(y.iloc[0]["low"], x.iloc[:5]["low"].min())
        self.assertEqual(y.iloc[0]["close"], x.iloc[4]["close"])
        self.assertEqual(y.iloc[12]["session_date"], x.iloc[60]["session_date"])


if __name__ == "__main__":
    unittest.main()
