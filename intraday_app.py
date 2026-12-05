
"""
INTRADAY APP V1.5

Telegram interactive menu + existing Intraday dashboard.

Preserves:
- Existing scan engine
- Neon state and risk controls
- Scheduler and session baseline
- Protected manual scan endpoint
- READ_ONLY execution mode
- No trading orders are submitted

Adds:
- Protected Telegram webhook
- Persistent bilingual Telegram main menu
- Safe menu routing (no manual scan triggered by menu)
- Existing BUY / STRONG BUY recommendation persistence
- Telegram connection test endpoint

SCHEDULER:
- Session baseline: 09:25 New York time
- Market scans: every 5 minutes from 09:30 to 16:00
- Weekdays only
- No overlapping scans
- Missed jobs are not accumulated
"""

import os
import json
import logging
import math
import threading
import uuid
import hmac
import io
from datetime import datetime, timedelta
from PIL import Image, ImageDraw, ImageFont
import requests
from flask import Flask, jsonify, request
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from zoneinfo import ZoneInfo

from intraday_engine import (
    scan_watchlist,
    capture_intraday_session_start,
    get_stock_bars,
    remove_unclosed_candle,
    DEFAULT_SYMBOLS,
)
from intraday_odr import (
    initialize_odr_storage,
    scan_odr_market,
    format_odr_alert,
    monitor_odr_outcomes,
    get_odr_observations,
    run_odr_six_month_backtest,
    save_odr_backtest_symbol,
)
from intraday_state import initialize_intraday_state
from intraday_recommendations import (
    initialize_intraday_recommendations,
    save_intraday_recommendations,
    get_intraday_recommendations,
    get_intraday_recommendation_summary,
    get_intraday_recommendation_rolling_summary,
    get_intraday_recommendations,
    update_intraday_recommendation_outcomes,
    backfill_missing_intraday_outcome_metrics,
)


# ==========================================================
# CONFIGURATION
# ==========================================================

app = Flask(__name__)

NEW_YORK = ZoneInfo("America/New_York")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
# The configured Telegram chat is the owner by default; this can be overridden.
TELEGRAM_OWNER_ID = os.getenv("TELEGRAM_OWNER_ID", TELEGRAM_CHAT_ID).strip()
TELEGRAM_WEBHOOK_SECRET = os.getenv(
    "TELEGRAM_WEBHOOK_SECRET", ""
)
INTRADAY_SHARED_SECRET = os.getenv(
    "INTRADAY_SHARED_SECRET", ""
)
# Separate credential for GET-only external analysis access. Never reuse the
# shared secret that can authorize scans, backtests, or Telegram test actions.
INTRADAY_READ_API_SECRET = os.getenv(
    "INTRADAY_READ_API_SECRET", ""
)

ENABLE_SCHEDULER = (
    os.getenv("ENABLE_INTRADAY_SCHEDULER", "true").lower()
    == "true"
)

