
"""
INTRADAY APP V1.4

Professional Telegram presentation:
Dashboard + Stock Cards.

Preserves:
- Existing scan engine
- Neon state and risk controls
- Scheduler and session baseline
- Protected manual endpoint
- READ_ONLY execution mode
- No trading orders are submitted

Adds:
- Independent Intraday recommendation persistence
- BUY and STRONG BUY only
- Recommendation storage failures do not block Telegram reports
- Protected Telegram connection test endpoint using INTRADAY_SHARED_SECRET
- Correct trade-level display

SCHEDULER:
- Session baseline: 09:25 New York time
- Market scans: every 5 minutes from 09:30 to 16:00
- Weekdays only
- No overlapping scans
- Missed jobs are not accumulated
"""

import os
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
from intraday_recommendations import (
    initialize_intraday_recommendations,
    save_intraday_recommendations,
)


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

scheduler = None
scheduler_lock = threading.Lock()


# ==========================================================
# FORMATTING HELPERS
# ==========================================================

def display_value(value, unavailable="N/A"):
    if value is None:
        return unavailable

    if isinstance(value, float):
        return f"{value:,.2f}"

    return str(value)


def display_price(value):
    if value is None:
        return "N/A"

    try:
        return f"${float(value):,.2f}"
    except (TypeError, ValueError):
        return "N/A"


def display_ratio(value):
    if value is None:
        return "N/A"

    try:
        return f"{float(value):.2f}x"
    except (TypeError, ValueError):
        return "N/A"


def signal_label(signal):
    labels = {
        "STRONG BUY": "🟢 STRONG BUY",
        "STRONG_BUY": "🟢 STRONG BUY",
        "BUY": "🟢 BUY",
        "WAIT": "🟡 WAIT",
        "AVOID": "🔴 AVOID",
        "SELL": "🔴 SELL",
    }

    normalized = str(signal or "UNKNOWN").upper()
    return labels.get(normalized, f"⚪ {normalized}")


def execution_label(item):
    ready = item.get(
        "execution_ready",
        item.get("execution_candidate", False),
    )

    if ready is True:
        return "🟢 READY"

    return "⏸ NOT READY"


def data_quality_summary(item):
    quality = item.get("data_quality")

    if not isinstance(quality, dict) or not quality:
        return "Data quality: N/A"

    invalid = []

    for timeframe, details in quality.items():
        if not isinstance(details, dict):
            continue

        if details.get("valid") is False:
            message = details.get("message", "Invalid data")
            invalid.append(f"{timeframe}: {message}")

    if invalid:
        return "⚠️ " + " | ".join(invalid)

    return "🟢 Data quality: FRESH"


def format_stock_card(item):
    symbol = item.get("symbol", "UNKNOWN")
    signal = item.get("signal", "UNKNOWN")

    # Trade levels are stored by the engine under trade_levels.
    levels = item.get("trade_levels")

    if not isinstance(levels, dict):
        levels = {}

    entry = item.get("entry_price")
    if entry is None:
        entry = levels.get("entry")

    target = item.get("target_price")
    if target is None:
        target = levels.get("target")

    stop = item.get("stop_price")
    if stop is None:
        stop = levels.get("stop_loss")

    lines = [
        "━━━━━━━━━━━━━━━━",
        f"📌 {symbol}",
        f"Signal: {signal_label(signal)}",
        f"Direction: {display_value(item.get('direction'))}",
        f"Score: {display_value(item.get('score'))}/100",
        "",
        f"💵 Current Price: {display_price(item.get('price'))}",
        f"🎯 Entry: {display_price(entry)}",
        f"🏁 Target: {display_price(target)}",
        f"🛑 Stop Loss: {display_price(stop)}",
        "",
        f"📊 VWAP: {display_price(item.get('vwap'))}",
        f"RSI: {display_value(item.get('rsi'))}",
        f"ATR: {display_value(item.get('atr'))}",
        f"Volume: {display_ratio(item.get('volume_ratio'))}",
        f"15m Trend: {display_value(item.get('trend_15m'))}",
        f"Trend Aligned: {display_value(item.get('trend_aligned'))}",
        "",
        f"Execution: {execution_label(item)}",
        f"Entry Ready: {display_value(item.get('entry_ready'))}",
        f"Status: {display_value(item.get('status'))}",
        data_quality_summary(item),
    ]

    reason = item.get("reason")

    if reason:
        lines.append(f"Reason: {reason}")

    return "\n".join(lines)


# ==========================================================
# TELEGRAM REPORT
# ==========================================================

