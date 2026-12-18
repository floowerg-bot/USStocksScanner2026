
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

PROCESS MODEL:
- Gunicorn preload_app must remain disabled; the scheduler and migration warm-up are process-local.

SCHEDULER:
- Session boundaries and early closes: Alpaca market calendar
- Session baseline: five minutes before the official open
- BUY and ODR scans: every five minutes from the official open until close
- Opening and closing reports: relative to the official session
- No overlapping scans
- Missed jobs are not accumulated
"""

import os
import json
import logging
import math
import threading
import time
import uuid
import hmac
import io
from datetime import datetime, timedelta
from PIL import Image, ImageDraw, ImageFont
import requests
from flask import Flask, jsonify, request
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from intraday_scheduler_monitor import (
    attach_scheduler_observability,
    log_scheduler_jobs,
)
from zoneinfo import ZoneInfo

from intraday_ticker_input import parse_ticker_request
from intraday_alert_controls import (initialize_alert_controls, get_preferences, set_show_indicators, filter_new_alerts, record_alerts_sent, is_alert_ready)
from intraday_reports import create_opening_report_image, create_closing_report_image
from intraday_report_archive import (
    initialize_report_archive,
    new_report_access_token,
    save_report_archive,
    get_report_archive,
    claim_report_delivery,
    complete_report_delivery,
)

from intraday_engine import (
    scan_watchlist,
    summarize_scan_coverage,
    summarize_scan_runtime,
    capture_intraday_session_start,
    get_stock_bars,
    remove_unclosed_candle,
    DEFAULT_SYMBOLS,
    get_market_session,
)
from odr_alert_delivery import (process_odr_alert_delivery, odr_user_alert_signal, ODR_USER_ALERTS_ENABLED, odr_report_visible_rows)
from intraday_odr_diagnostics import (
    initialize_odr_diagnostics,
    persist_odr_scan_diagnostics,
)
from intraday_odr import (
    initialize_odr_storage,
    scan_odr_market,
    format_odr_alert,
    monitor_odr_outcomes,
    get_odr_observations,
    get_pending_odr_alerts,
    record_odr_alert_sent,
    claim_odr_alert_delivery,
    finish_odr_alert_delivery,
    recover_stale_odr_alert_claims,
    run_odr_six_month_backtest,
    save_odr_backtest_symbol,
)
from twelvedata_ibm_test import run_ibm_source_comparison
from intraday_state import initialize_intraday_state
from intraday_diagnostics import (
    initialize_intraday_diagnostics,
    persist_intraday_scan_diagnostics,
)
from intraday_tasks import (initialize_task_store, create_task, update_task_progress, finish_task, get_task_reference, get_task_by_reference)
from intraday_recommendations import (
    initialize_intraday_recommendations,
    save_intraday_recommendations,
    finalize_intraday_recommendation_event_migration,
    get_intraday_recommendations,
    get_intraday_recommendation_summary,
    get_intraday_recommendation_rolling_summary,
    get_intraday_recommendations,
    update_intraday_recommendation_outcomes,
    backfill_missing_intraday_outcome_metrics,
    save_intraday_recommendation_deliveries,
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
TASK_REGISTRY_SHARED_SECRET = os.getenv("TASK_REGISTRY_SHARED_SECRET", "").strip()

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
odr_scan_lock = threading.Lock()
ODR_BACKTEST_LOCK = threading.Lock()
ODR_BACKTEST_JOBS = {}
TWELVE_DATA_IBM_TEST_LOCK = threading.Lock()

# Gunicorn preload_app=False is required: this scheduler and its migration gate are process-local.
scheduler = None
scheduler_lock = threading.Lock()

TELEGRAM_WEBHOOK_REGISTERED = False
EVENT_MIGRATION_READY = False
ROLLOUT_WARMUP_SECONDS = 75
TELEGRAM_WEBHOOK_URL = (
    "https://intraday-engine.onrender.com/telegram/webhook"
)


# ==========================================================
# TELEGRAM MENU
# ==========================================================

def get_chat_language(chat_id=None):
    """The user-facing Intraday interface is Arabic-only."""
    return "ar"


def menu_items(chat_id=None):
    english = get_chat_language(chat_id) == "en"
    labels = {
        "scan": "📡 Market Scan" if english else "📡 فحص السوق",
        "recommendations": "💡 Recommendations" if english else "💡 التوصيات",
        "analyze": "🔎 Analyze Stock" if english else "🔎 تحليل سهم",
        "positions": "📂 Open Positions" if english else "📂 الصفقات المفتوحة",
        "history": "📚 Recommendation History" if english else "📚 سجل التوصيات",
        "performance": "📊 Performance" if english else "📊 الأداء والإحصائيات",
        "watchlist": "⭐ Watchlist" if english else "⭐ قائمة المراقبة",
        "settings": "⚙️ Settings" if english else "⚙️ الإعدادات",
        "daily_report": "📄 Daily Report" if english else "📄 التقرير اليومي",
        "system": "🖥 System Status" if english else "🖥 حالة النظام",
    }
    return {label: action for action, label in labels.items()}


def telegram_main_keyboard(chat_id=None):
    """Return a persistent single-language Telegram keyboard."""
    labels = menu_items(chat_id)
    by_action = {action: label for label, action in labels.items()}
    return {
        "keyboard": [
            [{"text": by_action["scan"]}, {"text": by_action["recommendations"]}],
            [{"text": by_action["analyze"]}, {"text": by_action["positions"]}],
            [{"text": by_action["history"]}, {"text": by_action["performance"]}],
            [{"text": by_action["watchlist"]}, {"text": by_action["settings"]}],
            [{"text": by_action["daily_report"]}, {"text": by_action["system"]}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
        "one_time_keyboard": False,
    }


def main_menu_message(chat_id=None):
    if get_chat_language(chat_id) == "en":
        return (
            "📊 INTRADAY INTELLIGENCE\n"
            "━━━━━━━━━━━━━━━━\n"
            "Welcome to Intraday Intelligence.\n\n"
            "Choose a service from the menu.\n\n"
            "🔒 Execution Mode: READ_ONLY\n"
            "🚫 No automatic trading orders."
        )
    return (
        "📊 INTRADAY INTELLIGENCE\n"
        "━━━━━━━━━━━━━━━━\n"
        "مرحباً بك في نظام التداول اللحظي.\n\n"
        "اختر الخدمة من القائمة.\n\n"
        "🔒 وضع التشغيل: قراءة فقط\n"
        "🚫 لا توجد أوامر تداول تلقائية."
    )


def menu_placeholder(action, chat_id=None):
    english = get_chat_language(chat_id) == "en"
    messages = {
        "scan": "📡 Market Scan\n\nThis feature is not connected yet; no scan was started." if english else "📡 فحص السوق\n\nهذه الخدمة غير مرتبطة بعد؛ لم يبدأ أي فحص.",
        "recommendations": "💡 Recommendations\n\nRecommendations display is not connected yet." if english else "💡 التوصيات\n\nعرض التوصيات غير مرتبط بعد.",
        "analyze": "🔎 Analyze Stock\n\nSend a US ticker to analyze, for example ONCO or /ONCO." if english else "🔎 تحليل سهم\n\nأرسل رمز السهم الأمريكي للتحليل، مثل ONCO أو /ONCO.",
        "positions": "📂 Open Positions\n\nThis view is not connected yet." if english else "📂 الصفقات المفتوحة\n\nهذه الشاشة غير مرتبطة بعد.",
        "history": "📚 Recommendation History" if english else "📚 سجل التوصيات",
        "performance": "📊 Performance\n\nThis view is not connected yet." if english else "📊 الأداء والإحصائيات\n\nهذه الشاشة غير مرتبطة بعد.",
        "watchlist": "⭐ Watchlist\n\nThis view is not connected yet." if english else "⭐ قائمة المراقبة\n\nهذه الشاشة غير مرتبطة بعد.",
        "daily_report": "📄 Daily Report" if english else "📄 التقرير اليومي",
        "system": "🖥 System Status\n\nUse /health to check service health." if english else "🖥 حالة النظام\n\nاستخدم /health للتحقق من حالة الخدمة.",
    }
    return messages.get(action, "Please select a service." if english else "اختر خدمة من القائمة.")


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


def format_symbol_recommendation_history(symbol, limit=3):
    """Return recent ENTRY history for one symbol without counting promotions as trades."""
    symbol = str(symbol or "").strip().upper()
    if not symbol:
        return "📚 السجل السابق: رمز غير صالح."

    rows = get_intraday_recommendations(
        limit=1000,
        event_type="ENTRY",
    )
    matches = [
        row for row in rows
        if str(row.get("symbol") or "").strip().upper() == symbol
    ][:max(1, min(int(limit), 5))]

    if not matches:
        return "📚 السجل السابق: لا توجد توصيات محفوظة لهذا السهم."

    labels = {
        "ACTIVE": "نشطة",
        "TARGET_HIT": "حققت الهدف",
        "STOP_HIT": "وصلت إلى وقف الخسارة",
        "EXPIRED": "منتهية",
    }
    lines = ["📚 آخر التوصيات المسجلة لهذا السهم:"]
    for row in matches:
        stamp = row.get("signal_at")
        if hasattr(stamp, "astimezone"):
            stamp = stamp.astimezone(NEW_YORK).strftime("%Y-%m-%d %H:%M")
        elif isinstance(stamp, str):
            try:
                stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(NEW_YORK).strftime("%Y-%m-%d %H:%M")
            except ValueError:
                stamp = "وقت غير متاح"
        else:
            stamp = "وقت غير متاح"
        risk = "مجازة" if row.get("risk_approved") is True else "غير مجازة"
        status = labels.get(str(row.get("status") or "").upper(), "غير محددة")
        lines.append(
            f"• {str(row.get('signal') or 'N/A').upper()} | {stamp} | "
            f"{status} | بوابة المخاطر: {risk}"
        )
    lines.append("هذه سجلات سابقة وليست توصية جديدة.")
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

    if command == "/twelvedata_ibm_test":
        if not TELEGRAM_OWNER_ID or str(chat_id) != str(TELEGRAM_OWNER_ID):
            send_telegram_message("⛔ هذا الأمر متاح للمالك فقط.", chat_id=chat_id)
            return
        if not os.getenv("TWELVE_DATA_API_KEY", "").strip():
            send_telegram_message(
                "❌ مفتاح TWELVE_DATA_API_KEY غير مضبوط في Render. لم يبدأ الاختبار.",
                chat_id=chat_id,
            )
            return
        if not TWELVE_DATA_IBM_TEST_LOCK.acquire(blocking=False):
            send_telegram_message(
                "⏳ اختبار Twelve Data لـ IBM قيد التشغيل بالفعل.",
                chat_id=chat_id,
            )
            return
        send_telegram_message(
            "🧪 بدأ اختبار IBM التاريخي لمدة 6 أشهر.\n"
            "المقارنة: Twelve Data مقابل Alpaca الحالي.\n"
            "قد يستغرق تنزيل بيانات Twelve Data عدة دقائق بسبب حدود الخطة المجانية.\n"
            "🔒 اختبار قراءة فقط — لا تغيير لمصدر ODR ولا أوامر تداول.",
            chat_id=chat_id,
        )
        def run_ibm_test():
            try:
                def progress(event):
                    logger.info(
                        "IBM source comparison progress: %s",
                        {k: v for k, v in event.items() if k != "api_key"},
                    )
                result = run_ibm_source_comparison(progress_callback=progress)
                comparison = result.get("comparison", {})
                ohlcv = comparison.get("ohlcv", {})
                message = (
                    "📊 IBM — SIX-MONTH DATA SOURCE COMPARISON\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"Status: {'SUCCESS' if result.get('success') else 'INCOMPLETE'}\n"
                    f"Period: {result.get('period_start')} → {result.get('period_end')}\n"
                    f"Alpaca feed: {result.get('feed', '').upper()}\n"
                    f"Alpaca: {result.get('alpaca', {}).get('bars', 0):,} bars / "
                    f"{result.get('alpaca', {}).get('sessions', 0)} sessions\n"
                    f"Twelve Data: {result.get('twelve_data', {}).get('bars', 0):,} bars / "
                    f"{result.get('twelve_data', {}).get('sessions', 0)} sessions / "
                    f"{result.get('twelve_data', {}).get('requests', 0)} requests\n"
                    f"Matched timestamps: {comparison.get('overlap_bars', 0):,}\n"
                    f"Alpaca-only bars: {comparison.get('alpaca_only_bars', 0):,}\n"
                    f"Twelve-only bars: {comparison.get('twelve_data_only_bars', 0):,}\n"
                    f"OHLC mean absolute % diff — Open: {ohlcv.get('open', {}).get('mean_abs_difference_pct')}% | "
                    f"High: {ohlcv.get('high', {}).get('mean_abs_difference_pct')}% | "
                    f"Low: {ohlcv.get('low', {}).get('mean_abs_difference_pct')}% | "
                    f"Close: {ohlcv.get('close', {}).get('mean_abs_difference_pct')}%\n"
                    f"Volume mean absolute % diff: {ohlcv.get('volume', {}).get('mean_abs_difference_pct')}%\n"
                    f"VWAP matched sessions: {comparison.get('vwap', {}).get('matched_sessions', 0)} | "
                    f"mean abs % diff: {comparison.get('vwap', {}).get('mean_abs_difference_pct')}%\n"
                    "Production ODR source remains Alpaca. No orders submitted."
                )
                send_telegram_message(message, chat_id=chat_id)
                logger.info("IBM source comparison completed success=%s", result.get("success"))
            except Exception as exc:
                logger.exception("Twelve Data IBM source comparison failed")
                send_telegram_message(
                    "❌ تعذر إكمال اختبار IBM على Twelve Data.\n"
                    f"السبب: {str(exc)[:500]}\n"
                    "لم يتم تغيير مصدر Alpaca أو إعدادات ODR.",
                    chat_id=chat_id,
                )
            finally:
                TWELVE_DATA_IBM_TEST_LOCK.release()
        worker = threading.Thread(
            target=run_ibm_test,
            name="twelvedata-ibm-comparison",
            daemon=True,
        )
        try:
            worker.start()
        except Exception:
            TWELVE_DATA_IBM_TEST_LOCK.release()
            logger.exception("Unable to start Twelve Data IBM comparison thread")
            send_telegram_message("❌ تعذر بدء مهمة اختبار IBM.", chat_id=chat_id)
        return

    if command == "/odr_backtest":
        if not TELEGRAM_OWNER_ID or str(chat_id) != str(TELEGRAM_OWNER_ID):
            send_telegram_message("⛔ هذا الأمر متاح للمالك فقط.", chat_id=chat_id)
            return
        parts = text.split(maxsplit=2)
        feed = os.getenv("ALPACA_DATA_FEED", "iex").strip().lower()
        symbols_text = parts[1] if len(parts) > 1 else ""
        if symbols_text.lower() in ("iex", "sip"):
            feed = symbols_text.lower()
            symbols_text = parts[2] if len(parts) > 2 else ""
        if feed not in ("iex", "sip"):
            send_telegram_message("إعداد مصدر بيانات ODR غير صالح؛ استخدم iex أو sip.", chat_id=chat_id)
            return
        symbols = (
            [item.strip().upper() for item in symbols_text.replace(";", ",").split(",") if item.strip()]
            if symbols_text else list(DEFAULT_SYMBOLS)
        )
        symbols = list(dict.fromkeys(symbols))
        if not symbols or len(symbols) > 30:
            send_telegram_message("استخدم: /odr_backtest sip AAPL,NVDA,TSLA أو /odr_backtest sip (كل الأسهم).", chat_id=chat_id)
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
                "feed": feed,
                "started_at": datetime.now(NEW_YORK).isoformat(),
                "updated_at": datetime.now(NEW_YORK).isoformat(),
                "progress": {
                    "completed": 0, "total": len(symbols),
                    "current_symbol": None,
                    "coverage_ok_count": 0, "coverage_gap_count": 0,
                },
            }
        try:
            create_task(job_id, "Intraday", "ODR_SIX_MONTH_BACKTEST", symbols, feed=feed)
        except Exception:
            logger.exception("Unable to persist ODR task before starting job=%s", job_id)
            with ODR_BACKTEST_LOCK:
                ODR_BACKTEST_JOBS.pop(job_id, None)
            send_telegram_message("❌ لم يبدأ الاختبار: تعذر تسجيل المهمة في Neon.", chat_id=chat_id)
            return
        worker = threading.Thread(
            target=_run_odr_backtest_job,
            args=(job_id, symbols, feed),
            name="odr-telegram-backtest",
            daemon=True,
        )
        worker.start()
        if symbols == list(DEFAULT_SYMBOLS):
            scope_label = f"نطاق الاختبار: السوق بالكامل ({len(symbols)} سهم)"
        elif len(symbols) == 1:
            scope_label = f"السهم المحدد: {symbols[0]}"
        else:
            scope_label = "الأسهم المحددة: " + ", ".join(symbols)
        send_telegram_message(
            "🧪 بدأ اختبار ODR التاريخي لآخر 6 أشهر.\n"
            f"{scope_label}\n"
            f"عدد الأسهم: {len(symbols)}\n"
            f"Feed: {feed.upper()}\n"
            f"الرقم المرجعي: <code>{job_id}</code>\n"
            "📩 عند الاكتمال أرسل الرقم المرجعي إلى ChatGPT لاسترجاع التقرير الكامل.\n"
            "🔒 محاكاة تاريخية فقط — لا توجد أوامر تداول فعلية.",
            chat_id=chat_id,
            parse_mode="HTML",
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
            f"جلسات الاختبار للسهم الحالي: {progress.get('sessions_completed', 0)}/{progress.get('sessions_total', 0)}\n"
            f"آخر جلسة: {progress.get('current_session', 'N/A')}\n"
            f"آخر تحديث: {job.get('updated_at', 'N/A')}\n"
            f"Job: {job_id}",
            chat_id=chat_id,
        )
        return

    if command == "/alerts":
        parts = text.split(maxsplit=1)
        mode = parts[1].strip().lower() if len(parts) > 1 else "status"
        try:
            default_show = str(chat_id) != str(TELEGRAM_OWNER_ID)
            if mode in ("status", "settings"):
                pref = get_preferences(chat_id, default_show_indicators=default_show)
                current = "full" if pref["show_indicators"] else "compact"
                response = f"إعداداتك الحالية: {current}\n/alerts compact — إخفاء المؤشرات\n/alerts full — إظهار المؤشرات"
            elif mode in ("compact", "full"):
                set_show_indicators(chat_id, mode == "full")
                response = "تم حفظ العرض المختصر لحسابك." if mode == "compact" else "تم إظهار المؤشرات لحسابك."
            else:
                response = "استخدم /alerts compact أو /alerts full"
        except Exception:
            logger.exception("Telegram preferences operation failed.")
            response = "تعذر الوصول إلى إعداداتك في Neon حالياً."
        send_telegram_message(response, chat_id=chat_id, reply_markup=telegram_main_keyboard())
        return

    if command == "/details":
        parts = text.split()
        if len(parts) != 2:
            send_telegram_message("استخدم: /details MSFT", chat_id=chat_id)
            return
        requested = parse_ticker_request(parts[1])
        if not requested:
            send_telegram_message("رمز السهم غير صالح.", chat_id=chat_id)
            return
        try:
            analysis = scan_watchlist(symbols=[requested])
            results = analysis.get("results", []) if isinstance(analysis, dict) else []
            item = next((x for x in results if isinstance(x, dict) and str(x.get("symbol", "")).upper() == requested), None)
            response = ("🔬 التحليل الكامل | " + requested + "\n━━━━━━━━━━━━━━━━\n" + format_stock_card(item, show_indicators=True) + "\n\n🔒 READ_ONLY — لا توجد أوامر تداول.") if item else f"تعذر استرجاع تفاصيل {requested} حالياً."
        except Exception:
            logger.exception("Manual details request failed for %s", requested)
            response = f"تعذر استرجاع تفاصيل {requested} حالياً."
        send_telegram_message(response, chat_id=chat_id, reply_markup=telegram_main_keyboard())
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
            main_menu_message(chat_id),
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
            "/alerts compact|full - إخفاء أو إظهار المؤشرات لحسابك\n"
            "/details SYMBOL - استرجاع التحليل الفني الكامل\n"
            "/testphoto - إرسال صورة تجريبية للتقرير اليومي\n"
            "/odr_backtest - تشغيل اختبار ODR لآخر ستة أشهر (للمالك فقط)\n"
            "/odr_status - حالة وتقدم اختبار ODR الحالي\n"
            "/twelvedata_ibm_test - مقارنة بيانات IBM التاريخية مع Twelve Data (للمالك فقط)\n\n"
            "Available commands:\n"
            "/start - Open menu\n"
            "/menu - Show menu\n"
            "/health - Service status\n"
            "/role - Show your role\n"
            "/alerts compact|full - Hide or show indicators for your chat\n"
            "/details SYMBOL - Retrieve full technical analysis\n"
            "/testphoto - Send a sample daily report image\n"
            "/odr_backtest - Run the six-month ODR backtest (owner only)\n"
            "/odr_status - Show ODR backtest progress\n"
            "/twelvedata_ibm_test - Compare six-month IBM history with Twelve Data (owner only)",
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

    action = menu_items(chat_id).get(text)

    if action:
        if action == "settings":
            try:
                default_show = str(chat_id) != str(TELEGRAM_OWNER_ID)
                pref = get_preferences(chat_id, default_show_indicators=default_show)
                mode = "كامل" if pref["show_indicators"] else "مختصر"
                response_text = (
                    f"⚙️ الإعدادات\\nالعرض: {mode}\\n/alerts compact — إخفاء المؤشرات\\n/alerts full — إظهار المؤشرات\\n/details MSFT — التحليل الكامل\\n\\nلغة الواجهة: العربية"
                )
            except Exception:
                response_text = "تعذر قراءة الإعدادات حالياً."
            send_telegram_message(response_text, chat_id=chat_id, reply_markup=telegram_main_keyboard(chat_id))
            return
        if action == "analyze":
            send_telegram_message(
                menu_placeholder("analyze", chat_id),
                chat_id=chat_id,
                reply_markup=telegram_main_keyboard(),
            )
            return
        if action == "history":
            response_text = format_intraday_recommendation_history()
        elif action == "daily_report":
            send_intraday_daily_report()
            return
        else:
            response_text = menu_placeholder(action, chat_id)

        send_telegram_message(
            response_text,
            chat_id=chat_id,
            reply_markup=telegram_main_keyboard(),
        )
        return

    # Accept a standalone ticker as plain text or as a slash command.
    # Known bot commands are excluded from ticker parsing.
    reserved_commands = {
        "/start", "/menu", "/help", "/health", "/role", "/testphoto",
        "/alerts", "/details", "/odr_backtest", "/odr_status", "/twelvedata_ibm_test",
    }
    requested_ticker = (
        None if command in reserved_commands
        else parse_ticker_request(text)
    )
    if requested_ticker:
        try:
            analysis = scan_watchlist(symbols=[requested_ticker])
            results = analysis.get("results", []) if isinstance(analysis, dict) else []
            item = results[0] if results and isinstance(results[0], dict) else None
            if item is None:
                response_text = (
                    f"تعذر إنشاء تحليل لـ {requested_ticker}.\n"
                    "No analysis result was returned."
                )
            else:
                response_text = (
                    "🔎 INTRADAY STOCK ANALYSIS\n"
                    "━━━━━━━━━━━━━━━━\n"
                    + format_stock_card(item)
                    + "\n\n"
                    + format_symbol_recommendation_history(requested_ticker)
                    + "\n\n🔒 تحليل فقط — READ_ONLY. لا يتم إرسال أوامر تداول."
                    + "\nAnalysis only — no trading orders are submitted."
                )
        except Exception:
            logger.exception("Telegram stock analysis failed for %s", requested_ticker)
            response_text = (
                f"تعذر تحليل {requested_ticker} حالياً بسبب مشكلة في البيانات أو الخدمة.\n"
                "Unable to analyze this ticker right now; please try again later."
            )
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


def handle_telegram_callback(callback_query):
    """Reject legacy language callbacks and keep the Arabic-only menu."""
    if not isinstance(callback_query, dict):
        return
    callback_id = callback_query.get("id")
    message = callback_query.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    data = callback_query.get("data", "")
    if data not in ("lang:ar", "lang:en"):
        return
    if chat_id is not None:
        send_telegram_message(
            "تم إلغاء تغيير اللغة؛ الواجهة بالعربية.",
            chat_id=chat_id,
            reply_markup=telegram_main_keyboard(chat_id),
        )
    if callback_id and TELEGRAM_BOT_TOKEN:
        try:
            requests.post(
                f"{TELEGRAM_API}/answerCallbackQuery",
                json={"callback_query_id": callback_id, "text": "الواجهة بالعربية"},
                timeout=10,
            )
        except Exception:
            logger.exception("Unable to acknowledge legacy language callback.")



def handle_telegram_update(update):
    """Process supported Telegram update types."""

    if not isinstance(update, dict):
        return

    callback_query = update.get("callback_query")
    if isinstance(callback_query, dict):
        handle_telegram_callback(callback_query)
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
        "STRONG BUY": "🟢 شراء قوي",
        "STRONG_BUY": "🟢 شراء قوي",
        "BUY": "🟢 شراء",
        "WAIT": "🟡 انتظار",
        "AVOID": "🔴 تجنب",
        "SELL": "🔴 بيع",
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


def format_stock_card(item, show_indicators=True):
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

    target_method_labels = {
        "NEAREST_15M_SWING_RESISTANCE": "أقرب قمة مقاومة مؤكدة على إطار 15 دقيقة",
        "ATR_MOMENTUM_PROJECTION": "إسقاط ATR وفق الزخم والحجم والاتجاه",
        "NEAREST_15M_SWING_SUPPORT": "أقرب قاع دعم مؤكد على إطار 15 دقيقة",
    }
    target_method = target_method_labels.get(
        levels.get("target_method"),
        "مستويات فنية ديناميكية",
    )
    direction_label = {
        "BUY": "شراء",
        "SELL": "بيع",
    }.get(str(item.get("direction") or "").upper(), "غير محدد")
    trend_label = {
        "BULLISH": "صاعد",
        "BEARISH": "هابط",
        "SIDEWAYS": "عرضي",
        "MIXED": "مختلط",
    }.get(str(item.get("trend_15m") or "").upper(), "غير متاح")
    trend_alignment_label = (
        "متوافق" if item.get("trend_aligned") is True
        else "غير متوافق" if item.get("trend_aligned") is False
        else "غير متاح"
    )

    lines = [
        "━━━━━━━━━━━━━━━━",
        f"📌 {symbol}",
        f"الإشارة: {signal_label(signal)}",
        f"الاتجاه: {direction_label}",
        f"التقييم: {display_value(item.get('score'))}/100",
        "",
        f"💵 السعر الحالي: {display_price(item.get('price'))}",
        f"🎯 الدخول: {display_price(entry)}",
        f"🏁 الهدف: {display_price(target)}",
        f"🧭 منهج الهدف: {target_method}" if levels.get("target_method") else None,
        f"🛑 وقف الخسارة: {display_price(stop)}",
        f"العائد إلى المخاطرة: {display_value(levels.get('risk_reward'))}R" if levels.get("risk_reward") is not None else None,
        "",
        f"بوابة المخاطر: {'🟢 مجازة' if isinstance(item.get('risk_check'), dict) and item.get('risk_check', {}).get('approved') is True else '⏸ غير جاهزة'}",
        f"جاهزية الدخول: {'نعم' if item.get('entry_ready') is True else 'لا'}",
        f"جودة البيانات: {'محدثة' if isinstance(item.get('data_quality'), dict) and item.get('data_quality') and all(isinstance(v, dict) and v.get('valid') is True for v in item.get('data_quality', {}).values()) else 'تحتاج تحقق'}",
        f"الحالة: {display_value(item.get('status'))}",
    ]
    lines = [line for line in lines if line is not None]

    if show_indicators:
        lines.extend([
            "",
            f"📊 VWAP: {display_price(item.get('vwap'))}",
            f"RSI: {display_value(item.get('rsi'))}",
            f"ATR: {display_value(item.get('atr'))}",
            f"الحجم النسبي: {display_ratio(item.get('volume_ratio'))}",
            f"اتجاه 15 دقيقة: {trend_label}",
            f"توافق الاتجاه: {trend_alignment_label}",
        ])
    reason = item.get("reason")
    if reason and show_indicators:
        lines.append(f"السبب: {reason}")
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
    parse_mode=None,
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
    if parse_mode is not None:
        payload["parse_mode"] = parse_mode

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


def _send_intraday_alert_text(message, max_chars=3800):
    """Send an alert and return Telegram message IDs for audit linkage."""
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

    message_ids = []
    errors = []

    for chunk in chunks:
        try:
            if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
                raise RuntimeError("Telegram bot token or chat ID is missing")
            response = requests.post(
                f"{TELEGRAM_API}/sendMessage",
                json={
                    "chat_id": str(TELEGRAM_CHAT_ID),
                    "text": chunk,
                },
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("ok") is not True:
                raise RuntimeError("Telegram API did not confirm message delivery")
            result = payload.get("result")
            message_id = result.get("message_id") if isinstance(result, dict) else None
            if not isinstance(message_id, int):
                raise RuntimeError("Telegram response omitted message_id")
            message_ids.append(message_id)
        except Exception as exc:
            logger.exception("Intraday alert Telegram delivery failed.")
            errors.append(str(exc)[:500])
            break

    return {
        "sent": len(message_ids) == len(chunks),
        "message_ids": message_ids,
        "chunks_total": len(chunks),
        "chunks_sent": len(message_ids),
        "error": " | ".join(errors) if errors else None,
    }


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


def format_intraday_recommendation_alerts(result, opportunities_override=None, show_indicators=True):
    """Format text-only alerts for BUY and STRONG BUY recommendations."""
    if not isinstance(result, dict):
        return ""

    results = result.get("results", [])
    if not isinstance(results, list):
        return ""

    opportunities = (
        [item for item in opportunities_override if isinstance(item, dict)]
        if opportunities_override is not None else [
            item for item in results
            if isinstance(item, dict)
            and str(item.get("signal", "")).upper().strip()
            in ("BUY", "STRONG BUY", "STRONG_BUY")
        ]
    )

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
        lines.append(format_stock_card(item, show_indicators=show_indicators))
        lines.append("")

    lines.extend([
        "🔒 Analytical signals only | READ_ONLY",
        "🚫 No trading orders are submitted.",
    ])
    return "\n".join(lines)


# ==========================================================
# INDEPENDENT ODR SCAN
# ==========================================================


def run_odr_scan(source="scheduled"):
    """Run the independent ODR monitor without blocking BUY scan scheduling."""
    if not odr_scan_lock.acquire(blocking=False):
        logger.warning("ODR scan skipped because another ODR scan is running.")
        return {
            "success": False,
            "skipped": True,
            "reason": "An ODR scan is already running",
            "orders_submitted": 0,
            "execution_mode": "READ_ONLY",
        }

    try:
        logger.info("Starting independent ODR scan: %s", source)
        # This DB-backed claim is shared by every Render instance; the
        # process-local lock above is only an efficiency guard.
        recovered = recover_stale_odr_alert_claims()
        if recovered:
            logger.warning("ODR stale alert claims quarantined: %s", recovered)
        scan_time = datetime.now(NEW_YORK)
        result = scan_odr_market(DEFAULT_SYMBOLS, now=scan_time)
        try:
            diagnostic_storage = persist_odr_scan_diagnostics(
                result, scanned_at=scan_time
            )
            logger.info("ODR persistent diagnostics: %s", diagnostic_storage)
        except Exception:
            logger.exception("ODR diagnostic persistence failed; ODR scan continues unchanged.")
        result["outcome_monitor"] = monitor_odr_outcomes(now=scan_time)

        # Recover persisted confirmations after restarts using immutable
        # signal_metrics, not mutable metrics from later WATCH scans.
        pending_alerts = get_pending_odr_alerts(session_date=scan_time.date(), now=scan_time)
        alert_by_symbol = {
            str(item.get("symbol") or "").strip().upper(): item
            for item in result.get("alerts", [])
            if str(item.get("symbol") or "").strip()
        }
        for pending in pending_alerts:
            symbol = str(pending.get("symbol") or "").strip().upper()
            if symbol:
                alert_by_symbol[symbol] = pending
        result["alerts"] = list(alert_by_symbol.values())
        if pending_alerts:
            logger.warning(
                "ODR pending confirmed alerts recovered from immutable snapshots: %s",
                [item.get("symbol") for item in pending_alerts],
            )

        for alert in result.get("alerts", []):
            process_odr_alert_delivery(
                alert,
                scan_time.date(),
                format_message=format_odr_alert,
                send_message=_send_intraday_report_text,
                claim_delivery=claim_odr_alert_delivery,
                finish_delivery=finish_odr_alert_delivery,
                record_sent=record_odr_alert_sent,
                logger=logger,
            )
        return result
    except Exception as exc:
        logger.exception("Independent ODR scan failed.")
        return {
            "success": False,
            "reason": str(exc)[:500],
            "orders_submitted": 0,
            "execution_mode": "READ_ONLY",
        }
    finally:
        odr_scan_lock.release()



# ==========================================================
# SCAN
# ==========================================================

def run_intraday_scan(source="automatic"):

    if not EVENT_MIGRATION_READY:
        logger.warning(
            "Intraday scan held during zero-downtime rollout warm-up."
        )
        return {
            "success": False,
            "reason": "Startup migration warm-up is still in progress.",
            "execution_mode": "READ_ONLY",
            "orders_submitted": 0,
        }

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

        # ODR runs on its own five-minute scheduler and lock so it cannot
        # hold up the one-minute BUY entry scanner.
        odr_result = {
            "success": True,
            "skipped": True,
            "reason": "ODR is scheduled independently every five minutes",
            "orders_submitted": 0,
            "execution_mode": "READ_ONLY",
        }
        if source != "automatic":
            odr_result = run_odr_scan(source=source)

        result = scan_watchlist()
        try:
            diagnostic_storage = persist_intraday_scan_diagnostics(
                result, source=source, scanned_at=datetime.now(NEW_YORK)
            )
            logger.info("Intraday persistent diagnostics: %s", diagnostic_storage)
        except Exception:
            logger.exception("Intraday diagnostic persistence failed; scan continues unchanged.")
        scan_quality = summarize_scan_coverage(result)
        logger.info("Intraday scan quality: %s", scan_quality)
        scan_runtime = summarize_scan_runtime(result)
        logger.info("Intraday scan runtime: %s", scan_runtime)
        # Qualified recommendations alone are persisted; rejected symbols
        # still need concise, structured diagnostics for data-quality audits.
        scan_rows = result.get("results", []) if isinstance(result, dict) else []
        buy_candidates = [
            row for row in scan_rows
            if isinstance(row, dict)
            and str(row.get("signal") or "").upper().replace("_", " ") in ("BUY", "STRONG BUY")
        ]
        alert_gate_counts = {
            "raw_buy_signals": len(buy_candidates),
            "entry_ready": sum(row.get("entry_ready") is True for row in buy_candidates),
            "execution_ready": sum(row.get("execution_ready") is True or row.get("execution_candidate") is True for row in buy_candidates),
            "risk_approved": sum(isinstance(row.get("risk_check"), dict) and row["risk_check"].get("approved") is True for row in buy_candidates),
            "valid_trade_levels": sum(isinstance(row.get("trade_levels"), dict) and row["trade_levels"].get("valid") is True for row in buy_candidates),
            "fresh_data": sum(isinstance(row.get("data_quality"), dict) and bool(row["data_quality"]) and all(isinstance(v, dict) and v.get("valid") is True for v in row["data_quality"].values()) for row in buy_candidates),
            "alert_ready": sum(is_alert_ready(row) for row in buy_candidates),
        }
        logger.info("Intraday BUY alert readiness: %s", alert_gate_counts)
        for row in scan_rows:
            if not isinstance(row, dict):
                continue
            logger.info(
                "Intraday symbol diagnostic symbol=%s status=%s signal=%s direction=%s score=%s entry_ready=%s execution_ready=%s execution_candidate=%s risk_approved=%s risk_reasons=%s levels_valid=%s levels_reason=%s reason=%s data_quality=%s history_quality=%s",
                str(row.get("symbol") or "N/A").upper(),
                str(row.get("status") or "UNKNOWN").upper(),
                str(row.get("signal") or "N/A").upper(),
                str(row.get("direction") or "N/A").upper(),
                row.get("score"),
                row.get("entry_ready"),
                row.get("execution_ready"),
                row.get("execution_candidate"),
                (row.get("risk_check") or {}).get("approved") if isinstance(row.get("risk_check"), dict) else None,
                (row.get("risk_check") or {}).get("reasons") if isinstance(row.get("risk_check"), dict) else [],
                (row.get("trade_levels") or {}).get("valid") if isinstance(row.get("trade_levels"), dict) else None,
                (row.get("trade_levels") or {}).get("reason") if isinstance(row.get("trade_levels"), dict) else None,
                str(row.get("reason") or "")[:240],
                row.get("data_quality") or {},
                row.get("history_quality") or {},
            )
        if scan_quality["quality"] != "COMPLETE":
            logger.warning(
                "Intraday scan coverage degraded; do not interpret this cycle as a clean no-signal session: %s",
                scan_quality,
            )
        recommendation_storage = {
            "success": True,
            "inserted": 0,
            "duplicates": 0,
            "rejected": 0,
            "reason": "No new Telegram alert has been delivered yet",
        }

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

        message = ""
        telegram_sent = False
        alert_items = []
        try:
            scan_items = result.get("results", []) if isinstance(result, dict) else []
            alert_items = filter_new_alerts(TELEGRAM_CHAT_ID, scan_items)
            default_show = str(TELEGRAM_CHAT_ID) != str(TELEGRAM_OWNER_ID)
            preferences = get_preferences(TELEGRAM_CHAT_ID, default_show_indicators=default_show)
            message = format_intraday_recommendation_alerts(
                result, opportunities_override=alert_items,
                show_indicators=preferences["show_indicators"],
            )
        except Exception:
            logger.exception("Durable alert filtering/preferences unavailable; suppressing BUY alerts (fail closed).")
            alert_items = []
            message = ""
        telegram_delivery = {
            "sent": False,
            "message_ids": [],
            "chunks_total": 0,
            "chunks_sent": 0,
            "error": None,
        }
        if message:
            delivery_started = time.monotonic()
            telegram_delivery = _send_intraday_alert_text(message)
            telegram_sent = bool(telegram_delivery.get("sent"))
            delivery_duration = round(time.monotonic() - delivery_started, 3)

            # Persist only if Telegram confirmed at least one message. Every
            # stored recommendation gets the exact Telegram message IDs.
            if telegram_delivery.get("message_ids"):
                recommendation_storage = persist_intraday_recommendations({
                    **result,
                    "results": alert_items,
                })
                if recommendation_storage.get("success"):
                    try:
                        save_intraday_recommendation_deliveries(
                            recommendation_storage.get("recommendation_ids", []),
                            TELEGRAM_CHAT_ID,
                            telegram_delivery.get("message_ids", []),
                            delivery_status=(
                                "SENT" if telegram_sent else "PARTIAL"
                            ),
                            sent_at=datetime.now(NEW_YORK),
                            error=telegram_delivery.get("error"),
                        )
                    except Exception:
                        logger.exception(
                            "Unable to persist Telegram delivery linkage."
                        )

                    # Do not re-arm the same signal unless all chunks arrived.
                    if telegram_sent:
                        try:
                            record_alerts_sent(TELEGRAM_CHAT_ID, alert_items)
                        except Exception:
                            logger.exception(
                                "Unable to persist sent Intraday alert state."
                            )
                else:
                    logger.error(
                        "Telegram alert sent but recommendation persistence failed: %s",
                        recommendation_storage,
                    )

            logger.info(
                "Intraday BUY alert delivery: %s",
                {
                    **telegram_delivery,
                    "qualified_alerts": len(alert_items),
                    "delivery_seconds": delivery_duration,
                    "scan_seconds": result.get("scan_duration_seconds"),
                    "scan_timestamp": result.get("timestamp"),
                },
            )
        else:
            logger.info("No new execution-ready BUY alert; duplicates/ineligible signals suppressed.")

        return {
            "success": True,
            "telegram_sent": telegram_sent,
            "telegram_delivery": telegram_delivery,
            "recommendation_storage": recommendation_storage,
            "odr": odr_result,
            "scan_quality": scan_quality,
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
        limit=1000,
        event_type="ENTRY",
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
                        "open": float(bar["Open"]),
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
        expire_symbols=checked_symbols,
        session_date=now.date(),
        expire_current_session=expire_at_close,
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
    rows = get_intraday_recommendations(
        session_date=session_date,
        limit=1000,
        event_type="ENTRY",
    )
    lines = [
        "📋 CORE INTRADAY RECOMMENDATION DETAILS",
        "━━━━━━━━━━━━━━━━━━━━",
        "Source: risk-approved core Intraday ledger (ODR is reported separately).",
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
        risk_approved = row.get("risk_approved") is True
        risk_reasons = row.get("risk_reasons") or []
        if isinstance(risk_reasons, str):
            try:
                risk_reasons = json.loads(risk_reasons)
            except (TypeError, ValueError):
                risk_reasons = [risk_reasons]
        risk_note = (
            "Risk gate: PASS"
            if risk_approved else
            "⚠️ Risk gate: BLOCKED — " + "; ".join(str(x) for x in risk_reasons)
        )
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
            risk_note,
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
        "Performance includes only risk-approved recommendations.",
        "",
    ]
    totals = {
        "total": 0, "TARGET_HIT": 0, "STOP_HIT": 0,
        "ACTIVE": 0, "EXPIRED": 0, "blocked": 0,
    }
    for signal in ("STRONG BUY", "BUY"):
        item = summary.get(signal, {})
        total = int(item.get("total", 0))
        target = int(item.get("TARGET_HIT", 0))
        stop = int(item.get("STOP_HIT", 0))
        active = int(item.get("ACTIVE", 0))
        expired = int(item.get("EXPIRED", 0))
        blocked = int(item.get("blocked", 0))
        resolved = target + stop
        rate = (target / resolved * 100.0) if resolved else None
        for key in ("total", "TARGET_HIT", "STOP_HIT", "ACTIVE", "EXPIRED"):
            totals[key] += int(item.get(key, 0))
        totals["blocked"] += blocked
        rate_text = f"{rate:.1f}%" if rate is not None else "N/A — no resolved outcomes"
        lines.extend([
            f"{'🟢' if signal == 'STRONG BUY' else '🔵'} {signal}",
            f"Recommendations: {total} | 🎯 Targets: {target} | 🛑 Stops: {stop}",
            f"Success rate: {rate_text}",
            f"⌛ Unresolved: {active} | Expired: {expired}",
            f"⚠️ Risk-blocked signals excluded: {blocked}",
            "",
        ])
    resolved = totals["TARGET_HIT"] + totals["STOP_HIT"]
    overall_rate = totals["TARGET_HIT"] / resolved * 100.0 if resolved else None
    lines.extend([
        "━━━━━━━━━━━━━━━━━━━━",
        "📈 OVERALL RESULTS",
        f"Total eligible recommendations: {totals['total']}",
        f"🎯 Targets reached: {totals['TARGET_HIT']}",
        f"🛑 Stop losses reached: {totals['STOP_HIT']}",
        f"⌛ Unresolved at close: {totals['ACTIVE']}",
        f"Expired after close: {totals['EXPIRED']}",
        f"⚠️ Risk-blocked signals excluded: {totals['blocked']}",
        f"Success rate: {f'{overall_rate:.1f}%' if overall_rate is not None else 'N/A — no resolved outcomes'}",
        "",
        "Success rate = targets ÷ (targets + stops), for risk-approved recommendations only.",
        "Risk-blocked signals remain in the audit details but are excluded from performance.",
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
        bundled = os.path.join(
            os.path.dirname(__file__),
            "assets", "fonts", "NotoSansArabic[wdth,wght].ttf",
        )
        candidates = [
            bundled,
            "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansArabic-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
        for path in candidates:
            try:
                face = ImageFont.truetype(path, size)
                if bold and hasattr(face, "get_variation_axes"):
                    try:
                        axes = face.get_variation_axes()
                        values = [
                            axis.get("maximum", axis.get("default", 400))
                            if "weight" in str(axis.get("name", "")).lower()
                            else axis.get("default", 100)
                            for axis in axes
                        ]
                        face.set_variation_by_axes(values)
                    except (OSError, ValueError, AttributeError):
                        pass
                return face
            except OSError:
                continue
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
    blocked_count = 0
    for row in recommendations:
        if not isinstance(row, dict):
            continue
        if row.get("risk_approved") is not True:
            blocked_count += 1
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
        + 220 + gap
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

    card(y, 220)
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
    txt(70, y + 188, f"RISK-BLOCKED SIGNALS EXCLUDED: {blocked_count}", yellow, small_font)
    y += 220 + gap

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


def _archive_intraday_report(report_type, session_date, recommendations, summary=None, extra=None):
    """Render and persist a report image plus its structured read-only data."""
    report_id = f"IN-{session_date.strftime('%Y%m%d')}-{'OPEN' if report_type == 'opening' else 'CLOSE'}"
    token = new_report_access_token()
    base_url = (
        os.getenv("PUBLIC_BASE_URL", "").strip()
        or os.getenv("RENDER_EXTERNAL_URL", "").strip()
        or "https://intraday-engine.onrender.com"
    ).rstrip("/")
    qr_url = f"{base_url}/intraday/reports/{report_id}?token={token}"
    if report_type == "opening":
        photo = create_opening_report_image(session_date.isoformat(), recommendations, qr_url=qr_url)
    else:
        photo = create_closing_report_image(session_date.isoformat(), recommendations, qr_url=qr_url)
    archived = False
    try:
        save_report_archive(
            report_id=report_id,
            report_type=report_type,
            session_date=session_date,
            access_token=token,
            image_png=photo.getvalue(),
            report_data={
                "session_date": session_date.isoformat(),
                "report_type": report_type,
                "summary": summary or {},
                "recommendations": recommendations or [],
                "extra": extra or {},
            },
        )
        archived = True
    except Exception:
        logger.exception("Intraday report archive write failed: %s", report_id)
        if report_type == "opening":
            photo = create_opening_report_image(session_date.isoformat(), recommendations)
        else:
            photo = create_closing_report_image(session_date.isoformat(), recommendations)
    return photo, report_id, archived


def _odr_recommendation_details_text(odr_rows):
    """Format ODR outcomes from their independent ledger and immutable signal snapshots."""
    rows = odr_report_visible_rows(odr_rows)
    lines = [
        "📋 ODR RECOMMENDATION DETAILS — INDEPENDENT LEDGER",
        "━━━━━━━━━━━━━━━━━━━━",
        f"Confirmed ODR setups with valid levels: {len(rows)}",
        f"Telegram alerts confirmed sent: {sum(bool(row.get('alert_sent_at')) for row in rows)}",
        "ODR outcomes are not included in core risk-approved Intraday performance.",
        "",
    ]
    status_labels = {"TARGET_HIT": "🎯 TARGET HIT", "STOP_HIT": "🛑 STOP HIT", "CONFIRMED": "🟡 ACTIVE / UNRESOLVED", "EXPIRED": "⌛ EXPIRED"}
    for row in sorted(rows, key=lambda item: _report_timestamp(item.get("signal_at")) or _report_timestamp(item.get("observed_at")) or datetime.min.replace(tzinfo=NEW_YORK)):
        symbol = str(row.get("symbol") or "N/A").strip().upper()
        status = str(row.get("status") or "N/A").strip().upper()
        snapshot = row.get("signal_metrics")
        if isinstance(snapshot, str):
            try: snapshot = json.loads(snapshot)
            except (TypeError, ValueError): snapshot = {}
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        signal = odr_user_alert_signal({**snapshot, "status": "CONFIRMED"}) or "BUY"
        signal_at = _report_timestamp(row.get("signal_at"))
        time_text = signal_at.strftime("%H:%M ET") if signal_at else "N/A"
        try:
            realized = float(row.get("realized_return_pct"))
            return_text = f"{realized:+.3f}%" if math.isfinite(realized) else "N/A"
        except (TypeError, ValueError, OverflowError): return_text = "N/A"
        delivery_text = "Telegram: SENT" if row.get("alert_sent_at") is not None else "Telegram: not recorded as sent"
        lines.extend([
            f"• {symbol} — ODR {signal}",
            f"Entry: {_report_number(row.get('entry_price'))} | Target: {_report_number(row.get('target_price'))} | Stop: {_report_number(row.get('stop_loss'))}",
            f"Signal: {time_text} | Result: {status_labels.get(status, status)} | Recorded return: {return_text}",
            delivery_text,
            "",
        ])
    if not rows: lines.append("No confirmed ODR setups with complete trade levels recorded.")
    return lines


def _send_intraday_opening_report_unclaimed():
    """Send and archive the first-session recommendation set."""
    now = datetime.now(NEW_YORK)
    if now.weekday() >= 5:
        return {"success": False, "reason": "Weekend"}
    session_date = now.date()
    try:
        recommendations = get_intraday_recommendations(session_date=session_date, limit=1000)
        photo, report_id, archived = _archive_intraday_report("opening", session_date, recommendations)
        sent = send_telegram_photo(photo, caption=f"تقرير افتتاح السوق | {session_date} | {report_id}")
        logger.info("Intraday opening report delivery: %s", {"session_date": str(session_date), "recommendations": len(recommendations), "photo_sent": sent, "archived": archived, "report_id": report_id})
        return {"success": bool(sent), "photo_sent": sent, "archived": archived, "count": len(recommendations), "report_id": report_id}
    except Exception as exc:
        logger.exception("Intraday opening report failed.")
        return {"success": False, "reason": str(exc)[:500]}



def send_intraday_opening_report():
    """Deliver the opening report once per session, across process restarts."""
    now = datetime.now(NEW_YORK)
    if now.weekday() >= 5:
        return {"success": False, "reason": "Weekend"}
    report_id = f"IN-{now.date().strftime('%Y%m%d')}-OPEN"
    try:
        claimed = claim_report_delivery(report_id)
    except Exception:
        logger.exception("Could not claim Intraday opening report delivery; send suppressed.")
        return {"success": False, "reason": "delivery_claim_unavailable"}
    if not claimed:
        logger.info("Intraday opening report duplicate suppressed: %s", report_id)
        return {"success": True, "duplicate_suppressed": True, "report_id": report_id}
    try:
        result = _send_intraday_opening_report_unclaimed()
    except Exception:
        try:
            complete_report_delivery(report_id, "FAILED")
        except Exception:
            logger.exception("Could not persist failed opening report delivery: %s", report_id)
        raise
    status = "SENT" if result.get("photo_sent") else "FAILED"
    try:
        if not complete_report_delivery(report_id, status):
            logger.error("Opening report delivery state was not finalized: %s", report_id)
    except Exception:
        logger.exception("Could not persist opening report delivery state: %s", report_id)
    return {**result, "delivery_state": status}


def send_intraday_daily_report():
    """Deliver the closing report once per session, across process restarts."""
    now = datetime.now(NEW_YORK)
    if now.weekday() >= 5:
        return {"success": False, "reason": "Weekend"}
    report_id = f"IN-{now.date().strftime('%Y%m%d')}-CLOSE"
    try:
        claimed = claim_report_delivery(report_id)
    except Exception:
        logger.exception("Could not claim Intraday closing report delivery; send suppressed.")
        return {"success": False, "reason": "delivery_claim_unavailable"}
    if not claimed:
        logger.info("Intraday closing report duplicate suppressed: %s", report_id)
        return {"success": True, "duplicate_suppressed": True, "report_id": report_id}
    try:
        result = _send_intraday_daily_report_unclaimed()
    except Exception:
        try:
            complete_report_delivery(report_id, "FAILED")
        except Exception:
            logger.exception("Could not persist failed closing report delivery: %s", report_id)
        raise
    delivered = bool(result.get("photo_sent") or result.get("message_sent"))
    status = "SENT" if delivered else "FAILED"
    try:
        if not complete_report_delivery(report_id, status):
            logger.error("Closing report delivery state was not finalized: %s", report_id)
    except Exception:
        logger.exception("Could not persist closing report delivery state: %s", report_id)
    return {**result, "report_id": report_id, "delivery_state": status}


def _send_intraday_daily_report_unclaimed():
    """Finalize today's checked outcomes and send the daily Telegram report."""
    now = datetime.now(NEW_YORK)
    if now.weekday() >= 5:
        return {"success": False, "reason": "Weekend"}

    session_date = now.date()
    session = get_market_session(session_date)
    finalized = bool(session and now >= session["close"])
    monitor_result = monitor_intraday_recommendation_outcomes(
        expire_at_close=finalized,
    )
    summary = get_intraday_recommendation_summary(session_date)
    message = _daily_report_summary_text(summary)

    # ODR is an independent analytical stream; keep its results visible
    # without mixing them into the core risk-approved recommendation ledger.
    odr_rows = []
    try:
        odr_rows = get_odr_observations(session_date=session_date, limit=1000)
        odr_rows = [
            row for row in odr_rows
            if row.get("entry_price") is not None
            and row.get("target_price") is not None
            and row.get("stop_loss") is not None
        ]
        odr_delivered = sum(row.get("alert_sent_at") is not None for row in odr_rows)
        odr_targets = sum(row.get("status") == "TARGET_HIT" for row in odr_rows)
        odr_stops = sum(row.get("status") == "STOP_HIT" for row in odr_rows)
        odr_active = sum(row.get("status") == "CONFIRMED" for row in odr_rows)
        odr_expired = sum(row.get("status") == "EXPIRED" for row in odr_rows)
        odr_resolved = odr_targets + odr_stops
        odr_rate = f"{odr_targets / odr_resolved * 100:.1f}%" if odr_resolved else "N/A"
        message += (
            "\n\n📊 ODR — أداء مستقل"
            "\n━━━━━━━━━━━━━━━━━━━━"
            f"\nإشارات ODR المؤكدة ذات مستويات مكتملة: {len(odr_rows)}"
            f"\nتنبيهات تيليجرام المرسلة: {odr_delivered}"
            f"\n🎯 الأهداف: {odr_targets} | 🛑 الوقف: {odr_stops}"
            f"\n⌛ النشطة: {odr_active} | المنتهية: {odr_expired}"
            f"\nنسبة النجاح: {odr_rate}"
            "\nODR تحليلي مستقل | Long-only | READ_ONLY"
        )
    except Exception:
        logger.exception("ODR daily performance summary failed.")
        message += "\n\n⚠️ تعذر تحميل إحصاءات ODR المستقلة."

    if not finalized:
        message = (
            "⏳ LIVE SNAPSHOT — السوق لم يُغلق بعد؛ "
            "التوصيات النشطة لم تُنهَ صلاحيتها.\n\n"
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
        blocked = sum(
            int(rolling.get(signal, {}).get("blocked_total", 0))
            for signal in ("BUY", "STRONG BUY")
        )
        resolved = targets + stops
        rate = f"{targets / resolved * 100:.1f}%" if resolved else "N/A"
        rolling_sections.append(
            f"Latest {period} sessions with recommendations "
            f"({rolling.get('sessions_count', 0)} sessions, "
            f"{rolling.get('from_date') or 'N/A'} to {rolling.get('to_date') or 'N/A'}): "
            f"{total} eligible recs | Risk-blocked {blocked} | "
            f"Targets {targets} | Stops {stops} | Success {rate}"
        )

    message += "\n\n" + "\n".join(
        _recommendation_details_text(session_date, report_time=now)
    )
    message += "\n" + "\n".join(_odr_recommendation_details_text(odr_rows))
    message += "\n" + "\n".join(rolling_sections)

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

        photo, report_id, archived = _archive_intraday_report(
            "closing",
            session_date,
            image_recommendations,
            summary=summary,
            extra={
                "rolling": rolling_sections,
                "monitor": monitor_result,
                "odr_recommendations": odr_rows,
                "odr_summary": {
                    "confirmed_with_levels": len(odr_rows),
                    "telegram_alerts_sent": odr_delivered,
                    "targets": odr_targets,
                    "stops": odr_stops,
                    "active": odr_active,
                    "expired": odr_expired,
                    "success_rate_pct": odr_targets / odr_resolved * 100 if odr_resolved else None,
                },
                "report_text": message,
            },
        )
        photo_sent = send_telegram_photo(
            photo,
            caption=f"INTRADAY DAILY PERFORMANCE | {session_date} | {report_id}",
        )
        logger.info(
            "Intraday closing report archive: %s",
            {"report_id": report_id, "archived": archived, "photo_sent": photo_sent},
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

@app.route("/intraday/reports/<report_id>", methods=["GET"])
def archived_intraday_report_image(report_id):
    token = request.args.get("token", "")
    try:
        record = get_report_archive(report_id, token)
        if record is None:
            return jsonify({"success": False, "error": "Report not found or access token invalid."}), 404
        response = app.response_class(record["image_png"], mimetype="image/png")
        response.headers["Cache-Control"] = "private, no-store"
        return response
    except Exception:
        logger.exception("Archived Intraday report image retrieval failed.")
        return jsonify({"success": False, "error": "Report archive is unavailable."}), 503


@app.route("/intraday/reports/<report_id>/data", methods=["GET"])
def archived_intraday_report_data(report_id):
    token = request.args.get("token", "")
    try:
        record = get_report_archive(report_id, token)
        if record is None:
            return jsonify({"success": False, "error": "Report not found or access token invalid."}), 404
        response = app.response_class(
            json.dumps({
                "success": True,
                "report_id": record["report_id"],
                "report_type": record["report_type"],
                "session_date": record["session_date"],
                "created_at": record["created_at"],
                "report_data": record["report_data"],
            }, ensure_ascii=False, default=str),
            mimetype="application/json",
        )
        response.headers["Cache-Control"] = "private, no-store"
        return response
    except Exception:
        logger.exception("Archived Intraday report data retrieval failed.")
        return jsonify({"success": False, "error": "Report archive is unavailable."}), 503


@app.route("/tasks/external", methods=["POST"])
def register_external_task():
    """Register a completed companion-service task in the shared reference registry."""
    if not TASK_REGISTRY_SHARED_SECRET:
        return jsonify({"success": False, "error": "Task registry secret is not configured."}), 503
    supplied = request.headers.get("X-Task-Registry-Secret", "")
    if not hmac.compare_digest(supplied, TASK_REGISTRY_SHARED_SECRET):
        return jsonify({"success": False, "error": "Unauthorized."}), 401
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "error": "Invalid JSON body."}), 400
    project = str(payload.get("project", "")).strip()
    task_type = str(payload.get("task_type", "")).strip()
    if project.lower() != "swing" or not task_type:
        return jsonify({"success": False, "error": "Only named Swing tasks can be registered."}), 400
    status = str(payload.get("status", "completed")).strip()
    if status not in {"completed", "completed_with_coverage_gaps", "failed"}:
        return jsonify({"success": False, "error": "Invalid terminal status."}), 400
    task_id = uuid.uuid4().hex
    symbols = payload.get("symbols", [])
    if not isinstance(symbols, list):
        return jsonify({"success": False, "error": "symbols must be a list."}), 400
    try:
        created = create_task(task_id, "Swing", task_type, symbols)
        finish_task(
            task_id, status,
            result=payload.get("result") if isinstance(payload.get("result"), dict) else {},
            error=payload.get("error"),
        )
        return jsonify({
            "success": True,
            "reference_code": created["reference_code"],
            "project": "Swing",
            "status": status,
        }), 201
    except Exception:
        logger.exception("External Swing task registration failed.")
        return jsonify({"success": False, "error": "Task registration failed."}), 500


