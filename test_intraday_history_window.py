import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import intraday_engine


class HistoricalBarsWindowTests(unittest.TestCase):
    def test_signal_history_uses_one_bounded_recent_page(self):
        now = datetime(2026, 12, 15, 15, 30, tzinfo=timezone.utc)
        marker = object()

        with patch.object(intraday_engine, "get_stock_bars", return_value=marker) as fetch, \
             patch.object(intraday_engine, "filter_regular_session_history", return_value=marker):
            result = intraday_engine.get_historical_bars("AAPL", "1Min", now=now)

        self.assertIs(result, marker)
        fetch.assert_called_once()
        kwargs = fetch.call_args.kwargs
        self.assertEqual(kwargs["symbol"], "AAPL")
        self.assertEqual(kwargs["timeframe"], "1Min")
        self.assertEqual(kwargs["limit"], intraday_engine.HISTORY_LIMIT)
        self.assertEqual(kwargs["end"], now.isoformat())
        self.assertNotIn("start", kwargs)
        self.assertEqual(kwargs["max_pages"], 1)


    def test_single_page_cap_does_not_follow_alpaca_next_page_token(self):
        payload = {
            "bars": [{
                "o": 100, "h": 101, "l": 99, "c": 100.5,
                "v": 1000, "t": "2026-12-15T15:29:00Z",
            }],
            "next_page_token": "older-page",
        }

        with patch.object(intraday_engine, "_get", return_value=payload) as request:
            frame = intraday_engine.get_stock_bars(
                "AAPL", "1Min", limit=200, max_pages=1,
            )

        request.assert_called_once()
        self.assertEqual(len(frame), 1)
        self.assertEqual(float(frame.iloc[0]["Close"]), 100.5)


    def test_two_page_cap_fetches_exactly_two_pages(self):
        first = {
            "bars": [{
                "o": 100, "h": 101, "l": 99, "c": 100.5,
                "v": 1000, "t": "2026-12-15T15:29:00Z",
            }],
            "next_page_token": "older-page",
        }
        second = {
            "bars": [{
                "o": 100.5, "h": 102, "l": 100, "c": 101.5,
                "v": 1200, "t": "2026-12-15T15:28:00Z",
            }],
            "next_page_token": "another-page",
        }

        with patch.object(intraday_engine, "_get", side_effect=[first, second]) as request:
            frame = intraday_engine.get_stock_bars(
                "AAPL", "1Min", limit=200, max_pages=2,
            )

        self.assertEqual(request.call_count, 2)
        self.assertEqual(len(frame), 2)


if __name__ == "__main__":
    unittest.main()
