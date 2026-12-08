import json
from datetime import datetime, timezone

import intraday_report_archive as archive
import intraday_reports as reports
from intraday_alert_controls import is_alert_ready, should_emit_alert


def test_opening_report_forwards_secure_qr_url(monkeypatch):
    captured = {}
    monkeypatch.setattr(reports, "_render", lambda *args, **kwargs: captured.update(kwargs) or "image")
    result = reports.create_opening_report_image("2026-12-07", [], qr_url="https://example.test/open")
    assert result == "image"
    assert captured["qr_url"] == "https://example.test/open"


def test_closing_report_forwards_secure_qr_url(monkeypatch):
    captured = {}
    monkeypatch.setattr(reports, "_render", lambda *args, **kwargs: captured.update(kwargs) or "image")
    result = reports.create_closing_report_image("2026-12-07", [], qr_url="https://example.test/close")
    assert result == "image"
    assert captured["qr_url"] == "https://example.test/close"


def test_report_renderers_still_support_png_without_explicit_qr_url():
    opening = reports.create_opening_report_image("2026-12-07", [])
    closing = reports.create_closing_report_image("2026-12-07", [])
    assert opening.getvalue().startswith(b"\x89PNG\r\n\x1a\n")
    assert closing.getvalue().startswith(b"\x89PNG\r\n\x1a\n")


def test_alert_readiness_requires_all_execution_and_data_gates():
    item = {
        "symbol": "MSFT",
        "signal": "BUY",
        "direction": "BUY",
        "entry_ready": True,
        "execution_ready": True,
        "risk_check": {"approved": True},
        "trade_levels": {"valid": True, "entry": 100, "target": 105, "stop_loss": 98},
        "data_quality": {"1m": {"valid": True}, "5m": {"valid": True}},
    }
    assert is_alert_ready(item)
    item["execution_ready"] = False
    assert not is_alert_ready(item)


def test_alert_transition_suppresses_repeat_and_allows_one_upgrade():
    now = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
    previous = {"signal": "BUY", "is_active": True, "last_alert_at": now}
    assert not should_emit_alert(previous, "BUY", now)
    assert should_emit_alert(previous, "STRONG BUY", now)
    assert not should_emit_alert(
        {"signal": "STRONG BUY", "is_active": True, "last_alert_at": now},
        "STRONG BUY",
        now,
    )


def test_alert_rearms_only_after_inactive_cooldown():
    now = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
    previous = {"signal": "BUY", "is_active": False, "last_alert_at": now}
    from datetime import timedelta
    assert not should_emit_alert(previous, "BUY", now + timedelta(minutes=14))
    assert should_emit_alert(previous, "BUY", now + timedelta(minutes=15))


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.row = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params):
        if "INSERT INTO intraday_report_archive" in sql:
            scope, report_id, report_type, session_date, token_hash, image_png, payload = params
            self.db[report_id] = {
                "account_scope": scope,
                "report_id": report_id,
                "report_type": report_type,
                "session_date": session_date,
                "access_token_hash": token_hash,
                "image_png": image_png,
                "report_data": json.loads(payload),
                "created_at": datetime.now(timezone.utc),
            }
        elif "FROM intraday_report_archive" in sql:
            self.row = self.db.get(params[1])

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self):
        return FakeCursor(self.db)


def test_report_archive_round_trip_and_rejects_invalid_token(monkeypatch):
    db = {}
    monkeypatch.setattr(archive.state, "_connect", lambda: FakeConnection(db))
    monkeypatch.setattr(archive.state, "_account_scope", lambda: "unit-test")
    token = "a" * 48
    archive.save_report_archive(
        report_id="IN-20261207-OPEN",
        report_type="opening",
        session_date="2026-12-07",
        access_token=token,
        image_png=b"fake-png",
        report_data={"session_date": "2026-12-07", "recommendations": []},
    )
    record = archive.get_report_archive("IN-20261207-OPEN", token)
    assert record["image_png"] == b"fake-png"
    assert record["report_data"]["session_date"] == "2026-12-07"
    assert archive.get_report_archive("IN-20261207-OPEN", "wrong-token") is None
