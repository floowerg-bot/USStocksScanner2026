"""
INTRADAY APP V1.0

Independent Flask service for Intraday V1.5.
- Manual scan through a protected internal endpoint.
- Automatic scans every 5 minutes during regular US market hours.
- Captures session baseline at 09:25 New York time.
- Sends scan results to the existing Telegram chat.
- No trading orders are submitted.
"""

import os
import json
import logging
import threading
import hmac

import requests
from flask import Flask, jsonify, request
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from zoneinfo import ZoneInfo

from intraday_engine import (
    scan_watchlist,
    capture_intraday_session_start,
)
from intraday_state import initialize_intraday_state


# ==========================================================
# CONFIGURATION
# ==========================================================

app = Flask(__name__)

NEW_YORK = ZoneInfo("America/New_York")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
INTRADAY_SHARED_SECRET = os.getenv("INTRADAY_SHARED_SECRET", "")

ENABLE_SCHEDULER = (
    os.getenv("ENABLE_INTRADAY_SCHEDULER", "true").lower() == "true"
)

TELEGRAM_API = (
    f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("intraday")

scan_lock = threading.Lock()


# ==========================================================
# TELEGRAM
# ==========================================================

def send_telegram_message(message):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        logger.error("Telegram credentials are missing.")
        return False

    try:
        response = requests.post(
            TELEGRAM_API,
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message[:4000],
            },
            timeout=15,
        )

        response.raise_for_status()
        result = response.json()

        return result.get("ok", False)

    except Exception:
        logger.exception("Telegram message failed.")
        return False


# ==========================================================
# SCAN
# ==========================================================

def run_intraday_scan(source="automatic"):
    if not scan_lock.acquire(blocking=False):
        return {
            "success": False,
            "reason": "A scan is already running.",
        }

    try:
        logger.info("Starting Intraday scan: %s", source)

        result = scan_watchlist()

        message = (
            "INTRADAY SCAN\n"
            f"Source: {source}\n\n"
            + json.dumps(
                result,
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        )

        telegram_sent = send_telegram_message(message)

        return {
            "success": True,
            "telegram_sent": telegram_sent,
            "result": result,
        }

    except Exception as exc:
        logger.exception("Intraday scan failed.")

        return {
            "success": False,
            "reason": str(exc),
        }

    finally:
        scan_lock.release()


# ==========================================================
# SESSION BASELINE
# ==========================================================

def capture_session_baseline():
    try:
        result = capture_intraday_session_start()
        logger.info("Session baseline result: %s", result)

        return result

    except Exception:
        logger.exception("Session baseline capture failed.")
        return None


# ==========================================================
# PROTECTED MANUAL SCAN ENDPOINT
# ==========================================================

@app.route("/intraday/scan", methods=["POST"])
def manual_scan():

    if not INTRADAY_SHARED_SECRET:
        return jsonify({
            "success": False,
            "error": "Server secret is not configured.",
        }), 503

    supplied_secret = request.headers.get(
        "X-Intraday-Secret", ""
    )

    if not hmac.compare_digest(
        supplied_secret,
        INTRADAY_SHARED_SECRET,
    ):
        return jsonify({
            "success": False,
            "error": "Unauthorized.",
        }), 401

    result = run_intraday_scan(source="manual")

    status_code = 200 if result.get("success") else 409

    return jsonify(result), status_code


# ==========================================================
# HEALTH CHECK
# ==========================================================

@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "service": "Intraday",
        "version": "1.0",
        "status": "running",
        "execution_mode": "READ_ONLY",
        "orders_submitted": 0,
    })


# ==========================================================
# SCHEDULER
# ==========================================================

def start_scheduler():

    scheduler = BackgroundScheduler(
        timezone=NEW_YORK
    )

    # Capture baseline at 09:25 New York time.
    scheduler.add_job(
        capture_session_baseline,
        CronTrigger(
            day_of_week="mon-fri",
            hour=9,
            minute=25,
            timezone=NEW_YORK,
        ),
        id="intraday_session_baseline",
        replace_existing=True,
        max_instances=1,
    )

    # Market scans: 09:45 through 09:55.
    scheduler.add_job(
        run_intraday_scan,
        CronTrigger(
            day_of_week="mon-fri",
            hour=9,
            minute="45-55/5",
            timezone=NEW_YORK,
        ),
        kwargs={"source": "automatic"},
        id="intraday_opening_scan",
        replace_existing=True,
        max_instances=1,
    )

    # Market scans: 10:00 through 14:55.
    scheduler.add_job(
        run_intraday_scan,
        CronTrigger(
            day_of_week="mon-fri",
            hour="10-14",
            minute="*/5",
            timezone=NEW_YORK,
        ),
        kwargs={"source": "automatic"},
        id="intraday_regular_scan",
        replace_existing=True,
        max_instances=1,
    )

    # Market scans: 15:00 through 15:50.
    scheduler.add_job(
        run_intraday_scan,
        CronTrigger(
            day_of_week="mon-fri",
            hour=15,
            minute="0-50/5",
            timezone=NEW_YORK,
        ),
        kwargs={"source": "automatic"},
        id="intraday_closing_scan",
        replace_existing=True,
        max_instances=1,
    )

    scheduler.start()

    logger.info("Intraday scheduler started.")


# ==========================================================
# STARTUP
# ==========================================================

try:
    state_result = initialize_intraday_state()
    logger.info("Intraday state initialization: %s", state_result)

except Exception:
    logger.exception("Intraday state initialization failed.")

if ENABLE_SCHEDULER:
    start_scheduler()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "10000")),
    )

