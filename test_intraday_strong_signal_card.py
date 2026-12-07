import io
import unittest

from PIL import Image

from intraday_strong_signal_card import (
    create_strong_strong_buy_card,
    entry_zone,
    promote_signal,
    qualifies_strong_strong_buy,\n    should_send_strong_strong_buy_card,
)


def qualified_item():
    return {
        "symbol": "TEST",
        "signal": "STRONG BUY",
        "direction": "BUY",
        "score": 100,
        "entry_ready": True,
        "entry_price": 100.0,
        "atr": 2.0,
        "target_price": 105.0,
        "stop_price": 98.0,
        "rsi": 60.0,
        "volume_ratio": 1.5,
        "trend_aligned": True,
        "breakout": True,
        "candle_confirmation": True,
        "near_resistance": False,
        "vwap": 99.0,
        "timestamp": "2026-12-07 10:35 ET",
    }


class StrongStrongBuyCardTests(unittest.TestCase):
    def test_strict_qualification_promotes_existing_strong_buy(self):
        item = qualified_item()
        self.assertTrue(qualifies_strong_strong_buy(item))
        self.assertEqual(promote_signal(item)["signal"], "STRONG STRONG BUY")

    def test_promotes_buy_and_direct_jump_from_other_states(self):
        for prior_signal in ("BUY", "WAIT", "AVOID", "SELL"):
            with self.subTest(prior_signal=prior_signal):
                item = qualified_item()
                item["signal"] = prior_signal
                self.assertTrue(qualifies_strong_strong_buy(item))
                self.assertEqual(promote_signal(item)["signal"], "STRONG STRONG BUY")

    def test_does_not_promote_when_a_required_confirmation_is_missing(self):
        item = qualified_item()
        item["entry_ready"] = False
        self.assertFalse(qualifies_strong_strong_buy(item))
        item = qualified_item()
        item["direction"] = "SELL"
        self.assertFalse(qualifies_strong_strong_buy(item))
        item = qualified_item()
        item["volume_ratio"] = 1.19
        self.assertFalse(qualifies_strong_strong_buy(item))

    def test_entry_zone_is_two_prices_and_atr_based(self):
        self.assertEqual(entry_zone(qualified_item()), (99.8, 100.2))

    def test_promoted_signal_can_render_its_card(self):
        item = promote_signal(qualified_item())
        image_file = create_strong_strong_buy_card(item)
        image_file.seek(0)
        image = Image.open(io.BytesIO(image_file.read()))
        self.assertEqual(image.format, "PNG")

    def test_card_is_valid_white_png_using_real_supplied_levels(self):
        image_file = create_strong_strong_buy_card(qualified_item())
        image_file.seek(0)
        image = Image.open(io.BytesIO(image_file.read()))
        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size, (1200, 1200))
        self.assertEqual(image.getpixel((10, 10)), (255, 255, 255))

    def test_card_rejects_missing_or_inconsistent_trade_levels(self):
        item = qualified_item()
        item.pop("target_price")
        with self.assertRaises(ValueError):
            create_strong_strong_buy_card(item)
        item = qualified_item()
        item["stop_price"] = 101.0
        with self.assertRaises(ValueError):
            create_strong_strong_buy_card(item)


    def test_transition_guard_sends_only_on_entry_and_allows_direct_jump(self):
        for prior in ("BUY", "STRONG BUY", "WAIT", "AVOID", "SELL"):
            with self.subTest(prior=prior):
                state = {"TEST": prior}
                self.assertTrue(should_send_strong_strong_buy_card(
                    "TEST", "STRONG STRONG BUY", state
                ))
                state["TEST"] = "STRONG STRONG BUY"
                self.assertFalse(should_send_strong_strong_buy_card(
                    "TEST", "STRONG STRONG BUY", state
                ))

    def test_transition_guard_rearms_after_leaving_tier_and_retries_failed_send(self):
        state = {"TEST": "BUY"}
        self.assertTrue(should_send_strong_strong_buy_card(
            "TEST", "STRONG STRONG BUY", state
        ))
        # Simulated failed delivery: caller leaves state unchanged, allowing retry.
        self.assertTrue(should_send_strong_strong_buy_card(
            "TEST", "STRONG STRONG BUY", state
        ))
        self.assertFalse(should_send_strong_strong_buy_card("TEST", "WAIT", state))
        self.assertEqual(state["TEST"], "WAIT")
        self.assertTrue(should_send_strong_strong_buy_card(
            "TEST", "STRONG STRONG BUY", state
        ))

    def test_transition_guard_ignores_missing_symbol_or_state(self):
        state = {}
        self.assertFalse(should_send_strong_strong_buy_card(
            "", "STRONG STRONG BUY", state
        ))
        self.assertFalse(should_send_strong_strong_buy_card("TEST", "BUY", None))

if __name__ == "__main__":
    unittest.main()
