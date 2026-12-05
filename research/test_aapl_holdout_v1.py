import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from aapl_holdout_v1 import (
    CUTOFF_UTC,
    _quote_at_or_after,
    holm_bonferroni,
    load_and_validate_inputs,
    simulate_portfolio,
)


class AAPLHoldoutV1Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bars_path = self.root / "bars.csv"
        self.manifest_path = self.root / "sessions.csv"
        self.quotes_path = self.root / "quotes.csv"
        self.fees_path = self.root / "fees.json"
        self.fees = {
            "commission_per_share_usd": 0.005,
            "other_fee_per_share_usd": 0.0,
            "sell_notional_fee_rate": 0.00002,
            "source": "test fixture only",
            "effective_date": "2026-12-07",
        }
        self.write_fixture()

    def tearDown(self):
        self.tmp.cleanup()

    def write_fixture(self, *, feed="sip", pre_cutoff=False, missing_minute=False):
        start = pd.Timestamp("2026-12-07T14:30:00Z")
        if pre_cutoff:
            start = CUTOFF_UTC - pd.Timedelta(minutes=10)
        timestamps = [start + pd.Timedelta(minutes=i) for i in range(60)]
        if missing_minute:
            timestamps.pop(15)
        rows = []
        for i, ts in enumerate(timestamps):
            p = 100.0 + i * 0.01
            rows.append({
                "ts": ts.isoformat(), "open": p, "high": p + 0.03,
                "low": p - 0.03, "close": p + 0.01, "volume": 1000,
                "symbol": "AAPL", "feed": feed, "timeframe": "1Min",
            })
        pd.DataFrame(rows).to_csv(self.bars_path, index=False)
        pd.DataFrame([{"session_date": "2026-12-07", "expected_minutes": 60, "calendar": "XNYS", "calendar_version": "test-fixture"}]).to_csv(
            self.manifest_path, index=False
        )
        qts = [start + pd.Timedelta(minutes=i, seconds=1) for i in range(61)]
        quotes = pd.DataFrame({
            "ts": [x.isoformat() for x in qts],
            "bid": [100.0 + i * 0.01 for i in range(61)],
            "ask": [100.02 + i * 0.01 for i in range(61)],
            "symbol": ["AAPL"] * 61, "feed": ["sip"] * 61, "quote_type": ["NBBO"] * 61,
        })
        quotes.to_csv(self.quotes_path, index=False)
        self.fees_path.write_text(json.dumps(self.fees), encoding="utf-8")

    def test_accepts_only_post_cutoff_sip_rth_complete_sessions(self):
        bars, quotes, fees = load_and_validate_inputs(
            self.bars_path, self.manifest_path, self.quotes_path, self.fees_path
        )
        self.assertEqual(len(bars), 60)
        self.assertEqual(len(quotes), 61)
        self.assertEqual(set(bars.feed), {"sip"})
        self.assertEqual(fees["source"], "test fixture only")

    def test_rejects_pre_cutoff_discovery_rows(self):
        self.write_fixture(pre_cutoff=True)
        with self.assertRaisesRegex(ValueError, "Pre-cutoff"):
            load_and_validate_inputs(self.bars_path, self.manifest_path, self.quotes_path, self.fees_path)

    def test_rejects_non_nbbo_quote_feed(self):
        quotes = pd.read_csv(self.quotes_path)
        quotes["quote_type"] = "venue_quote"
        quotes.to_csv(self.quotes_path, index=False)
        with self.assertRaisesRegex(ValueError, "consolidated NBBO"):
            load_and_validate_inputs(self.bars_path, self.manifest_path, self.quotes_path, self.fees_path)

    def test_rejects_iex_or_mixed_feed(self):
        self.write_fixture(feed="iex")
        with self.assertRaisesRegex(ValueError, "SIP only"):
            load_and_validate_inputs(self.bars_path, self.manifest_path, self.quotes_path, self.fees_path)

    def test_rejects_missing_rth_minute(self):
        self.write_fixture(missing_minute=True)
        with self.assertRaisesRegex(ValueError, "expected 60 RTH bars"):
            load_and_validate_inputs(self.bars_path, self.manifest_path, self.quotes_path, self.fees_path)

    def test_rejects_missing_fee_provenance(self):
        self.fees_path.write_text(json.dumps({"commission_per_share_usd": 0.0}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Fee file must include"):
            load_and_validate_inputs(self.bars_path, self.manifest_path, self.quotes_path, self.fees_path)

    def test_quote_lookup_rejects_stale_or_wrong_session_quotes(self):
        quotes = pd.DataFrame({
            "ts": pd.to_datetime(["2026-12-07T14:30:10Z"], utc=True),
            "bid": [100.0], "ask": [100.02], "session_date": ["2026-12-07"],
        })
        self.assertIsNone(_quote_at_or_after(quotes, pd.Timestamp("2026-12-07T14:30:00Z"), "2026-12-07"))
        self.assertIsNone(_quote_at_or_after(quotes, pd.Timestamp("2026-12-07T14:30:01Z"), "2026-12-08"))

    def test_portfolio_uses_whole_shares_and_deducts_both_sides_fees(self):
        candidates = pd.DataFrame([{
            "session_date": "2026-12-07",
            "signal_ts": pd.Timestamp("2026-12-07T14:30:00Z"),
            "entry_decision_ts": pd.Timestamp("2026-12-07T14:35:00Z"),
            "exit_decision_ts": pd.Timestamp("2026-12-07T15:05:00Z"),
            "entry_ask": 100.02, "exit_bid": 101.00,
            "status": "QUOTE_VALID",
        }])
        ledger, summary = simulate_portfolio(candidates, self.fees)
        self.assertEqual(len(ledger), 1)
        self.assertTrue(float(ledger.iloc[0].shares).is_integer())
        self.assertGreater(ledger.iloc[0].shares, 0)
        self.assertGreater(ledger.iloc[0].entry_fees_usd, 0)
        self.assertGreater(ledger.iloc[0].exit_fees_usd, 0)
        self.assertGreater(summary["ending_cash_usd"], summary["starting_cash_usd"])

    def test_holm_bonferroni_controls_familywise_adjusted_pvalues(self):
        adjusted = holm_bonferroni([0.01, 0.04, 0.03])
        self.assertAlmostEqual(adjusted[0], 0.03)
        self.assertAlmostEqual(adjusted[1], 0.06)
        self.assertAlmostEqual(adjusted[2], 0.06)

    def test_holm_bonferroni_rejects_invalid_pvalues(self):
        with self.assertRaisesRegex(ValueError, "between zero and one"):
            holm_bonferroni([0.01, 1.2])

    def test_holm_correction_is_monotonic_and_bounded(self):
        adjusted = holm_bonferroni([0.04, 0.01, 0.03])
        self.assertEqual(adjusted, [0.06, 0.03, 0.06])

    def test_mark_to_market_equity_includes_intratrade_quote_drawdown(self):
        candidates = pd.DataFrame([{
            "session_date": "2026-12-07",
            "signal_ts": pd.Timestamp("2026-12-07T14:30:00Z"),
            "entry_decision_ts": pd.Timestamp("2026-12-07T14:35:00Z"),
            "entry_quote_ts": pd.Timestamp("2026-12-07T14:35:01Z"),
            "exit_decision_ts": pd.Timestamp("2026-12-07T15:05:00Z"),
            "exit_quote_ts": pd.Timestamp("2026-12-07T15:05:01Z"),
            "entry_ask": 100.02, "exit_bid": 101.00,
            "status": "QUOTE_VALID",
        }])
        quotes = pd.DataFrame({
            "ts": pd.to_datetime(["2026-12-07T14:35:01Z", "2026-12-07T14:50:00Z", "2026-12-07T15:05:01Z"], utc=True),
            "bid": [100.00, 98.00, 101.00],
            "ask": [100.02, 98.02, 101.02],
            "session_date": ["2026-12-07"] * 3,
        })
        ledger, summary = simulate_portfolio(candidates, self.fees, quotes)
        self.assertEqual(summary["equity_marks"], 5)
        self.assertLess(summary["max_drawdown_pct"], 0)
        self.assertEqual(len(ledger), 1)

    def test_empty_portfolio_is_not_profitable(self):
        ledger, summary = simulate_portfolio(pd.DataFrame(columns=[
            "status", "entry_decision_ts", "exit_decision_ts"
        ]), self.fees)
        self.assertTrue(ledger.empty)
        self.assertEqual(summary["ending_cash_usd"], summary["starting_cash_usd"])
        self.assertEqual(summary["executed_trades"], 0)


if __name__ == "__main__":
    unittest.main()
