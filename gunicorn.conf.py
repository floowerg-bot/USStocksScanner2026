"""
Gunicorn process model for the Intraday production service.

The application starts APScheduler during module initialization. Keep app
loading in the worker process (after fork) so the scheduler, startup migration
flag, Telegram handlers, and health endpoint share one process state.
A preloaded app would start the scheduler in the master and leave the worker
with a stale copy of EVENT_MIGRATION_READY.
"""

preload_app = False
workers = 1
