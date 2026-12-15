import unittest
from unittest.mock import patch

import intraday_app


class IntradayAnalysisHistoryTests(unittest.TestCase):
    @patch.object(intraday_app, "get_intraday_recommendations")
    def test_shows_only_requested_symbol_entry_history(self, mock_get):
        mock_get.return_value = [
            {
                "symbol": "MSFT",
                "signal": "STRONG BUY",
                "signal_at": "2026-12-15T15:00:00-05:00",
                "status": "TARGET_HIT",
                "risk_approved": True,
                "event_type": "ENTRY",
            },
            {
                "symbol": "AAPL",
                "signal": "BUY",
                "signal_at": "2026-12-15T14:00:00-05:00",
                "status": "ACTIVE",
                "risk_approved": False,
                "event_type": "ENTRY",
            },
        ]
        result = intraday_app.format_symbol_recommendation_history("MSFT")
        mock_get.assert_called_once_with(limit=1000, event_type="ENTRY")
        self.assertIn("STRONG BUY", result)
        self.assertIn("حققت الهدف", result)
        self.assertNotIn("AAPL", result)

    @patch.object(intraday_app, "get_intraday_recommendations", return_value=[])
    def test_reports_when_symbol_has_no_prior_recommendations(self, _mock_get):
        result = intraday_app.format_symbol_recommendation_history("NVDA")
        self.assertIn("لا توجد توصيات محفوظة", result)


if __name__ == "__main__":
    unittest.main()
