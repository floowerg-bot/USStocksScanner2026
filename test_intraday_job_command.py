import os
import unittest
from unittest.mock import patch

os.environ["ENABLE_INTRADAY_SCHEDULER"] = "false"
os.environ["TELEGRAM_CHAT_ID"] = "123456"
os.environ["TELEGRAM_OWNER_ID"] = "123456"
import intraday_app


class IntradayJobCommandTests(unittest.TestCase):
    def setUp(self):
        self.chat = {"id": 123456}

    def test_job_command_rejects_non_owner(self):
        with patch.object(intraday_app, "TELEGRAM_OWNER_ID", "999999"), \
             patch.object(intraday_app, "send_telegram_message") as send, \
             patch.object(intraday_app, "get_job_by_reference") as lookup:
            intraday_app.handle_telegram_message({"chat": self.chat, "text": "/job INT-ABCDEF1234"})
        lookup.assert_not_called()
        self.assertIn("المالك فقط", send.call_args.args[0])

    def test_job_command_validates_reference_before_lookup(self):
        with patch.object(intraday_app, "send_telegram_message") as send, \
             patch.object(intraday_app, "get_job_by_reference") as lookup:
            intraday_app.handle_telegram_message({"chat": self.chat, "text": "/job BAD-REF"})
        lookup.assert_not_called()
        self.assertIn("INT-XXXXXXXXXX", send.call_args.args[0])

    def test_job_command_returns_safe_status_to_owner(self):
        job = {"reference_code": "INT-ABCDEF1234", "status": "succeeded"}
        with patch.object(intraday_app, "get_job_by_reference", return_value=job) as lookup, \
             patch.object(intraday_app, "format_job_status", return_value="Task: report\nStatus: SUCCEEDED"), \
             patch.object(intraday_app, "send_telegram_message") as send:
            intraday_app.handle_telegram_message({"chat": self.chat, "text": "/job INT-ABCDEF1234"})
        lookup.assert_called_once_with(intraday_app.intraday_db_connect, "INT-ABCDEF1234")
        self.assertIn("SUCCEEDED", send.call_args.args[0])

    def test_job_command_handles_inactive_queue_without_leaking_error(self):
        with patch.object(intraday_app, "get_job_by_reference", side_effect=RuntimeError("private database detail")), \
             patch.object(intraday_app, "send_telegram_message") as send:
            intraday_app.handle_telegram_message({"chat": self.chat, "text": "/job INT-ABCDEF1234"})
        self.assertIn("غير مفعّل", send.call_args.args[0])
        self.assertNotIn("private database detail", send.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
