import unittest

import intraday_durable_jobs as jobs


class IntradayJobCommandValidationTests(unittest.TestCase):
    def test_reference_lookup_is_owner_only(self):
        self.assertEqual(
            jobs.validate_job_lookup("123", "456", "INT-ABCDEF1234"),
            "FORBIDDEN",
        )

    def test_reference_lookup_rejects_invalid_code(self):
        self.assertEqual(
            jobs.validate_job_lookup("123", "123", "BAD-REF"),
            "INVALID_REFERENCE",
        )

    def test_reference_lookup_normalizes_valid_code(self):
        self.assertEqual(
            jobs.validate_job_lookup("123", "123", "int-abcdef1234"),
            "INT-ABCDEF1234",
        )

    def test_safe_status_formatter_hides_payload_and_error(self):
        formatted = jobs.format_job_status({
            "reference_code": "INT-ABCDEF1234",
            "job_type": "report", "status": "succeeded",
            "progress_current": 2, "progress_total": 2,
            "attempts": 1, "max_attempts": 3,
            "payload": {"private": "not visible"},
            "error": "private database error",
            "result": {"summary": "completed", "private": "not visible"},
        })
        self.assertIn("2/2 (100%)", formatted)
        self.assertIn("completed", formatted)
        self.assertNotIn("not visible", formatted)
        self.assertNotIn("private database error", formatted)


if __name__ == "__main__":
    unittest.main()
