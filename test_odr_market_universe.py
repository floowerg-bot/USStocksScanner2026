import unittest
from unittest.mock import patch

import intraday_universe
from intraday_odr import normalize_odr_symbols, _configured_worker_count


class ODRMarketUniverseTests(unittest.TestCase):
    def setUp(self):
        intraday_universe._cached_symbols = None
        intraday_universe._cached_at = 0.0

    def test_combines_nasdaq_and_dow_without_duplicates(self):
        nasdaq = [f"N{i}" for i in range(100)] + ["AAPL"]
        dow = ["AAPL"] + [f"D{i}" for i in range(29)]
        with patch.object(intraday_universe, "_fetch_nasdaq100", return_value=nasdaq), \
             patch.object(intraday_universe, "_fetch_dow30", return_value=dow):
            symbols = intraday_universe.get_odr_market_symbols(force_refresh=True)
        self.assertEqual(len(symbols), 130)
        self.assertEqual(len(symbols), len(set(symbols)))
        self.assertIn("AAPL", symbols)

    def test_dow_uses_validated_fallback_when_wikipedia_table_changes(self):
        with patch.object(intraday_universe.pd, "read_html", side_effect=ValueError("table changed")):
            symbols = intraday_universe._fetch_dow30()
        self.assertEqual(len(symbols), 30)
        self.assertIn("AAPL", symbols)
        self.assertIn("WMT", symbols)

    def test_universe_fetch_fails_closed_without_cache(self):
        with patch.object(intraday_universe, "_fetch_nasdaq100", side_effect=RuntimeError("offline")):
            with self.assertRaises(RuntimeError):
                intraday_universe.get_odr_market_symbols(force_refresh=True)

    def test_stale_good_cache_survives_refresh_failure(self):
        intraday_universe._cached_symbols = ["AAPL", "MSFT"]
        intraday_universe._cached_at = 0.0
        with patch.object(intraday_universe, "_fetch_nasdaq100", side_effect=RuntimeError("offline")):
            symbols = intraday_universe.get_odr_market_symbols(force_refresh=True)
        self.assertEqual(symbols, ["AAPL", "MSFT"])

    def test_odr_does_not_truncate_at_30_and_deduplicates(self):
        symbols = [f"S{i}" for i in range(123)] + ["S0", "aapl", "AAPL"]
        normalized = normalize_odr_symbols(symbols)
        self.assertEqual(len(normalized), 124)
        self.assertEqual(len(normalized), len(set(normalized)))
        self.assertIn("S122", normalized)

    def test_odr_rejects_oversized_universe_instead_of_silent_truncation(self):
        with self.assertRaises(ValueError):
            normalize_odr_symbols([f"S{i}" for i in range(151)])

    def test_worker_count_uses_safe_default_for_invalid_value(self):
        self.assertEqual(_configured_worker_count("invalid"), 6)

    def test_worker_count_is_bounded(self):
        self.assertEqual(_configured_worker_count("0"), 1)
        self.assertEqual(_configured_worker_count("99"), 12)


if __name__ == "__main__":
    unittest.main()
