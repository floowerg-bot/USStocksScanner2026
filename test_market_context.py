import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import requests

from market_context import (
    assess_news_sentiment, classify_news_risk, fetch_alpaca_news, format_market_context,
    normalize_symbols, sec_company_search_url, tradingview_chart_url,
)


class MarketContextTests(unittest.TestCase):
    def test_normalize_symbols_deduplicates_and_rejects_invalid(self):
        self.assertEqual(normalize_symbols([" nvda ", "NVDA", "bad ticker", "AAPL"]), ["NVDA", "AAPL"])

    def test_chart_and_sec_links(self):
        self.assertIn("symbol=BRK.B", tradingview_chart_url("BRK.B"))
        self.assertIn("q=NVDA", sec_company_search_url("NVDA"))
        with self.assertRaises(ValueError):
            tradingview_chart_url("bad ticker")

    def test_high_risk_news_is_flagged(self):
        result = classify_news_risk([{"headline": "Company faces SEC investigation"}])
        self.assertEqual(result["level"], "HIGH")

    def test_event_news_is_not_high_risk(self):
        result = classify_news_risk([{"headline": "Company announces quarterly earnings"}])
        self.assertEqual(result["level"], "EVENT")

    def test_fetch_without_credentials_is_safe(self):
        result = fetch_alpaca_news(["NVDA"], api_key="", secret_key="")
        self.assertEqual(result["status"], "not_configured")
        self.assertEqual(result["by_symbol"], {})

    def test_batch_fetch_groups_by_symbol(self):
        session = Mock()
        response = Mock()
        response.json.return_value = {"news": [{
            "id": 1, "headline": "NVDA quarterly results",
            "symbols": ["NVDA"], "url": "https://example.com/story",
        }]}
        response.raise_for_status.return_value = None
        session.get.return_value = response
        result = fetch_alpaca_news(["NVDA", "AAPL"], "key", "secret", session=session)
        self.assertEqual(result["status"], "available")
        self.assertEqual(len(result["by_symbol"]["NVDA"]), 1)
        self.assertEqual(result["by_symbol"]["AAPL"], [])
        self.assertEqual(session.get.call_count, 1)
        params = session.get.call_args.kwargs["params"]
        end_time = datetime.fromisoformat(params["end"].replace("Z", "+00:00"))
        start_time = datetime.fromisoformat(params["start"].replace("Z", "+00:00"))
        self.assertLessEqual(end_time, datetime.now(timezone.utc) - timedelta(minutes=14))
        self.assertAlmostEqual((end_time - start_time).total_seconds(), 24 * 60 * 60, delta=1)

    def test_http_403_is_reported_as_subscription_entitlement(self):
        session = Mock()
        response = Mock()
        response.status_code = 403
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        session.get.return_value = response
        result = fetch_alpaca_news(["NVDA"], "key", "secret", session=session)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["http_status"], 403)
        text = format_market_context("NVDA", result)
        self.assertIn("HTTP 403", text)
        self.assertIn("صلاحية الاشتراك", text)

    def test_positive_and_negative_news_assessment(self):
        positive = assess_news_sentiment([{"headline": "Company beats estimates and raises guidance"}])
        negative = assess_news_sentiment([{"headline": "Company faces fraud investigation"}])
        mixed = assess_news_sentiment([
            {"headline": "Company beats estimates"},
            {"headline": "Company faces investigation"},
        ])
        self.assertEqual(positive["sentiment"], "POSITIVE")
        self.assertEqual(negative["sentiment"], "NEGATIVE")
        self.assertEqual(mixed["sentiment"], "MIXED")

    def test_market_context_is_arabic_and_includes_reason_and_source(self):
        result = {
            "status": "available",
            "by_symbol": {"NVDA": [{
                "headline": "Company beats estimates and raises guidance",
                "source": "Example News",
                "created_at": "2026-12-07T12:00:00Z",
                "url": "https://example.com/news",
            }]},
        }
        text = format_market_context("NVDA", result)
        self.assertIn("تحليل الأخبار", text)
        self.assertIn("إيجابية", text)
        self.assertIn("المصدر: Example News", text)
        self.assertIn("تقييم المحلل", text)

    def test_format_never_invents_signal(self):
        text = format_market_context("NVDA", {"status": "available", "by_symbol": {"NVDA": []}})
        self.assertIn("الرسم البياني:", text)
        self.assertIn("إفصاحات الشركة:", text)
        self.assertIn("لا توجد عناوين أخبار", text)
        self.assertNotIn("BUY", text)


if __name__ == "__main__":
    unittest.main()
