from intraday_odr import _odr_backtest_record, _previous_odr_status


def test_previous_status_reads_psycopg_dict_row():
    assert _previous_odr_status({"status": "WATCH"}) == "WATCH"


def test_previous_status_reads_tuple_row():
    assert _previous_odr_status(("CONFIRMED",)) == "CONFIRMED"


def test_previous_status_handles_missing_row():
    assert _previous_odr_status(None) is None


def test_previous_status_handles_missing_dict_key():
    assert _previous_odr_status({}) is None


def test_backtest_record_reads_dict_row():
    record = _odr_backtest_record({"status": "DONE", "coverage": {"bars": 10}, "result": {"trades": 2}, "updated_at": "now"})
    assert record == {"status": "DONE", "coverage": {"bars": 10}, "result": {"trades": 2}, "updated_at": "now"}


def test_backtest_record_reads_tuple_row():
    assert _odr_backtest_record(("DONE", {"bars": 10}, {"trades": 2}, "now"))["status"] == "DONE"


def test_backtest_record_handles_missing_row():
    assert _odr_backtest_record(None) is None
