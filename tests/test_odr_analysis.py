import unittest

from tools.odr_analysis import analyze_result, compare_results


def trade(symbol, day, status, ret, entry_at, score=85):
    return {
        "symbol": symbol,
        "session_date": day,
        "status": status,
        "return_pct": ret,
        "entry_at": entry_at,
        "mfe_pct": 1.2,
        "mae_pct": -0.6,
        "score": score,
    }


class ODRAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "trades": [
                trade("AAPL", "2026-01-05", "TARGET_HIT", 1.0, "2026-01-05T14:35:00+00:00"),
                trade("AAPL", "2026-01-06", "STOP_HIT", -0.5, "2026-01-06T15:35:00+00:00"),
                trade("MSFT", "2026-01-06", "EXPIRED", 0.1, "2026-01-06T17:05:00+00:00"),
            ]
        }

    def test_overall_stats_exclude_expired_from_resolved_win_rate(self):
        result = analyze_result(self.payload)
        self.assertEqual(result["overall"]["trades"], 3)
        self.assertEqual(result["overall"]["resolved"], 2)
        self.assertEqual(result["overall"]["targets"], 1)
        self.assertEqual(result["overall"]["stops"], 1)
        self.assertEqual(result["overall"]["expired"], 1)
        self.assertEqual(result["overall"]["win_rate_pct"], 50.0)
        self.assertEqual(result["overall"]["expectancy_pct"], 0.25)

    def test_entry_windows_convert_utc_to_new_york(self):
        result = analyze_result(self.payload)
        # 14:35 UTC in January is 09:35 New York.
        self.assertEqual(result["entry_windows"]["09:30-10:00"]["trades"], 1)
        self.assertEqual(result["entry_windows"]["10:00-11:00"]["trades"], 1)

    def test_per_symbol_breakdown(self):
        result = analyze_result(self.payload)
        self.assertEqual(result["symbols"]["AAPL"]["trades"], 2)
        self.assertEqual(result["symbols"]["MSFT"]["expired"], 1)

    def test_neon_symbol_rows_are_supported(self):
        payload = {
            "records": [
                {"symbol": "AAPL", "result": {"trades": [
                    trade("AAPL", "2026-01-05", "TARGET_HIT", 1.0, "2026-01-05T14:35:00+00:00")
                ]}},
                {"symbol": "MSFT", "result": "{\"trades\": []}"},
            ]
        }
        self.assertEqual(analyze_result(payload)["overall"]["trades"], 1)

    def test_paired_comparison_reports_winner_retention_and_loser_exclusion(self):
        baseline = {"trades": [
            trade("AAPL", "2026-01-05", "TARGET_HIT", 1.0, "2026-01-05T14:35:00+00:00"),
            trade("AAPL", "2026-01-06", "STOP_HIT", -0.5, "2026-01-06T15:35:00+00:00"),
            trade("MSFT", "2026-01-07", "STOP_HIT", -0.4, "2026-01-07T15:35:00+00:00"),
        ]}
        filtered = {"trades": [
            trade("AAPL", "2026-01-05", "TARGET_HIT", 1.0, "2026-01-05T14:35:00+00:00"),
        ]}
        result = compare_results(baseline, filtered)
        self.assertEqual(result["signals_filtered_out"], 2)
        self.assertEqual(result["baseline_winners_retained"], 1)
        self.assertEqual(result["baseline_losers_excluded"], 2)
        self.assertEqual(result["matched_trade_keys"], 1)


if __name__ == "__main__":
    unittest.main()
