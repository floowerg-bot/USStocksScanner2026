import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd

import intraday_engine


class IntradayUniverseBatchTests(unittest.TestCase):
    def test_default_universe_contains_200_unique_symbols(self):
        self.assertEqual(intraday_engine.MAX_SYMBOLS, 200)
        self.assertEqual(len(intraday_engine.DEFAULT_SYMBOLS), 200)
        self.assertEqual(len(set(intraday_engine.DEFAULT_SYMBOLS)), 200)

    def test_multi_symbol_request_uses_batched_endpoint_and_aggregate_limit(self):
        now = datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc)
        bars = [{
            "t": "2026-12-16T14:59:00Z",
            "o": 100,
            "h": 101,
            "l": 99,
            "c": 100.5,
            "v": 1000,
        }]
        with patch.object(intraday_engine, "_get", return_value={
            "bars": {"AAPL": bars, "MSFT": bars},
        }) as request, patch.object(
            intraday_engine, "filter_regular_session_history",
            side_effect=lambda frame, now=None: frame,
        ):
            result = intraday_engine.get_multi_stock_bars(
                ["AAPL", "MSFT"],
                "1Min",
                now=now,
                limit_per_symbol=200,
            )

        self.assertEqual(set(result), {"AAPL", "MSFT"})
        self.assertEqual(len(result["AAPL"]), 1)
        args, kwargs = request.call_args
        self.assertTrue(args[0].endswith("/v2/stocks/bars"))
        self.assertEqual(kwargs["params"]["symbols"], "AAPL,MSFT")
        self.assertEqual(kwargs["params"]["limit"], 400)
        self.assertEqual(kwargs["params"]["timeframe"], "1Min")
        self.assertEqual(
            kwargs["params"]["start"],
            (now - pd.Timedelta(hours=12)).isoformat(),
        )

    def test_full_universe_is_fetched_and_analyzed_in_50_symbol_batches(self):
        symbols = intraday_engine.DEFAULT_SYMBOLS
        frame = pd.DataFrame(
            {"Open": [100], "High": [101], "Low": [99], "Close": [100], "Volume": [1000]},
            index=pd.DatetimeIndex(["2026-12-16T15:00:00Z"]),
        )
        def fake_multi(batch, timeframe, now=None, limit_per_symbol=None):
            return {symbol: frame.copy() for symbol in batch}

        with patch.object(
            intraday_engine, "get_multi_stock_bars", side_effect=fake_multi
        ) as multi, patch.object(
            intraday_engine, "filter_current_session_bars", return_value=frame
        ):
            data, request_count = intraday_engine.fetch_watchlist_market_data(
                symbols,
                now=datetime(2026, 12, 16, 10, 0, tzinfo=intraday_engine.NY),
                market_clock=None,
            )

        self.assertEqual(len(data), 200)
        self.assertEqual(request_count, 12)
        self.assertEqual(multi.call_count, 12)
        self.assertTrue(all(item["error"] is None for item in data.values()))
        self.assertTrue(all(not item["bars_1m"].empty for item in data.values()))
        self.assertTrue(all(not item["bars_5m"].empty for item in data.values()))
        self.assertTrue(all(not item["bars_15m"].empty for item in data.values()))
        self.assertTrue(all(not item["session_bars_5m"].empty for item in data.values()))

    def test_multi_symbol_history_paginates_then_caps_each_symbol(self):
        now = datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)
        def make_bars(start_minute, count):
            return [{
                "t": (pd.Timestamp("2026-12-16T14:30:00Z") + pd.Timedelta(minutes=i)).isoformat(),
                "o": 100, "h": 101, "l": 99, "c": 100.5, "v": 1000,
            } for i in range(start_minute, start_minute + count)]

        first_page = {"bars": {"AAPL": make_bars(0, 200)}, "next_page_token": "page-2"}
        second_page = {"bars": {"AAPL": make_bars(200, 100)}}
        with patch.object(intraday_engine, "_get", side_effect=[first_page, second_page]) as request, patch.object(
            intraday_engine, "filter_regular_session_history", side_effect=lambda frame, now=None: frame
        ):
            result = intraday_engine.get_multi_stock_bars(
                ["AAPL"], "1Min", now=now, limit_per_symbol=200
            )

        self.assertEqual(request.call_count, 2)
        self.assertEqual(len(result["AAPL"]), 200)
        self.assertEqual(result["AAPL"].index[-1], pd.Timestamp("2026-12-16T19:29:00Z"))
        self.assertEqual(request.call_args_list[1].kwargs["params"]["page_token"], "page-2")

    def test_timeframe_lookbacks_cover_previous_sessions(self):
        self.assertEqual(intraday_engine.HISTORY_LOOKBACK, {
            "1Min": pd.Timedelta(hours=12),
            "5Min": pd.Timedelta(days=5),
            "15Min": pd.Timedelta(days=5),
        })


if __name__ == "__main__":
    unittest.main()
