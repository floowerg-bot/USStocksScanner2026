import unittest

from intraday_odr_reports import reconstruct_odr_backtest_report


def trade(status, return_pct, confidence="80-89", time_to_target=None):
    return {
        "status": status,
        "return_pct": return_pct,
        "mfe_pct": max(return_pct, 0.1),
        "mae_pct": min(return_pct, -0.1),
        "confidence_bucket": confidence,
        "time_to_target_minutes": time_to_target,
    }


class ODRReportReconstructionTests(unittest.TestCase):
    def test_reconstructs_saved_symbols_and_preserves_coverage_gaps(self):
        rows = [
            {
                "symbol": "AAPL",
                "status": "completed",
                "coverage": {"coverage_complete": True, "feed": "sip"},
                "result": {
                    "symbol": "AAPL",
                    "trades": [
                        trade("TARGET_HIT", 1.0, time_to_target=12),
                        trade("STOP_HIT", -0.5),
                        trade("EXPIRED", 0.0),
                    ],
                    "exit_variant_analysis": {},
                },
            },
            {
                "symbol": "NVDA",
                "status": "coverage_gap",
                "coverage": {
                    "coverage_complete": False,
                    "symbol": "NVDA",
                    "error": "Insufficient six-month coverage",
                    "feed": "sip",
                },
                "result": {},
            },
        ]

        report = reconstruct_odr_backtest_report(["aapl", "NVDA"], rows)

        self.assertEqual(report["report_status"], "RECOVERED_WITH_COVERAGE_GAPS")
        self.assertTrue(report["report_complete"])
        self.assertFalse(report["success"])
        self.assertEqual(report["feed"], "sip")
        self.assertEqual(report["symbols_requested"], 2)
        self.assertEqual(report["symbols_persisted"], 2)
        self.assertEqual(report["symbols_backtested"], 1)
        self.assertEqual(report["total_trades"], 3)
        self.assertEqual(report["resolved_trades"], 2)
        self.assertEqual(report["target_hits"], 1)
        self.assertEqual(report["stop_hits"], 1)
        self.assertEqual(report["win_rate_pct"], 50.0)
        self.assertEqual(report["coverage_errors"][0]["symbol"], "NVDA")
        self.assertEqual(report["missing_symbols"], [])
        self.assertEqual(report["execution_mode"], "READ_ONLY")
        self.assertEqual(report["orders_submitted"], 0)
        self.assertFalse(report["exit_variant_analysis_available"])
        self.assertEqual(report["exit_variant_analysis"], {})

    def test_missing_persisted_symbol_fails_closed(self):
        rows = [{
            "symbol": "AAPL",
            "status": "completed",
            "coverage": {"coverage_complete": True},
            "result": {"symbol": "AAPL", "trades": [], "exit_variant_analysis": {}},
        }]

        report = reconstruct_odr_backtest_report(["AAPL", "NVDA"], rows, feed="sip")

        self.assertEqual(report["report_status"], "INCOMPLETE_PERSISTENCE")
        self.assertFalse(report["report_complete"])
        self.assertEqual(report["symbols_persisted"], 1)
        self.assertEqual(report["missing_symbols"], ["NVDA"])
        self.assertEqual(report["total_trades"], 0)

    def test_completed_row_without_trade_payload_is_not_counted_as_saved(self):
        report = reconstruct_odr_backtest_report(
            ["AAPL"],
            [{"symbol": "AAPL", "status": "completed", "coverage": {}, "result": {}}],
        )
        self.assertEqual(report["report_status"], "INCOMPLETE_PERSISTENCE")
        self.assertEqual(report["missing_symbols"], ["AAPL"])
        self.assertEqual(report["symbols_persisted"], 0)

    def test_json_encoded_database_values_are_supported(self):
        report = reconstruct_odr_backtest_report(
            ["AAPL"],
            [{
                "symbol": "AAPL",
                "status": "completed",
                "coverage": '{"coverage_complete": true, "feed": "sip"}',
                "result": '{"symbol": "AAPL", "trades": [], "exit_variant_analysis": {}}',
            }],
        )
        self.assertEqual(report["report_status"], "RECOVERED_COMPLETE")
        self.assertTrue(report["success"])


if __name__ == "__main__":
    unittest.main()
