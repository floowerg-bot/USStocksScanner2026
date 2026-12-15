"""
Gunicorn process model for the Intraday production service.

Start APScheduler from post_worker_init, after the worker has forked and
loaded the WSGI application. This keeps the scheduler, startup migration
flag, Telegram handlers, and health endpoint in the same process even if
an upstream setting enables app preloading.
"""

preload_app = False
workers = 1


def post_worker_init(worker):
    import intraday_app

    if intraday_app.ENABLE_SCHEDULER:
        intraday_app.start_scheduler()
    else:
        intraday_app.schedule_startup_rollout()