@app.route("/tasks/<reference_code>", methods=["GET"])
def shared_task_lookup(reference_code):
    """Protected lookup used by the companion service and reference retrieval workflow."""
    if not TASK_REGISTRY_SHARED_SECRET:
        return jsonify({"success": False, "error": "Task registry secret is not configured."}), 503
    supplied = request.headers.get("X-Task-Registry-Secret", "")
    if not hmac.compare_digest(supplied, TASK_REGISTRY_SHARED_SECRET):
        return jsonify({"success": False, "error": "Unauthorized."}), 401
    try:
        task = get_task_by_reference(reference_code)
        if task is None:
            return jsonify({"success": False, "error": "Task reference not found."}), 404
        return app.response_class(
            json.dumps({"success": True, "task": task}, ensure_ascii=False, default=str),
            mimetype="application/json",
            headers={"Cache-Control": "private, no-store"},
        )
    except Exception:
        logger.exception("Shared task lookup failed.")
        return jsonify({"success": False, "error": "Task registry unavailable."}), 503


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


def _run_odr_backtest_job(job_id, symbols, feed):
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
            if event == "backtest_session_complete":
                progress["sessions_completed"] = update.get("completed_sessions", 0)
                progress["sessions_total"] = update.get("total_sessions", 0)
                progress["current_session"] = update.get("current_session")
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
        try:
            update_task_progress(job_id, progress, status="running")
        except Exception:
            logger.exception("ODR task progress persistence failed job=%s", job_id)
        logger.info("ODR activity job=%s event=%s symbol=%s page=%s pages=%s bars=%s",
                    job_id, event, update.get("current_symbol"), update.get("page"),
                    update.get("pages_received"), update.get("bars_received"))
        if event == "symbol_complete":
            send_telegram_message(
                f"⏳ تقدم اختبار ODR — {update['completed']}/{update['total']}\n"
                f"السهم المكتمل: {update['current_symbol']}\n"
                f"التغطية: {'مكتملة' if update.get('coverage_ok') else 'غير مكتملة'}\n"
                f"الصفقات المسجلة: {update.get('symbol_trades', 0)}\n"
                f"الرقم المرجعي: <code>{job_id}</code>",
                chat_id=TELEGRAM_CHAT_ID,
                parse_mode="HTML",
            )
    try:
        result = run_odr_six_month_backtest(symbols, progress_callback=on_progress, feed=feed)
        status = "completed" if result.get("success") else "completed_with_coverage_gaps"
        with ODR_BACKTEST_LOCK:
            previous = ODR_BACKTEST_JOBS.get(job_id, {})
            ODR_BACKTEST_JOBS[job_id] = {
                **previous, "status": status, "result": result,
                "updated_at": datetime.now(NEW_YORK).isoformat(),
            }
        finish_task(job_id, status, result=result)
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
        if symbols == list(DEFAULT_SYMBOLS):
            completion_scope = f"نطاق السوق بالكامل ({len(symbols)} سهم)"
        elif len(symbols) == 1:
            completion_scope = f"السهم: {symbols[0]}"
        else:
            completion_scope = "الأسهم: " + ", ".join(symbols)
        reference_code = get_task_reference(job_id) or job_id
        send_telegram_message(
            "✅ اكتمل اختبار ODR التاريخي.\n"
            f"{completion_scope}\n"
            f"الحالة: {status}\n"
            "رمز المهمة:\n"
            f"<code>{reference_code}</code>\n"
            "📩 انسخ الرقم المرجعي وأرسله إلى ChatGPT لاسترجاع التقرير الكامل.\n"
            "🔒 محاكاة فقط — لا توجد أوامر تداول.",
            chat_id=TELEGRAM_CHAT_ID,
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.exception("ODR six-month backtest job failed.")
        with ODR_BACKTEST_LOCK:
            previous = ODR_BACKTEST_JOBS.get(job_id, {})
            ODR_BACKTEST_JOBS[job_id] = {
                **previous, "status": "failed", "error": str(exc)[:500],
                "updated_at": datetime.now(NEW_YORK).isoformat(),
            }
        try:
            finish_task(job_id, "failed", error=str(exc)[:500])
        except Exception:
            logger.exception("ODR failed task status could not be persisted job=%s", job_id)
        if len(symbols) == 1:
            failure_scope = f"السهم: {symbols[0]}"
        else:
            failure_scope = "الأسهم: " + ", ".join(symbols)
        send_telegram_message(
            "❌ تعذر إكمال اختبار ODR.\n"
            f"{failure_scope}\n"
            "الحالة: Failed\n"
            "الرقم المرجعي:\n"
            f"<code>{job_id}</code>",
            chat_id=TELEGRAM_CHAT_ID,
            parse_mode="HTML",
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
    feed = str(payload.get("feed") or os.getenv("ALPACA_DATA_FEED", "iex")).strip().lower()
    if feed not in ("iex", "sip"):
        return jsonify({"success": False, "error": "feed must be either iex or sip."}), 400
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
            "feed": feed,
            "started_at": datetime.now(NEW_YORK).isoformat(),
        }
    worker = threading.Thread(
        target=_run_odr_backtest_job,
        args=(job_id, symbols, feed),
        name="odr-six-month-backtest",
        daemon=True,
    )
    worker.start()
    return jsonify({
        "success": True, "status": "running", "job_id": job_id,
        "symbols_requested": len(symbols),
        "feed": feed,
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
    try:
        current_session = get_market_session(datetime.now(NEW_YORK).date())
    except Exception:
        logger.exception("Market calendar health lookup failed.")
        current_session = None

    session_status = (
        {
            "date": current_session["date"],
            "open": current_session["open"].isoformat(),
            "close": current_session["close"].isoformat(),
            "source": current_session["source"],
        }
        if current_session else None
    )

    return jsonify({
        "service": "Intraday",
        "version": "1.7-odr",
        "status": "running",
        "odr_enabled": True,
        "odr_user_alerts_enabled": ODR_USER_ALERTS_ENABLED,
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
        "buy_scan_interval_minutes": 5,
        "odr_scan_interval_minutes": 5,
        "market_calendar_source": "Alpaca /v2/calendar",
        "dynamic_market_schedule": True,
        "market_session": session_status,
        "scan_schedule": (
            "BUY/ODR scans every 5 minutes within official Alpaca session; "
            "baseline 5 minutes before open; opening report +26 minutes; "
            "daily report +15 minutes after actual close"
        ),
        "event_migration_ready": EVENT_MIGRATION_READY,
    })


# ==========================================================
# SCHEDULER
# ==========================================================

def complete_startup_rollout():
    """
    Wait for Render's previous instance to drain, then finalize the
    backward-incompatible recommendation index migration and resume jobs.
    """
    global EVENT_MIGRATION_READY

    try:
        migration = finalize_intraday_recommendation_event_migration()
        if not isinstance(migration, dict) or not migration.get("success"):
            raise RuntimeError("Recommendation event migration did not complete")

        EVENT_MIGRATION_READY = True

        if scheduler is not None and scheduler.running:
            scheduler.resume()

        logger.info(
            "Intraday rollout warm-up completed; scheduler resumed. %s",
            migration,
        )
    except Exception:
        logger.exception(
            "Intraday rollout warm-up failed; scheduled scans remain paused."
        )


def schedule_startup_rollout():
    timer = threading.Timer(
        ROLLOUT_WARMUP_SECONDS,
        complete_startup_rollout,
    )
    timer.daemon = True
    timer.start()
    logger.info(
        "Intraday scheduler rollout warm-up scheduled for %s seconds.",
        ROLLOUT_WARMUP_SECONDS,
    )


_SESSION_DISPATCH_LOCK = threading.Lock()
_SESSION_TASKS_COMPLETED = set()


def dispatch_market_session_tasks():
    """Drive all session work from Alpaca's official daily market calendar."""
    now = datetime.now(NEW_YORK)
    try:
        session = get_market_session(now.date())
    except Exception:
        logger.exception(
            "Unable to load official market calendar; session jobs skipped safely."
        )
        return

    if not session:
        logger.info("No official US market session for %s; scheduled work skipped.", now.date())
        return

    market_open = session["open"]
    market_close = session["close"]
    session_key = now.date().isoformat()
    elapsed_seconds = (now - market_open).total_seconds()

    def run_once(task_name, callback):
        key = (session_key, task_name)
        with _SESSION_DISPATCH_LOCK:
            if key in _SESSION_TASKS_COMPLETED:
                return
            result = callback()
            if isinstance(result, dict) and result.get("success") is False:
                logger.warning("Session task %s did not succeed; it will retry on the next dispatcher tick.", task_name)
                return
            _SESSION_TASKS_COMPLETED.add(key)
            # Keep the in-memory guard bounded to recent sessions.
            if len(_SESSION_TASKS_COMPLETED) > 20:
                keep_dates = {session_key, (now - timedelta(days=3)).date().isoformat()}
                _SESSION_TASKS_COMPLETED.intersection_update(
                    item for item in _SESSION_TASKS_COMPLETED if item[0] in keep_dates
                )

    # The baseline remains five minutes before the actual session open.
    if -5 * 60 <= elapsed_seconds < 0:
        run_once("baseline", capture_session_baseline)
        return

    if elapsed_seconds < 0 or now >= market_close:
        if market_close + timedelta(minutes=15) <= now < market_close + timedelta(minutes=75):
            run_once("daily_report", send_intraday_daily_report)
        return

    # Anchor the five-minute cadence to the actual opening bell, not a fixed
    # wall-clock hour. This also naturally handles early-close sessions.
    elapsed_minutes = int(elapsed_seconds // 60)
    if elapsed_minutes % 5 == 0:
        run_once(f"buy_scan_{elapsed_minutes}", run_intraday_scan)
        run_once(f"odr_scan_{elapsed_minutes}", lambda: run_odr_scan(source="scheduled"))

    # Preserve the existing opening portrait timing as +26 minutes from open.
    if 26 <= elapsed_minutes <= 27:
        run_once("opening_report", send_intraday_opening_report)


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
        attach_scheduler_observability(new_scheduler, logger)
        new_scheduler.add_job(
            dispatch_market_session_tasks,
            IntervalTrigger(minutes=1, timezone=NEW_YORK),
            id="intraday_dynamic_market_session_dispatcher",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=120,
        )

        try:
            new_scheduler.start(paused=True)
            scheduler = new_scheduler
            logger.info(
                "Intraday dynamic market-calendar scheduler prepared: "
                "calendar-driven baseline, BUY/ODR scans, opening and closing reports."
            )
            log_scheduler_jobs(scheduler, logger)
            schedule_startup_rollout()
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
    diagnostic_result = initialize_intraday_diagnostics()
    logger.info("Intraday diagnostics initialization: %s", diagnostic_result)
except Exception:
    logger.exception("Intraday diagnostics initialization failed; scan logic remains available.")


try:
    task_store_result = initialize_task_store()
    logger.info("Task store initialization: %s", task_store_result)
except Exception:
    logger.exception("Task store initialization failed.")

try:
    odr_storage_result = initialize_odr_storage()
    logger.info("ODR storage initialization: %s", odr_storage_result)
except Exception:
    logger.exception("ODR storage initialization failed; ODR persistence is unavailable.")

try:
    odr_diagnostic_result = initialize_odr_diagnostics()
    logger.info("ODR diagnostics initialization: %s", odr_diagnostic_result)
except Exception:
    logger.exception("ODR diagnostics initialization failed; ODR scan logic remains available.")

try:
    recommendations_result = initialize_intraday_recommendations()
    logger.info("Intraday recommendations initialization: %s", recommendations_result)
except Exception:
    logger.exception("Intraday recommendations initialization failed.")

try:
    report_archive_result = initialize_report_archive()
    logger.info("Intraday report archive initialization: %s", report_archive_result)
except Exception:
    logger.exception("Intraday report archive initialization failed; report archival is unavailable.")

try:
    logger.info("Intraday alert controls initialization: %s", initialize_alert_controls())
except Exception:
    logger.exception("Intraday alert controls initialization failed; alert delivery will fail closed.")

register_telegram_webhook()

# Optional one-shot diagnostic runner. It is enabled only temporarily by the
# operator through Render environment variables, and is never part of ODR scans.
if (
    os.getenv("RUN_TWELVE_DATA_IBM_TEST_ONCE", "false").strip().lower() == "true"
    and os.getenv("TWELVE_DATA_API_KEY", "").strip()
):
    def _run_startup_twelvedata_ibm_test():
        try:
            result = run_ibm_source_comparison(
                progress_callback=lambda event: logger.info(
                    "Startup IBM source comparison progress: %s", event
                ),
                feed_override=os.getenv("IBM_SOURCE_COMPARISON_FEED", "sip"),
            )
            comparison = result.get("comparison", {})
            logger.info(
                "Startup IBM source comparison finished: success=%s "
                "Alpaca=%s TwelveData=%s overlap=%s comparison=%s",
                result.get("success"),
                result.get("alpaca", {}).get("bars"),
                result.get("twelve_data", {}).get("bars"),
                comparison.get("overlap_bars"),
                comparison,
            )
            send_telegram_message(
                "📊 IBM SIX-MONTH DATA CHECK\n"
                f"Status: {'SUCCESS' if result.get('success') else 'INCOMPLETE'}\n"
                f"Alpaca ({result.get('feed', '').upper()}): "
                f"{result.get('alpaca', {}).get('bars', 0):,} bars / "
                f"{result.get('alpaca', {}).get('sessions', 0)} sessions\n"
                f"Twelve Data: {result.get('twelve_data', {}).get('bars', 0):,} bars / "
                f"{result.get('twelve_data', {}).get('sessions', 0)} sessions\n"
                f"Matched timestamps: {comparison.get('overlap_bars', 0):,}\n"
                f"VWAP mean difference: "
                f"{comparison.get('vwap', {}).get('mean_abs_difference_pct')}%\n"
                "Alpaca remains the production ODR source. No orders submitted."
            )
        except Exception as exc:
            logger.exception("Startup Twelve Data IBM comparison failed")
            send_telegram_message(
                "❌ IBM Twelve Data check failed: " + str(exc)[:500]
            )

    threading.Thread(
        target=_run_startup_twelvedata_ibm_test,
        name="startup-twelvedata-ibm-check",
        daemon=True,
    ).start()

if __name__ == "__main__":
    if ENABLE_SCHEDULER:
        start_scheduler()
    else:
        schedule_startup_rollout()

    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "10000")),
    )
