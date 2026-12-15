import hashlib
import unittest
from datetime import date
from unittest.mock import patch

import intraday_report_archive as archive


class FakeCursor:
    def __init__(self, row=None):
        self.row = row
        self.sql = None
        self.params = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self.sql = sql
        self.params = params

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, row=None):
        self.fake_cursor = FakeCursor(row)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def cursor(self):
        return self.fake_cursor


class IntradayReportArchiveTests(unittest.TestCase):
    def test_access_tokens_are_long_and_unique(self):
        first = archive.new_report_access_token()
        second = archive.new_report_access_token()
        self.assertGreaterEqual(len(first), 40)
        self.assertNotEqual(first, second)

    def test_rejects_invalid_report_type_before_database_access(self):
        with self.assertRaisesRegex(ValueError, "report_type"):
            archive.save_report_archive(
                "IN-20261207-INVALID", "daily", date(2026, 12, 7),
                archive.new_report_access_token(), b"png", {},
            )

    def test_rejects_missing_image_before_database_access(self):
        with self.assertRaisesRegex(ValueError, "PNG image bytes"):
            archive.save_report_archive(
                "IN-20261207-CLOSE", "closing", date(2026, 12, 7),
                archive.new_report_access_token(), b"", {},
            )

    def test_rejects_weak_access_token_before_database_access(self):
        with self.assertRaisesRegex(ValueError, "strong report access token"):
            archive.save_report_archive(
                "IN-20261207-CLOSE", "closing", date(2026, 12, 7),
                "weak", b"png", {},
            )

    def test_save_stores_only_sha256_token_hash(self):
        token = archive.new_report_access_token()
        connection = FakeConnection()
        with patch.object(archive.state, "_connect", return_value=connection), patch.object(archive.state, "_account_scope", return_value="test-scope"):
            result = archive.save_report_archive(
                "IN-20261207-CLOSE", "closing", date(2026, 12, 7),
                token, b"PNG", {"items": []},
            )
        self.assertTrue(result["success"])
        self.assertIn("access_token_hash", connection.fake_cursor.sql)
        self.assertIn(hashlib.sha256(token.encode("utf-8")).hexdigest(), connection.fake_cursor.params)
        self.assertNotIn(token, connection.fake_cursor.params)

    def test_claim_report_delivery_is_atomic_and_fail_closed(self):
        report_id = "IN-20261215-CLOSE"
        claimed_connection = FakeConnection({"report_id": report_id})
        with patch.object(archive.state, "_connect", return_value=claimed_connection), patch.object(archive.state, "_account_scope", return_value="test-scope"):
            self.assertTrue(archive.claim_report_delivery(report_id))
        self.assertIn("ON CONFLICT", claimed_connection.fake_cursor.sql)
        self.assertIn("status = 'FAILED'", claimed_connection.fake_cursor.sql)
        self.assertIn("RETURNING report_id", claimed_connection.fake_cursor.sql)

        duplicate_connection = FakeConnection(None)
        with patch.object(archive.state, "_connect", return_value=duplicate_connection), patch.object(archive.state, "_account_scope", return_value="test-scope"):
            self.assertFalse(archive.claim_report_delivery(report_id))

    def test_complete_report_delivery_only_accepts_terminal_states(self):
        report_id = "IN-20261215-CLOSE"
        connection = FakeConnection({"report_id": report_id})
        with patch.object(archive.state, "_connect", return_value=connection), patch.object(archive.state, "_account_scope", return_value="test-scope"):
            self.assertTrue(archive.complete_report_delivery(report_id, "SENT"))
        self.assertIn("status = 'SENDING'", connection.fake_cursor.sql)
        self.assertEqual(connection.fake_cursor.params[0], "SENT")
        with self.assertRaisesRegex(ValueError, "status must be SENT or FAILED"):
            archive.complete_report_delivery(report_id, "SENDING")

    def test_get_report_archive_requires_matching_token(self):
        token = archive.new_report_access_token()
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        row = {
            "report_id": "IN-20261207-CLOSE",
            "report_type": "closing",
            "session_date": date(2026, 12, 7),
            "access_token_hash": token_hash,
            "image_png": b"PNG",
            "report_data": {"items": []},
            "created_at": "2026-12-07T21:00:00Z",
        }
        connection = FakeConnection(row)
        with patch.object(archive.state, "_connect", return_value=connection), patch.object(archive.state, "_account_scope", return_value="test-scope"):
            found = archive.get_report_archive("IN-20261207-CLOSE", token)
        self.assertIsNotNone(found)
        self.assertEqual(found["image_png"], b"PNG")
        self.assertNotIn("access_token_hash", found)

        connection = FakeConnection(row)
        with patch.object(archive.state, "_connect", return_value=connection), patch.object(archive.state, "_account_scope", return_value="test-scope"):
            denied = archive.get_report_archive("IN-20261207-CLOSE", "wrong-token")
        self.assertIsNone(denied)


if __name__ == "__main__":
    unittest.main()
