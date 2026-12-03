
"""
INTRADAY RUNNER V1.0

Independent scheduler for Intraday Engine V1.7.

- Captures session baseline at 09:25 New York time.
- Retries baseline capture on failure.
- Runs scans every 5 minutes during regular market hours.
- Uses Alpaca market clock to confirm the market is open.
- No order execution.
- Independent from Swing V10.
"""

import logging
import time

from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from intraday_engine import (
    capture_intraday_session_start,
    get_market_clock,
    is_regular_session,
    scan_watchlist,
)


# ==========================================================
# CONFIGURATION
# ==========================================================

NY = ZoneInfo("America/New_York")

BASELINE_RETRIES = 3
BASELINE_RETRY_DELAY = 10

SCHEDULER_TIMEZONE = "America/New_York"


# ==========================================================
# LOGGING
# ==========================================================

logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s | INTRADAY RUNNER | "
        "%(levelname)s | %(message)s"
    ),
)

logger = logging.getLogger("intraday_runner")


# ==========================================================
# BASELINE CAPTURE
# ==========================================================

def capture_daily_baseline():
    """
    Capture the account equity baseline.

    The engine enforces the 09:25-09:30 window
    and stores the baseline in Neon.
    """

    logger.info("Starting session baseline capture")

    for attempt in range(1, BASELINE_RETRIES + 1):

        try:
            result = capture_intraday_session_start()

            if isinstance(result, dict) and result.get("success"):
                logger.info(
                    "Session baseline captured successfully"
                )
                return result

            reason = (
                result.get("reason", "Unknown failure")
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
                "Unexpected baseline capture error"
            )

        if attempt < BASELINE_RETRIES:
            time.sleep(BASELINE_RETRY_DELAY)

    logger.error(
        "Baseline capture failed after all retries. "
        "Risk approval will remain blocked by the engine."
    )

    return {
        "success": False,
        "reason": "All baseline capture attempts failed",
    }


# ==========================================================
# MARKET SCAN
# ==========================================================

def run_intraday_scan():
    """
    Run the Intraday Engine only when the regular
    US market session is confirmed open.
    """

    try:
        now = datetime.now(NY)

        market_clock = get_market_clock()

        if not is_regular_session(
            now=now,
            market_clock=market_clock,
        ):
            logger.info(
                "Market is not in regular session. "
                "Scan skipped."
            )
            return

        logger.info("Starting Intraday market scan")

        report = scan_watchlist(now=now)

        if not isinstance(report, dict):
            logger.error("Invalid scan report returned")
            return

        results = report.get("results", [])

        buy_count = 0
        strong_buy_count = 0
        other_count = 0

        for item in results:
            if not isinstance(item, dict):
                continue

            signal = str(
                item.get("signal", "")
            ).upper()

            if signal == "BUY":
                buy_count += 1

            elif signal == "STRONG BUY":
                strong_buy_count += 1

            else:
                other_count += 1

        logger.info(
            "Scan completed | Symbols: %s | "
            "STRONG BUY: %s | BUY: %s | Other: %s | "
            "Orders submitted: %s",
            report.get("symbols_scanned", 0),
            strong_buy_count,
            buy_count,
            other_count,
            report.get("orders_submitted", 0),
        )

        if report.get("orders_submitted", 0) != 0:
            logger.critical(
                "Unexpected order submission count detected"
            )

    except Exception:
        logger.exception("Intraday scan failed")


# ==========================================================
# SCHEDULER
# ==========================================================

def create_scheduler():

    scheduler = BlockingScheduler(
        timezone=SCHEDULER_TIMEZONE
    )

    # Baseline: weekdays at 09:25 New York time.
    scheduler.add_job(
        capture_daily_baseline,
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour=9,
            minute=25,
            timezone=SCHEDULER_TIMEZONE,
        ),
        id="intraday_session_baseline",
        name="Intraday Session Baseline",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=30,
        replace_existing=True,
    )

    # First scan window: 09:30 through 09:55.
    scheduler.add_job(
        run_intraday_scan,
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour=9,
            minute="30,35,40,45,50,55",
            timezone=SCHEDULER_TIMEZONE,
        ),
        id="intraday_morning_scans",
        name="Intraday Morning Scans",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=60,
        replace_existing=True,
    )

    # Remaining session: 10:00 through 15:55.
    scheduler.add_job(
        run_intraday_scan,
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour="10-15",
            minute="*/5",
            timezone=SCHEDULER_TIMEZONE,
        ),
        id="intraday_regular_scans",
        name="Intraday Regular Scans",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=60,
        replace_existing=True,
    )

    return scheduler


# ==========================================================
# MAIN
# ==========================================================

def main():

    logger.info(
        "Intraday Runner V1.0 starting"
    )

    logger.info(
        "Timezone: %s",
        SCHEDULER_TIMEZONE,
    )

    logger.info(
        "Execution mode: READ_ONLY - NO ORDERS"
    )

    scheduler = create_scheduler()

    try:
        scheduler.start()

    except (KeyboardInterrupt, SystemExit):
        logger.info("Intraday Runner stopping")

        if scheduler.running:
            scheduler.shutdown(wait=False)


if __name__ == "__main__":
    main()
