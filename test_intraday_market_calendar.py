import unittest
from datetime import date, datetime
from unittest.mock import patch

import intraday_engine


class IntradayMarketCalendarTests(unittest.TestCase):
    def setUp(self):
        intraday_engine._MARKET_SESSION_CACHE.clear()

    def tearDown(self):
        intraday_engine._MARKET_SESSION_CACHE.clear()

    def test_calendar_returns_early_close_boundaries(self):
        payload = [{"date": "2026-11-27", "open": "09:30", "close": "13:00"}]
        with patch.object(intraday_engine, "_get", return_value=payload):
            session = intraday_engine.get_market_session(date(2026, 11, 27))
        self.assertEqual(session["open"].strftime("%H:%M"), "09:30")
        self.assertEqual(session["close"].strftime("%H:%M"), "13:00")
        self.assertEqual(session["source"], "alpaca_calendar")

    def test_non_trading_day_has_no_session(self):
        with patch.object(intraday_engine, "_get", return_value=[]):
            session = intraday_engine.get_market_session(date(2026, 12, 25))
        self.assertIsNone(session)

    def test_regular_session_obeys_early_close(self):
        session = {
            "open": datetime.fromisoformat("2026-11-27T09:30:00-05:00"),
            "close": datetime.fromisoformat("2026-11-27T13:00:00-05:00"),
        }
        with patch.object(intraday_engine, "get_market_session", return_value=session):
            with patch.object(intraday_engine, "get_market_clock", return_value={
                "is_open": True,
                "timestamp": "2026-11-27T12:59:00-05:00",
                "next_close": "2026-11-27T13:00:00-05:00",
            }):
                self.assertTrue(intraday_engine.is_regular_session(
                    datetime.fromisoformat("2026-11-27T12:59:00-05:00")
                ))
            with patch.object(intraday_engine, "get_market_clock", return_value={
                "is_open": False,
                "timestamp": "2026-11-27T13:00:00-05:00",
                "next_close": "2026-11-27T13:00:00-05:00",
            }):
                self.assertFalse(intraday_engine.is_regular_session(
                    datetime.fromisoformat("2026-11-27T13:00:00-05:00")
                ))


if __name__ == "__main__":
    unittest.main()
