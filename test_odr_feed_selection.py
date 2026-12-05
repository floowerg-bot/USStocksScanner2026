import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import intraday_odr


class ODRFeedSelectionTests(unittest.TestCase):
    def test_resolve_feed_accepts_iex_and_sip(self):
        self.assertEqual(intraday_odr._resolve_feed("iex"), "iex")
        self.assertEqual(intraday_odr._resolve_feed("SIP"), "sip")

    def test_resolve_feed_rejects_unknown_feed(self):
        with self.assertRaises(ValueError):
            intraday_odr._resolve_feed("free")

    @patch.object(intraday_odr.requests, "get")
    @patch.object(intraday_odr, "_headers", return_value={})
    def test_fetch_alpaca_bars_sends_selected_feed(self, _headers, get):
        response = Mock()
        response.json.return_value = {"bars": []}
        response.raise_for_status.return_value = None
        get.return_value = response

        start = datetime(2026, 6, 1, tzinfo=timezone.utc)
        end = datetime(2026, 6, 2, tzinfo=timezone.utc)
        frame, coverage = intraday_odr.fetch_alpaca_bars(
            "AAPL", start, end, feed="sip"
        )

        self.assertTrue(frame.empty)
        self.assertEqual(coverage["feed"], "sip")
        self.assertEqual(get.call_args.kwargs["params"]["feed"], "sip")

    @patch.object(intraday_odr, "backtest_odr_symbol")
    @patch.object(intraday_odr, "fetch_alpaca_1m_history")
    def test_backtest_uses_selected_feed_and_reports_it(self, fetch_history, backtest):
        fetch_history.return_value = (
            object(),
            {"coverage_complete": True, "feed": "sip", "bars": 30000,
             "sessions_found": 100, "span_days": 150},
        )
        backtest.return_value = {"trades": []}

        result = intraday_odr.run_odr_six_month_backtest(
            ["AAPL"],
            now=datetime(2026, 12, 5, tzinfo=intraday_odr.NY),
            feed="sip",
        )

        self.assertEqual(result["feed"], "sip")
        self.assertEqual(result["symbols_backtested"], 1)
        self.assertEqual(fetch_history.call_args.kwargs["feed"], "sip")


if __name__ == "__main__":
    unittest.main()
