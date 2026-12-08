from datetime import datetime, timezone

import pandas as pd

from intraday_odr import _odr_signal_start


def test_odr_signal_start_parses_iso_timestamp_string():
    result = _odr_signal_start("2026-12-08T14:10:00-05:00")
    assert result == pd.Timestamp("2026-12-08T19:11:00Z")


def test_odr_signal_start_accepts_aware_datetime():
    signal_at = datetime(2026, 12, 8, 19, 10, tzinfo=timezone.utc)
    assert _odr_signal_start(signal_at) == pd.Timestamp("2026-12-08T19:11:00Z")


def test_odr_signal_start_rejects_naive_datetime():
    try:
        _odr_signal_start(datetime(2026, 12, 8, 19, 10))
    except ValueError:
        return
    raise AssertionError("Naive signal_at timestamps must be rejected")
