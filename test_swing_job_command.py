import os
import unittest
from unittest.mock import patch

os.environ["DISABLE_STARTUP_FOR_TESTS"] = "1"
import bot


class SwingJobCommandTests(unittest.TestCase):
    def test_job_command_rejects_non_owner(self):
        with patch.object(bot, "is_owner", return_value=False), \
             patch.object(bot, "send_message") as send, \
             patch.object(bot, "get_job_by_reference") as lookup:
            bot.handle_update({"message": {"chat": {"id": 123}, "text": "/job SWG-ABCDEF1234"}})
        lookup.assert_not_called()
        self.assertIn("المالك فقط", send.call_args.args[1])

    def test_job_command_validates_reference_before_database_lookup(self):
        with patch.object(bot, "is_owner", return_value=True), \
             patch.object(bot, "send_message") as send, \
             patch.object(bot, "get_job_by_reference") as lookup:
            bot.handle_update({"message": {"chat": {"id": 123}, "text": "/job BAD-REF"}})
        lookup.assert_not_called()
        self.assertIn("SWG-XXXXXXXXXX", send.call_args.args[1])

    def test_job_command_returns_safe_status_to_owner(self):
        job = {"reference_code": "SWG-ABCDEF1234", "status": "succeeded"}
        with patch.object(bot, "is_owner", return_value=True), \
             patch.object(bot, "get_job_by_reference", return_value=job) as lookup, \
             patch.object(bot, "format_job_status", return_value="Task: report\nStatus: SUCCEEDED"), \
             patch.object(bot, "send_message") as send:
            bot.handle_update({"message": {"chat": {"id": 123}, "text": "/job SWG-ABCDEF1234"}})
        lookup.assert_called_once_with(bot.db_connect, "SWG-ABCDEF1234")
        self.assertIn("SUCCEEDED", send.call_args.args[1])

    def test_job_command_handles_inactive_queue_without_leaking_error(self):
        with patch.object(bot, "is_owner", return_value=True), \
             patch.object(bot, "get_job_by_reference", side_effect=RuntimeError("private database detail")), \
             patch.object(bot, "send_message") as send:
            bot.handle_update({"message": {"chat": {"id": 123}, "text": "/job SWG-ABCDEF1234"}})
        self.assertIn("غير مفعّل", send.call_args.args[1])
        self.assertNotIn("private database detail", send.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