def format_intraday_report(result, source="automatic"):

    if not isinstance(result, dict):
        return "INTRADAY SCAN\nUnable to format scan result."

    results = result.get("results", [])

    if not isinstance(results, list):
        results = []

    total = len(results)

    strong_buy = 0
    buy = 0
    wait = 0
    avoid = 0

    for item in results:
        if not isinstance(item, dict):
            continue

        signal = str(item.get("signal", "")).upper()

        if signal in ("STRONG BUY", "STRONG_BUY"):
            strong_buy += 1
        elif signal == "BUY":
            buy += 1
        elif signal == "WAIT":
            wait += 1
        elif signal in ("AVOID", "SELL"):
            avoid += 1

    opportunities = [
        item for item in results
        if isinstance(item, dict)
        and str(item.get("signal", "")).upper()
        in ("STRONG BUY", "STRONG_BUY", "BUY")
    ]

    opportunities.sort(
        key=lambda item: (
            0 if str(item.get("signal", "")).upper()
            in ("STRONG BUY", "STRONG_BUY") else 1,
            -(item.get("score") or 0),
        )
    )

    timestamp = result.get("timestamp", "N/A")

    lines = [
        "📊 INTRADAY INTELLIGENCE",
        "━━━━━━━━━━━━━━━━",
        f"🕒 Time: {timestamp}",
        f"📡 Source: {source.upper()}",
        f"📈 Market: {'OPEN' if result.get('market_open') else 'CLOSED'}",
        f"📊 Data Feed: {result.get('data_feed', 'N/A')}",
        "",
        "01 — MARKET DASHBOARD",
        "━━━━━━━━━━━━━━━━",
        f"💰 Account Equity: {display_price(result.get('current_account_equity'))}",
        f"💵 Buying Power: {display_price(result.get('buying_power'))}",
        f"📌 Stocks Scanned: {result.get('symbols_scanned', total)}",
        f"📂 Open Positions: {result.get('open_positions', 0)}",
        "",
        "SIGNAL DISTRIBUTION",
        f"🟢 STRONG BUY: {strong_buy}",
        f"🟢 BUY: {buy}",
        f"🟡 WAIT: {wait}",
        f"🔴 AVOID / SELL: {avoid}",
        "",
        "02 — TOP OPPORTUNITIES",
        "━━━━━━━━━━━━━━━━",
    ]

    if opportunities:
        for item in opportunities[:5]:
            lines.append(format_stock_card(item))
    else:
        lines.append("No qualified BUY opportunities in this scan.")

    lines.extend([
        "",
        "03 — RISK CONTROL",
        "━━━━━━━━━━━━━━━━",
        f"Session Equity: {display_price(result.get('session_start_equity'))}",
        f"Daily P/L: {display_price(result.get('daily_pnl'))}",
        f"Risk Inputs Available: {display_value(result.get('risk_inputs_available'))}",
    ])

    guard = result.get("daily_loss_guard", {})

    if isinstance(guard, dict):
        blocked = guard.get("blocked")

        if blocked is True:
            lines.append("🛑 Daily Loss Guard: BLOCKED")
        elif blocked is False:
            lines.append("🟢 Daily Loss Guard: CLEAR")
        else:
            lines.append("Daily Loss Guard: N/A")

        if guard.get("reason"):
            lines.append(f"Reason: {guard.get('reason')}")

    lines.extend([
        "",
        "04 — SYSTEM STATUS",
        "━━━━━━━━━━━━━━━━",
        f"🗄 Neon State: {'AVAILABLE' if result.get('state_available') else 'UNAVAILABLE'}",
        f"📡 Data Feed: {result.get('data_feed', 'N/A')}",
        f"🔒 Execution Mode: {result.get('execution_mode', 'READ_ONLY')}",
        f"🚫 Orders Submitted: {result.get('orders_submitted', 0)}",
    ])

    if result.get("state_message"):
        lines.append(f"State: {result.get('state_message')}")

    lines.extend([
        "",
        "⚠️ Analytical signals only.",
        "No trading orders are submitted.",
    ])

    return "\n".join(lines)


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
# INTRADAY RECOMMENDATION STORAGE
# ==========================================================

def persist_intraday_recommendations(scan_result):
    """
    Persist eligible BUY and STRONG BUY recommendations.

    Storage errors are isolated and must never prevent
    the scan report from being sent to Telegram.
    """

    if not isinstance(scan_result, dict):
        return {
            "success": False,
            "reason": "Invalid scan result container",
        }

    results = scan_result.get("results")

    if not isinstance(results, list):
        return {
            "success": False,
            "reason": "Scan results are not a list",
        }

    try:
        storage_result = save_intraday_recommendations(
            results,
            scan_timestamp=scan_result.get("timestamp"),
        )

        if not isinstance(storage_result, dict):
            raise ValueError(
                "Invalid recommendation storage response"
            )

        logger.info(
            "Intraday recommendation storage: %s",
            storage_result,
        )

        return storage_result

    except Exception as exc:
        logger.exception(
            "Intraday recommendation persistence failed. "
            "Continuing without blocking Telegram."
        )

        return {
            "success": False,
            "reason": str(exc),
        }


