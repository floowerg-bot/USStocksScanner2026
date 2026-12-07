import os
import unittest
from unittest.mock import Mock, patch

import pandas as pd
import twelvedata_ibm_test as td


class TwelveDataIBMTests(unittest.TestCase):
    def test_only_ibm_is_allowed(self):
        with self.assertRaises(ValueError):
            td._valid_symbol("AAPL")

    def test_normalizes_twelve_data_values_to_utc(self):
        payload = {
            "meta": {"exchange_timezone": "America/New_York"},
            "values": [{
                "datetime": "2026-11-02 09:30:00",
                "open": "100", "high": "101", "low": "99",
                "close": "100.5", "volume": "1200",
            }],
        }
        frame = td._normalize_twelve_data(payload)
        self.assertEqual(len(frame), 1)
        self.assertEqual(str(frame.index.tz), "UTC")
        self.assertEqual(frame.iloc[0]["Close"], 100.5)
        self.assertEqual(frame.index[0], pd.Timestamp("2026-11-02T14:30:00Z"))

    def test_api_error_is_reported_without_exposing_key(self):
        with self.assertRaisesRegex(RuntimeError, "invalid API key"):
            td._normalize_twelve_data({"status": "error", "message": "invalid API key"})

    @patch.dict(os.environ, {"TWELVE_DATA_API_KEY": "test-secret"})
    def test_fetch_splits_history_and_respects_request_spacing(self):
        payload = {
            "meta": {"exchange_timezone": "America/New_York"},
            "values": [{
                "datetime": "2026-11-02 09:30:00",
                "open": "100", "high": "101", "low": "99",
                "close": "100.5", "volume": "1200",
            }],
        }
        response = Mock()
        response.json.return_value = payload
        response.raise_for_status.return_value = None
        get = Mock(return_value=response)
        sleeps = []
        start = pd.Timestamp("2026-11-02T09:30:00", tz="America/New_York")
        end = start + pd.Timedelta(days=13)
        frame, diag = td.fetch_twelvedata_ibm_history(
            start, end, request_get=get, sleep_fn=sleeps.append
        )
        self.assertEqual(get.call_count, 3)
        self.assertEqual(len(sleeps), 2)
        self.assertTrue(all(x == td.REQUEST_SPACING_SECONDS for x in sleeps))
        self.assertEqual(diag["requests"], 3)
        self.assertEqual(len(frame), 1)
        headers = get.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "apikey test-secret")

    def test_comparison_reports_timestamp_and_price_differences(self):
        idx = pd.date_range("2026-11-02T14:30:00Z", periods=2, freq="min")
        a = pd.DataFrame({
            "Open": [100, 101], "High": [101, 102], "Low": [99, 100],
            "Close": [100.5, 101.5], "Volume": [1000, 1100],
        }, index=idx)
        b = a.copy()
        b.iloc[1, b.columns.get_loc("Close")] = 101.6
        result = td.compare_ibm_sources(a, b)
        self.assertEqual(result["overlap_bars"], 2)
        self.assertEqual(result["alpaca_only_bars"], 0)
        self.assertEqual(result["twelve_data_only_bars"], 0)
        self.assertGreater(result["ohlcv"]["close"]["mean_abs_difference"], 0)

    def test_symbol_validation_is_case_insensitive(self):
        self.assertEqual(td._valid_symbol("ibm"), "IBM")


    def test_comparison_can_use_sip_without_changing_production_feed(self):
        idx = pd.date_range("2026-12-04T14:30:00Z", periods=2, freq="min")
        frame = pd.DataFrame({
            "Open": [100, 101], "High": [101, 102], "Low": [99, 100],
            "Close": [100.5, 101.5], "Volume": [1000, 1100],
        }, index=idx)
        diag = {"symbol": "IBM", "pages": 1, "bars": 2}
        with patch("intraday_odr.FEED", "iex"):
            with patch("intraday_odr.fetch_alpaca_bars", return_value=(frame, diag)) as alpaca_fetch:
                with patch.object(td, "fetch_twelvedata_ibm_history", return_value=(frame, {"bars": 2, "requests": 1})):
                    result = td.run_ibm_source_comparison(
                        now=pd.Timestamp("2026-12-07T12:00:00-05:00"),
                        feed_override="sip",
                    )
        self.assertEqual(result["feed"], "sip")
        self.assertEqual(alpaca_fetch.call_args.kwargs["feed"], "sip")

if __name__ == "__main__":
    unittest.main()
