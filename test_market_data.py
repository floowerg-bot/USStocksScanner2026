import unittest
from unittest.mock import patch
import pandas as pd
import market_data


class MarketDataTests(unittest.TestCase):
    def setUp(self):
        market_data.clear_cache()

    def test_successful_download_is_cached(self):
        frame = pd.DataFrame({"Close": [10.0]})
        with patch.object(market_data.yf, "download", return_value=frame) as download:
            first = market_data.download_history("AAPL")
            second = market_data.download_history("AAPL")
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        download.assert_called_once()

    def test_empty_response_is_retried_once_then_short_cached(self):
        empty = pd.DataFrame()
        with patch.object(
            market_data.yf, "download", side_effect=[empty, empty]
        ) as download, patch.object(market_data.time, "sleep"):
            self.assertIsNone(market_data.download_history("EMPTY"))
            self.assertIsNone(market_data.download_history("EMPTY"))
        self.assertEqual(download.call_count, 2)

    def test_empty_response_retries_then_succeeds(self):
        frame = pd.DataFrame({"Close": [12.0]})
        with patch.object(
            market_data.yf, "download", side_effect=[pd.DataFrame(), frame]
        ) as download, patch.object(market_data.time, "sleep"):
            result = market_data.download_history("RECOVER")
        self.assertIsNotNone(result)
        self.assertEqual(float(result["Close"].iloc[0]), 12.0)
        self.assertEqual(download.call_count, 2)

    def test_throttling_retries_then_succeeds(self):
        frame = pd.DataFrame({"Close": [11.0]})
        with patch.object(
            market_data.yf,
            "download",
            side_effect=[RuntimeError("HTTP 429 Too Many Requests"), frame],
        ) as download, patch.object(market_data.time, "sleep"):
            result = market_data.download_history("RETRY")
        self.assertIsNotNone(result)
        self.assertEqual(download.call_count, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