TELEGRAM_API = (
    f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("intraday")

scan_lock = threading.Lock()
ODR_BACKTEST_LOCK = threading.Lock()
ODR_BACKTEST_JOBS = {}

scheduler = None
scheduler_lock = threading.Lock()

TELEGRAM_WEBHOOK_REGISTERED = False
TELEGRAM_WEBHOOK_URL = (
    "https://intraday-engine.onrender.com/telegram/webhook"
)


# ==========================================================
# TELEGRAM MENU
# ==========================================================

MENU_ITEMS = {
    "📡 فحص السوق | Market Scan": "scan",
    "💡 التوصيات | Recommendations": "recommendations",
    "🔎 تحليل سهم | Analyze Stock": "analyze",
    "📂 الصفقات المفتوحة | Open Positions": "positions",
    "📚 سجل التوصيات | Recommendation History": "history",
    "📊 الأداء والإحصائيات | Performance": "performance",
    "⭐ قائمة المراقبة | Watchlist": "watchlist",
    "⚙️ الإعدادات | Settings": "settings",
    "📄 التقرير اليومي | Daily Report": "daily_report",
    "🖥 حالة النظام | System Status": "system",
    "🌐 اللغة | Language": "language",
}


def telegram_main_keyboard():
    """Return the persistent bilingual Telegram keyboard."""

    return {
        "keyboard": [
            [
                {"text": "📡 فحص السوق | Market Scan"},
                {"text": "💡 التوصيات | Recommendations"},
            ],
            [
                {"text": "🔎 تحليل سهم | Analyze Stock"},
                {"text": "📂 الصفقات المفتوحة | Open Positions"},
            ],
            [
                {"text": "📚 سجل التوصيات | Recommendation History"},
                {"text": "📊 الأداء والإحصائيات | Performance"},
            ],
            [
                {"text": "⭐ قائمة المراقبة | Watchlist"},
                {"text": "⚙️ الإعدادات | Settings"},
            ],
            [
                {"text": "📄 التقرير اليومي | Daily Report"},
                {"text": "🖥 حالة النظام | System Status"},
            ],
            [
                {"text": "🌐 اللغة | Language"},
            ],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
        "one_time_keyboard": False,
    }


def main_menu_message():
    return (
        "📊 INTRADAY INTELLIGENCE\n"
        "━━━━━━━━━━━━━━━━\n"
        "مرحباً بك في نظام التداول اللحظي.\n"
        "Welcome to Intraday Intelligence.\n\n"
        "اختر الخدمة من القائمة.\n"
        "Select a service from the menu.\n\n"
        "🔒 Execution Mode: READ_ONLY\n"
        "🚫 No automatic trading orders."
    )


def menu_placeholder(action):
    """
    Safe responses for features not yet connected.

    Important:
    Selecting Market Scan from the menu does not
    execute a scan or consume market-data API calls.
    """

    messages = {
        "scan": (
            "📡 فحص السوق | Market Scan\n\n"
            "هذه الخدمة قيد الربط بالواجهة.\n"
            "This feature is being connected.\n\n"
            "لن يبدأ فحص السوق من هذا الزر حالياً."
        ),
        "recommendations": (
            "💡 التوصيات | Recommendations\n\n"
            "عرض التوصيات قيد الربط.\n"
            "Recommendations display is being connected."
        ),
        "analyze": (
            "🔎 تحليل سهم | Analyze Stock\n\n"
            "أرسل رمز السهم بعد اكتمال ربط الخدمة.\n"
            "Ticker analysis is being connected."
        ),
        "positions": (
            "📂 الصفقات المفتوحة | Open Positions\n\n"
            "عرض الصفقات قيد الربط.\n"
            "Open positions display is being connected."
        ),
        "history": (
            "📚 سجل التوصيات | Recommendation History\n\n"
            "السجل قيد الربط.\n"
            "Recommendation history is being connected."
        ),
        "performance": (
            "📊 الأداء والإحصائيات | Performance\n\n"
            "الإحصائيات قيد الربط.\n"
            "Performance statistics are being connected."
        ),
        "watchlist": (
            "⭐ قائمة المراقبة | Watchlist\n\n"
            "قائمة المراقبة قيد الربط.\n"
            "Watchlist is being connected."
        ),
        "settings": (
            "⚙️ الإعدادات | Settings\n\n"
            "الإعدادات قيد التجهيز.\n"
            "Settings are being prepared."
        ),
        "daily_report": (
            "📄 التقرير اليومي | Daily Report\n\n"
            "التقرير اليومي قيد الربط.\n"
            "Daily report is being connected."
        ),
        "system": (
            "🖥 حالة النظام | System Status\n\n"
            "استخدم /health للتحقق من حالة خدمة Render.\n"
            "Use /health to check the Render service."
        ),
        "language": (
            "🌐 اللغة | Language\n\n"
            "القائمة الحالية ثنائية اللغة.\n"
            "The current menu is bilingual.\n\n"
            "اختيار اللغة المنفردة سيتم ربطه في مرحلة الإعدادات."
        ),
    }

    return messages.get(
        action,
        "اختر خدمة من القائمة.\nPlease select a menu item.",
    )


def format_intraday_recommendation_history(limit=12):
    """Read and format the latest persisted Intraday BUY recommendations."""

    try:
        rows = get_intraday_recommendations(limit=limit)
    except Exception:
        logger.exception(
            "Unable to read Intraday recommendation history from Neon."
        )
        return (
            "📚 سجل التوصيات | Recommendation History\n\n"
            "تعذر قراءة السجل من قاعدة بيانات Intraday حالياً.\n"
            "Could not read Intraday history from Neon. "
            "Please check the service logs."
        )

    if not rows:
        return (
            "📚 سجل التوصيات | Recommendation History\n"
            "━━━━━━━━━━━━━━━━\n"
            "لا توجد توصيات BUY محفوظة حتى الآن.\n"
            "No BUY or STRONG BUY recommendations have been stored yet.\n\n"
            "يتم حفظ التوصيات المؤهلة فقط بعد الفحص المجدول أو اليدوي."
        )

    def value_text(value):
        if value is None:
            return "N/A"
        if hasattr(value, "isoformat"):
            try:
                return value.isoformat()
            except Exception:
                pass
        return str(value)

    def price_text(value):
        if value is None:
            return "N/A"
        try:
            return f"${float(value):,.2f}"
        except (TypeError, ValueError):
            return "N/A"

    def risk_reasons_text(value):
        """Format the rejection reasons stored with the recommendation."""
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                value = [value] if value.strip() else []

        if isinstance(value, dict):
            value = value.get("reasons", [])

        if not isinstance(value, list):
            value = []

        cleaned = [
            str(reason).strip()
            for reason in value
            if reason is not None and str(reason).strip()
        ]

        if not cleaned:
            return "No rejection reason stored."

        # Keep Telegram history readable while retaining actual saved reasons.
        return " | ".join(cleaned[:2])[:220]

    lines = [
        "📚 سجل التوصيات | Recommendation History",
        "━━━━━━━━━━━━━━━━",
        f"يعرض أحدث {len(rows)} توصية محفوظة.",
        f"Showing the latest {len(rows)} stored recommendations.",
        "",
    ]

    status_labels = {
        "ACTIVE": "🟢 ACTIVE",
        "TARGET_HIT": "🎯 TARGET HIT",
        "STOP_HIT": "🛑 STOP HIT",
        "EXPIRED": "⌛ EXPIRED",
    }

    for index, row in enumerate(rows, start=1):
        signal = str(row.get("signal") or "N/A").upper()
        symbol = str(row.get("symbol") or "N/A").upper()
        status = str(row.get("status") or "N/A").upper()
        status_label = status_labels.get(status, status)
        risk_approved = row.get("risk_approved") is True

        lines.extend([
            f"{index}. {symbol} — {signal}",
            f"Status: {status_label}",
            f"Date: {value_text(row.get('session_date'))}",
            f"Entry: {price_text(row.get('entry_price'))} | "
            f"Target: {price_text(row.get('target_price'))}",
            f"Stop: {price_text(row.get('stop_loss'))} | "
            f"Last: {price_text(row.get('last_price'))}",
            f"Risk Approved: {'YES' if risk_approved else 'NO'}",
        ])

        if not risk_approved:
            lines.append(
                "Risk reason: "
                + risk_reasons_text(row.get("risk_reasons"))
            )

        lines.append("━━━━━━━━━━━━━━━━")

    lines.extend([
        "🔒 Intraday records only.",
        "BUY and STRONG BUY are listed separately.",
        "Risk approval is displayed as stored; no risk rules are changed.",
        "No trading orders are submitted.",
    ])

    return "\n".join(lines)


def handle_telegram_message(message):
    """Handle an incoming Telegram message safely."""

    if not isinstance(message, dict):
        return

    chat = message.get("chat", {})
    chat_id = chat.get("id")

    if chat_id is None:
        return

    # Restrict this bot interface to the configured chat.
    if (
        not TELEGRAM_CHAT_ID
        or str(chat_id) != str(TELEGRAM_CHAT_ID)
    ):
        logger.warning(
            "Ignored Telegram update from an unconfigured chat."
        )
        return

    text = message.get("text", "")

    if not isinstance(text, str):
        return

    text = text.strip()

    if not text:
        return

    command = text.split(maxsplit=1)[0].split("@", 1)[0].lower()

    if command == "/odr_backtest":
        if not TELEGRAM_OWNER_ID or str(chat_id) != str(TELEGRAM_OWNER_ID):
            send_telegram_message("⛔ هذا الأمر متاح للمالك فقط.", chat_id=chat_id)
            return
        parts = text.split(maxsplit=1)
        symbols = (
            [item.strip().upper() for item in parts[1].replace(";", ",").split(",") if item.strip()]
            if len(parts) > 1 else list(DEFAULT_SYMBOLS)
        )
        symbols = list(dict.fromkeys(symbols))
        if not symbols or len(symbols) > 30:
            send_telegram_message("استخدم: /odr_backtest AAPL,NVDA,TSLA (حد أقصى 30 سهماً).", chat_id=chat_id)
            return
        with ODR_BACKTEST_LOCK:
            active_job = next(
                (job_id for job_id, job in ODR_BACKTEST_JOBS.items()
                 if job.get("status") in ("queued", "running")),
                None,
            )
            if active_job:
                send_telegram_message(
                    "يوجد اختبار ODR قيد التشغيل بالفعل. Job: " + active_job,
                    chat_id=chat_id,
                )
                return
            job_id = uuid.uuid4().hex
            ODR_BACKTEST_JOBS[job_id] = {
                "status": "running",
                "symbols": symbols,
                "started_at": datetime.now(NEW_YORK).isoformat(),
                "updated_at": datetime.now(NEW_YORK).isoformat(),
                "progress": {
                    "completed": 0, "total": len(symbols),
                    "current_symbol": None,
                    "coverage_ok_count": 0, "coverage_gap_count": 0,
                },
            }
        worker = threading.Thread(
            target=_run_odr_backtest_job,
            args=(job_id, symbols),
            name="odr-telegram-backtest",
            daemon=True,
        )
        worker.start()
        send_telegram_message(
            "🧪 بدأ اختبار ODR لآخر 6 أشهر.\n"
            f"عدد الأسهم: {len(symbols)}\n"
            f"Job: {job_id}\n"
            "سأرسل لك النتائج هنا عند الانتهاء. لا توجد أوامر تداول.",
            chat_id=chat_id,
        )
        return

    if command == "/odr_status":
        if not TELEGRAM_OWNER_ID or str(chat_id) != str(TELEGRAM_OWNER_ID):
            send_telegram_message("⛔ هذا الأمر متاح للمالك فقط.", chat_id=chat_id)
            return
        with ODR_BACKTEST_LOCK:
            active = [(job_id, dict(job)) for job_id, job in ODR_BACKTEST_JOBS.items()
                      if job.get("status") in ("queued", "running")]
            latest = active[-1] if active else (
                (next(reversed(ODR_BACKTEST_JOBS)), dict(next(reversed(ODR_BACKTEST_JOBS.values()))))
                if ODR_BACKTEST_JOBS else None
            )
        if not latest:
            send_telegram_message("لا توجد مهمة ODR مسجلة حالياً.", chat_id=chat_id)
            return
        job_id, job = latest
        progress = job.get("progress", {})
        completed = int(progress.get("completed", 0))
        total = int(progress.get("total", len(job.get("symbols", []))))
        current = progress.get("current_symbol", "لم يبدأ بعد")
        send_telegram_message(
            "🧪 ODR BACKTEST STATUS\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"الحالة: {job.get('status')}\n"
            f"التقدم: {completed}/{total} ({(completed / total * 100):.0f}%)\n"
            f"السهم الحالي/الأخير: {current}\n"
            f"تغطية مكتملة: {progress.get('coverage_ok_count', 0)}\n"
            f"فجوات/أخطاء: {progress.get('coverage_gap_count', 0)}\n"
            f"المرحلة: {progress.get('phase', 'N/A')}\n"
            f"صفحة البيانات: {progress.get('page', '-')} | الصفحات المستلمة: {progress.get('pages_received', 0)}\n"
            f"الشموع المستلمة: {progress.get('bars_received', 0)}\n"
            f"آخر تحديث: {job.get('updated_at', 'N/A')}\n"
            f"Job: {job_id}",
            chat_id=chat_id,
        )
        return

    if command == "/role":
        role = "OWNER" if str(chat_id) == TELEGRAM_OWNER_ID else "USER"
        send_telegram_message(
            f"صلاحيتك الحالية: {role}",
            chat_id=chat_id,
            reply_markup=telegram_main_keyboard(),
        )
        return

    if text in ("/start", "/menu", "القائمة", "Menu"):
        send_telegram_message(
            main_menu_message(),
            chat_id=chat_id,
            reply_markup=telegram_main_keyboard(),
        )
        return

    if text in ("/help", "مساعدة", "Help"):
        send_telegram_message(
            "الأوامر المتاحة:\n"
            "/start - فتح القائمة\n"
            "/menu - عرض القائمة\n"
            "/health - حالة الخدمة\n"
            "/role - عرض صلاحيتك\n"
            "/testphoto - إرسال صورة تجريبية للتقرير اليومي\n"
            "/odr_backtest - تشغيل اختبار ODR لآخر ستة أشهر (للمالك فقط)\n"
            "/odr_status - حالة وتقدم اختبار ODR الحالي\n\n"
            "Available commands:\n"
            "/start - Open menu\n"
            "/menu - Show menu\n"
            "/health - Service status\n"
            "/role - Show your role\n"
            "/testphoto - Send a sample daily report image\n"
            "/odr_backtest - Run the six-month ODR backtest (owner only)\n"
            "/odr_status - Show ODR backtest progress",
            chat_id=chat_id,
            reply_markup=telegram_main_keyboard(),
        )
        return

    if text.split("@", 1)[0] == "/testphoto":
        sample_summary = {
            "session_date": datetime.now(NEW_YORK).date().isoformat(),
            "STRONG BUY": {
                "total": 2, "TARGET_HIT": 1, "STOP_HIT": 0,
                "ACTIVE": 1, "EXPIRED": 0,
            },
            "BUY": {
                "total": 1, "TARGET_HIT": 0, "STOP_HIT": 1,
                "ACTIVE": 0, "EXPIRED": 0,
            },
        }
        try:
            sample_recommendations = [
                {
                    "symbol": "AAPL", "signal": "STRONG BUY",
                    "status": "TARGET_HIT", "entry_price": 250.00,
                    "last_price": 255.80, "highest_price": 257.10,
                    "target_price": 255.00, "stop_loss": 247.50,
                },
                {
                    "symbol": "NVDA", "signal": "STRONG BUY",
                    "status": "ACTIVE", "entry_price": 180.00,
                    "last_price": 181.20, "highest_price": 183.40,
                    "target_price": 185.00, "stop_loss": 177.00,
                },
                {
                    "symbol": "MSFT", "signal": "BUY",
                    "status": "STOP_HIT", "entry_price": 420.00,
                    "last_price": 418.00, "highest_price": 421.00,
                    "target_price": 428.00, "stop_loss": 415.00,
                },
            ]
            photo = create_intraday_daily_report_image(
                sample_summary,
                finalized=True,
                recommendations=sample_recommendations,
            )
            sent = send_telegram_photo(
                photo,
                caption="🧪 TEST IMAGE — sample layout only; not real trading performance.",
                chat_id=chat_id,
            )
        except Exception:
            logger.exception("Intraday Telegram test image failed.")
            sent = False

        if not sent:
            send_telegram_message(
                "تعذر إرسال الصورة التجريبية. راجع سجل تشغيل Intraday.",
                chat_id=chat_id,
            )
        else:
            logger.info("Intraday test image sent successfully.")
        return

    action = MENU_ITEMS.get(text)

    if action:
        if action == "history":
            response_text = format_intraday_recommendation_history()
        elif action == "daily_report":
            send_intraday_daily_report()
            return
        else:
            response_text = menu_placeholder(action)

        send_telegram_message(
            response_text,
            chat_id=chat_id,
            reply_markup=telegram_main_keyboard(),
        )
        return

    send_telegram_message(
        "لم أفهم الطلب. اختر خدمة من القائمة.\n"
        "I did not recognize that request. "
        "Please select an item from the menu.",
        chat_id=chat_id,
        reply_markup=telegram_main_keyboard(),
    )


def handle_telegram_update(update):
    """Process supported Telegram update types."""

    if not isinstance(update, dict):
        return

    message = update.get("message")

    if isinstance(message, dict):
        handle_telegram_message(message)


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
        (
            "Cash-Flow Verification: VERIFIED"
            if result.get("cash_flows_verified") is True
            else "Cash-Flow Verification: NOT VERIFIED"
        ),
        f"Verification Audit Saved: {display_value(result.get('cash_flow_verification_saved'))}",
        f"Verification Checked At: {result.get('cash_flow_verification_checked_at') or 'N/A'}",
        f"Activities Reviewed: {result.get('cash_flow_activity_count', 0)}",
        f"Pages Reviewed: {result.get('cash_flow_page_count', 0)}",
    ])

    if result.get("daily_pnl_message"):
        lines.append(
            f"Daily P/L Detail: {str(result.get('daily_pnl_message'))[:500]}"
        )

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
        "",
        "⚠️ Analytical signals only.",
        "No trading orders are submitted.",
    ])

    if result.get("state_message"):
        lines.append(f"State: {result.get('state_message')}")

    return "\n".join(lines)


# ==========================================================
# INTRADAY IMAGE REPORT
# ==========================================================

