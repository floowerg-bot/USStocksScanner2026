
"""
INTRADAY RUNNER V1.0

Scheduled read-only Intraday execution.
- Captures the daily session baseline five minutes before the official market open.
- Runs scans every 5 minutes during the configured session.
- No order execution.
"""

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

from intraday_engine import (
    capture_intraday_session_start,
    get_market_clock,
    is_regular_session,
    scan_watchlist,
    get_market_session,
)


NY = ZoneInfo("America/New_York")

BASELINE_RETRIES = 3
BASELINE_RETRY_DELAY = 10

logger = logging.getLogger("intraday_runner")


def capture_daily_baseline():
    """Capture and verify the session baseline."""

    for attempt in range(1, BASELINE_RETRIES + 1):
        try:
            now = datetime.now(NY)

            result = capture_intraday_session_start(now=now)

            # The engine returns baseline_valid on successful
            # persistence. An existing valid baseline is also valid.
            baseline_ok = (
                isinstance(result, dict)
                and (
                    result.get("baseline_valid") is True
                    or (
                        result.get("success") is True
                        and "baseline_valid" not in result
                    )
                )
            )

            if baseline_ok:
                logger.info(
                    "Session baseline is valid | Created: %s | Date: %s",
                    result.get("created", "unknown"),
                    result.get("session_date", "unknown"),
                )

                return {
                    "success": True,
                    **result,
                }

            reason = (
                result.get("reason", "Baseline is not valid")
                if isinstance(result, dict)
                else str(result)
            )

            logger.warning(
                "Baseline attempt %s/%s failed: %s",
                attempt,
                BASELINE_RETRIES,
                reason,
            )

        except Exception:
            logger.exception(
                "Baseline attempt %s/%s raised an exception",
                attempt,
                BASELINE_RETRIES,
            )

        if attempt < BASELINE_RETRIES:
            time.sleep(BASELINE_RETRY_DELAY)

    logger.error(
        "Daily baseline capture failed after %s attempts. "
        "Risk approval remains unavailable.",
        BASELINE_RETRIES,
    )

    return {
        "success": False,
        "reason": "Baseline capture failed",
    }


def run_intraday_scan():
    """Run one read-only intraday scan."""

    try:
        now = datetime.now(NY)
        market_clock = get_market_clock()

        if not is_regular_session(now, market_clock):
            logger.info("Market is not in a valid regular session.")
            return

        report = scan_watchlist(now=now)

        if not isinstance(report, dict):
            logger.error("Invalid scan report returned by engine.")
            return

        results = report.get("results", [])

        buy_count = 0
        strong_buy_count = 0
        other_count = 0

        for item in results:
            signal = item.get("signal")

            if signal == "STRONG BUY":
                strong_buy_count += 1
            elif signal == "BUY":
                buy_count += 1
            else:
                other_count += 1

        logger.info(
            "Intraday scan completed | Scanned: %s | "
            "BUY: %s | STRONG BUY: %s | Other: %s | "
            "Orders submitted: %s | Mode: %s",
            report.get("symbols_scanned", len(results)),
            buy_count,
            strong_buy_count,
            other_count,
            report.get("orders_submitted", 0),
            report.get("execution_mode", "READ_ONLY"),
        )

    except Exception:
        logger.exception("Intraday scan failed.")


_RUNNER_COMPLETED_TASKS = set()


def dispatch_runner_session_tasks():
    """Run standalone runner tasks against official calendar boundaries."""
    now = datetime.now(NY)
    try:
        session = get_market_session(now.date())
    except Exception:
        logger.exception("Unable to load Alpaca calendar; runner skipped safely.")
        return
    if not session:
        return

    opened = session["open"]
    closed = session["close"]
    elapsed = (now - opened).total_seconds()
    date_key = now.date().isoformat()

    if -300 <= elapsed < 0:
        key = (date_key, "baseline")
        if key not in _RUNNER_COMPLETED_TASKS:
            result = capture_daily_baseline()
            if result.get("success"):
                _RUNNER_COMPLETED_TASKS.add(key)
        return

    if 0 <= elapsed and now < closed:
        minute = int(elapsed // 60)
        key = (date_key, f"scan-{minute}")
        if minute % 5 == 0 and key not in _RUNNER_COMPLETED_TASKS:
            run_intraday_scan()
            _RUNNER_COMPLETED_TASKS.add(key)


def create_scheduler():
    """Create a calendar-driven New York market scheduler."""
    scheduler = BlockingScheduler(timezone=NY)
    scheduler.add_job(
        dispatch_runner_session_tasks,
        trigger=IntervalTrigger(minutes=1, timezone=NY),
        id="dynamic_market_session_dispatcher",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=60,
    )
    return scheduler


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    scheduler = create_scheduler()

    logger.info("Intraday Runner V1.0 starting in READ_ONLY mode.")

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Intraday Runner shutting down.")
        scheduler.shutdown(wait=False)


if __name__ == "__main__":
    main()
