import unittest
import numpy as np
import pandas as pd
from aapl_indicator_research_v4 import add_indicators, aggregate_5m

class V4Tests(unittest.TestCase):
    @staticmethod
    def sample(days=24,bars=60):
        rows=[]
        start=pd.Timestamp("2026-01-05 14:30:00+00:00")
        for d in range(days):
            day=(start+pd.Timedelta(days=d)).date()
            for i in range(bars):
                close=100+d*.03+i*.01+np.sin((d*bars+i)/7)*.08
                rows.append({"ts":start+pd.Timedelta(days=d,minutes=i),"open":close-.01,"high":close+.05,"low":close-.05,"close":close,"volume":1000+d*10+i,"session_date":day,"bar_slot":i})
        return pd.DataFrame(rows)

    def test_indicator_columns_and_values(self):
        out=add_indicators(self.sample())
        for col in ["adx14","plus_di","minus_di","aroon_up","aroon_down","cmf20","mfi14","donchian_high20","keltner_upper","bb_percent_b","natr14","rvol_slot20","orb30","vwap_reclaim"]:
            self.assertIn(col,out.columns)
        self.assertTrue(np.isfinite(out["natr14"].dropna()).all())

    def test_prefix_invariance(self):
        full=self.sample()
        a=add_indicators(full)
        b=add_indicators(full.iloc[:900].copy())
        cols=["adx14","plus_di","minus_di","aroon_up","aroon_down","cmf20","mfi14","donchian_high20","keltner_upper","bb_percent_b","natr14","rvol_slot20"]
        for col in cols:
            np.testing.assert_allclose(a.loc[:899,col].to_numpy(),b[col].to_numpy(),equal_nan=True,rtol=1e-10,atol=1e-10)

    def test_same_slot_volume_uses_prior_sessions_only(self):
        x=self.sample(days=22,bars=35)
        a=add_indicators(x)
        idx=21*35
        expected=np.median(x.iloc[:21*35:35]["volume"].to_numpy()[-20:])
        self.assertAlmostEqual(a.loc[idx,"slot_volume_median20"],expected)

    def test_5m_aggregation(self):
        x=self.sample(days=2,bars=60)
        y=aggregate_5m(x)
        self.assertEqual(len(y),24)
        self.assertEqual(y.iloc[0]["volume"],sum(x.iloc[:5]["volume"]))
        self.assertEqual(y.iloc[0]["open"],x.iloc[0]["open"])
        self.assertEqual(y.iloc[0]["close"],x.iloc[4]["close"])

if __name__=="__main__": unittest.main()