def create_intraday_report_image(result, source="automatic"):
    """
    Create a mobile-readable PNG report using only values returned by the scan.
    This function changes presentation only; it does not run scans or alter signals.
    """
    if not isinstance(result, dict):
        raise ValueError("Invalid report data")

    # Prefer installed TrueType fonts so the report remains readable on phones.
    def load_font(size, bold=False):
        candidates = (
            [
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
                "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
            ]
            if bold else [
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
                "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            ]
        )

        for font_path in candidates:
            if os.path.exists(font_path):
                try:
                    return ImageFont.truetype(font_path, size)
                except OSError:
                    continue

        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    background = "#101827"
    panel = "#1D2A3B"
    panel_alt = "#243449"
    white = "#F4F7FB"
    muted = "#B8C5D6"
    blue = "#65C8FF"
    green = "#45D483"
    yellow = "#F5C451"
    red = "#FF7777"

    width = 1200
    margin = 38
    gap = 20
    inner_width = width - (margin * 2)

    title_font = load_font(42, bold=True)
    section_font = load_font(29, bold=True)
    label_font = load_font(23, bold=True)
    body_font = load_font(25)
    value_font = load_font(36, bold=True)
    small_font = load_font(20)

    results = result.get("results", [])
    if not isinstance(results, list):
        results = []
    results = [item for item in results if isinstance(item, dict)]

    def normalized_signal(item):
        return str(item.get("signal", "")).upper().strip()

    strong = sum(
        1 for item in results
        if normalized_signal(item) in ("STRONG BUY", "STRONG_BUY")
    )
    buys = sum(1 for item in results if normalized_signal(item) == "BUY")
    waits = sum(1 for item in results if normalized_signal(item) == "WAIT")
    avoids = sum(
        1 for item in results
        if normalized_signal(item) in ("AVOID", "SELL")
    )

    opportunities = [
        item for item in results
        if normalized_signal(item) in ("BUY", "STRONG BUY", "STRONG_BUY")
    ]
    opportunities.sort(
        key=lambda item: (
            0 if normalized_signal(item) in ("STRONG BUY", "STRONG_BUY") else 1,
            -(float(item.get("score") or 0)),
        )
    )
    opportunities = opportunities[:5]

    # Compute the canvas height from the number of displayed opportunities.
    header_h = 205
    account_h = 190
    distribution_h = 175
    opportunity_row_h = 76
    opportunity_h = 125 + max(1, len(opportunities)) * opportunity_row_h
    system_h = 250
    footer_h = 85
    height = (
        margin + header_h + gap + account_h + gap
        + distribution_h + gap + opportunity_h + gap
        + system_h + footer_h
    )

    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)

    def rounded_card(y1, card_height, fill=panel):
        draw.rounded_rectangle(
            (margin, y1, width - margin, y1 + card_height),
            radius=24,
            fill=fill,
        )

    def text_at(x, y, value, color=white, font=body_font):
        draw.text((x, y), str(value), fill=color, font=font)

    def fit_text(value, max_chars=42):
        value = str(value)
        if len(value) <= max_chars:
            return value
        return value[:max_chars - 1] + "…"

    y = margin
    rounded_card(y, header_h, fill="#17283B")
    text_at(68, y + 27, "INTRADAY INTELLIGENCE", blue, title_font)
    text_at(70, y + 92, f"Time: {result.get('timestamp', 'N/A')}", white, body_font)
    text_at(70, y + 132, f"Source: {str(source).upper()}", muted, small_font)
    market_status = "OPEN" if result.get("market_open") else "CLOSED"
    market_color = green if result.get("market_open") else yellow
    text_at(690, y + 132, f"MARKET: {market_status}", market_color, label_font)
    y += header_h + gap

    rounded_card(y, account_h)
    half = (inner_width - gap) // 2
    text_at(68, y + 25, "ACCOUNT EQUITY", blue, label_font)
    text_at(
        68, y + 72,
        display_price(result.get("current_account_equity")),
        white, value_font,
    )
    right_x = margin + half + gap + 25
    text_at(right_x, y + 25, "BUYING POWER", blue, label_font)
    text_at(
        right_x, y + 72,
        display_price(result.get("buying_power")),
        white, value_font,
    )
    text_at(68, y + 139, f"Stocks scanned: {result.get('symbols_scanned', len(results))}", muted, small_font)
    text_at(right_x, y + 139, f"Open positions: {result.get('open_positions', 0)}", muted, small_font)
    y += account_h + gap

    rounded_card(y, distribution_h)
    text_at(68, y + 20, "SIGNAL DISTRIBUTION", blue, section_font)
    cells = [
        ("STRONG BUY", strong, green),
        ("BUY", buys, green),
        ("WAIT", waits, yellow),
        ("AVOID / SELL", avoids, red),
    ]
    cell_width = inner_width // 4
    for index, (label, count, color) in enumerate(cells):
        x = margin + 25 + index * cell_width
        text_at(x, y + 83, label, color, small_font)
        text_at(x, y + 111, count, white, value_font)
    y += distribution_h + gap

    rounded_card(y, opportunity_h)
    text_at(68, y + 20, "TOP BUY OPPORTUNITIES", blue, section_font)
    if opportunities:
        for index, item in enumerate(opportunities):
            row_y = y + 78 + index * opportunity_row_h
            if index:
                draw.line(
                    (68, row_y - 12, width - 68, row_y - 12),
                    fill="#35465B",
                    width=2,
                )
            symbol = fit_text(item.get("symbol", "N/A"), 12)
            signal = normalized_signal(item)
            score = display_value(item.get("score"))
            price = display_price(item.get("price"))
            signal_color = green
            text_at(70, row_y, f"{index + 1}. {symbol}", white, label_font)
            text_at(330, row_y, signal, signal_color, body_font)
            text_at(650, row_y, f"Score: {score}", white, body_font)
            text_at(900, row_y, price, blue, body_font)
    else:
        text_at(70, y + 88, "No qualified BUY opportunities in this scan.", muted, body_font)
    y += opportunity_h + gap

    rounded_card(y, system_h)
    text_at(68, y + 20, "RISK & SYSTEM STATUS", blue, section_font)
    text_at(70, y + 78, f"Daily P/L: {display_price(result.get('daily_pnl'))}", white, body_font)
    text_at(70, y + 122, f"Session equity: {display_price(result.get('session_start_equity'))}", muted, small_font)
    text_at(70, y + 164, f"Neon state: {'AVAILABLE' if result.get('state_available') else 'UNAVAILABLE'}", green if result.get("state_available") else red, small_font)
    text_at(650, y + 78, f"Execution: {result.get('execution_mode', 'READ_ONLY')}", white, body_font)
    text_at(650, y + 122, f"Orders submitted: {result.get('orders_submitted', 0)}", white, small_font)

    guard = result.get("daily_loss_guard", {})
    if isinstance(guard, dict) and guard.get("blocked") is True:
        guard_text = "Daily loss guard: BLOCKED"
        guard_color = red
    elif isinstance(guard, dict) and guard.get("blocked") is False:
        guard_text = "Daily loss guard: CLEAR"
        guard_color = green
    else:
        guard_text = "Daily loss guard: N/A"
        guard_color = muted
    text_at(650, y + 164, guard_text, guard_color, small_font)

    footer_y = y + system_h + 25
    text_at(68, footer_y, "ANALYTICAL SIGNALS ONLY  |  READ_ONLY  |  NO ORDERS SUBMITTED", muted, small_font)

    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output


def send_telegram_photo(photo, caption, chat_id=None):
    if not TELEGRAM_BOT_TOKEN:
        return False

    destination = (
        str(chat_id)
        if chat_id is not None
        else TELEGRAM_CHAT_ID
    )

    if not destination:
        return False

    try:
        response = requests.post(
            f"{TELEGRAM_API}/sendPhoto",
            data={
                "chat_id": destination,
                "caption": str(caption)[:1024],
            },
            files={
                "photo": ("intraday_report.png", photo, "image/png")
            },
            timeout=30,
        )

        response.raise_for_status()
        return response.json().get("ok", False) is True

    except Exception:
        logger.exception("Telegram photo sending failed.")
        return False


def send_telegram_message(
    message,
    chat_id=None,
    reply_markup=None,
):
    if not TELEGRAM_BOT_TOKEN:
        logger.error("Telegram bot token is missing.")
        return False

    destination = (
        str(chat_id)
        if chat_id is not None
        else TELEGRAM_CHAT_ID
    )

    if not destination:
        logger.error("Telegram chat ID is missing.")
        return False

    payload = {
        "chat_id": destination,
        "text": str(message)[:4000],
    }

    if reply_markup is not None:
        payload["reply_markup"] = reply_markup

    try:
        response = requests.post(
            f"{TELEGRAM_API}/sendMessage",
            json=payload,
            timeout=15,
        )

        response.raise_for_status()
        result = response.json()

        if not isinstance(result, dict):
            return False

        return result.get("ok", False) is True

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


def format_intraday_recommendation_alerts(result):
    """Format text-only alerts for BUY and STRONG BUY recommendations."""
    if not isinstance(result, dict):
        return ""

    results = result.get("results", [])
    if not isinstance(results, list):
        return ""

    opportunities = [
        item for item in results
        if isinstance(item, dict)
        and str(item.get("signal", "")).upper().strip()
        in ("BUY", "STRONG BUY", "STRONG_BUY")
    ]

    def sort_key(item):
        signal = str(item.get("signal", "")).upper().strip()
        try:
            score = float(item.get("score") or 0)
        except (TypeError, ValueError, OverflowError):
            score = 0.0
        return (
            0 if signal in ("STRONG BUY", "STRONG_BUY") else 1,
            -score,
        )

    opportunities.sort(key=sort_key)
    if not opportunities:
        return ""

    lines = [
        "🟢 INTRADAY BUY ALERTS",
        "━━━━━━━━━━━━━━━━",
        f"🕒 Time: {result.get('timestamp', 'N/A')}",
        f"📌 Qualified recommendations: {len(opportunities)}",
        "",
    ]

    for item in opportunities:
        lines.append(format_stock_card(item))
        lines.append("")

    lines.extend([
        "🔒 Analytical signals only | READ_ONLY",
        "🚫 No trading orders are submitted.",
    ])
    return "\n".join(lines)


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

        # ODR runs independently from the existing signal scanner and risk gates.
        odr_result = {
            "success": False, "skipped": True,
            "reason": "ODR scan has not run", "orders_submitted": 0,
        }
        try:
            odr_result = scan_odr_market(DEFAULT_SYMBOLS)
            odr_result["outcome_monitor"] = monitor_odr_outcomes()
            for odr_alert in odr_result.get("alerts", []):
                sent = _send_intraday_report_text(format_odr_alert(odr_alert))
                logger.info(
                    "ODR state alert delivery: %s",
                    {"symbol": odr_alert.get("symbol"), "sent": sent},
                )
        except Exception as odr_exc:
            logger.exception("Independent ODR scan failed; standard Intraday scan continues.")
            odr_result = {
                "success": False, "reason": str(odr_exc)[:500],
                "orders_submitted": 0, "execution_mode": "READ_ONLY",
            }

        result = scan_watchlist()
        recommendation_storage = (
            persist_intraday_recommendations(result)
        )

        try:
            monitor_result = monitor_intraday_recommendation_outcomes()
            logger.info(
                "Intraday outcome monitor after scan: %s",
                monitor_result,
            )
        except Exception:
            logger.exception(
                "Intraday outcome monitoring failed; scan delivery will continue."
            )

        message = format_intraday_recommendation_alerts(result)
        telegram_sent = False

        if message:
            telegram_sent = _send_intraday_report_text(message)
            logger.info(
                "Intraday BUY alert delivery: %s",
                {"sent": telegram_sent, "qualified_alerts": True},
            )
        else:
            logger.info(
                "No BUY or STRONG BUY recommendations; no Telegram alert sent."
            )

        return {
            "success": True,
            "telegram_sent": telegram_sent,
            "recommendation_storage": recommendation_storage,
            "odr": odr_result,
            "result": result,
        }

    except Exception as exc:
        logger.exception("Intraday scan failed.")

        return {
            "success": False,
            "reason": str(exc),
            "odr": odr_result if "odr_result" in locals() else {
                "success": False, "reason": "ODR did not run",
                "orders_submitted": 0, "execution_mode": "READ_ONLY",
            },
        }

    finally:
        scan_lock.release()


