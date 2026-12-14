import unittest
from datetime import datetime, timedelta, timezone

import pandas as pd

from swing_closeout_monitor import (
    bar_starts_after_recommendation,
    classify_bar,
    completed_regular_session_bars,
    dispatch_pending_deliveries,
    is_five_minute_slot,
    mark_orphaned_deliveries_unknown,
    should_replay_bar,
)


class FakeStore:
    def __init__(self):
        self.outbox = {
            "event-1": {
                "symbol": "AAPL",
                "event_type": "TARGET",
                "payload": {
                    "entry_price": 100,
                    "target_price": 105,
                    "stop_price": 95,
                    "condition_at": "2026-12-14T14:35:00+00:00",
                },
                "state": "PENDING",
            }
        }
        self.deliveries = [{
            "event_key": "event-1",
            "chat_id": "chat-1",
            "state": "PENDING",
            "telegram_message_id": None,
        }]

    def connect(self):
        return FakeConnection(self)


class FakeConnection:
    def __init__(self, store):
        self.store = store

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def cursor(self):
        return FakeCursor(self.store)

    def commit(self):
        pass


class FakeCursor:
    def __init__(self, store):
        self.store = store
        self.row = None
        self.rowcount = -1

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def fetchone(self):
        return self.row

    def execute(self, sql, params=None):
        q = " ".join(sql.lower().split())
        self.row = None
        self.rowcount = 0

        if "with candidate as" in q:
            candidate = next((d for d in self.store.deliveries if d["state"] == "PENDING"), None)
            if candidate:
                candidate["state"] = "SENDING"
                self.row = (candidate["event_key"], candidate["chat_id"])
                self.rowcount = 1
        elif q.startswith("select symbol,event_type,payload from public.swing_alert_outbox"):
            event = self.store.outbox.get(params[0])
            if event:
                self.row = (event["symbol"], event["event_type"], event["payload"])
        elif q.startswith("update public.swing_alert_outbox set state='sending'"):
            event = self.store.outbox.get(params[0])
            if event:
                event["state"] = "SENDING"
                self.rowcount = 1
        elif q.startswith("update public.swing_alert_deliveries set state=%s"):
            state, message_id, _error, _state_again, event_key, chat_id = params
            delivery = next((d for d in self.store.deliveries
                             if d["event_key"] == event_key and d["chat_id"] == chat_id), None)
            if delivery:
                delivery["state"] = state
                delivery["telegram_message_id"] = message_id
                self.rowcount = 1
        elif q.startswith("select count(*),count(*) filter"):
            event_key = params[0]
            rows = [d for d in self.store.deliveries if d["event_key"] == event_key]
            total = len(rows)
            sent = sum(d["state"] == "SENT" for d in rows)
            unknown = sum(d["state"] == "UNKNOWN" for d in rows)
            failed = sum(d["state"] == "FAILED" for d in rows)
            outstanding = sum(d["state"] in {"PENDING", "SENDING"} for d in rows)
            self.row = (total, sent, unknown, failed, outstanding)
        elif q.startswith("update public.swing_alert_outbox set state=%s"):
            state, _state_again, event_key = params
            event = self.store.outbox.get(event_key)
            if event:
                event["state"] = state
                self.rowcount = 1
        elif q.startswith("update public.swing_alert_deliveries") and "where state='sending'" in q:
            for delivery in self.store.deliveries:
                if delivery["state"] == "SENDING":
                    delivery["state"] = "UNKNOWN"
                    self.rowcount += 1
        elif q.startswith("update public.swing_alert_outbox o"):
            for event_key, event in self.store.outbox.items():
                if event["state"] == "SENDING" and any(
                    d["event_key"] == event_key and d["state"] == "UNKNOWN"
                    for d in self.store.deliveries
                ):
                    event["state"] = "UNKNOWN"
                    self.rowcount += 1
        else:
            raise AssertionError(f"Unexpected SQL in fake test database: {q}")


