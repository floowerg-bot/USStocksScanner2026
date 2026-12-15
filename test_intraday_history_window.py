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


if __name__ == "__main__":
    unittest.main()