# ==========================================================
# RECOMMENDATION OUTCOME MONITORING & DAILY REPORT
# ==========================================================

def monitor_intraday_recommendation_outcomes(expire_at_close=False):
    """Check active recommendations and repair missing modeled outcome metrics."""
    now = datetime.now(NEW_YORK)
    backfill_result = {"success": False, "backfilled": 0}
    try:
        backfill_result = backfill_missing_intraday_outcome_metrics()
        if backfill_result.get("backfilled", 0):
            logger.info(
                "Backfilled %s resolved Intraday recommendation outcome metrics.",
                backfill_result["backfilled"],
            )
    except Exception:
        logger.exception("Unable to backfill resolved Intraday outcome metrics.")

    active = get_intraday_recommendations(
        status="ACTIVE",
        session_date=now.date(),
        limit=1000,
    )
    if not active:
        return {
            "success": True,
            "checked_symbols": [],
            "outcomes": {},
            "metrics_backfill": backfill_result,
        }

    grouped = {}
    for row in active:
        symbol = str(row.get("symbol") or "").upper()
        if symbol:
            grouped.setdefault(symbol, []).append(row)

    bars_by_symbol = {}
    checked_symbols = []

    for symbol, rows in grouped.items():
        try:
            # updated_at is the last successful outcome check; keep a
            # small overlap to avoid missing a just-closed 1-minute bar.
            earliest = min(
                row.get("updated_at") or row["signal_at"]
                for row in rows
            )
            if earliest.tzinfo is None:
                raise ValueError("Recommendation timestamp is missing timezone")
            start_time = earliest - timedelta(minutes=2)
            start = start_time.astimezone(ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")
            end = now.astimezone(ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")

            frame = get_stock_bars(
                symbol,
                timeframe="1Min",
                limit=1000,
                start=start,
                end=end,
            )
            frame = remove_unclosed_candle(
                frame,
                timeframe="1Min",
                now=now,
            )

            bars = []
            if frame is not None and not frame.empty:
                for stamp, bar in frame.iterrows():
                    bars.append({
                        "timestamp": stamp.to_pydatetime(),
                        "high": float(bar["High"]),
                        "low": float(bar["Low"]),
                        "close": float(bar["Close"]),
                    })

            bars_by_symbol[symbol] = bars
            if bars:
                checked_symbols.append(symbol)

        except Exception:
            logger.exception(
                "Outcome monitoring failed for %s; leaving its recommendations unresolved.",
                symbol,
            )

    outcomes = update_intraday_recommendation_outcomes(
        bars_by_symbol,
        expire_symbols=(checked_symbols if expire_at_close else []),
        session_date=now.date(),
    )

    logger.info(
        "Intraday recommendation outcome monitoring: %s",
        {"checked_symbols": checked_symbols, "outcomes": outcomes},
    )

    return {
        "success": True,
        "checked_symbols": checked_symbols,
        "outcomes": outcomes,
        "metrics_backfill": backfill_result,
    }


def _report_number(value, prefix="$"):
    """Format a finite numeric value; missing values remain N/A."""
    if value is None:
        return "N/A"
    try:
        number = float(value)
        if not math.isfinite(number):
            return "N/A"
        return f"{prefix}{number:,.2f}"
    except (TypeError, ValueError, OverflowError):
        return "N/A"


def _report_timestamp(value):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return None
    return value.astimezone(NEW_YORK)


def _recommendation_details_text(session_date, report_time=None):
    """Build per-symbol outcome diagnostics without changing strategy logic."""
    rows = get_intraday_recommendations(session_date=session_date, limit=1000)
    lines = [
        "📋 RECOMMENDATION DETAILS",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    if not rows:
        lines.append("No BUY / STRONG BUY recommendations recorded.")
        return lines

    status_labels = {
        "TARGET_HIT": "🎯 TARGET HIT",
        "STOP_HIT": "🛑 STOP HIT",
        "EXPIRED": "⌛ EXPIRED",
        "ACTIVE": "🟡 ACTIVE / UNRESOLVED",
    }
    report_time = report_time or datetime.now(NEW_YORK)

    for row in rows:
        symbol = str(row.get("symbol") or "N/A").upper()
        signal = str(row.get("signal") or "N/A").upper()
        status = str(row.get("status") or "N/A").upper()
        entry = row.get("entry_price")
        high = row.get("highest_price")
        low = row.get("lowest_price")

        signal_at = _report_timestamp(row.get("signal_at"))
        if status == "TARGET_HIT":
            end_at = _report_timestamp(row.get("target_hit_at"))
        elif status == "STOP_HIT":
            end_at = _report_timestamp(row.get("stop_hit_at"))
        elif status == "ACTIVE":
            end_at = report_time
        else:
            end_at = _report_timestamp(row.get("updated_at"))

        duration_text = "N/A"
        if signal_at and end_at and end_at >= signal_at:
            elapsed = int((end_at - signal_at).total_seconds() // 60)
            duration_text = f"{elapsed} min"

        mfe_text = "N/A"
        mae_text = "N/A"
        try:
            entry_value = float(entry)
            if math.isfinite(entry_value) and entry_value > 0:
                if high is not None:
                    high_value = float(high)
                    if math.isfinite(high_value):
                        mfe_text = f"{((high_value / entry_value) - 1) * 100:+.2f}%"
                if low is not None:
                    low_value = float(low)
                    if math.isfinite(low_value):
                        mae_text = f"{((low_value / entry_value) - 1) * 100:+.2f}%"
        except (TypeError, ValueError, OverflowError):
            pass

        signal_time_text = signal_at.strftime("%H:%M ET") if signal_at else "N/A"
        lines.extend([
            f"• {symbol} — {signal}",
            (
                f"Entry: {_report_number(entry)} | "
                f"Target: {_report_number(row.get('target_price'))} | "
                f"Stop: {_report_number(row.get('stop_loss'))}"
            ),
            (
                f"Signal: {signal_time_text} | "
                f"Result: {status_labels.get(status, status)} | "
                f"Duration: {duration_text}"
            ),
            (
                f"Post-entry High: {_report_number(high)} "
                f"(MFE {mfe_text}) | "
                f"Low: {_report_number(low)} (MAE {mae_text})"
            ),
            "",
        ])

    lines.extend([
        "MFE = maximum favorable move from entry.",
        "MAE = maximum adverse move from entry.",
        "N/A means the required price or timestamp was not recorded; it is not treated as zero.",
    ])
    return lines


def _daily_report_summary_text(summary):
    lines = [
        "📊 INTRADAY — DAILY PERFORMANCE",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📅 Session: {summary.get('session_date', 'N/A')} (New York)",
        "",
    ]

    totals = {"total": 0, "TARGET_HIT": 0, "STOP_HIT": 0, "ACTIVE": 0, "EXPIRED": 0}
    for signal in ("STRONG BUY", "BUY"):
        item = summary.get(signal, {})
        total = int(item.get("total", 0))
        target = int(item.get("TARGET_HIT", 0))
        stop = int(item.get("STOP_HIT", 0))
        active = int(item.get("ACTIVE", 0))
        expired = int(item.get("EXPIRED", 0))
        resolved = target + stop
        rate = (target / resolved * 100.0) if resolved else None

        for key in totals:
            totals[key] += int(item.get(key, 0))

        rate_text = f"{rate:.1f}%" if rate is not None else "N/A — no resolved outcomes"
        lines.extend([
            f"{'🟢' if signal == 'STRONG BUY' else '🔵'} {signal}",
            f"Recommendations: {total} | 🎯 Targets: {target} | 🛑 Stops: {stop}",
            f"Success rate: {rate_text}",
            f"⌛ Unresolved: {active} | Expired: {expired}",
            "",
        ])

    resolved = totals["TARGET_HIT"] + totals["STOP_HIT"]
    overall_rate = (
        totals["TARGET_HIT"] / resolved * 100.0
        if resolved else None
    )
    lines.extend([
        "━━━━━━━━━━━━━━━━━━━━",
        "📈 OVERALL RESULTS",
        f"Total recommendations: {totals['total']}",
        f"🎯 Targets reached: {totals['TARGET_HIT']}",
        f"🛑 Stop losses reached: {totals['STOP_HIT']}",
        f"⌛ Unresolved at close: {totals['ACTIVE']}",
        f"Expired after close: {totals['EXPIRED']}",
        f"Success rate: {f'{overall_rate:.1f}%' if overall_rate is not None else 'N/A — no resolved outcomes'}",
        "",
        "Success rate = targets ÷ (targets + stops).",
        "Unresolved/expired recommendations are excluded from the rate.",
        "If target and stop are touched in the same 1-minute candle, the stop is counted conservatively.",
        "",
        "🔒 Intraday only | READ_ONLY | No orders submitted",
    ])
    return "\n".join(lines)


def create_intraday_daily_report_image(
    summary,
    finalized=True,
    recommendations=None,
):
    """Render a ranked end-of-session report without changing trading logic."""
    width, margin, gap = 1200, 38, 18
    background, panel, panel_alt = "#FFFFFF", "#F3F6FA", "#EAF0F7"
    ink, muted, blue = "#17212F", "#667085", "#1677C8"
    green, red, yellow = "#168A50", "#D64545", "#B7791F"

    def font(size, bold=False):
        path = (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
            if bold else
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        )
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            return ImageFont.load_default()

    title_font = font(38, True)
    section_font = font(27, True)
    label_font = font(21, True)
    body_font = font(20)
    small_font = font(17)
    value_font = font(34, True)

    if not isinstance(recommendations, list):
        recommendations = []

    def number(value):
        try:
            result = float(value)
            return result if math.isfinite(result) else None
        except (TypeError, ValueError, OverflowError):
            return None

    def price(value):
        parsed = number(value)
        return f"${parsed:,.2f}" if parsed is not None else "N/A"

    def current_performance(row):
        entry = number(row.get("entry_price"))
        last = number(row.get("last_price"))
        if entry is None or entry <= 0 or last is None:
            return None
        return ((last / entry) - 1.0) * 100.0

    def realized_performance(row):
        status = str(row.get("status") or "").upper()
        if status not in ("TARGET_HIT", "STOP_HIT"):
            return None
        stored = number(row.get("realized_return_pct"))
        if stored is not None:
            return stored
        entry = number(row.get("entry_price"))
        exit_value = number(row.get("exit_price"))
        if exit_value is None:
            exit_value = number(
                row.get("target_price") if status == "TARGET_HIT"
                else row.get("stop_loss")
            )
        if entry is None or entry <= 0 or exit_value is None:
            return None
        return ((exit_value / entry) - 1.0) * 100.0

    def sort_performance(row):
        return (
            realized_performance(row)
            if realized_performance(row) is not None
            else current_performance(row)
        )

    def status_label(status):
        return {
            "TARGET_HIT": "TARGET HIT",
            "STOP_HIT": "STOP HIT",
            "ACTIVE": "OPEN",
            "EXPIRED": "EXPIRED",
        }.get(str(status or "").upper(), str(status or "N/A").upper())

    grouped = {"STRONG BUY": [], "BUY": []}
    for row in recommendations:
        if not isinstance(row, dict):
            continue
        signal = str(row.get("signal") or "").upper().replace("_", " ")
        if signal in grouped:
            grouped[signal].append(row)

    # Rank each signal class independently by recorded price performance.
    for signal in grouped:
        grouped[signal].sort(
            key=lambda row: (
                sort_performance(row) is not None,
                sort_performance(row) if sort_performance(row) is not None else float("-inf"),
            ),
            reverse=True,
        )

    row_height = 142
    section_header_height = 62
    detail_height = sum(
        section_header_height + max(1, len(grouped[signal])) * row_height + 16
        for signal in ("STRONG BUY", "BUY")
    )
    height = (
        margin + 128 + gap
        + 190 + gap
        + detail_height + gap
        + 190 + gap
        + 72 + margin
    )

    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)

    def card(y, h, fill=panel):
        draw.rounded_rectangle(
            (margin, y, width - margin, y + h),
            radius=22,
            fill=fill,
        )

    def txt(x, y, value, color=ink, face=body_font):
        draw.text((x, y), str(value), fill=color, font=face)

    y = margin
    card(y, 128, "#EEF5FC")
    title = (
        "INTRADAY DAILY PERFORMANCE"
        if finalized else "INTRADAY PERFORMANCE SNAPSHOT"
    )
    txt(66, y + 22, title, blue, title_font)
    txt(
        68, y + 82,
        f"SESSION: {summary.get('session_date', 'N/A')}  |  NEW YORK",
        muted, label_font,
    )
    y += 128 + gap

    card(y, 190)
    txt(66, y + 18, "SIGNAL CLASSIFICATION", blue, section_font)
    for idx, signal in enumerate(("STRONG BUY", "BUY")):
        item = summary.get(signal, {})
        x = 70 + idx * 545
        color = green if signal == "STRONG BUY" else blue
        txt(x, y + 65, signal, color, label_font)
        txt(x, y + 101, f"Total: {item.get('total', 0)}", ink, body_font)
        txt(x, y + 133, f"Targets: {item.get('TARGET_HIT', 0)}", green, body_font)
        txt(x, y + 162, f"Stops: {item.get('STOP_HIT', 0)}", red, body_font)
    y += 190 + gap

    for signal in ("STRONG BUY", "BUY"):
        rows = grouped[signal]
        section_color = green if signal == "STRONG BUY" else blue
        section_height = section_header_height + max(1, len(rows)) * row_height + 16
        card(y, section_height)
        txt(66, y + 15, signal, section_color, section_font)
        txt(720, y + 20, "RANKED BY PERFORMANCE ↓", muted, small_font)

        if not rows:
            txt(70, y + 82, "No recommendations recorded.", muted, body_font)
        else:
            for index, row in enumerate(rows):
                row_y = y + section_header_height + index * row_height
                if index:
                    draw.line(
                        (66, row_y - 7, width - 66, row_y - 7),
                        fill="#D9E1EA",
                        width=2,
                    )

                symbol = str(row.get("symbol") or "N/A").upper()[:12]
                status = str(row.get("status") or "N/A").upper()
                current_change = current_performance(row)
                realized_change = realized_performance(row)
                display_change = (
                    realized_change if realized_change is not None
                    else current_change
                )
                if display_change is None:
                    change_text, change_color = "N/A", muted
                else:
                    change_text = f"{display_change:+.2f}%"
                    change_color = green if display_change > 0 else red if display_change < 0 else muted

                if status == "TARGET_HIT":
                    status_color = green
                elif status == "STOP_HIT":
                    status_color = red
                elif status == "ACTIVE":
                    status_color = yellow
                else:
                    status_color = muted

                txt(70, row_y + 2, f"{index + 1}. {symbol}", ink, label_font)
                txt(330, row_y + 3, change_text, change_color, label_font)
                txt(550, row_y + 5, status_label(status), status_color, small_font)

                prices_line_1 = (
                    f"Entry {price(row.get('entry_price'))}   "
                    f"Last {price(row.get('last_price'))}   "
                    f"High {price(row.get('highest_price'))}"
                )
                prices_line_2 = (
                    f"Target {price(row.get('target_price'))}   "
                    f"Stop {price(row.get('stop_loss'))}"
                )
                current_text = (
                    f"Current {current_change:+.2f}%"
                    if current_change is not None else "Current N/A"
                )
                realized_text = (
                    f"Realized {realized_change:+.2f}%"
                    if realized_change is not None else "Realized —"
                )
                txt(70, row_y + 43, prices_line_1, muted, small_font)
                txt(70, row_y + 70, prices_line_2, muted, small_font)
                txt(70, row_y + 97, f"{current_text}   |   {realized_text}", ink, small_font)

        y += section_height + gap

    card(y, 190)
    txt(66, y + 17, "OVERALL PERFORMANCE", blue, section_font)
    total = sum(int(summary.get(s, {}).get("total", 0)) for s in ("BUY", "STRONG BUY"))
    targets = sum(int(summary.get(s, {}).get("TARGET_HIT", 0)) for s in ("BUY", "STRONG BUY"))
    stops = sum(int(summary.get(s, {}).get("STOP_HIT", 0)) for s in ("BUY", "STRONG BUY"))
    active = sum(int(summary.get(s, {}).get("ACTIVE", 0)) for s in ("BUY", "STRONG BUY"))
    expired = sum(int(summary.get(s, {}).get("EXPIRED", 0)) for s in ("BUY", "STRONG BUY"))
    resolved = targets + stops
    rate = f"{targets / resolved * 100:.1f}%" if resolved else "N/A"
    txt(70, y + 67, f"Recommendations: {total}", ink, value_font)
    txt(650, y + 67, f"Success rate: {rate}", green if resolved else yellow, value_font)
    txt(70, y + 126, f"TARGET HIT: {targets}   |   STOP HIT: {stops}", ink, body_font)
    txt(70, y + 158, f"OPEN: {active}   |   EXPIRED: {expired}", muted, body_font)
    y += 190 + gap

    card(y, 72)
    txt(66, y + 10, "Current = last recorded price vs entry. Realized = target/stop trigger level vs entry.", muted, small_font)
    txt(66, y + 39, "Modeled outcome; not an executed fill. N/A = unavailable  |  READ_ONLY  |  NO ORDERS", muted, small_font)

    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output

def _send_intraday_report_text(message, max_chars=3800):
    """Send long reports as complete Telegram messages without truncating details."""
    chunks = []
    current = ""

    for line in str(message).splitlines(keepends=True):
        remaining = line
        while remaining:
            available = max_chars - len(current)
            if available <= 0:
                chunks.append(current)
                current = ""
                available = max_chars

            piece = remaining[:available]
            current += piece
            remaining = remaining[len(piece):]

            if len(current) >= max_chars:
                chunks.append(current)
                current = ""

    if current:
        chunks.append(current)

    if not chunks:
        chunks = [""]

    results = []
    for chunk in chunks:
        results.append(send_telegram_message(chunk))

    return all(results)


def send_intraday_daily_report():
    """Finalize today's checked outcomes and send the daily Telegram report."""
    now = datetime.now(NEW_YORK)
    if now.weekday() >= 5:
        return {"success": False, "reason": "Weekend"}

    session_date = now.date()
    finalized = (now.hour * 60 + now.minute) >= (16 * 60 + 10)
    monitor_result = monitor_intraday_recommendation_outcomes(
        expire_at_close=finalized,
    )
    summary = get_intraday_recommendation_summary(session_date)
    message = _daily_report_summary_text(summary)
    if not finalized:
        message = (
            "⏳ LIVE SNAPSHOT — السوق لم يُغلق بعد؛ "
            "التوصيات النشطة لم تُنهَ صلاحيتها.\\n\\n"
            + message
        )

    rolling_sections = [
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "📆 ROLLING PERFORMANCE",
    ]
    for period in (5, 10, 20):
        rolling = get_intraday_recommendation_rolling_summary(
            period,
            through_date=session_date,
        )
        targets = sum(
            int(rolling.get(signal, {}).get("TARGET_HIT", 0))
            for signal in ("BUY", "STRONG BUY")
        )
        stops = sum(
            int(rolling.get(signal, {}).get("STOP_HIT", 0))
            for signal in ("BUY", "STRONG BUY")
        )
        total = sum(
            int(rolling.get(signal, {}).get("total", 0))
            for signal in ("BUY", "STRONG BUY")
        )
        resolved = targets + stops
        rate = f"{targets / resolved * 100:.1f}%" if resolved else "N/A"
        rolling_sections.append(
            f"Latest {period} sessions with recommendations "
            f"({rolling.get('sessions_count', 0)} sessions, "
            f"{rolling.get('from_date') or 'N/A'} to {rolling.get('to_date') or 'N/A'}): "
            f"{total} recs | Targets {targets} | Stops {stops} | Success {rate}"
        )

    message += "\\n\\n" + "\\n".join(
        _recommendation_details_text(session_date, report_time=now)
    )
    message += "\\n" + "\\n".join(rolling_sections)

    photo_sent = False
    try:
        try:
            image_recommendations = get_intraday_recommendations(
                session_date=session_date,
                limit=1000,
            )
        except Exception:
            logger.exception("Could not load daily recommendations for image.")
            image_recommendations = []

        photo = create_intraday_daily_report_image(
            summary,
            finalized=finalized,
            recommendations=image_recommendations,
        )
        photo_sent = send_telegram_photo(
            photo,
            caption=f"INTRADAY DAILY PERFORMANCE | {session_date}",
        )
    except Exception:
        logger.exception("Daily performance image generation failed.")

    message_sent = _send_intraday_report_text(message)
    result = {
        "success": bool(photo_sent or message_sent),
        "photo_sent": photo_sent,
        "message_sent": message_sent,
        "monitor": monitor_result,
        "summary": summary,
    }
    logger.info("Intraday daily report result: %s", result)
    return result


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
# PROTECTED TELEGRAM WEBHOOK
# ==========================================================

@app.route("/telegram/webhook", methods=["POST"])
def telegram_webhook():

    if not TELEGRAM_WEBHOOK_SECRET:
        return jsonify({
            "success": False,
            "error": "Telegram webhook secret is not configured.",
        }), 503

    supplied_secret = request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token", ""
    )

    if not hmac.compare_digest(
        supplied_secret,
        TELEGRAM_WEBHOOK_SECRET,
    ):
        return jsonify({
            "success": False,
            "error": "Unauthorized.",
        }), 401

    update = request.get_json(silent=True)

    if not isinstance(update, dict):
        return jsonify({
            "success": False,
            "error": "Invalid Telegram update.",
        }), 400

    try:
        handle_telegram_update(update)

    except Exception:
        logger.exception("Telegram webhook update failed.")

        # Return 200 to avoid repeated delivery of a
        # malformed or failed update.
        return jsonify({
            "success": False,
            "error": "Update processing failed.",
        }), 200

    return jsonify({"success": True}), 200


# ==========================================================
# TELEGRAM WEBHOOK REGISTRATION
# ==========================================================

def register_telegram_webhook():

    global TELEGRAM_WEBHOOK_REGISTERED

    TELEGRAM_WEBHOOK_REGISTERED = False

    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_WEBHOOK_SECRET:
        logger.warning(
            "Telegram webhook registration skipped: required configuration is missing."
        )
        return False

    allowed_secret_chars = (
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "0123456789_-"
    )

    if (
        len(TELEGRAM_WEBHOOK_SECRET) > 256
        or not all(
            char in allowed_secret_chars
            for char in TELEGRAM_WEBHOOK_SECRET
        )
    ):
        logger.error(
            "Telegram webhook registration skipped: webhook secret format is invalid."
        )
        return False

    try:
        response = requests.post(
            f"{TELEGRAM_API}/setWebhook",
            json={
                "url": TELEGRAM_WEBHOOK_URL,
                "allowed_updates": ["message"],
                "drop_pending_updates": False,
                "secret_token": TELEGRAM_WEBHOOK_SECRET,
            },
            timeout=20,
        )

        response.raise_for_status()
        result = response.json()

        if result.get("ok") is True and result.get("result") is True:
            TELEGRAM_WEBHOOK_REGISTERED = True
            logger.info("Telegram webhook registered successfully.")
            return True

        logger.error(
            "Telegram webhook registration was rejected by Telegram."
        )
        return False

    except Exception:
        logger.exception("Telegram webhook registration failed.")
        return False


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
# PROTECTED ODR HISTORY AND SIX-MONTH BACKTEST
# ==========================================================

@app.route("/intraday/odr/history", methods=["GET"])
def odr_history():
    if not INTRADAY_SHARED_SECRET:
        return jsonify({"success": False, "error": "Server secret is not configured."}), 503
    supplied_secret = request.headers.get("X-Intraday-Secret", "")
    if not hmac.compare_digest(supplied_secret, INTRADAY_SHARED_SECRET):
        return jsonify({"success": False, "error": "Unauthorized."}), 401
    try:
        rows = get_odr_observations(limit=500)
        return app.response_class(
            json.dumps({"success": True, "records": rows}, default=str),
            mimetype="application/json",
        )
    except Exception as exc:
        logger.exception("ODR history read failed.")
        return jsonify({"success": False, "error": str(exc)[:400]}), 500


def _run_odr_backtest_job(job_id, symbols):
    def on_progress(update):
        now_text = datetime.now(NEW_YORK).isoformat()
        event = update.get("event", "symbol_complete")
        if event == "symbol_complete":
            try:
                save_odr_backtest_symbol(
                    job_id, update["current_symbol"],
                    "completed" if update.get("coverage_ok") else "coverage_gap",
                    coverage=update.get("coverage"), result=update.get("result"),
                )
            except Exception:
                logger.exception("ODR per-symbol persistence failed job=%s symbol=%s",
                                 job_id, update.get("current_symbol"))
        with ODR_BACKTEST_LOCK:
            job = ODR_BACKTEST_JOBS.get(job_id)
            if job is None:
                return
            progress = dict(job.get("progress", {}))
            progress["completed"] = update.get("completed", progress.get("completed", 0))
            progress["total"] = update.get("total", progress.get("total", len(job.get("symbols", []))))
            progress["current_symbol"] = update.get("current_symbol", progress.get("current_symbol"))
            progress["phase"] = update.get("phase", progress.get("phase", "starting"))
            if event == "symbol_started":
                progress["page"] = 0
                progress["pages_received"] = 0
                progress["bars_received"] = 0
            else:
                progress["page"] = update.get("page", progress.get("page"))
                progress["pages_received"] = update.get("pages_received", progress.get("pages_received", 0))
                progress["bars_received"] = update.get("bars_received", progress.get("bars_received", 0))
            progress["last_page_seconds"] = update.get("elapsed_seconds", progress.get("last_page_seconds"))
            if event == "symbol_complete":
                progress["coverage_ok_count"] = progress.get("coverage_ok_count", 0) + int(update.get("coverage_ok", False))
                progress["coverage_gap_count"] = progress.get("coverage_gap_count", 0) + int(not update.get("coverage_ok", False))
                progress["trades_found"] = progress.get("trades_found", 0) + int(update.get("symbol_trades", 0))
                progress["last_error"] = update.get("error")
                progress["phase"] = "symbol_complete"
            job["progress"] = progress
            job["updated_at"] = now_text
        logger.info("ODR activity job=%s event=%s symbol=%s page=%s pages=%s bars=%s",
                    job_id, event, update.get("current_symbol"), update.get("page"),
                    update.get("pages_received"), update.get("bars_received"))
        if event == "symbol_complete" and (
            update.get("completed") == 1 or update.get("completed") % 5 == 0
            or update.get("completed") == update.get("total")
        ):
            send_telegram_message(
                f"⏳ ODR progress: {update['completed']}/{update['total']} stocks\n"
                f"Current: {update['current_symbol']}\n"
                f"Coverage OK: {progress['coverage_ok_count']} | Gaps: {progress['coverage_gap_count']}\n"
                f"Job: {job_id}",
                chat_id=TELEGRAM_CHAT_ID,
            )
    try:
        result = run_odr_six_month_backtest(symbols, progress_callback=on_progress)
        status = "completed" if result.get("success") else "completed_with_coverage_gaps"
        with ODR_BACKTEST_LOCK:
            previous = ODR_BACKTEST_JOBS.get(job_id, {})
            ODR_BACKTEST_JOBS[job_id] = {
                **previous, "status": status, "result": result,
                "updated_at": datetime.now(NEW_YORK).isoformat(),
            }
        win_rate = result.get("win_rate_pct")
        expectancy = result.get("expectancy_pct_per_trade")
        average = result.get("average_return_pct")
        failed_rate = result.get("failed_signal_rate_pct")
        average_mfe = result.get("average_mfe_pct")
        average_mae = result.get("average_mae_pct")
        average_target_time = result.get("average_time_to_target_minutes")
        lines = [
            "📊 ODR — SIX-MONTH BACKTEST",
            "━━━━━━━━━━━━━━━━━━━━",
            "Symbols requested: " + str(result.get("symbols_requested")),
            "Symbols with full coverage: " + str(result.get("symbols_backtested")),
            "Coverage gaps: " + str(len(result.get("coverage_errors", []))),
            "Feed: " + str(result.get("feed")),
            "Trades: " + str(result.get("total_trades")),
            "Resolved: " + str(result.get("resolved_trades")),
            "🎯 Targets: " + str(result.get("target_hits")),
            "🛑 Stops: " + str(result.get("stop_hits")),
            "⌛ Expired: " + str(result.get("expired")),
            "Win rate: " + (str(win_rate) + "%" if win_rate is not None else "N/A"),
            "Failed-signal proxy (stops/resolved): " + (str(failed_rate) + "%" if failed_rate is not None else "N/A"),
            "Expectancy (net): " + (str(expectancy) + "%" if expectancy is not None else "N/A"),
            "Average net return: " + (str(average) + "%" if average is not None else "N/A"),
            "Average MFE: " + (str(average_mfe) + "%" if average_mfe is not None else "N/A"),
            "Average MAE: " + (str(average_mae) + "%" if average_mae is not None else "N/A"),
            "Average time to target: " + (str(average_target_time) + " min" if average_target_time is not None else "N/A"),
            "Slippage/side: " + str(result.get("slippage_bps_per_side")) + " bps",
            "Fees/side: " + str(result.get("fee_bps_per_side")) + " bps",
            "",
            "Confidence buckets: " + json.dumps(result.get("confidence_breakdown", {}), ensure_ascii=False),
            "Results include configured costs; they are historical simulations, not actual fills.",
            "ODR only | READ_ONLY | No orders submitted.",
        ]
        if result.get("coverage_errors"):
            lines.append("Coverage notes:")
            for item in result["coverage_errors"][:3]:
                lines.append(str(item.get("symbol", "N/A")) + ": " + str(item.get("error", "Insufficient six-month coverage")))
        send_telegram_message("\n".join(lines), chat_id=TELEGRAM_CHAT_ID)
    except Exception as exc:
        logger.exception("ODR six-month backtest job failed.")
        with ODR_BACKTEST_LOCK:
            previous = ODR_BACKTEST_JOBS.get(job_id, {})
            ODR_BACKTEST_JOBS[job_id] = {
                **previous, "status": "failed", "error": str(exc)[:500],
                "updated_at": datetime.now(NEW_YORK).isoformat(),
            }
        send_telegram_message(
            "❌ تعذر إكمال اختبار ODR. راجع سجل Render.\n" + str(exc)[:300],
            chat_id=TELEGRAM_CHAT_ID,
        )


@app.route("/intraday/odr/backtest", methods=["POST"])
def odr_backtest():
    if not INTRADAY_SHARED_SECRET:
        return jsonify({"success": False, "error": "Server secret is not configured."}), 503
    supplied_secret = request.headers.get("X-Intraday-Secret", "")
    if not hmac.compare_digest(supplied_secret, INTRADAY_SHARED_SECRET):
        return jsonify({"success": False, "error": "Unauthorized."}), 401
    payload = request.get_json(silent=True) or {}
    symbols = payload.get("symbols", DEFAULT_SYMBOLS)
    if not isinstance(symbols, list) or not symbols:
        return jsonify({"success": False, "error": "symbols must be a non-empty list."}), 400
    if len(symbols) > 30:
        return jsonify({"success": False, "error": "Maximum 30 symbols per backtest."}), 400
    with ODR_BACKTEST_LOCK:
        for existing_id, job in ODR_BACKTEST_JOBS.items():
            if job.get("status") in ("queued", "running"):
                return jsonify({
                    "success": False, "status": job.get("status"),
                    "job_id": existing_id, "error": "An ODR backtest is already running.",
                }), 409
        job_id = uuid.uuid4().hex
        ODR_BACKTEST_JOBS[job_id] = {
            "status": "running", "symbols": [str(s).upper() for s in symbols],
            "started_at": datetime.now(NEW_YORK).isoformat(),
        }
    worker = threading.Thread(
        target=_run_odr_backtest_job,
        args=(job_id, symbols),
        name="odr-six-month-backtest",
        daemon=True,
    )
    worker.start()
    return jsonify({
        "success": True, "status": "running", "job_id": job_id,
        "symbols_requested": len(symbols),
        "status_url": "/intraday/odr/backtest/" + job_id,
    }), 202


@app.route("/intraday/odr/backtest/<job_id>", methods=["GET"])
def odr_backtest_status(job_id):
    if not INTRADAY_SHARED_SECRET:
        return jsonify({"success": False, "error": "Server secret is not configured."}), 503
    supplied_secret = request.headers.get("X-Intraday-Secret", "")
    if not hmac.compare_digest(supplied_secret, INTRADAY_SHARED_SECRET):
        return jsonify({"success": False, "error": "Unauthorized."}), 401
    with ODR_BACKTEST_LOCK:
        job = ODR_BACKTEST_JOBS.get(job_id)
    if job is None:
        return jsonify({"success": False, "error": "Backtest job not found; it may have been cleared by a service restart."}), 404
    return app.response_class(
        json.dumps({"success": True, "job_id": job_id, **job}, default=str),
        mimetype="application/json",
    )


# ==========================================================
# READ-ONLY ODR API V1 (FOR EXTERNAL ANALYSIS CLIENTS)
# ==========================================================

def _odr_api_auth_error():
    """Return an auth error response, or None when access is authorized."""
    if not INTRADAY_READ_API_SECRET:
        return jsonify({
            "success": False,
            "error": "Read-only API secret is not configured.",
        }), 503

    supplied_secret = request.headers.get("X-Intraday-Secret", "")
    if not hmac.compare_digest(supplied_secret, INTRADAY_READ_API_SECRET):
        return jsonify({
            "success": False,
            "error": "Unauthorized.",
        }), 401

    return None


def _odr_api_valid_job_id(job_id):
    return (
        isinstance(job_id, str)
        and len(job_id) == 32
        and all(char in "0123456789abcdef" for char in job_id.lower())
    )


def _odr_api_read_symbol_rows(job_id, limit=30, offset=0, symbol=None):
    """Read only persisted ODR symbol outcomes from the Intraday Neon database."""
    import intraday_state as state

    sql = """
        SELECT job_id, symbol, status, coverage, result, updated_at
        FROM intraday_odr_backtest_symbols
        WHERE job_id = %s
    """
    params = [job_id]

    if symbol:
        sql += " AND symbol = %s"
        params.append(symbol)

    sql += " ORDER BY symbol LIMIT %s OFFSET %s"
    params.extend([int(limit), int(offset)])

    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            return cur.fetchall()


def _odr_api_symbol_summary(row):
    result = row.get("result") or {}
    trades = result.get("trades") or []
    counts = {}
    for trade in trades:
        status = str(trade.get("status") or "UNKNOWN").upper()
        counts[status] = counts.get(status, 0) + 1

    return {
        "symbol": row.get("symbol"),
        "status": row.get("status"),
        "coverage": row.get("coverage") or {},
        "trades_count": len(trades),
        "trade_status_counts": counts,
        "sessions": result.get("sessions"),
        "bars": result.get("bars"),
        "updated_at": row.get("updated_at"),
    }


@app.route("/api/v1/intraday/odr/jobs", methods=["GET"])
def odr_api_list_jobs():
    """List current in-memory jobs and jobs with persisted per-symbol results."""
    auth_error = _odr_api_auth_error()
    if auth_error:
        return auth_error

    try:
        import intraday_state as state
        limit = min(max(int(request.args.get("limit", "20")), 1), 50)

        with state._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT job_id,
                           COUNT(*) AS symbols_persisted,
                           COUNT(*) FILTER (WHERE status = 'completed') AS symbols_completed,
                           COUNT(*) FILTER (WHERE status = 'coverage_gap') AS symbols_with_gaps,
                           MAX(updated_at) AS last_updated
                    FROM intraday_odr_backtest_symbols
                    GROUP BY job_id
                    ORDER BY MAX(updated_at) DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
                persisted = cur.fetchall()

        jobs = {
            row["job_id"]: {
                "job_id": row["job_id"],
                "symbols_persisted": row["symbols_persisted"],
                "symbols_completed": row["symbols_completed"],
                "symbols_with_gaps": row["symbols_with_gaps"],
                "last_updated": row["last_updated"],
                "status": "results_persisted",
            }
            for row in persisted
        }

        with ODR_BACKTEST_LOCK:
            memory_jobs = [
                (job_id, dict(job))
                for job_id, job in ODR_BACKTEST_JOBS.items()
            ]

        for job_id, job in memory_jobs:
            item = jobs.setdefault(job_id, {"job_id": job_id})
            item.update({
                "status": job.get("status"),
                "started_at": job.get("started_at"),
                "updated_at": job.get("updated_at"),
                "progress": job.get("progress", {}),
                "symbols_requested": len(job.get("symbols", [])),
            })
            if job.get("result"):
                item["result_summary"] = {
                    key: job["result"].get(key)
                    for key in (
                        "symbols_requested", "symbols_backtested",
                        "total_trades", "resolved_trades", "target_hits",
                        "stop_hits", "expired", "win_rate_pct",
                        "expectancy_pct_per_trade", "average_return_pct",
                        "coverage_errors",
                    )
                }

        ordered = sorted(
            jobs.values(),
            key=lambda item: str(
                item.get("updated_at") or item.get("last_updated") or ""
            ),
            reverse=True,
        )[:limit]

        return jsonify({
            "success": True,
            "api_version": "1",
            "execution_mode": "READ_ONLY",
            "orders_submitted": 0,
            "jobs": ordered,
        }), 200

    except Exception as exc:
        logger.exception("ODR API job listing failed.")
        return jsonify({
            "success": False,
            "error": str(exc)[:300],
        }), 500


@app.route("/api/v1/intraday/odr/jobs/<job_id>", methods=["GET"])
def odr_api_get_job(job_id):
    """Get job progress plus a durable summary of per-symbol Neon results."""
    auth_error = _odr_api_auth_error()
    if auth_error:
        return auth_error

    if not _odr_api_valid_job_id(job_id):
        return jsonify({"success": False, "error": "Invalid job_id."}), 400

    try:
        rows = _odr_api_read_symbol_rows(job_id, limit=30, offset=0)
        with ODR_BACKTEST_LOCK:
            memory_job = ODR_BACKTEST_JOBS.get(job_id)
            memory_job = dict(memory_job) if memory_job else None

        if memory_job is None and not rows:
            return jsonify({
                "success": False,
                "error": "Job not found in memory or persisted results.",
            }), 404

        result = {
            "success": True,
            "api_version": "1",
            "job_id": job_id,
            "execution_mode": "READ_ONLY",
            "orders_submitted": 0,
            "symbols_persisted": len(rows),
            "symbols": [
                _odr_api_symbol_summary(row)
                for row in rows
            ],
        }

        if memory_job:
            result.update({
                "status": memory_job.get("status"),
                "started_at": memory_job.get("started_at"),
                "updated_at": memory_job.get("updated_at"),
                "symbols_requested": len(memory_job.get("symbols", [])),
                "progress": memory_job.get("progress", {}),
                "error": memory_job.get("error"),
            })
            if memory_job.get("result"):
                result["result"] = memory_job["result"]
        else:
            result["status"] = "persisted_results_available"

        return app.response_class(
            json.dumps(result, default=str),
            mimetype="application/json",
        ), 200

    except Exception as exc:
        logger.exception("ODR API job read failed.")
        return jsonify({
            "success": False,
            "error": str(exc)[:300],
        }), 500


@app.route("/api/v1/intraday/odr/jobs/<job_id>/symbols", methods=["GET"])
def odr_api_list_job_symbols(job_id):
    """List persisted per-symbol coverage and trade summaries."""
    auth_error = _odr_api_auth_error()
    if auth_error:
        return auth_error

    if not _odr_api_valid_job_id(job_id):
        return jsonify({"success": False, "error": "Invalid job_id."}), 400

    try:
        limit = min(max(int(request.args.get("limit", "30")), 1), 30)
        offset = min(max(int(request.args.get("offset", "0")), 0), 1000)
        rows = _odr_api_read_symbol_rows(
            job_id, limit=limit, offset=offset
        )
        return app.response_class(
            json.dumps({
                "success": True,
                "api_version": "1",
                "job_id": job_id,
                "count": len(rows),
                "symbols": [
                    _odr_api_symbol_summary(row)
                    for row in rows
                ],
                "execution_mode": "READ_ONLY",
                "orders_submitted": 0,
            }, default=str),
            mimetype="application/json",
        ), 200
    except Exception as exc:
        logger.exception("ODR API symbol listing failed.")
        return jsonify({
            "success": False,
            "error": str(exc)[:300],
        }), 500


@app.route("/api/v1/intraday/odr/jobs/<job_id>/symbols/<symbol>", methods=["GET"])
def odr_api_get_job_symbol(job_id, symbol):
    """Read one complete persisted symbol result, including its simulated trades."""
    auth_error = _odr_api_auth_error()
    if auth_error:
        return auth_error

    if not _odr_api_valid_job_id(job_id):
        return jsonify({"success": False, "error": "Invalid job_id."}), 400

    symbol = str(symbol or "").strip().upper()
    if (
        not symbol
        or len(symbol) > 16
        or not all(char.isalnum() or char in ".-" for char in symbol)
    ):
        return jsonify({"success": False, "error": "Invalid symbol."}), 400

    try:
        rows = _odr_api_read_symbol_rows(
            job_id, limit=1, offset=0, symbol=symbol
        )
        if not rows:
            return jsonify({
                "success": False,
                "error": "No persisted result for this symbol and job.",
            }), 404

        row = rows[0]
        return app.response_class(
            json.dumps({
                "success": True,
                "api_version": "1",
                "job_id": job_id,
                "symbol": symbol,
                "status": row.get("status"),
                "coverage": row.get("coverage") or {},
                "result": row.get("result") or {},
                "updated_at": row.get("updated_at"),
                "execution_mode": "READ_ONLY",
                "orders_submitted": 0,
            }, default=str),
            mimetype="application/json",
        ), 200
    except Exception as exc:
        logger.exception("ODR API symbol result read failed.")
        return jsonify({
            "success": False,
            "error": str(exc)[:300],
        }), 500



# ==========================================================
# READ-ONLY MCP SERVER (CHATGPT CUSTOM CONNECTOR)
# ==========================================================

ODR_MCP_TOOLS = [
    {
        "name": "list_odr_backtest_jobs",
        "description": "List recent ODR backtests and their current progress. Read-only; does not start a backtest.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 50}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_odr_backtest_job",
        "description": "Read the status, progress, and persisted symbol summaries for one ODR backtest.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "pattern": "^[a-fA-F0-9]{32}$"}
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_odr_backtest_symbols",
        "description": "List persisted ODR results and coverage summaries for each symbol in a backtest.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "pattern": "^[a-fA-F0-9]{32}$"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30},
                "offset": {"type": "integer", "minimum": 0, "maximum": 1000},
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_odr_backtest_symbol_result",
        "description": "Read the full persisted historical simulation and trades for one symbol in an ODR backtest.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "pattern": "^[a-fA-F0-9]{32}$"},
                "symbol": {"type": "string", "minLength": 1, "maxLength": 16},
            },
            "required": ["job_id", "symbol"],
            "additionalProperties": False,
        },
    },
]