class SwingCloseoutMonitorTests(unittest.TestCase):
    def test_five_minute_scheduler_runs_only_on_five_minute_boundaries(self):
        for minute in range(60):
            now = datetime(2026, 12, 14, 14, minute, tzinfo=timezone.utc)
            self.assertEqual(is_five_minute_slot(now), minute % 5 == 0)

    def test_five_minute_scheduler_rejects_naive_timestamp(self):
        with self.assertRaises(ValueError):
            is_five_minute_slot(datetime(2026, 12, 14, 14, 35))

    def test_replay_window_includes_only_last_processed_bar(self):
        last_processed = datetime(2026, 12, 14, 14, 40, tzinfo=timezone.utc)
        self.assertFalse(should_replay_bar(last_processed - timedelta(minutes=5), last_processed))
        self.assertTrue(should_replay_bar(last_processed, last_processed))
        self.assertTrue(should_replay_bar(last_processed + timedelta(minutes=5), last_processed))
        self.assertTrue(should_replay_bar(last_processed - timedelta(minutes=5), None))
    def test_excludes_forming_bar(self):
        idx = pd.DatetimeIndex([
            pd.Timestamp("2026-12-14 14:30:00", tz="UTC"),
            pd.Timestamp("2026-12-14 14:35:00", tz="UTC"),
        ])
        frame = pd.DataFrame(
            {"High": [101, 102], "Low": [99, 100], "Close": [100, 101]},
            index=idx,
        )
        bars = completed_regular_session_bars(
            frame, datetime(2026, 12, 14, 14, 37, tzinfo=timezone.utc)
        )
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0][0], datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc))

    def test_excludes_premarket_and_after_hours(self):
        idx = pd.DatetimeIndex([
            pd.Timestamp("2026-12-14 14:25:00", tz="UTC"),
            pd.Timestamp("2026-12-14 21:00:00", tz="UTC"),
        ])
        frame = pd.DataFrame(
            {"High": [101, 102], "Low": [99, 100], "Close": [100, 101]},
            index=idx,
        )
        bars = completed_regular_session_bars(
            frame, datetime(2026, 12, 14, 21, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(bars, [])

    def test_skips_bar_that_opened_before_recommendation_creation(self):
        bar_open = datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc)
        created = datetime(2026, 12, 14, 14, 32, tzinfo=timezone.utc)
        self.assertFalse(bar_starts_after_recommendation(bar_open, created))
        self.assertTrue(bar_starts_after_recommendation(
            datetime(2026, 12, 14, 14, 35, tzinfo=timezone.utc), created
        ))

    def test_rejects_naive_bar_timestamp(self):
        frame = pd.DataFrame(
            {"High": [101], "Low": [99], "Close": [100]},
            index=pd.DatetimeIndex(["2026-12-14 14:30:00"]),
        )
        with self.assertRaises(ValueError):
            completed_regular_session_bars(
                frame, datetime(2026, 12, 14, 14, 40, tzinfo=timezone.utc)
            )

    def test_same_bar_touch_is_ambiguous(self):
        self.assertEqual(classify_bar({"High": 106, "Low": 94}, target=105, stop=95), "AMBIGUOUS")

    def test_empty_provider_response_is_recorded_as_data_gap(self):
        from swing_closeout_monitor import scan_active_recommendations

        calls = []

        def empty_provider(symbol, **kwargs):
            calls.append((symbol, kwargs))
            return None

        result = scan_active_recommendations(
            records=[{
                "id": "synthetic-r1", "symbol": "AAPL", "status": "ACTIVE",
                "entry_price": 100, "target_price": 105, "stop_price": 95,
                "created_at": "2026-12-14T14:00:00+00:00",
            }],
            download_history=empty_provider,
            connect=lambda: self.fail("No database transaction should start without bars"),
            now=datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(result["data_gaps"], 1)
        self.assertEqual(result["errors"], 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "AAPL")
        self.assertEqual(calls[0][1], {
            "period": "5d", "interval": "5m", "auto_adjust": True,
        })

    def test_target_and_stop_are_distinct(self):
        self.assertEqual(classify_bar({"High": 106, "Low": 99}, 105, 95), "TARGET")
        self.assertEqual(classify_bar({"High": 101, "Low": 94}, 105, 95), "STOP")
        self.assertIsNone(classify_bar({"High": 103, "Low": 97}, 105, 95))

    def test_confirmed_telegram_acceptance_is_sent_once(self):
        store = FakeStore()
        sends = []

        def send(chat_id, message):
            sends.append((chat_id, message))
            return {"ok": True, "result": {"message_id": 77}}

        first = dispatch_pending_deliveries(
            connect=store.connect, send_message=send, limit=5
        )
        second = dispatch_pending_deliveries(
            connect=store.connect, send_message=send, limit=5
        )

        self.assertEqual(first["sent"], 1)
        self.assertEqual(second["claimed"], 0)
        self.assertEqual(len(sends), 1)
        self.assertEqual(store.deliveries[0]["state"], "SENT")
        self.assertEqual(store.deliveries[0]["telegram_message_id"], "77")
        self.assertEqual(store.outbox["event-1"]["state"], "SENT")

    def test_ambiguous_telegram_result_is_quarantined_not_retried(self):
        store = FakeStore()
        sends = []

        def send(chat_id, message):
            sends.append(chat_id)
            return {"ok": True, "result": {}}

        first = dispatch_pending_deliveries(
            connect=store.connect, send_message=send, limit=5
        )
        second = dispatch_pending_deliveries(
            connect=store.connect, send_message=send, limit=5
        )

        self.assertEqual(first["unknown"], 1)
        self.assertEqual(second["claimed"], 0)
        self.assertEqual(sends, ["chat-1"])
        self.assertEqual(store.deliveries[0]["state"], "UNKNOWN")
        self.assertEqual(store.outbox["event-1"]["state"], "UNKNOWN")

    def test_restart_quarantines_inflight_delivery(self):
        store = FakeStore()
        store.deliveries[0]["state"] = "SENDING"
        store.outbox["event-1"]["state"] = "SENDING"

        changed = mark_orphaned_deliveries_unknown(store.connect)

        self.assertEqual(changed, 1)
        self.assertEqual(store.deliveries[0]["state"], "UNKNOWN")
        self.assertEqual(store.outbox["event-1"]["state"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
