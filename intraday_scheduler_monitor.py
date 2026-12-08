"""Small APScheduler event logger used to verify production job execution."""
from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_ERROR, EVENT_JOB_MISSED


SCHEDULER_EVENT_MASK = EVENT_JOB_EXECUTED | EVENT_JOB_ERROR | EVENT_JOB_MISSED


def log_scheduler_event(event, logger):
    job_id = getattr(event, "job_id", "unknown")
    scheduled = getattr(event, "scheduled_run_time", None)
    if getattr(event, "code", None) == EVENT_JOB_MISSED:
        logger.warning(
            "Intraday scheduler job missed: job_id=%s scheduled_run_time=%s",
            job_id,
            scheduled,
        )
        return

    exception = getattr(event, "exception", None)
    if getattr(event, "code", None) == EVENT_JOB_ERROR:
        logger.error(
            "Intraday scheduler job failed: job_id=%s scheduled_run_time=%s exception=%r",
            job_id,
            scheduled,
            exception,
        )
        return

    if getattr(event, "code", None) == EVENT_JOB_EXECUTED:
        logger.info(
            "Intraday scheduler job executed: job_id=%s scheduled_run_time=%s",
            job_id,
            scheduled,
        )


def attach_scheduler_observability(scheduler, logger):
    """Attach a listener for successful, failed, and missed scheduled jobs."""
    scheduler.add_listener(
        lambda event: log_scheduler_event(event, logger),
        SCHEDULER_EVENT_MASK,
    )


def log_scheduler_jobs(scheduler, logger):
    """Log registered jobs and their next scheduled execution after startup."""
    jobs = scheduler.get_jobs()
    logger.info("Intraday scheduler registered jobs: count=%s", len(jobs))
    for job in jobs:
        logger.info(
            "Intraday scheduler job registered: job_id=%s next_run_time=%s",
            job.id,
            job.next_run_time,
        )
    return len(jobs)
