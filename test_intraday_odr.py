import unittest
from zoneinfo import ZoneInfo
import pandas as pd
from unittest.mock import patch, Mock
import intraday_odr as odr

NY=ZoneInfo("America/New_York")

def make_bars(prices):
    idx=pd.date_range("2026-11-02 09:30",periods=len(prices),freq="1min",tz=NY).tz_convert("UTC")
    return pd.DataFrame([{"Open":p,"High":p+.05,"Low":p-.05,"Close":p,"Volume":1000} for p in prices],index=idx)

class ODRTests(unittest.TestCase):
    def test_odr_exit_simulation_prioritizes_stop_on_same_bar(self):
        frame = pd.DataFrame(
            [{"Open": 100.0, "High": 103.0, "Low": 97.0, "Close": 101.0, "Volume": 1000}],
            index=pd.date_range("2026-11-02 09:30", periods=1, freq="1min", tz=NY),
        )
        result = odr._simulate_odr_exit(
            frame, entry_i=0, entry_fill=100.0, stop=98.0, target=102.0, cost_rate=0.0
        )
        self.assertEqual(result["status"], "STOP_HIT")
        self.assertEqual(result["return_pct"], -2.0)

    def test_odr_time_exit_uses_close_after_requested_bars(self):
        frame = pd.DataFrame(
            [
                {"Open": 100.0, "High": 100.2, "Low": 99.8, "Close": 100.1, "Volume": 1000},
                {"Open": 100.1, "High": 100.3, "Low": 99.9, "Close": 100.2, "Volume": 1000},
                {"Open": 100.2, "High": 100.4, "Low": 100.0, "Close": 100.3, "Volume": 1000},
            ],
            index=pd.date_range("2026-11-02 09:30", periods=3, freq="1min", tz=NY),
        )
        result = odr._simulate_odr_exit(
            frame, entry_i=0, entry_fill=100.0, stop=99.0, target=102.0,
            cost_rate=0.0, max_bars=2,
        )
        self.assertEqual(result["status"], "TIME_EXIT")
        self.assertEqual(result["bars_held"], 2)
        self.assertEqual(result["return_pct"], 0.2)

    def test_exit_variant_summary_aggregates_resolved_and_time_exits(self):
        summary = odr._summarize_odr_exit_variants({
            "sample": [
                {"status": "TARGET_HIT", "return_pct": 1.0, "mfe_pct": 1.2, "bars_held": 5},
                {"status": "STOP_HIT", "return_pct": -0.5, "mfe_pct": 0.1, "bars_held": 2},
                {"status": "TIME_EXIT", "return_pct": 0.2, "mfe_pct": 0.4, "bars_held": 15},
            ]
        })["sample"]
        self.assertEqual(summary["trades"], 3)
        self.assertEqual(summary["targets"], 1)
        self.assertEqual(summary["stops"], 1)
        self.assertEqual(summary["time_exits"], 1)
        self.assertEqual(summary["resolved_win_rate_pct"], 50.0)
        self.assertAlmostEqual(summary["average_net_return_pct"], 0.23333, places=5)

    def test_watch_observation_is_saved_without_alert_required(self):
        from types import SimpleNamespace
        from datetime import datetime
        import sys

        class Cursor:
            def __init__(self, previous): self.previous = previous
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None): pass
            def fetchone(self): return {"status": None}

        class Connection:
            def __init__(self, previous): self.previous = previous
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor(self.previous)

        fake_state = SimpleNamespace(
            _connect=lambda: Connection(None),
            _account_scope=lambda: "test",
        )
        watch = {"status": "WATCH", "opening_price": 100, "opening_low": 98,
                 "last_price": 99, "dip_pct": 2, "entry_price": None,
                 "target_price": None, "stop_loss": None}
        with patch.dict(sys.modules, {"intraday_state": fake_state}):
            result = odr.save_odr_observation(
                "TEST", watch, now=datetime(2026, 12, 8, 10, 0, tzinfo=NY)
            )
        self.assertTrue(result["saved"])
        self.assertFalse(result["alert_required"])

    def test_vwap_reclaim_is_a_cross_not_just_above_vwap(self):
        def analyze(prices):
            frame = make_bars(prices)
            with patch.object(odr, "_atr", return_value=pd.Series([1.0] * len(frame), index=frame.index)), \
                 patch.object(odr, "_rsi", return_value=pd.Series([55.0] * len(frame), index=frame.index)), \
                 patch.object(odr, "_higher_low", return_value=(True, 99.0)), \
                 patch.object(odr, "_ifvg", return_value=(False, None)):
                return odr.analyze_odr(frame)

        common = [100,99,99.1,99.2,99.3,99.4,99.45,99.5,99.55,99.6,
                  99.65,99.7,99.75,99.8,99.85,99.9,99.95,100,100.05,100.1]
        crossed = analyze(common + [100.15,100.2,99.5,100.5])
        self.assertEqual(crossed["diagnostics"]["vwap_reclaim"], "PASS")
        self.assertTrue(crossed["vwap_reclaimed"])

        already_above = analyze(common + [100.2,100.3,100.5,100.6])
        self.assertGreater(already_above["last_price"], already_above["vwap"])
        self.assertFalse(already_above["vwap_reclaimed"])
        self.assertEqual(already_above["diagnostics"]["vwap_reclaim"], "WAIT")

    def test_confirmed_status_without_vwap_cross_never_becomes_user_alert(self):
        confirmed = {
            "status": "CONFIRMED", "score": 95, "symbol": "TSLA",
            "higher_low": True, "vwap_reclaimed": False, "breakout": True,
            "momentum_up": True, "trend_bullish_5m": True,
            "ifvg_reclaimed": True, "entry_price": 100.0,
            "target_price": 106.0, "stop_loss": 98.0, "risk_reward": 3.0,
        }
        self.assertIsNone(odr.odr_user_alert_signal(confirmed))
        self.assertEqual(odr.format_odr_alert(confirmed), "")

    def test_confirmed_alert_remains_retryable_until_successful_delivery(self):
        from types import SimpleNamespace
        from datetime import datetime
        import sys

        now = datetime(2026, 12, 9, 10, 0, tzinfo=NY)
        confirmed = {
            "status": "CONFIRMED", "opening_price": 100, "opening_low": 98,
            "last_price": 101, "dip_pct": 2, "entry_price": 101,
            "target_price": 104, "stop_loss": 99,
        }

        class Cursor:
            def __init__(self, row): self.row = row
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None): pass
            def fetchone(self): return self.row

        class Connection:
            def __init__(self, row): self.row = row
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor(self.row)

        fake_state = SimpleNamespace(
            _connect=lambda: Connection({"status": "CONFIRMED", "alert_sent_at": None}),
            _account_scope=lambda: "test",
        )
        with patch.dict(sys.modules, {"intraday_state": fake_state}):
            retry = odr.save_odr_observation("TEST", confirmed, now=now)
        self.assertTrue(retry["alert_required"])

        fake_state._connect = lambda: Connection({
            "status": "CONFIRMED", "alert_sent_at": now
        })
        with patch.dict(sys.modules, {"intraday_state": fake_state}):
            already_sent = odr.save_odr_observation("TEST", confirmed, now=now)
        self.assertFalse(already_sent["alert_required"])

    def test_mark_odr_alert_sent_only_marks_confirmed_unsent_row(self):
        from types import SimpleNamespace
        from datetime import datetime
        import sys

        captured = {"sql": None, "params": None}

        class Cursor:
            rowcount = 1
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None):
                captured["sql"], captured["params"] = sql, params

        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor()

        fake_state = SimpleNamespace(
            _connect=lambda: Connection(),
            _account_scope=lambda: "test",
        )
        now = datetime(2026, 12, 9, 10, 0, tzinfo=NY)
        with patch.dict(sys.modules, {"intraday_state": fake_state}):
            result = odr.mark_odr_alert_sent("TEST", now=now)
        self.assertTrue(result["marked"])
        self.assertIn("status='CONFIRMED'", captured["sql"])
        self.assertIn("alert_sent_at IS NULL", captured["sql"])

    def test_watch_is_never_a_user_alert_even_with_max_score(self):
        watch = {
            "status": "WATCH", "score": 100, "symbol": "TSLA",
            "higher_low": True, "vwap_reclaimed": True, "breakout": True,
            "momentum_up": True, "entry_price": 100, "target_price": 105,
            "stop_loss": 98, "risk_reward": 2,
        }
        self.assertIsNone(odr.odr_user_alert_signal(watch))
        self.assertEqual(odr.format_odr_alert(watch), "")

    def test_confirmed_setup_is_delivered_as_buy(self):
        confirmed = {
            "status": "CONFIRMED", "score": 80, "symbol": "INTC",
            "higher_low": True, "vwap_reclaimed": True, "breakout": True,
            "momentum_up": True, "trend_bullish_5m": False,
            "ifvg_reclaimed": False, "entry_price": 55.0,
            "target_price": 57.0, "stop_loss": 54.0, "risk_reward": 2.0,
        }
        self.assertEqual(odr.odr_user_alert_signal(confirmed), "BUY")
        message = odr.format_odr_alert(confirmed)
        self.assertIn("شراء (BUY)", message)
        self.assertIn("الرمز: INTC", message)
        self.assertNotIn("WATCH", message)

    def test_high_quality_confirmed_setup_is_strong_buy(self):
        confirmed = {
            "status": "CONFIRMED", "score": 95, "symbol": "TSLA",
            "higher_low": True, "vwap_reclaimed": True, "breakout": True,
            "momentum_up": True, "trend_bullish_5m": True,
            "ifvg_reclaimed": True, "entry_price": 100.0,
            "target_price": 106.0, "stop_loss": 98.0, "risk_reward": 3.0,
        }
        self.assertEqual(odr.odr_user_alert_signal(confirmed), "STRONG BUY")
        self.assertIn("شراء قوي (STRONG BUY)", odr.format_odr_alert(confirmed))

    def test_confirmed_setup_with_invalid_risk_is_suppressed(self):
        confirmed = {
            "status": "CONFIRMED", "score": 100, "symbol": "MU",
            "higher_low": True, "vwap_reclaimed": True, "breakout": True,
            "momentum_up": True, "trend_bullish_5m": True,
            "ifvg_reclaimed": True, "entry_price": 100.0,
            "target_price": 101.0, "stop_loss": 99.0, "risk_reward": 1.0,
        }
        self.assertIsNone(odr.odr_user_alert_signal(confirmed))

    def test_no_setup_without_opening_dip(self):
        r=odr.analyze_odr(make_bars([100+i*.01 for i in range(30)]))
        self.assertEqual(r["status"],"NO_SETUP")
        self.assertFalse(r["order_submitted"])

    def test_ongoing_decline_never_confirms(self):
        p=[100,99.8,99.6,99.4,99.2,99,98.8,98.6,98.4,98.2,98,97.8,97.6,97.4,97.2,97,96.8,96.6,96.4,96.2,96]
        r=odr.analyze_odr(make_bars(p))
        self.assertNotEqual(r["status"],"CONFIRMED")

    def test_first_ten_minutes_are_observation_only(self):
        r=odr.analyze_odr(make_bars([100,99.8,99.6,99.4,99.2,99,99.1,99.2,99.3,99.4]))
        self.assertEqual(r["status"],"NO_SETUP")

    def test_naive_timestamp_rejected(self):
        f=make_bars([100+i*.01 for i in range(20)])
        f.index=f.index.tz_localize(None)
        self.assertEqual(odr.analyze_odr(f)["status"],"NO_SETUP")

    def test_history_coverage_thresholds_are_fail_closed(self):
        self.assertGreaterEqual(odr.MIN_HISTORY_SESSIONS,100)
        self.assertGreaterEqual(odr.MIN_HISTORY_BARS,30000)
        self.assertGreaterEqual(odr.MIN_HISTORY_SPAN_DAYS,150)

    def test_history_coverage_handles_numpy_date_array(self):
        idx = pd.DatetimeIndex([
            "2026-06-01T13:30:00Z",
            "2026-06-02T13:30:00Z",
        ])
        frame = pd.DataFrame({
            "Open": [100.0, 101.0], "High": [101.0, 102.0],
            "Low": [99.0, 100.0], "Close": [100.5, 101.5],
            "Volume": [1000, 1200],
        }, index=idx)
        with patch("intraday_odr.fetch_alpaca_bars", return_value=(frame, {"pages": 1, "bars": 2})), patch.object(odr, "MIN_HISTORY_SESSIONS", 2), patch.object(odr, "MIN_HISTORY_BARS", 2), patch.object(odr, "MIN_HISTORY_SPAN_DAYS", 0):
            result, diag = odr.fetch_alpaca_1m_history(
                "AAPL", now=pd.Timestamp("2026-06-03T16:00:00", tz=NY).to_pydatetime(), days=3
            )
        self.assertEqual(len(result), 2)
        self.assertEqual(diag["sessions_found"], 2)
        self.assertTrue(diag["coverage_complete"])

    def test_no_lookahead_backtest_does_not_invent_trade(self):
        p=[100,99.7,99.4,99.1,98.9,98.7,98.6,98.5,98.4,98.3,98.2,98.1,98,97.9,97.8,97.7,97.6,97.5,97.4,97.3,97.2,97.1,97]
        self.assertEqual(odr.backtest_odr_symbol("TEST",make_bars(p))["trades"],[])

    def test_six_month_backtest_reports_progress_for_each_symbol(self):
        progress=[]
        frame=make_bars([100+i*.01 for i in range(25)])
        coverage={"coverage_complete":True,"symbol":"TEST","sessions_found":150}
        with patch("intraday_odr.fetch_alpaca_1m_history", return_value=(frame,coverage)), patch("intraday_odr.backtest_odr_symbol", return_value={"symbol":"TEST","trades":[],"sessions":1,"bars":25}):
            result=odr.run_odr_six_month_backtest(["AAA","BBB"], progress_callback=progress.append)
        completed=[item for item in progress if item.get("event")=="symbol_complete"]
        started=[item for item in progress if item.get("event")=="symbol_started"]
        self.assertEqual([item["completed"] for item in completed],[1,2])
        self.assertEqual([item["current_symbol"] for item in completed],["AAA","BBB"])
        self.assertEqual([item["current_symbol"] for item in started],["AAA","BBB"])
        self.assertTrue(all(item["coverage_ok"] for item in completed))
        self.assertEqual(result["symbols_backtested"],2)

    def test_watch_state_detects_stabilized_opening_dip(self):
        p=[100,99.95,99.90,99.85,99.80,99.75,99.70,99.65,99.60,99.55,
           99.40,99.45,99.50,99.55,99.60,99.65,99.70,99.72,99.74,99.76,
           99.78,99.80,99.82,99.84,99.86,99.88,99.90]
        result=odr.analyze_odr(make_bars(p))
        self.assertEqual(result["status"],"WATCH")
        self.assertFalse(result["order_submitted"])
        self.assertEqual(result["direction"],"NONE")

    @patch("intraday_odr._headers", return_value={})
    @patch("intraday_odr.requests.get")
    def test_historical_fetch_follows_next_page_token(self, mock_get, _headers):
        first=Mock()
        first.json.return_value={"bars":[{"t":"2026-11-02T14:30:00Z","o":100,"h":100.1,"l":99.9,"c":100,"v":1000}],"next_page_token":"page-2"}
        second=Mock()
        second.json.return_value={"bars":[{"t":"2026-11-02T14:31:00Z","o":100,"h":100.2,"l":99.95,"c":100.1,"v":1200}]}
        mock_get.side_effect=[first,second]
        progress=[]
        frame,diag=odr.fetch_alpaca_bars("AAPL",pd.Timestamp("2026-11-02T14:30:00Z"),pd.Timestamp("2026-11-02T14:32:00Z"),page_limit=1,progress_callback=progress.append)
        self.assertEqual(len(frame),2)
        self.assertEqual(diag["pages"],2)
        self.assertEqual(mock_get.call_args_list[1].kwargs["params"]["page_token"],"page-2")
        self.assertEqual([x["event"] for x in progress],["page_started","page_received","page_started","page_received"])
        self.assertEqual(progress[-1]["bars_received"],2)

    @patch("intraday_odr._headers", return_value={})
    @patch("intraday_odr.requests.get")
    def test_repeated_history_page_token_fails_closed(self, mock_get, _headers):
        response=Mock()
        response.json.return_value={"bars":[],"next_page_token":"repeat"}
        mock_get.side_effect=[response,response]
        with self.assertRaises(RuntimeError):
            odr.fetch_alpaca_bars("AAPL",pd.Timestamp("2026-11-02T14:30:00Z"),pd.Timestamp("2026-11-02T14:32:00Z"),page_limit=1)


    def test_backtest_reports_progress_for_each_session(self):
        progress = []
        result = odr.backtest_odr_symbol(
            "TEST",
            make_bars([100 + i * 0.01 for i in range(25)]),
            progress_callback=progress.append,
        )
        self.assertEqual(result["sessions"], 1)
        self.assertEqual(len(progress), 1)
        self.assertEqual(progress[0]["event"], "backtest_session_complete")
        self.assertEqual(progress[0]["completed_sessions"], 1)
        self.assertEqual(progress[0]["total_sessions"], 1)

    def test_feed_selection_accepts_iex_and_sip_and_rejects_unknown(self):
        self.assertEqual(odr._resolve_feed("iex"), "iex")
        self.assertEqual(odr._resolve_feed("SIP"), "sip")
        with self.assertRaises(ValueError):
            odr._resolve_feed("invalid")

    @patch("intraday_odr._headers", return_value={})
    @patch("intraday_odr.requests.get")
    def test_historical_fetch_sends_explicit_sip_feed(self, mock_get, _headers):
        response = Mock()
        response.json.return_value = {"bars": []}
        response.raise_for_status.return_value = None
        mock_get.return_value = response
        frame, diag = odr.fetch_alpaca_bars(
            "AAPL",
            pd.Timestamp("2026-11-02T14:30:00Z"),
            pd.Timestamp("2026-11-02T14:32:00Z"),
            feed="sip",
        )
        self.assertTrue(frame.empty)
        self.assertEqual(diag["feed"], "sip")
        self.assertEqual(mock_get.call_args.kwargs["params"]["feed"], "sip")

    @patch("intraday_odr.fetch_alpaca_bars")
    def test_sip_history_end_is_16_minutes_behind_now(self, mock_fetch):
        mock_fetch.return_value = (
            pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"],
                         index=pd.DatetimeIndex([], tz="UTC")),
            {"pages": 0, "bars": 0},
        )
        now = pd.Timestamp("2026-12-05T12:00:00", tz=NY).to_pydatetime()
        odr.fetch_alpaca_1m_history("AAPL", now=now, days=3, feed="sip")
        requested_start, requested_end = mock_fetch.call_args.args[1:3]
        self.assertEqual(requested_end, pd.Timestamp(now) - pd.Timedelta(minutes=16))
        self.assertEqual(requested_start, requested_end - pd.Timedelta(days=3))
        self.assertEqual(mock_fetch.call_args.kwargs["feed"], "sip")

    @patch("intraday_odr.fetch_alpaca_bars")
    def test_iex_history_end_is_not_shifted(self, mock_fetch):
        mock_fetch.return_value = (
            pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"],
                         index=pd.DatetimeIndex([], tz="UTC")),
            {"pages": 0, "bars": 0},
        )
        now = pd.Timestamp("2026-12-05T12:00:00", tz=NY).to_pydatetime()
        odr.fetch_alpaca_1m_history("AAPL", now=now, days=3, feed="iex")
        requested_start, requested_end = mock_fetch.call_args.args[1:3]
        self.assertEqual(requested_end, pd.Timestamp(now))
        self.assertEqual(requested_start, requested_end - pd.Timedelta(days=3))
        self.assertEqual(mock_fetch.call_args.kwargs["feed"], "iex")

    @patch("intraday_odr.fetch_alpaca_1m_history")
    @patch("intraday_odr.backtest_odr_symbol")
    def test_six_month_backtest_propagates_and_reports_sip_feed(self, mock_backtest, mock_history):
        frame = make_bars([100 + i * 0.01 for i in range(25)])
        mock_history.return_value = (
            frame,
            {"coverage_complete": True, "feed": "sip", "bars": 30000,
             "sessions_found": 127, "span_days": 182},
        )
        mock_backtest.return_value = {"symbol": "AAPL", "trades": [], "sessions": 127, "bars": 30000}
        result = odr.run_odr_six_month_backtest(
            ["AAPL"],
            now=pd.Timestamp("2026-12-05T12:00:00", tz=NY).to_pydatetime(),
            feed="sip",
        )
        self.assertEqual(mock_history.call_args.kwargs["feed"], "sip")
        self.assertEqual(result["feed"], "sip")
        self.assertEqual(result["symbols_backtested"], 1)

    def test_outcome_monitor_aliases_coalesced_signal_timestamp(self):
        from types import SimpleNamespace
        from datetime import datetime
        import sys

        captured = {"sql": None}
        row = {
            "symbol": "TEST", "entry_price": 100.0, "target_price": 105.0,
            "stop_loss": 95.0,
            "signal_at": datetime(2026, 12, 8, 15, 0, tzinfo=NY),
            "highest_price": 101.0, "lowest_price": 99.0,
        }

        class Cursor:
            rowcount = 0
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, params=None):
                if "COALESCE(signal_at,observed_at)" in sql:
                    captured["sql"] = sql
            def fetchall(self): return [row]

        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def cursor(self): return Cursor()

        fake_state = SimpleNamespace(
            _connect=lambda: Connection(), _account_scope=lambda: "test"
        )
        empty = pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"],
                             index=pd.DatetimeIndex([], tz="UTC"))
        with patch.dict(sys.modules, {"intraday_state": fake_state}):
            with patch.object(odr, "fetch_alpaca_bars", return_value=(empty, {})):
                result = odr.monitor_odr_outcomes(
                    now=datetime(2026, 12, 8, 15, 30, tzinfo=NY)
                )

        self.assertIn("AS signal_at", captured["sql"])
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["resolved"], [])


    def test_entry_filter_report_uses_chronological_holdout_and_sample_gate(self):
        trades = []
        for i in range(40):
            date = pd.Timestamp("2026-10-01") + pd.Timedelta(days=i)
            signal_at = date.tz_localize("America/New_York") + pd.Timedelta(hours=11, minutes=30)
            trades.append({
                "session_date": date.date().isoformat(),
                "signal_at": signal_at.tz_convert("UTC").isoformat(),
                "status": "TARGET_HIT" if i % 2 == 0 else "STOP_HIT",
                "return_pct": 0.5 if i % 2 == 0 else -0.4,
                "mfe_pct": 0.6,
                "score": 85,
                "signal_dip_pct": 0.6,
                "trend_bullish_5m": True,
                "ifvg_reclaimed": False,
                "seller_absorption_estimate": True,
                "entry_gap_pct": -0.01,
            })
        report = odr.summarize_odr_entry_filters(trades)
        self.assertEqual(report["holdout_start"], trades[26]["session_date"])
        baseline = report["filters"]["baseline_all"]
        self.assertEqual(baseline["all"]["trades"], 40)
        self.assertEqual(baseline["train"]["trades"], 26)
        self.assertEqual(baseline["holdout"]["trades"], 14)
        self.assertFalse(baseline["sample_sufficient"])
        self.assertFalse(baseline["promotion_eligible_for_further_review"])

    def test_entry_filter_report_uses_confirmed_features_and_et_time(self):
        base = {
            "session_date": "2026-12-01",
            "signal_at": "2026-12-01T16:30:00+00:00",
            "status": "TARGET_HIT",
            "return_pct": 0.4,
            "mfe_pct": 0.5,
            "score": 85,
            "signal_dip_pct": 0.6,
            "trend_bullish_5m": True,
            "ifvg_reclaimed": True,
            "seller_absorption_estimate": True,
            "entry_gap_pct": -0.02,
        }
        report = odr.summarize_odr_entry_filters([base])
        filters = report["filters"]
        self.assertEqual(filters["time_1130_1200_et"]["all"]["trades"], 1)
        self.assertEqual(filters["trend_and_ifvg"]["all"]["trades"], 1)
        self.assertEqual(filters["trend_and_absorption_proxy"]["all"]["trades"], 1)
        self.assertEqual(filters["no_positive_entry_gap"]["all"]["trades"], 1)
        self.assertIn("Exploratory", report["warning"])

if __name__=="__main__": unittest.main()