def _odr_mcp_auth_error():
    """Require a dedicated bearer token; never accept the action-capable shared secret."""
    if not INTRADAY_READ_API_SECRET:
        return jsonify({
            "error": "Read-only MCP credential is not configured."
        }), 503

    authorization = request.headers.get("Authorization", "")
    prefix = "Bearer "
    supplied = (
        authorization[len(prefix):].strip()
        if authorization.startswith(prefix)
        else ""
    )
    if not hmac.compare_digest(supplied, INTRADAY_READ_API_SECRET):
        return jsonify({"error": "Unauthorized."}), 401

    return None


def _odr_mcp_call_read_view(view, path, args):
    """Reuse the tested GET-only REST views without exposing write routes."""
    query = {}
    if view is odr_api_list_jobs:
        query = {"limit": str(args.get("limit", 20))}
        view_args = ()
    elif view is odr_api_get_job:
        view_args = (args["job_id"],)
    elif view is odr_api_list_job_symbols:
        query = {
            "limit": str(args.get("limit", 30)),
            "offset": str(args.get("offset", 0)),
        }
        view_args = (args["job_id"],)
    else:
        view_args = (args["job_id"], args["symbol"])

    with app.test_request_context(
        path,
        method="GET",
        query_string=query,
        headers={"X-Intraday-Secret": INTRADAY_READ_API_SECRET},
    ):
        response_value = view(*view_args)
        if isinstance(response_value, tuple):
            response, status_code = response_value
        else:
            response, status_code = response_value, 200
        payload = response.get_json(silent=True)
        if payload is None:
            payload = {"success": False, "error": "Unexpected API response."}
        return payload, status_code


