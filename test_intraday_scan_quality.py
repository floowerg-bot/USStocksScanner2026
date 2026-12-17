import unittest

from intraday_engine import summarize_scan_coverage


class IntradayScanQualitySummaryTests(unittest.TestCase):
    def test_complete_scan_with_no_signals_is_clean_zero_signal(self):
        result = summarize_scan_coverage({
            "symbols_scanned": 30,
            "timestamp": "2026-12-16T11:35:00-05:00",
            "data_feed": "iex",
            "results": [{"symbol": f"S{i}", "status": "OK", "signal": "WAIT"} for i in range(30)],
        })
        self.assertEqual(result["quality"], "COMPLETE")
        self.assertEqual(result["coverage_pct"], 100.0)
        self.assertEqual(result["data_errors"], 0)
        self.assertEqual(result["buy_signals"], 0)

    def test_partial_data_errors_mark_scan_incomplete(self):
        rows = [{"symbol": f"S{i}", "status": "OK", "signal": "WAIT"} for i in range(28)]
        rows.extend([
            {"symbol": "ERR1", "status": "DATA_ERROR", "signal": "AVOID"},
            {"symbol": "ERR2", "status": "ANALYSIS_ERROR", "signal": "AVOID"},
        ])
        result = summarize_scan_coverage({"symbols_scanned": 30, "results": rows})
        self.assertEqual(result["quality"], "INCOMPLETE")
        self.assertEqual(result["data_errors"], 1)
        self.assertEqual(result["analysis_errors"], 1)
        self.assertAlmostEqual(result["coverage_pct"], 93.3, places=1)

    def test_blocked_analysis_statuses_mark_scan_incomplete(self):
        rows = [
            {"symbol": "AAPL", "status": "ANALYZED", "signal": "WAIT"},
            {"symbol": "MSFT", "status": "INSUFFICIENT_HISTORY", "signal": "AVOID"},
            {"symbol": "NVDA", "status": "STALE_OR_MISSING_DATA", "signal": "AVOID"},
            {"symbol": "AMZN", "status": "INSUFFICIENT_SESSION_DATA", "signal": "AVOID"},
        ]
        result = summarize_scan_coverage({"symbols_scanned": 4, "results": rows})
        self.assertEqual(result["quality"], "INCOMPLETE")
        self.assertEqual(result["symbols_analysis_ready"], 1)
        self.assertEqual(result["symbols_analysis_blocked"], 3)
        self.assertEqual(result["coverage_pct"], 25.0)
        self.assertEqual(result["buy_signals"], 0)

    def test_risk_inputs_unavailable_is_analysis_ready(self):
        result = summarize_scan_coverage({
            "symbols_scanned": 1,
            "results": [{
                "symbol": "AAPL",
                "status": "RISK_INPUTS_UNAVAILABLE",
                "signal": "WAIT",
            }],
        })
        self.assertEqual(result["quality"], "COMPLETE")
        self.assertEqual(result["symbols_analysis_ready"], 1)
        self.assertEqual(result["symbols_analysis_blocked"], 0)

    def test_missing_symbol_results_mark_scan_incomplete(self):
        result = summarize_scan_coverage({
            "symbols_scanned": 30,
            "results": [{"symbol": f"S{i}", "status": "OK", "signal": "WAIT"} for i in range(29)],
        })
        self.assertEqual(result["quality"], "INCOMPLETE")
        self.assertEqual(result["symbols_missing"], 1)

    def test_invalid_and_empty_scan_results_are_not_clean_zero_signal(self):
        self.assertEqual(summarize_scan_coverage(None)["quality"], "INVALID_RESULT")
        self.assertEqual(summarize_scan_coverage({"symbols_scanned": 0, "results": []})["quality"], "NO_SYMBOLS")

    def test_runtime_summary_reports_duration_and_freshness_per_timeframe(self):
        from intraday_engine import summarize_scan_runtime

        result = summarize_scan_runtime({
            "scan_duration_seconds": 42.5,
            "market_data_request_streams": 12,
            "market_data_batch_size": 50,
            "analysis_workers": 4,
            "results": [
                {
                    "status": "ANALYZED",
                    "data_quality": {
                        "1Min": {"valid": True, "message": "Fresh data"},
                        "5Min": {"valid": True, "message": "Fresh data"},
                        "15Min": {"valid": False, "message": "Stale data"},
                    },
                },
                {
                    "status": "STALE_OR_MISSING_DATA",
                    "data_quality": {
                        "1Min": {"valid": True, "message": "Fresh data"},
                        "5Min": {"valid": False, "message": "Stale data"},
                        "15Min": {"valid": False, "message": "Stale data"},
                    },
                },
            ],
        })
        self.assertEqual(result["scan_duration_seconds"], 42.5)
        self.assertEqual(result["market_data_request_streams"], 12)
        self.assertEqual(result["market_data_batch_size"], 50)
        self.assertEqual(result["analysis_workers"], 4)
        self.assertEqual(result["timeframes"]["1Min"], {"checked": 2, "valid": 2, "invalid": 0})
        self.assertEqual(result["timeframes"]["5Min"], {"checked": 2, "valid": 1, "invalid": 1})
        self.assertEqual(result["timeframes"]["15Min"], {"checked": 2, "valid": 0, "invalid": 2})
        self.assertEqual(result["analysis_status_counts"]["ANALYZED"], 1)


    def test_runtime_summary_reports_history_counts_separately_from_freshness(self):
        from intraday_engine import summarize_scan_runtime

        result = summarize_scan_runtime({
            "results": [{
                "status": "INSUFFICIENT_HISTORY",
                "data_quality": {
                    "1Min": {"valid": True, "message": "Fresh data"},
                    "5Min": {"valid": True, "message": "Fresh data"},
                },
                "history_quality": {
                    "1Min": {"valid": True, "bars": 200, "minimum_bars": 25},
                    "5Min": {"valid": False, "bars": 12, "minimum_bars": 25},
                },
            }],
        })
        self.assertEqual(result["timeframes"]["1Min"], {"checked": 1, "valid": 1, "invalid": 0})
        self.assertEqual(result["history_timeframes"]["1Min"], {
            "checked": 1, "sufficient": 1, "insufficient": 0, "bars_total": 200,
        })
        self.assertEqual(result["history_timeframes"]["5Min"], {
            "checked": 1, "sufficient": 0, "insufficient": 1, "bars_total": 12,
        })
