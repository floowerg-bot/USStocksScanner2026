import unittest
import numpy as np
import pandas as pd

from aapl_indicator_research_v3 import indicators

class IndicatorV3Tests(unittest.TestCase):
    @staticmethod
    def sample(rows=360):
        idx=pd.date_range("2026-01-05 14:30:00+00:00",periods=rows,freq="min")
        # Three separate RTH-like sessions of 120 bars each.
        session=np.repeat([pd.Timestamp("2026-01-05").date(),pd.Timestamp("2026-01-06").date(),pd.Timestamp("2026-01-07").date()],120)
        close=100+np.arange(rows)*0.012+np.sin(np.arange(rows)/5)*0.15
        return pd.DataFrame({
            "ts":idx[:rows],
            "open":close-0.02,
            "high":close+0.08,
            "low":close-0.08,
            "close":close,
            "volume":1000+(np.arange(rows)%17)*20,
            "session_date":session[:rows],
        })

    def test_expected_indicator_columns_and_finite_adaptive_lines(self):
        out=indicators(self.sample())
        for col in ["kama","mcginley","connors_rsi","chop14","bb_width","rvol20","vwap","signed_volume_proxy"]:
            self.assertIn(col,out.columns)
        self.assertTrue(np.isfinite(out["kama"].dropna()).all())
        self.assertTrue(np.isfinite(out["mcginley"].dropna()).all())
        self.assertTrue(out["vwap"].notna().all())

    def test_prefix_invariance_no_future_data_dependency(self):
        full=self.sample()
        prefix=full.iloc[:210].copy()
        a=indicators(full)
        b=indicators(prefix)
        cols=["ema20","kama","mcginley","connors_rsi","chop14","bb_width","rvol20","vwap"]
        for col in cols:
            np.testing.assert_allclose(a.loc[:209,col].to_numpy(),b[col].to_numpy(),rtol=1e-10,atol=1e-10,equal_nan=True)

    def test_vwap_resets_at_session_boundary(self):
        out=indicators(self.sample())
        for day,group in out.groupby("session_date"):
            typical=(group.iloc[0]["high"]+group.iloc[0]["low"]+group.iloc[0]["close"])/3
            self.assertAlmostEqual(group.iloc[0]["vwap"],typical,places=8)

if __name__=="__main__":
    unittest.main()