@app.route("/mcp", methods=["POST"])
def intraday_readonly_mcp():
    """Stateless Streamable HTTP MCP endpoint exposing only ODR read tools."""
    auth_error = _odr_mcp_auth_error()
    if auth_error:
        return auth_error

    message = request.get_json(silent=True)
    if not isinstance(message, dict):
        return jsonify({
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32700, "message": "Invalid JSON-RPC request."},
        }), 400

    request_id = message.get("id")
    method = message.get("method")

    if method == "notifications/initialized":
        return "", 202

    if method == "initialize":
        return jsonify({
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {
                    "tools": {"listChanged": False}
                },
                "serverInfo": {
                    "name": "intraday-odr-readonly",
                    "version": "1.0.0",
                },
                "instructions": (
                    "This server exposes historical ODR backtest data only. "
                    "All tools are read-only. It cannot start scans, start backtests, "
                    "change settings, or submit trading orders."
                ),
            },
        }), 200

    if method == "ping":
        return jsonify({
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {},
        }), 200

    if method == "tools/list":
        return jsonify({
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"tools": ODR_MCP_TOOLS},
        }), 200

    if method != "tools/call":
        return jsonify({
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32601, "message": "Method not found."},
        }), 200

    params = message.get("params") or {}
    tool_name = params.get("name")
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        arguments = {}

    dispatch = {
        "list_odr_backtest_jobs": (
            odr_api_list_jobs,
            "/api/v1/intraday/odr/jobs",
            set(),
        ),
        "get_odr_backtest_job": (
            odr_api_get_job,
            "/api/v1/intraday/odr/jobs/{job_id}",
            {"job_id"},
        ),
        "list_odr_backtest_symbols": (
            odr_api_list_job_symbols,
            "/api/v1/intraday/odr/jobs/{job_id}/symbols",
            {"job_id"},
        ),
        "get_odr_backtest_symbol_result": (
            odr_api_get_job_symbol,
            "/api/v1/intraday/odr/jobs/{job_id}/symbols/{symbol}",
            {"job_id", "symbol"},
        ),
    }

    if tool_name not in dispatch:
        return jsonify({
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32602, "message": "Unknown read-only tool."},
        }), 200

    view, path_template, required = dispatch[tool_name]
    if not required.issubset(arguments):
        return jsonify({
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32602, "message": "Missing required tool arguments."},
        }), 200

    path = path_template.format(**{
        key: str(arguments.get(key, ""))
        for key in ("job_id", "symbol")
    })

    try:
        payload, status_code = _odr_mcp_call_read_view(
            view, path, arguments
        )
        text_payload = json.dumps(payload, default=str, ensure_ascii=False)
        return jsonify({
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{"type": "text", "text": text_payload}],
                "structuredContent": payload,
                "isError": status_code >= 400,
            },
        }), 200
    except Exception as exc:
        logger.exception("Read-only ODR MCP tool call failed.")
        return jsonify({
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{
                    "type": "text",
                    "text": json.dumps({
                        "success": False,
                        "error": str(exc)[:300],
                    }),
                }],
                "isError": True,
            },
        }), 200


