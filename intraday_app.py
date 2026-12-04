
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
import threading
import hmac
import io
from PIL import Image, ImageDraw, ImageFont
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
    get_intraday_recommendations,
)


# ==========================================================
# CONFIGURATION
# ==========================================================

app = Flask(__name__)

NEW_YORK = ZoneInfo("America/New_York")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
TELEGRAM_WEBHOOK_SECRET = os.getenv(
    "TELEGRAM_WEBHOOK_SECRET", ""
)
INTRADAY_SHARED_SECRET = os.getenv(
    "INTRADAY_SHARED_SECRET", ""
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
            "/health - حالة الخدمة\n\n"
            "Available commands:\n"
            "/start - Open menu\n"
            "/menu - Show menu\n"
            "/health - Service status",
            chat_id=chat_id,
            reply_markup=telegram_main_keyboard(),
        )
        return

    action = MENU_ITEMS.get(text)

    if action:
        if action == "history":
            response_text = format_intraday_recommendation_history()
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

        telegram_sent = False

        try:
            report_image = create_intraday_report_image(
                result,
                source=source,
            )

            telegram_sent = send_telegram_photo(
                report_image,
                caption=(
                    "INTRADAY INTELLIGENCE | "
                    f"{result.get('timestamp', 'N/A')}"
                ),
            )

        except Exception:
            logger.exception("Image report generation failed.")

        if not telegram_sent:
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
        "version": "1.6",
        "status": "running",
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


register_telegram_webhook()

if ENABLE_SCHEDULER:
    start_scheduler()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "10000")),
    )
