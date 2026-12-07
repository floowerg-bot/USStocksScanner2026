import unittest
from zoneinfo import ZoneInfo
import pandas as pd
from unittest.mock import patch, Mock
import intraday_odr as odr

NY=ZoneInfo("America/New_York")

def make_bars(prices):
    idx=pd.date_range("2026-11-02 09:30",periods=len(prices),freq="1min",tz=NY).tz_convert("UTC")
    return pd.DataFrame([{"Open":p,"High":p+.05,"Low":p-.05,"Close":p,"Volume":1000} for p in prices],index=idx)

class ODRTests(unittest.TestCase):
    def test_no_setup_without_opening_dip(self):
        r=odr.analyze_odr(make_bars([100+i*.01 for i in range(30)]))
        self.assertEqual(r["status"],"NO_SETUP")
        self.assertFalse(r["order_submitted"])

    def test_ongoing_decline_never_confirms(self):
        p=[100,99.8,99.6,99.4,99.2,99,98.8,98.6,98.4,98.2,98,97.8,97.6,97.4,97.2,97,96.8,96.6,96.4,96.2,96]
        r=odr.analyze_odr(make_bars(p))
        self.assertNotEqual(r["status"],"CONFIRMED")

    def test_first_ten_minutes_are_observation_only(self):
        r=odr.analyze_odr(make_bars([100,99.8,99.6,99.4,99.2,99,99.1,99.2,99.3,99.4]))
        self.assertEqual(r["status"],"NO_SETUP")

    def test_naive_timestamp_rejected(self):
        f=make_bars([100+i*.01 for i in range(20)])
        f.index=f.index.tz_localize(None)
        self.assertEqual(odr.analyze_odr(f)["status"],"NO_SETUP")

    def test_history_coverage_thresholds_are_fail_closed(self):
        self.assertGreaterEqual(odr.MIN_HISTORY_SESSIONS,90)
        self.assertGreaterEqual(odr.MIN_HISTORY_BARS,20000)

    def test_watch_state_detects_stabilized_opening_dip(self):
        prices=[100,99.95,99.90,99.85,99.80,99.75,99.70,99.65,99.60,99.55,
                99.40,99.45,99.50,99.55,99.60,99.65,99.70,99.72,99.74,99.76,
                99.78,99.80,99.82,99.84,99.86,99.88,99.90]
        result=odr.analyze_odr(make_bars(prices))
        self.assertEqual(result["status"],"WATCH")
        self.assertFalse(result["order_submitted"])
        self.assertEqual(result["direction"],"NONE")
        self.assertIn("diagnostics", result)
        self.assertEqual(result["diagnostics"]["entry_gate"], "BLOCKED")
        self.assertIn(result["diagnostics"]["higher_low"], ("PASS", "WAIT"))
        self.assertIn(result["diagnostics"]["vwap_reclaim"], ("PASS", "WAIT"))
        self.assertIn(result["diagnostics"]["swing_high_break"], ("PASS", "WAIT"))
        self.assertTrue(result["entry_blockers"])
        self.assertFalse(result["execution_candidate"])

    def test_vwap_reclaim_requires_cross_not_just_price_above_vwap(self):
        def analyze(prices):
            frame=make_bars(prices)
            with patch.object(odr, "_atr", return_value=pd.Series([1.0]*len(frame), index=frame.index)), \
                 patch.object(odr, "_rsi", return_value=pd.Series([55.0]*len(frame), index=frame.index)), \
                 patch.object(odr, "_higher_low", return_value=(True, 99.0)), \
                 patch.object(odr, "_ifvg", return_value=(False, None)):
                return odr.analyze_odr(frame)

        common=[100,99,99.1,99.2,99.3,99.4,99.45,99.5,99.55,99.6,
                99.65,99.7,99.75,99.8,99.85,99.9,99.95,100,100.05,100.1]
        crossed=analyze(common+[100.15,100.2,99.5,100.5])
        self.assertEqual(crossed["diagnostics"]["vwap_reclaim"], "PASS")

        already_above=analyze(common+[100.2,100.3,100.5,100.6])
        self.assertGreater(already_above["last_price"], already_above["vwap"])
        self.assertEqual(already_above["diagnostics"]["vwap_reclaim"], "WAIT")
        crossed["symbol"] = "TEST"
        alert = odr.format_odr_alert(crossed)
        self.assertIn("HIGHER_LOW:", alert)
        self.assertIn("VWAP_RECLAIM: PASS", alert)
        self.assertIn("SWING_HIGH_BREAK:", alert)
        self.assertIn("ENTRY_GATE:", alert)

    @patch("intraday_odr._headers", return_value={})
    @patch("intraday_odr.requests.get")
    def test_historical_fetch_follows_next_page_token(self, mock_get, _headers):
        first=Mock()
        first.json.return_value={"bars":[{"t":"2026-11-02T14:30:00Z","o":100,"h":100.1,"l":99.9,"c":100,"v":1000}],"next_page_token":"page-2"}
        second=Mock()
        second.json.return_value={"bars":[{"t":"2026-11-02T14:31:00Z","o":100,"h":100.2,"l":99.95,"c":100.1,"v":1200}]}
        mock_get.side_effect=[first,second]
        start=pd.Timestamp("2026-11-02T14:30:00Z")
        end=pd.Timestamp("2026-11-02T14:32:00Z")
        frame,diag=odr.fetch_alpaca_bars("AAPL",start,end,page_limit=1)
        self.assertEqual(len(frame),2)
        self.assertEqual(diag["pages"],2)
        self.assertEqual(mock_get.call_args_list[1].kwargs["params"]["page_token"],"page-2")

    @patch("intraday_odr._headers", return_value={})
    @patch("intraday_odr.requests.get")
    def test_repeated_history_page_token_fails_closed(self, mock_get, _headers):
        response=Mock()
        response.json.return_value={"bars":[],"next_page_token":"repeat"}
        mock_get.side_effect=[response,response]
        with self.assertRaises(RuntimeError):
            odr.fetch_alpaca_bars(
                "AAPL",pd.Timestamp("2026-11-02T14:30:00Z"),
                pd.Timestamp("2026-11-02T14:32:00Z"),page_limit=1,
            )

    def test_no_lookahead_backtest_does_not_invent_trade(self):
        p=[100,99.7,99.4,99.1,98.9,98.7,98.6,98.5,98.4,98.3,98.2,98.1,98,97.9,97.8,97.7,97.6,97.5,97.4,97.3,97.2,97.1,97]
        self.assertEqual(odr.backtest_odr_symbol("TEST",make_bars(p))["trades"],[])

if __name__=="__main__": unittest.main()
