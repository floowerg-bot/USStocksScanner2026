import unittest

import odr_alert_delivery as odr_delivery
from odr_alert_delivery import odr_user_alert_signal
from intraday_odr import format_odr_alert, get_pending_odr_alerts


class ODRAtomicDeliveryClaimTests(unittest.TestCase):
    def _fake_state(self, fetchone_result=None, rowcount=1):
        from types import SimpleNamespace
        import sys

        captured = {"sql": None, "params": None}
        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None):
                captured["sql"] = sql
                captured["params"] = params
                self.rowcount = rowcount
            def fetchone(self): return fetchone_result
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor()
        fake = SimpleNamespace(_connect=lambda: Connection(), _account_scope=lambda: "test")
        return fake, captured, sys

    def test_atomic_claim_uses_unique_insert_and_only_winner_sends(self):
        from unittest.mock import patch
        import sys
        from types import SimpleNamespace
        import intraday_odr as odr

        captured = {"sql": None, "params": None}
        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None):
                captured["sql"], captured["params"] = sql, params
            def fetchone(self): return {"symbol": "AAPL"}
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor()
        fake = SimpleNamespace(_connect=lambda: Connection(), _account_scope=lambda: "test")
        with patch.dict(sys.modules, {"intraday_state": fake}):
            self.assertTrue(odr.claim_odr_alert_delivery("aapl"))
        self.assertIn("ON CONFLICT(account_scope,session_date,symbol) DO NOTHING", captured["sql"])
        self.assertIn("RETURNING symbol", captured["sql"])
        self.assertEqual(captured["params"][2], "AAPL")

    def test_duplicate_claim_returns_false_without_a_second_send(self):
        from unittest.mock import patch
        import sys
        from types import SimpleNamespace
        import intraday_odr as odr

        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None): self.sql = sql
            def fetchone(self): return None
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor()
        fake = SimpleNamespace(_connect=lambda: Connection(), _account_scope=lambda: "test")
        with patch.dict(sys.modules, {"intraday_state": fake}):
            self.assertFalse(odr.claim_odr_alert_delivery("AAPL"))

    def test_stale_claims_are_quarantined_not_retried(self):
        from unittest.mock import patch
        import sys
        from types import SimpleNamespace
        import intraday_odr as odr

        captured = {"sql": None}
        class Cursor:
            rowcount = 2
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None): captured["sql"] = sql
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor()
        fake = SimpleNamespace(_connect=lambda: Connection(), _account_scope=lambda: "test")
        with patch.dict(sys.modules, {"intraday_state": fake}):
            self.assertEqual(odr.recover_stale_odr_alert_claims(), 2)
        self.assertIn("delivery_state='UNKNOWN'", captured["sql"])
        self.assertIn("INTERVAL '2 minutes'", captured["sql"])




class ODRPendingAlertRecoveryTests(unittest.TestCase):
    def test_pending_alert_uses_immutable_snapshot_and_excludes_claimed_rows(self):
        from unittest.mock import patch
        import sys
        from types import SimpleNamespace
        from datetime import date, datetime
        from zoneinfo import ZoneInfo
        snapshot = {
            "status": "CONFIRMED", "higher_low": True, "vwap_reclaimed": True,
            "breakout": True, "momentum_up": True, "entry_price": 100.0,
            "target_price": 103.0, "stop_loss": 98.0, "risk_reward": 2.0, "score": 85,
        }
        captured = {"sql": None, "params": None}
        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None): captured["sql"], captured["params"] = sql, params
            def fetchall(self): return [{"symbol": "adbe", "signal_metrics": snapshot}]
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor()
        fake = SimpleNamespace(_connect=lambda: Connection(), _account_scope=lambda: "test")
        with patch.dict(sys.modules, {"intraday_state": fake}):
            alerts = get_pending_odr_alerts(session_date=date(2026, 12, 15), now=datetime(2026, 12, 15, 12, 5, tzinfo=ZoneInfo('America/New_York')))
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["symbol"], "ADBE")
        self.assertEqual(alerts[0]["score"], 85)
        self.assertIn("o.status='CONFIRMED'", captured["sql"])
        self.assertIn("o.alert_sent_at IS NULL", captured["sql"])
        self.assertIn("o.signal_metrics IS NOT NULL", captured["sql"])
        self.assertIn("NOT EXISTS", captured["sql"])
        self.assertEqual(captured["params"][1], date(2026, 12, 15))
        self.assertEqual(captured["params"][3], 10)
        self.assertIn("o.signal_at >=", captured["sql"])

    def test_pending_alert_skips_missing_or_invalid_snapshots(self):
        from unittest.mock import patch
        import sys
        from types import SimpleNamespace
        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None): pass
            def fetchall(self):
                return [{"symbol": "OLD", "signal_metrics": None},
                        {"symbol": "BAD", "signal_metrics": "not-json-object"}]
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor()
        fake = SimpleNamespace(_connect=lambda: Connection(), _account_scope=lambda: "test")
        with patch.dict(sys.modules, {"intraday_state": fake}):
            self.assertEqual(get_pending_odr_alerts(), [])


