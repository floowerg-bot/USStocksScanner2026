import unittest
from datetime import date

from intraday_report_archive import new_report_access_token, save_report_archive


class IntradayReportArchiveTests(unittest.TestCase):
    def test_access_tokens_are_long_and_unique(self):
        first = new_report_access_token()
        second = new_report_access_token()
        self.assertGreaterEqual(len(first), 40)
        self.assertNotEqual(first, second)

    def test_rejects_invalid_report_type_before_database_access(self):
        with self.assertRaisesRegex(ValueError, "report_type"):
            save_report_archive(
                "IN-20261207-INVALID",
                "daily",
                date(2026, 12, 7),
                new_report_access_token(),
                b"png",
                {},
            )

    def test_rejects_missing_image_before_database_access(self):
        with self.assertRaisesRegex(ValueError, "PNG image bytes"):
            save_report_archive(
                "IN-20261207-CLOSE",
                "closing",
                date(2026, 12, 7),
                new_report_access_token(),
                b"",
                {},
            )

    def test_rejects_weak_access_token_before_database_access(self):
        with self.assertRaisesRegex(ValueError, "strong report access token"):
            save_report_archive(
                "IN-20261207-CLOSE",
                "closing",
                date(2026, 12, 7),
                "weak",
                b"png",
                {},
            )


if __name__ == "__main__":
    unittest.main()
