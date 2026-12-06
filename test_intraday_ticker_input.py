import unittest

from intraday_ticker_input import parse_ticker_request


class IntradayTickerInputTests(unittest.TestCase):
    def test_accepts_plain_ticker(self):
        self.assertEqual(parse_ticker_request("ONCO"), "ONCO")

    def test_accepts_lowercase_and_whitespace(self):
        self.assertEqual(parse_ticker_request("  onco  "), "ONCO")

    def test_accepts_slash_command_ticker(self):
        self.assertEqual(parse_ticker_request("/onco"), "ONCO")

    def test_accepts_slash_command_with_bot_suffix(self):
        self.assertEqual(parse_ticker_request("/onco@IntradayBot"), "ONCO")

    def test_accepts_dollar_prefix_and_class_share_tickers(self):
        self.assertEqual(parse_ticker_request("$brk.b"), "BRK.B")
        self.assertEqual(parse_ticker_request("bf-b"), "BF-B")

    def test_rejects_empty_or_non_string_input(self):
        self.assertIsNone(parse_ticker_request(""))
        self.assertIsNone(parse_ticker_request(None))

    def test_rejects_multi_word_messages_and_invalid_characters(self):
        self.assertIsNone(parse_ticker_request("buy ONCO"))
        self.assertIsNone(parse_ticker_request("/ONCO!"))
        self.assertIsNone(parse_ticker_request("ONCO/"))
        self.assertIsNone(parse_ticker_request("A" * 11))


if __name__ == "__main__":
    unittest.main(verbosity=2)