class ODRUserAlertSignalTests(unittest.TestCase):
    def valid_setup(self):
        return {
            "status": "CONFIRMED",
            "higher_low": True,
            "vwap_reclaimed": True,
            "breakout": True,
            "momentum_up": True,
            "entry_price": 100,
            "target_price": 103,
            "stop_loss": 98,
            "risk_reward": 2.0,
            "score": 85,
            "trend_bullish_5m": False,
            "ifvg_reclaimed": False,
        }

    def test_watch_is_never_user_alerted(self):
        setup = self.valid_setup()
        setup["status"] = "WATCH"
        self.assertIsNone(odr_user_alert_signal(setup))

    def test_confirmed_setup_returns_buy(self):
        self.assertEqual(odr_user_alert_signal(self.valid_setup()), "BUY")

    def test_strong_buy_requires_stricter_confirmation(self):
        setup = self.valid_setup()
        setup.update(score=90, trend_bullish_5m=True, ifvg_reclaimed=True)
        self.assertEqual(odr_user_alert_signal(setup), "STRONG BUY")

    def test_missing_confirmation_gate_is_suppressed(self):
        setup = self.valid_setup()
        setup["breakout"] = False
        self.assertIsNone(odr_user_alert_signal(setup))

    def test_invalid_risk_reward_is_suppressed(self):
        setup = self.valid_setup()
        setup["risk_reward"] = 1.99
        self.assertIsNone(odr_user_alert_signal(setup))

    def test_hon_like_1_73_reward_risk_is_suppressed(self):
        setup = self.valid_setup()
        setup["risk_reward"] = 1.73
        self.assertIsNone(odr_user_alert_signal(setup))

    def test_compact_buy_message_contains_only_signal_symbol_and_levels(self):
        message = format_odr_alert({
            "symbol": "HON", "entry_price": 231.7,
            "target_price": 233.0, "stop_loss": 230.5,
            "opening_price": 232.33, "vwap": 230.75, "score": 95,
        }, signal="STRONG BUY")
        self.assertEqual(message.splitlines(), [
            "🟢 STRONG BUY", "HON", "Entry: 231.7",
            "Target: 233.0", "Stop: 230.5",
        ])
        self.assertNotIn("VWAP", message)
        self.assertNotIn("Score", message)

    def test_formatter_suppresses_non_buy_labels(self):
        self.assertEqual(format_odr_alert({"symbol": "HON"}, signal=None), "")
        self.assertEqual(format_odr_alert({"symbol": "HON"}, signal="WATCH"), "")

    def test_invalid_price_geometry_is_suppressed(self):
        setup = self.valid_setup()
        setup["stop_loss"] = 101
        self.assertIsNone(odr_user_alert_signal(setup))





class ODRReportVisibilityTests(unittest.TestCase):
    def test_watch_rows_with_stale_levels_are_excluded(self):
        rows = [
            {"symbol": "AAPL", "status": "WATCH", "entry_price": 100,
             "target_price": 103, "stop_loss": 98},
            {"symbol": "MSFT", "status": "CONFIRMED", "entry_price": 100,
             "target_price": 103, "stop_loss": 98},
        ]
        visible = odr_delivery.odr_report_visible_rows(rows)
        self.assertEqual([row["symbol"] for row in visible], ["MSFT"])

    def test_pre_buy_and_unknown_states_are_excluded(self):
        rows = [
            {"symbol": "AAPL", "status": "PRE-BUY", "entry_price": 100,
             "target_price": 103, "stop_loss": 98},
            {"symbol": "MSFT", "status": "UNKNOWN", "entry_price": 100,
             "target_price": 103, "stop_loss": 98},
        ]
        self.assertEqual(odr_delivery.odr_report_visible_rows(rows), [])

    def test_confirmed_and_resolved_rows_require_complete_levels(self):
        rows = [
            {"symbol": "AAPL", "status": "TARGET_HIT", "entry_price": 100,
             "target_price": 103, "stop_loss": 98},
            {"symbol": "MSFT", "status": "STOP_HIT", "entry_price": 100,
             "target_price": None, "stop_loss": 98},
        ]
        visible = odr_delivery.odr_report_visible_rows(rows)
        self.assertEqual([row["symbol"] for row in visible], ["AAPL"])


class ODRUserAlertReleaseGateTests(unittest.TestCase):
    def test_user_alerts_remain_disabled_until_strategy_release_gate_passes(self):
        self.assertFalse(odr_delivery.ODR_USER_ALERTS_ENABLED)

class ODRDeliveryPipelineTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        self._alert_gate = patch.object(odr_delivery, "ODR_USER_ALERTS_ENABLED", True)
        self._alert_gate.start()
        self.addCleanup(self._alert_gate.stop)

    def test_release_gate_suppresses_valid_confirmed_setup(self):
        from unittest.mock import patch
        with patch.object(odr_delivery, "ODR_USER_ALERTS_ENABLED", False):
            result, calls, logger = self._run()
        self.assertEqual(result["state"], "SUPPRESSED")
        self.assertEqual(calls, [])
        logger.warning.assert_called_once()
        self.assertIn("release_gate_closed", logger.warning.call_args[0][0])

    def _run(self, alert=None, *, claim_ok=True, send_ok=True, claim_error=None, send_error=None, finalize=True, record=None):
        from unittest.mock import Mock
        from datetime import date
        from odr_alert_delivery import process_odr_alert_delivery
        logger = Mock()
        calls = []
        def claim(symbol):
            calls.append(("claim", symbol))
            if claim_error: raise claim_error
            return claim_ok
        def send(message):
            calls.append(("send", message))
            if send_error: raise send_error
            return send_ok
        def finish(symbol, state, **kwargs):
            calls.append(("finish", symbol, state, kwargs))
            if isinstance(finalize, Exception): raise finalize
            return finalize
        def record_sent(symbol):
            calls.append(("record", symbol))
            return record or {"saved": True}
        setup = alert or {
            "symbol": "ADBE", "status": "CONFIRMED", "higher_low": True,
            "vwap_reclaimed": True, "breakout": True, "momentum_up": True,
            "entry_price": 100, "target_price": 103, "stop_loss": 98,
            "risk_reward": 2.0, "score": 85, "signal_at": "2026-12-15T11:50:00-05:00",
        }
        result = process_odr_alert_delivery(
            setup, date(2026, 12, 15),
            format_message=lambda obs, signal: f"{signal} {obs['symbol']}",
            send_message=send, claim_delivery=claim, finish_delivery=finish,
            record_sent=record_sent, logger=logger,
        )
        return result, calls, logger

    def test_policy_suppression_never_claims_or_sends(self):
        alert = {"symbol":"ADBE", "status":"WATCH"}
        result, calls, _ = self._run(alert)
        self.assertEqual(result["state"], "SUPPRESSED")
        self.assertEqual(calls, [])

    def test_claim_failure_fails_closed(self):
        result, calls, _ = self._run(claim_error=RuntimeError("db unavailable"))
        self.assertEqual(result["state"], "CLAIM_ERROR")
        self.assertEqual([x[0] for x in calls], ["claim"])

    def test_duplicate_claim_never_sends(self):
        result, calls, _ = self._run(claim_ok=False)
        self.assertEqual(result["state"], "DUPLICATE")
        self.assertEqual([x[0] for x in calls], ["claim"])

    def test_telegram_false_finalizes_unknown_without_retry(self):
        result, calls, _ = self._run(send_ok=False)
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertEqual([x[0] for x in calls], ["claim", "send", "finish"])
        self.assertEqual(calls[-1][2], "UNKNOWN")

    def test_telegram_exception_finalizes_unknown(self):
        result, calls, _ = self._run(send_error=RuntimeError("telegram timeout"))
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertEqual(calls[-1][2], "UNKNOWN")

    def test_success_records_sent(self):
        result, calls, _ = self._run()
        self.assertEqual(result["state"], "SENT")
        self.assertEqual([x[0] for x in calls], ["claim", "send", "finish", "record"])

    def test_finalization_failure_is_reported_as_unrecorded(self):
        result, calls, _ = self._run(finalize=RuntimeError("db write failed"))
        self.assertEqual(result["state"], "SENT_UNRECORDED")
        self.assertEqual([x[0] for x in calls], ["claim", "send", "finish"])

    def test_observation_marker_failure_is_reported(self):
        result, calls, _ = self._run(record={"saved": False})
        self.assertEqual(result["state"], "SENT_UNRECORDED")



class ODRSignalFilterAnalysisTests(unittest.TestCase):
    def test_filter_variants_use_entry_snapshot_and_report_coverage(self):
        from intraday_odr import _odr_signal_filter_analysis
        trades = [
            {"symbol":"AAPL","session_date":"2026-01-02","signal_at":"10:00","status":"TARGET_HIT",
             "return_pct":1.0,"mfe_pct":1.2,"mae_pct":-0.2,"rsi_at_signal":60,
             "trend_bullish_5m_at_signal":True},
            {"symbol":"MSFT","session_date":"2026-01-02","signal_at":"10:05","status":"STOP_HIT",
             "return_pct":-0.5,"mfe_pct":0.1,"mae_pct":-0.6,"rsi_at_signal":72,
             "trend_bullish_5m_at_signal":False},
        ]
        result = _odr_signal_filter_analysis(trades)
        self.assertEqual(result["baseline_all_confirmed"]["trades"], 2)
        self.assertEqual(result["trend_5m_bullish"]["trades"], 1)
        self.assertEqual(result["rsi_at_most_65"]["trades"], 1)
        self.assertEqual(result["rsi_at_most_70"]["trades"], 1)
        self.assertEqual(result["trend_5m_and_rsi_at_most_65"]["win_rate_pct"], 100.0)
        self.assertEqual(result["trend_5m_and_rsi_at_most_65"]["symbols"], 1)

if __name__ == "__main__":
    unittest.main()
