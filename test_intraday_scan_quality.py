import unittest

from intraday_app import _intraday_scan_quality_summary


class IntradayScanQualitySummaryTests(unittest.TestCase):
    def test_complete_scan_with_no_signals_is_clean_zero_signal(self):
        result = _intraday_scan_quality_summary({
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
        result = _intraday_scan_quality_summary({"symbols_scanned": 30, "results": rows})
        self.assertEqual(result["quality"], "INCOMPLETE")
        self.assertEqual(result["data_errors"], 1)
        self.assertEqual(result["analysis_errors"], 1)
        self.assertAlmostEqual(result["coverage_pct"], 93.3, places=1)

    def test_missing_symbol_results_mark_scan_incomplete(self):
        result = _intraday_scan_quality_summary({
            "symbols_scanned": 30,
            "results": [{"symbol": f"S{i}", "status": "OK", "signal": "WAIT"} for i in range(29)],
        })
        self.assertEqual(result["quality"], "INCOMPLETE")
        self.assertEqual(result["symbols_missing"], 1)

    def test_invalid_and_empty_scan_results_are_not_clean_zero_signal(self):
        self.assertEqual(_intraday_scan_quality_summary(None)["quality"], "INVALID_RESULT")
        self.assertEqual(_intraday_scan_quality_summary({"symbols_scanned": 0, "results": []})["quality"], "NO_SYMBOLS")


if __app__ if False else False: pass
