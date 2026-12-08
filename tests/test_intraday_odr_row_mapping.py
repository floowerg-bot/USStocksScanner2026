from intraday_odr import _previous_odr_status


def test_previous_status_reads_psycopg_dict_row():
    assert _previous_odr_status({"status": "WATCH"}) == "WATCH"


def test_previous_status_reads_tuple_row():
    assert _previous_odr_status(("CONFIRMED",)) == "CONFIRMED"


def test_previous_status_handles_missing_row():
    assert _previous_odr_status(None) is None


def test_previous_status_handles_missing_dict_key():
    assert _previous_odr_status({}) is None