# ==========================================================
# SCAN
# ==========================================================

def run_intraday_scan(source="automatic"):

    if not scan_lock.acquire(blocking=False):
        logger.warning(
            "Scan skipped because another scan is already running."
        )

        return {
            "success": False,
            "reason": "A scan is already running.",
        }

    try:
        logger.info("Starting Intraday scan: %s", source)

        result = scan_watchlist()

        recommendation_storage = (
            persist_intraday_recommendations(result)
        )

        message = format_intraday_report(
            result,
            source=source,
        )

        telegram_sent = send_telegram_message(message)

        return {
            "success": True,
            "telegram_sent": telegram_sent,
            "recommendation_storage": recommendation_storage,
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
# PROTECTED TELEGRAM CONNECTION TEST
# ==========================================================

@app.route("/telegram/test", methods=["POST"])
def telegram_test():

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

    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return jsonify({
            "success": False,
            "error": "Telegram credentials are not configured.",
        }), 503

    sent = send_telegram_message(
        "✅ Intraday Intelligence Telegram connection test\n"
        "Render can send messages to this Telegram chat."
    )

    if not sent:
        return jsonify({
            "success": False,
            "error": "Telegram message could not be sent. Check Render logs.",
        }), 502

    logger.info("Telegram connection test sent successfully.")

    return jsonify({
        "success": True,
        "message": "Telegram test message sent.",
    }), 200


# ==========================================================
# HEALTH CHECK
# ==========================================================

@app.route("/health", methods=["GET"])
def health():

    return jsonify({
        "service": "Intraday",
        "version": "1.4",
        "status": "running",
        "execution_mode": "READ_ONLY",
        "orders_submitted": 0,
        "scheduler_enabled": ENABLE_SCHEDULER,
        "scheduler_running": (
            scheduler is not None and scheduler.running
        ),
        "market_timezone": "America/New_York",
        "scan_schedule": "Weekdays, every 5 minutes, 09:30-16:00",
    })


# ==========================================================
# SCHEDULER
# ==========================================================

def start_scheduler():

    global scheduler

    with scheduler_lock:

        if scheduler is not None and scheduler.running:
            logger.info("Intraday scheduler is already running.")
            return

        new_scheduler = BackgroundScheduler(
            timezone=NEW_YORK,
            job_defaults={
                "coalesce": True,
                "max_instances": 1,
                "misfire_grace_time": 120,
            },
        )

        # --------------------------------------------------
        # SESSION BASELINE: 09:25 NEW YORK TIME
        # --------------------------------------------------

        new_scheduler.add_job(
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
            coalesce=True,
            misfire_grace_time=120,
        )

        # --------------------------------------------------
        # OPENING SCANS: 09:30 TO 09:55
        # --------------------------------------------------

        new_scheduler.add_job(
            run_intraday_scan,
            CronTrigger(
                day_of_week="mon-fri",
                hour=9,
                minute="30-55/5",
                timezone=NEW_YORK,
            ),
            kwargs={"source": "automatic"},
            id="intraday_opening_scan",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=120,
        )

        # --------------------------------------------------
        # REGULAR SCANS: 10:00 TO 15:55
        # --------------------------------------------------

        new_scheduler.add_job(
            run_intraday_scan,
            CronTrigger(
                day_of_week="mon-fri",
                hour="10-15",
                minute="*/5",
                timezone=NEW_YORK,
            ),
            kwargs={"source": "automatic"},
            id="intraday_regular_scan",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=120,
        )

        # --------------------------------------------------
        # FINAL SCAN: 16:00
        # --------------------------------------------------

        new_scheduler.add_job(
            run_intraday_scan,
            CronTrigger(
                day_of_week="mon-fri",
                hour=16,
                minute=0,
                timezone=NEW_YORK,
            ),
            kwargs={"source": "automatic"},
            id="intraday_final_scan",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=120,
        )

        try:
            new_scheduler.start()
            scheduler = new_scheduler

            logger.info(
                "Intraday scheduler started: "
                "weekdays, every 5 minutes, 09:30-16:00 New York time."
            )

        except Exception:
            logger.exception("Failed to start Intraday scheduler.")
            raise


# ==========================================================
# STARTUP
# ==========================================================

try:
    state_result = initialize_intraday_state()
    logger.info("Intraday state initialization: %s", state_result)

except Exception:
    logger.exception("Intraday state initialization failed.")


try:
    recommendations_result = initialize_intraday_recommendations()
    logger.info(
        "Intraday recommendations initialization: %s",
        recommendations_result,
    )

except Exception:
    logger.exception(
        "Intraday recommendations initialization failed. "
        "Scanning can continue, but recommendation storage is unavailable."
    )


if ENABLE_SCHEDULER:
    start_scheduler()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "10000")),
    )
