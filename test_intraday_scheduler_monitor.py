from types import SimpleNamespace
from unittest.mock import Mock

from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_ERROR, EVENT_JOB_MISSED

from intraday_scheduler_monitor import (
    SCHEDULER_EVENT_MASK,
    attach_scheduler_observability,
    log_scheduler_event,
    log_scheduler_jobs,
)


def test_scheduler_event_logs_success_error_and_missed():
    logger = Mock()
    scheduled = "2026-12-08T14:56:00Z"

    log_scheduler_event(SimpleNamespace(code=EVENT_JOB_EXECUTED, job_id="opening", scheduled_run_time=scheduled), logger)
    logger.info.assert_called_once()

    logger.reset_mock()
    log_scheduler_event(SimpleNamespace(code=EVENT_JOB_ERROR, job_id="closing", scheduled_run_time=scheduled, exception=RuntimeError("boom")), logger)
    logger.error.assert_called_once()

    logger.reset_mock()
    log_scheduler_event(SimpleNamespace(code=EVENT_JOB_MISSED, job_id="scan", scheduled_run_time=scheduled), logger)
    logger.warning.assert_called_once()


def test_attach_scheduler_observability_registers_all_job_event_types():
    scheduler = Mock()
    attach_scheduler_observability(scheduler, Mock())
    assert scheduler.add_listener.call_args.args[1] == SCHEDULER_EVENT_MASK


def test_log_scheduler_jobs_reports_registered_jobs():
    scheduler = Mock()
    scheduler.get_jobs.return_value = [
        SimpleNamespace(id="opening", next_run_time="2026-12-08T14:56:00Z"),
        SimpleNamespace(id="closing", next_run_time="2026-12-08T21:15:00Z"),
    ]
    logger = Mock()
    assert log_scheduler_jobs(scheduler, logger) == 2
    assert logger.info.call_count == 3