@app.route("/api/v1/openapi.json", methods=["GET"])
def intraday_read_api_openapi():
    """Publish the read-only API contract without exposing credentials."""
    return jsonify({
        "openapi": "3.0.3",
        "info": {
            "title": "Intraday Intelligence Read-Only API",
            "version": "1.0.0",
            "description": "Read-only ODR backtest progress and persisted historical results. No trading actions.",
        },
        "servers": [{"url": request.host_url.rstrip("/")}],
        "security": [{"IntradaySecret": []}],
        "components": {
            "securitySchemes": {
                "IntradaySecret": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-Intraday-Secret",
                }
            }
        },
        "paths": {
            "/api/v1/intraday/odr/jobs": {
                "get": {
                    "summary": "List ODR backtest jobs",
                    "parameters": [{
                        "name": "limit", "in": "query", "schema": {
                            "type": "integer", "minimum": 1, "maximum": 50
                        }
                    }],
                    "responses": {"200": {"description": "Job list"}},
                }
            },
            "/api/v1/intraday/odr/jobs/{job_id}": {
                "get": {
                    "summary": "Read ODR job status and progress",
                    "parameters": [{
                        "name": "job_id", "in": "path", "required": True,
                        "schema": {"type": "string", "pattern": "^[a-fA-F0-9]{32}$"}
                    }],
                    "responses": {"200": {"description": "Job status"}},
                }
            },
            "/api/v1/intraday/odr/jobs/{job_id}/symbols": {
                "get": {
                    "summary": "List persisted per-symbol results",
                    "parameters": [{
                        "name": "job_id", "in": "path", "required": True,
                        "schema": {"type": "string"}
                    }],
                    "responses": {"200": {"description": "Per-symbol summaries"}},
                }
            },
            "/api/v1/intraday/odr/jobs/{job_id}/symbols/{symbol}": {
                "get": {
                    "summary": "Read full result for one symbol",
                    "parameters": [
                        {"name": "job_id", "in": "path", "required": True, "schema": {"type": "string"}},
                        {"name": "symbol", "in": "path", "required": True, "schema": {"type": "string"}}
                    ],
                    "responses": {"200": {"description": "Full symbol result"}},
                }
            }
        }
    })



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
        "version": "1.7-odr",
        "status": "running",
        "odr_enabled": True,
        "odr_storage": "intraday_odr_observations",
        "odr_data_feed": os.getenv("ALPACA_DATA_FEED", "iex").lower(),
        "execution_mode": "READ_ONLY",
        "orders_submitted": 0,
        "scheduler_enabled": ENABLE_SCHEDULER,
        "scheduler_running": (
            scheduler is not None and scheduler.running
        ),
        "telegram_webhook_configured": bool(
            TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET
        ),
        "telegram_webhook_registered": TELEGRAM_WEBHOOK_REGISTERED,
        "telegram_menu_enabled": True,
        "market_timezone": "America/New_York",
        "scan_schedule": "Weekdays, every 5 minutes, 09:30-16:00; daily report 16:15 New York",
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

        # SESSION BASELINE: 09:25 NEW YORK TIME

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

        # OPENING SCANS: 09:30 TO 09:55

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

        # REGULAR SCANS: 10:00 TO 15:55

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

        # FINAL SCAN: 16:00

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

        # DAILY OUTCOME REPORT: 16:15 NEW YORK TIME
        new_scheduler.add_job(
            send_intraday_daily_report,
            CronTrigger(
                day_of_week="mon-fri",
                hour=16,
                minute=15,
                timezone=NEW_YORK,
            ),
            id="intraday_daily_performance_report",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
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
    odr_storage_result = initialize_odr_storage()
    logger.info("ODR storage initialization: %s", odr_storage_result)
except Exception:
    logger.exception("ODR storage initialization failed; ODR persistence is unavailable.")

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


register_telegram_webhook()

if ENABLE_SCHEDULER:
    start_scheduler()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "10000")),
    )
