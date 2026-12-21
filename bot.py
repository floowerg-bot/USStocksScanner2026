
import os
import json
import html
import logging
import threading
import time
import uuid
import io

from PIL import Image, ImageDraw, ImageFont

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import requests
import pandas as pd
import pandas_market_calendars as mcal
import yfinance as yf
from market_data import download_history
from swing_intraday_monitor import evaluate_intraday_bars
import psycopg

from psycopg.types.json import Jsonb
from flask import Flask, request
from recommendations import filter_recommendation_view
from swing_signal_quality import (
    price_action_confirmation,
    reject_sharp_selloff_rebound,
    location_score,
    validate_entry_quote,
    recommendation_card_levels,
    standard_entry_allowed,
    structural_trade_levels,
)


# ==========================================================
# US STOCKS SCANNER V10 - Render + Neon + Telegram
# V9 technical entry rules preserved
# ==========================================================

app = Flask(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
TELEGRAM_API = (
    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"
    if TELEGRAM_TOKEN else ""
)
TELEGRAM_WEBHOOK_SECRET = os.getenv(
    "TELEGRAM_WEBHOOK_SECRET", ""
).strip()
TELEGRAM_OWNER_ID = os.getenv("TELEGRAM_OWNER_ID", "").strip()
TASK_REGISTRY_SHARED_SECRET = os.getenv("TASK_REGISTRY_SHARED_SECRET", "").strip()
TASK_REGISTRY_URL = os.getenv("TASK_REGISTRY_URL", "https://intraday-engine.onrender.com").rstrip("/")

MIZAN_URL = "https://askmizan.com/api/v1/screen/{}"

DEFAULT_VALIDITY_DAYS = 6
MAX_VALIDITY_DAYS = 10
MAX_ALERTS = 10
SHARIA_CACHE_HOURS = 24
SHARIA_UNKNOWN_CACHE_HOURS = 1

NY = ZoneInfo("America/New_York")

_NYSE_CALENDAR = mcal.get_calendar("NYSE")
_NYSE_SESSION_CACHE = {}


def get_nyse_market_session(day=None):
    """Return the official NYSE regular session, including early closes."""
    if day is None:
        day = datetime.now(NY).date()
    elif isinstance(day, str):
        day = pd.Timestamp(day).date()
    elif isinstance(day, pd.Timestamp):
        day = day.date()

    key = day.isoformat()
    if key in _NYSE_SESSION_CACHE:
        return _NYSE_SESSION_CACHE[key]

    schedule = _NYSE_CALENDAR.schedule(
        start_date=day.isoformat(),
        end_date=day.isoformat(),
    )
    if schedule is None or schedule.empty:
        _NYSE_SESSION_CACHE[key] = None
        return None

    row = schedule.iloc[0]
    market_open = pd.Timestamp(row["market_open"])
    market_close = pd.Timestamp(row["market_close"])
    if market_open.tzinfo is None:
        market_open = market_open.tz_localize("UTC")
    if market_close.tzinfo is None:
        market_close = market_close.tz_localize("UTC")

    session = {
        "date": key,
        "open": market_open.tz_convert(NY).to_pydatetime(),
        "close": market_close.tz_convert(NY).to_pydatetime(),
        "source": "pandas_market_calendars:NYSE",
    }
    if session["close"] <= session["open"]:
        raise ValueError("NYSE calendar returned invalid session boundaries")

    _NYSE_SESSION_CACHE[key] = session
    return session

scan_lock = threading.Lock()
database_lock = threading.RLock()
scheduler_started = False
latest_swing_scan_id = None
analysis_failure_reasons = {}


# ==========================================================
# DATABASE
# ==========================================================

def get_database_url():
    value = os.getenv("DATABASE_URL", "").strip().strip('"').strip("'")

    if not value:
        raise RuntimeError(
            "DATABASE_URL is missing. Check Render Environment Variables."
        )

    if value.startswith("postgres://"):
        value = value.replace("postgres://", "postgresql://", 1)

    return value


def db_connect():
    return psycopg.connect(
        get_database_url(),
        connect_timeout=20,
        sslmode="require"
    )


def normalize_record(record):
    r = dict(record)

    r.setdefault("id", str(uuid.uuid4()))
    r["symbol"] = str(r.get("symbol", "")).upper()

    entry = float(
        r.get("entry_price", r.get("entry", r.get("price", 0))) or 0
    )

    r["entry_price"] = entry

    # Never manufacture levels for legacy or incomplete records.
    # Missing structural levels remain zero and cannot be presented as a trade.
    r.setdefault("target_price", r.get("target", 0))
    r.setdefault("stop_price", r.get("stop", 0))

    r["target_price"] = float(r.get("target_price") or 0)
    r["stop_price"] = float(r.get("stop_price") or 0)

    r["entry"] = entry
    r["target"] = r["target_price"]
    r["stop"] = r["stop_price"]

    r.setdefault("price", entry)
    r.setdefault("current_price", entry)
    r.setdefault("highest_price", entry if entry > 0 else None)
    r.setdefault("lowest_price", entry if entry > 0 else None)

    r.setdefault("target_pct", 10.0)
    r.setdefault("stop_pct", 5.0)

    r.setdefault("status", "ACTIVE")
    r.setdefault(
        "created_at",
        datetime.now(timezone.utc).isoformat()
    )
    r.setdefault(
        "updated_at",
        datetime.now(timezone.utc).isoformat()
    )

    r.setdefault("validity_days", DEFAULT_VALIDITY_DAYS)
    r.setdefault("valid_trading_days", DEFAULT_VALIDITY_DAYS)
    r.setdefault("max_validity_days", MAX_VALIDITY_DAYS)

    r.setdefault("trading_days_elapsed", 0)
    r.setdefault("days_remaining", DEFAULT_VALIDITY_DAYS)

    r.setdefault("extended", False)
    r.setdefault("extension_count", 0)

    r.setdefault("profit_loss_pct", 0.0)
    r.setdefault("result", None)

    r.setdefault("entry_session", None)
    r.setdefault("last_checked_session", None)
    r.setdefault("alert_flags", {})

    return r


def initialize_database():
    with database_lock, db_connect() as conn, conn.cursor() as cur:

        cur.execute("""
            CREATE TABLE IF NOT EXISTS recommendations (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                status TEXT NOT NULL,
                record_data JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)

        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_recommendations_symbol
            ON recommendations(symbol)
        """)

        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_recommendations_status
            ON recommendations(status)
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS swing_scan_diagnostics (
                id BIGSERIAL PRIMARY KEY,
                scan_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                outcome TEXT NOT NULL,
                stage TEXT NOT NULL,
                diagnostic JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (scan_id, symbol)
            )
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_swing_scan_diagnostics_symbol_created
            ON swing_scan_diagnostics(symbol, created_at DESC)
        """)

        cur.execute("SELECT COUNT(*) FROM recommendations")
        count = cur.fetchone()[0]

        # Import old JSON recommendations only if Neon is empty.
        if count == 0:
            legacy = os.getenv(
                "RECOMMENDATIONS_FILE",
                "recommendations.json"
            )

            if os.path.exists(legacy):
                try:
                    with open(legacy, encoding="utf-8") as f:
                        old_records = json.load(f)

                    if isinstance(old_records, dict):
                        old_records = list(old_records.values())

                    for old in old_records if isinstance(old_records, list) else []:
                        if not isinstance(old, dict):
                            continue

                        r = normalize_record(old)

                        cur.execute("""
                            INSERT INTO recommendations
                            (id, symbol, status, record_data)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT(id) DO NOTHING
                        """, (
                            r["id"],
                            r["symbol"],
                            r["status"],
                            Jsonb(r)
                        ))

                    logger.info("Legacy recommendations migration completed")

                except Exception:
                    logger.exception("Legacy migration failed")

    count = len(load_recommendations())

    logger.info("Neon initialized; recommendations=%s", count)

    return count


def load_recommendations():
    with db_connect() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT record_data
            FROM recommendations
            ORDER BY created_at DESC
        """)
        rows = cur.fetchall()

    records = []

    for (data,) in rows:
        if isinstance(data, str):
            data = json.loads(data)

        if isinstance(data, dict):
            records.append(normalize_record(data))

    return records


def persist_scan_diagnostics(scan_id, universe, analyses, analysis_failures=None):
    """Persist one auditable root-cause record for every symbol in a scan."""
    rows = []
    analysis_failures = analysis_failures or {}
    for symbol, markets in universe.items():
        item = analyses.get(symbol)
        if not isinstance(item, dict):
            failure_reason = analysis_failures.get(symbol, "ANALYSIS_UNAVAILABLE")
            outcome, stage = str(failure_reason), "DATA"
            details = {
                "markets": markets,
                "analysis_available": False,
                "analysis_failure_reason": failure_reason,
            }
        else:
            signal = str(item.get("signal") or "NO SIGNAL").upper()
            sharia = str(item.get("sharia") or "NOT_CHECKED").upper()
            block_reason = item.get("entry_block_reason")
            if signal not in ("STRONG BUY", "MEDIUM", "EARLY OPPORTUNITY"):
                outcome, stage = "NO_ELIGIBLE_SIGNAL", "TECHNICAL"
            elif sharia != "HALAL":
                outcome = "SHARIA_" + sharia
                stage = "SHARIA"
            elif block_reason:
                outcome, stage = str(block_reason), "ENTRY_VALIDATION"
            elif item.get("entry_allowed") is not True:
                outcome, stage = "TECHNICAL_ENTRY_RULES_NOT_MET", "TECHNICAL"
            elif item.get("entry_from_record") is True:
                outcome, stage = "RECOMMENDATION_PERSISTED", "PERSISTENCE"
            else:
                outcome = str(item.get("persistence_state") or "NOT_PERSISTED")
                stage = "PERSISTENCE"

            details = {
                "markets": markets,
                "analysis_available": True,
                "candle_date": item.get("candle_date"),
                "score": item.get("score"),
                "signal": signal,
                "entry_allowed": item.get("entry_allowed"),
                "trend_up": item.get("trend_up"),
                "macd_bullish": item.get("macd_bullish"),
                "rsi": item.get("rsi"),
                "volume_ratio": item.get("volume_ratio"),
                "near_resistance": item.get("near_resistance"),
                "extended": item.get("extended"),
                "price_action": item.get("price_action"),
                "rebound_guard": item.get("rebound_guard"),
                "structural_target": item.get("target_price"),
                "structural_stop": item.get("stop_price"),
                "sharia": sharia,
                "entry_block_reason": block_reason,
                "entry_quote_blocked": item.get("entry_quote_blocked"),
                "entry_quote_timestamp": item.get("entry_quote_timestamp"),
                "entry_quote_gap": item.get("entry_quote_gap"),
                "persistence_state": item.get("persistence_state"),
                "recommendation_id": item.get("recommendation_id"),
            }
        rows.append((scan_id, symbol, outcome, stage, Jsonb(details)))

    if not rows:
        return 0
    try:
        with database_lock, db_connect() as conn, conn.cursor() as cur:
            cur.executemany("""
                INSERT INTO swing_scan_diagnostics
                    (scan_id, symbol, outcome, stage, diagnostic)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (scan_id, symbol) DO UPDATE SET
                    outcome = EXCLUDED.outcome,
                    stage = EXCLUDED.stage,
                    diagnostic = EXCLUDED.diagnostic,
                    created_at = NOW()
            """, rows)
        logger.info("Swing root-cause diagnostics persisted: scan_id=%s symbols=%s", scan_id, len(rows))
        return len(rows)
    except Exception:
        # Diagnostics must never change or interrupt the trading-signal pipeline.
        logger.exception("Swing root-cause diagnostics persistence failed: scan_id=%s", scan_id)
        return 0


def update_scan_delivery_diagnostic(scan_id, symbol, delivered, attempted, failures, report_failures=0):
    try:
        payload = Jsonb({
            "delivery": {
                "attempted_chats": attempted,
                "failed_chats": failures,
                "report_failures": report_failures,
                "all_deliveries_accepted": delivered,
            }
        })
        with database_lock, db_connect() as conn, conn.cursor() as cur:
            cur.execute("""
                UPDATE swing_scan_diagnostics
                SET diagnostic = diagnostic || %s,
                    outcome = CASE
                        WHEN %s THEN 'DELIVERED'
                        WHEN %s > 0 AND %s = 0 THEN 'REPORT_DELIVERY_FAILED'
                        WHEN %s = 0 THEN 'NOT_SENT_NO_RECIPIENTS'
                        ELSE 'DELIVERY_FAILED'
                    END,
                    stage = 'DELIVERY',
                    created_at = NOW()
                WHERE scan_id = %s AND symbol = %s
            """, (
                payload, delivered, report_failures, attempted, scan_id, symbol
            ))
    except Exception:
        logger.exception("Swing delivery diagnostic update failed: scan_id=%s symbol=%s", scan_id, symbol)


def save_recommendation(record):
    r = normalize_record(record)

    with database_lock, db_connect() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO recommendations
            (id, symbol, status, record_data, updated_at)
            VALUES (%s, %s, %s, %s, NOW())

            ON CONFLICT(id) DO UPDATE SET
                symbol = EXCLUDED.symbol,
                status = EXCLUDED.status,
                record_data = EXCLUDED.record_data,
                updated_at = NOW()
        """, (
            r["id"],
            r["symbol"],
            r["status"],
            Jsonb(r)
        ))

    return r


def create_recommendation(data):
    symbol = str(data.get("symbol", "")).upper().strip()

    if not symbol:
        return None, "INVALID_SYMBOL"

    signal = str(data.get("signal", "")).upper()
    if signal not in ("STRONG BUY", "EARLY OPPORTUNITY"):
        return None, "SIGNAL_NOT_ELIGIBLE"

    if str(data.get("sharia", "UNKNOWN")).upper() != "HALAL":
        return None, "SHARIA_NOT_ELIGIBLE"

    try:
        price = float(data.get("price") or 0)
    except (TypeError, ValueError, OverflowError):
        return None, "INVALID_PRICE"
    if price <= 0:
        return None, "INVALID_PRICE"

    # Check active duplicates before validating the new candidate's levels.
    # This preserves the established lifecycle response for already-active symbols.
    with database_lock, db_connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT pg_advisory_xact_lock(
                hashtext('recommendations_active_symbol'),
                hashtext(%s)
            )
            """,
            (symbol,)
        )
        cur.execute(
            """
            SELECT record_data
            FROM recommendations
            WHERE symbol = %s
              AND status = 'ACTIVE'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (symbol,)
        )
        existing = cur.fetchone()
        if existing:
            existing_data = existing[0]
            if isinstance(existing_data, str):
                existing_data = json.loads(existing_data)
            if isinstance(existing_data, dict):
                existing_record = normalize_record(existing_data)
                existing_entry = float(existing_record.get("entry_price") or 0)
                existing_target = float(existing_record.get("target_price") or 0)
                existing_stop = float(existing_record.get("stop_price") or 0)
                if existing_target > existing_entry > existing_stop > 0:
                    return existing_record, "ALREADY_ACTIVE"
                logger.warning(
                    "Ignoring legacy ACTIVE recommendation with invalid structural levels "
                    "when checking duplicate symbol: %s (%s)",
                    symbol, existing_record.get("id")
                )

        try:
            target = float(data.get("target_price") or 0)
            stop = float(data.get("stop_price") or 0)
        except (TypeError, ValueError, OverflowError):
            return None, "INVALID_STRUCTURAL_LEVELS"
        if not (target > price > stop > 0):
            return None, "NO_VALID_STRUCTURAL_LEVELS"
        if (target - price) / (price - stop) < 2.0:
            return None, "STRUCTURAL_REWARD_RISK_BELOW_2R"

        now = datetime.now(timezone.utc).isoformat()
        market_session = datetime.now(NY).date().isoformat()
        record = normalize_record({
            "id": str(uuid.uuid4()),
            "symbol": symbol,
            "signal": signal,
            "recommendation_type": "EARLY" if signal == "EARLY OPPORTUNITY" else "STANDARD",
            "markets": data.get("markets", []),
            "sharia": "HALAL",
            "score": data.get("score", 0),
            "analysis_snapshot": data.get("analysis_snapshot", {}),
            "reference_close": data.get("reference_close"),
            "entry_quote_timestamp": data.get("entry_quote_timestamp"),
            "entry_price": price,
            "target_price": target,
            "stop_price": stop,
            "price": price,
            "current_price": price,
            "status": "ACTIVE",
            "created_at": now,
            "updated_at": now,
            "validity_days": DEFAULT_VALIDITY_DAYS,
            "valid_trading_days": DEFAULT_VALIDITY_DAYS,
            "max_validity_days": MAX_VALIDITY_DAYS,
            "trading_days_elapsed": 0,
            "days_remaining": DEFAULT_VALIDITY_DAYS,
            "entry_session": market_session,
            "last_checked_session": market_session,
            "alert_flags": {}
        })
        cur.execute(
            """
            INSERT INTO recommendations
                (id, symbol, status, record_data)
            VALUES (%s, %s, %s, %s)
            """,
            (record["id"], symbol, "ACTIVE", Jsonb(record))
        )

    logger.info("Recommendation created: %s", symbol)
    return record, "CREATED"

def _observed_date(day):
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _nth_weekday(year, month, weekday, n):
    first = datetime(year, month, 1).date()
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year, month, weekday):
    if month == 12:
        day = datetime(year + 1, 1, 1).date() - timedelta(days=1)
    else:
        day = datetime(year, month + 1, 1).date() - timedelta(days=1)
    return day - timedelta(days=(day.weekday() - weekday) % 7)


def _easter_sunday(year):
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return datetime(year, month, day).date()


def nyse_market_holidays(year):
    holidays = set()
    fixed = [(1, 1), (6, 19), (7, 4), (12, 25)]
    for month, day in fixed:
        actual = datetime(year, month, day).date()
        holidays.add(_observed_date(actual))
        if month == 1 and day == 1 and actual.weekday() == 5:
            # Saturday New Year's Day is observed on the prior Dec 31.
            holidays.add(datetime(year - 1, 12, 31).date())
    holidays.update({
        _nth_weekday(year, 1, 0, 3),   # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),   # Presidents' Day
        _last_weekday(year, 5, 0),     # Memorial Day
        _nth_weekday(year, 9, 0, 1),   # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
        _easter_sunday(year) - timedelta(days=2),  # Good Friday
    })
    return holidays


def is_nyse_trading_day(day):
    """Use the exchange calendar rather than weekday/holiday approximations."""
    try:
        return get_nyse_market_session(day) is not None
    except Exception:
        logger.exception("NYSE market calendar lookup failed")
        return False


def trading_days_between(start_value, end_value):
    """Count completed NYSE sessions strictly after start through end."""
    try:
        start = pd.Timestamp(start_value).date()
        end = pd.Timestamp(end_value).date()
        if end <= start:
            return 0
        return sum(
            1 for day in pd.date_range(start + timedelta(days=1), end, freq="D")
            if is_nyse_trading_day(day.date())
        )
    except Exception:
        logger.exception("Trading-day calculation failed")
        return 0


# ==========================================================
# JSON FILES
# ==========================================================

CHAT_FILE = "chats.json"
POSITIONS_FILE = "positions.json"
SHARIA_CACHE_FILE = "sharia_cache.json"
WATCHLIST_FILE = "watchlist.json"
WATCH_STATE_FILE = "watch_alert_state.json"
WATCH_SCHEDULE_FILE = "watch_schedule.json"
LANGUAGE_FILE = "user_languages.json"
PENDING_ANALYSIS_FILE = "pending_analysis.json"
ADMIN_FILE = "admin_chat_ids.json"


STATE_CACHE = None


def load_json(filename, default):
    """Load state from Neon once per process; migrate legacy JSON files lazily."""
    global STATE_CACHE
    try:
        with database_lock:
            if STATE_CACHE is None:
                with db_connect() as conn, conn.cursor() as cur:
                    cur.execute("CREATE TABLE IF NOT EXISTS bot_state (state_key TEXT PRIMARY KEY, state_data JSONB NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
                    cur.execute("SELECT state_key, state_data FROM bot_state")
                    rows = cur.fetchall()
                STATE_CACHE = {}
                for key, value in rows:
                    STATE_CACHE[str(key)] = json.loads(value) if isinstance(value, str) else value

            if filename in STATE_CACHE:
                return STATE_CACHE[filename]

            legacy = default
            if os.path.exists(filename):
                try:
                    with open(filename, encoding="utf-8") as file:
                        legacy = json.load(file)
                except (OSError, json.JSONDecodeError):
                    logger.exception("Legacy state file could not be read: %s", filename)

            with db_connect() as conn, conn.cursor() as cur:
                cur.execute("INSERT INTO bot_state (state_key, state_data) VALUES (%s, %s) ON CONFLICT (state_key) DO NOTHING", (filename, Jsonb(legacy)))
            STATE_CACHE[filename] = legacy
            logger.info("Bot state loaded/migrated to Neon: %s", filename)
            return legacy
    except Exception:
        logger.exception("Neon state load failed for %s", filename)
        try:
            with open(filename, encoding="utf-8") as file:
                return json.load(file)
        except (OSError, json.JSONDecodeError):
            return default


def save_json(filename, data):
    global STATE_CACHE
    try:
        with database_lock:
            with db_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("CREATE TABLE IF NOT EXISTS bot_state (state_key TEXT PRIMARY KEY, state_data JSONB NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
                    cur.execute("INSERT INTO bot_state (state_key, state_data, updated_at) VALUES (%s, %s, NOW()) ON CONFLICT (state_key) DO UPDATE SET state_data = EXCLUDED.state_data, updated_at = NOW()", (filename, Jsonb(data)))

            # Update the process cache only after the Neon transaction commits.
            if STATE_CACHE is None:
                STATE_CACHE = {}
            STATE_CACHE[filename] = data

        return True
    except Exception:
        logger.exception("Neon state save failed for %s", filename)
        return False


chat_ids = load_json(CHAT_FILE, [])
positions = load_json(POSITIONS_FILE, {})

sharia_cache = load_json(SHARIA_CACHE_FILE, {})
watchlists = load_json(WATCHLIST_FILE, {})
watch_alert_state = load_json(WATCH_STATE_FILE, {})
watch_schedule = load_json(WATCH_SCHEDULE_FILE, {})
user_languages = load_json(LANGUAGE_FILE, {})
pending_analysis = load_json(PENDING_ANALYSIS_FILE, {})
admin_chat_ids = load_json(ADMIN_FILE, [])

latest_results = {}


# ==========================================================
# TELEGRAM
# ==========================================================

def telegram_request(method, payload):
    if not TELEGRAM_TOKEN:
        return None

    # Retry only when the TCP connection was never established. Retrying
    # timeouts or HTTP errors could duplicate a message already accepted by
    # Telegram, so those remain single-attempt failures.
    for attempt in range(3):
        try:
            response = requests.post(
                f"{TELEGRAM_API}/{method}",
                json=payload,
                timeout=25
            )

            response.raise_for_status()

            result = response.json()

            if not result.get("ok"):
                logger.error("Telegram API error: %s", result)

            return result

        except requests.exceptions.ConnectionError as error:
            network_unreachable = "[Errno 101] Network is unreachable" in str(error)
            if network_unreachable and attempt < 2:
                delay = attempt + 1
                logger.warning(
                    "Telegram connection unavailable before send; retrying in %ss "
                    "(attempt %s/3)",
                    delay, attempt + 1
                )
                time.sleep(delay)
                continue
            logger.exception("Telegram request failed")
            return None

        except Exception:
            logger.exception("Telegram request failed")
            return None

    return None


def send_message(chat_id, message, reply_markup=None, parse_mode=None):
    payload = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True
    }

    if reply_markup:
        payload["reply_markup"] = reply_markup

    if parse_mode:
        payload["parse_mode"] = parse_mode

    return telegram_request("sendMessage", payload)


def answer_callback(callback_id, text=""):
    telegram_request(
        "answerCallbackQuery",
        {
            "callback_query_id": callback_id,
            "text": text,
            "show_alert": False
        }
    )


def register_chat(chat_id):
    value = str(chat_id)

    if value in chat_ids:
        return True

    chat_ids.append(value)
    if save_json(CHAT_FILE, chat_ids):
        return True

    chat_ids.remove(value)
    logger.error("Chat registration could not be persisted: %s", value)
    return False


def role_of(chat_id):
    value = str(chat_id)
    if TELEGRAM_OWNER_ID and value == TELEGRAM_OWNER_ID:
        return "OWNER"
    if value in {str(item) for item in admin_chat_ids}:
        return "ADMIN"
    return "USER"


def is_admin(chat_id):
    return role_of(chat_id) in ("OWNER", "ADMIN")


def is_owner(chat_id):
    return role_of(chat_id) == "OWNER"


def add_admin(chat_id):
    value = str(chat_id).strip()
    if not value or value == TELEGRAM_OWNER_ID:
        return False

    if value in {str(item) for item in admin_chat_ids}:
        return True

    admin_chat_ids.append(value)
    if save_json(ADMIN_FILE, admin_chat_ids):
        return True

    admin_chat_ids.remove(value)
    logger.error("Admin addition could not be persisted: %s", value)
    return False


def remove_admin(chat_id):
    value = str(chat_id).strip()
    if not value or value == TELEGRAM_OWNER_ID:
        return False

    original = list(admin_chat_ids)
    updated = [str(item) for item in original if str(item) != value]
    if len(updated) == len(original):
        return False

    admin_chat_ids[:] = updated
    if save_json(ADMIN_FILE, admin_chat_ids):
        return True

    admin_chat_ids[:] = original
    logger.error("Admin removal could not be persisted: %s", value)
    return False


def broadcast(message):
    for cid in list(chat_ids):
        send_message(cid, message)


def language_of(chat_id):
    # The Telegram interface is Arabic-only; language switching was removed.
    return "ar"


# ==========================================================
# WATCHLIST
# ==========================================================

def get_watchlist(chat_id):
    return watchlists.get(str(chat_id), [])


def add_to_watchlist(chat_id, symbol):
    key = str(chat_id)
    symbol = str(symbol).upper().strip()

    if not symbol:
        return False

    watchlists.setdefault(key, [])

    if symbol in watchlists[key]:
        return False

    watchlists[key].append(symbol)

    if save_json(WATCHLIST_FILE, watchlists):
        return True

    # Roll back the in-memory change when Neon did not confirm persistence.
    watchlists[key].remove(symbol)
    if not watchlists[key]:
        watchlists.pop(key, None)

    return None


def send_watchlist(chat_id):
    items = get_watchlist(chat_id)

    if not items:
        message = (
            "⭐ قائمة المراقبة فارغة حالياً."
            if language_of(chat_id) == "ar"
            else "Your watchlist is empty."
        )

        send_message(chat_id, message)
        return

    send_message(
        chat_id,
        "⭐ قائمة الأسهم للمراقبة\n\n" +
        "\n".join("• " + symbol for symbol in items)
    )


# ==========================================================
# AAOIFI / MIZAN
# ==========================================================

def check_sharia(symbol):
    symbol = str(symbol).strip().upper()
    now = datetime.now(timezone.utc).timestamp()
    cached = sharia_cache.get(symbol)

    if cached:
        try:
            age = (now - float(cached["timestamp"])) / 3600
            cached_status = cached.get("status")
            cache_hours = (
                SHARIA_CACHE_HOURS
                if cached_status in ("HALAL", "HARAM")
                else SHARIA_UNKNOWN_CACHE_HOURS
                if cached_status == "UNKNOWN"
                else 0
            )

            if cache_hours > 0 and age < cache_hours:
                return cached_status

        except (KeyError, TypeError, ValueError):
            logger.warning("Ignoring invalid AAOIFI cache entry for %s", symbol)

    try:
        response = requests.get(
            MIZAN_URL.format(symbol),
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=20
        )

        response.raise_for_status()
        data = response.json()

        status = None

        for screen in data.get("screens", []):
            if (
                isinstance(screen, dict)
                and str(screen.get("standard", "")).upper() == "AAOIFI"
            ):
                status = (
                    "HALAL" if screen.get("compliant") is True
                    else "HARAM" if screen.get("compliant") is False
                    else None
                )
                break

        if status is None:
            value = str(
                data.get("by_standard", {}).get("AAOIFI", "")
            ).lower()

            status = (
                "HALAL" if value in ("pass", "compliant")
                else "HARAM" if value in ("fail", "non-compliant")
                else None
            )

        if status not in ("HALAL", "HARAM"):
            status = "UNKNOWN"

        sharia_cache[symbol] = {
            "status": status,
            "timestamp": now
        }
        save_json(SHARIA_CACHE_FILE, sharia_cache)

        return status

    except requests.HTTPError as error:
        status_code = (
            error.response.status_code
            if error.response is not None
            else None
        )

        if status_code in (404, 422):
            sharia_cache[symbol] = {
                "status": "UNKNOWN",
                "timestamp": now
            }
            save_json(SHARIA_CACHE_FILE, sharia_cache)
            logger.warning(
                "Mizan has no usable AAOIFI result for %s (HTTP %s); "
                "caching UNKNOWN for %s hour",
                symbol,
                status_code,
                SHARIA_UNKNOWN_CACHE_HOURS,
            )
        else:
            sharia_cache[symbol] = {
                "status": "UNKNOWN",
                "timestamp": now
            }
            save_json(SHARIA_CACHE_FILE, sharia_cache)
            logger.warning(
                "Mizan HTTP request failed for %s (HTTP %s); "
                "caching fail-closed UNKNOWN for %s hour",
                symbol, status_code, SHARIA_UNKNOWN_CACHE_HOURS
            )

        return "UNKNOWN"

    except Exception as error:
        sharia_cache[symbol] = {
            "status": "UNKNOWN",
            "timestamp": now
        }
        save_json(SHARIA_CACHE_FILE, sharia_cache)
        logger.warning(
            "Mizan unavailable for %s (%s); "
            "caching fail-closed UNKNOWN for %s hour",
            symbol, type(error).__name__, SHARIA_UNKNOWN_CACHE_HOURS
        )
        return "UNKNOWN"


def sharia_label(status):
    return {
        "HALAL": "🟢 شرعي",
        "HARAM": "🔴 غير شرعي",
        "UNKNOWN": "🟡 غير محسوم"
    }.get(status, "🟡 غير محسوم")


# ==========================================================
# MARKET UNIVERSE
# ==========================================================

def get_nasdaq_symbols():
    url = "https://api.nasdaq.com/api/quote/list-type/nasdaq100"

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/"
    }

    try:
        response = requests.get(url, headers=headers, timeout=20)
        response.raise_for_status()

        data = response.json().get("data", {})
        rows = data.get("rows", [])

        if not rows and isinstance(data.get("data"), dict):
            rows = data["data"].get("rows", [])

        symbols = sorted({
            item["symbol"].strip().replace(".", "-")
            for item in rows
            if item.get("symbol")
        })

        if len(symbols) >= 90:
            return symbols

    except Exception:
        logger.exception("Nasdaq constituents request failed")

    return [
        "AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL",
        "GOOG", "AVGO", "TSLA", "COST", "NFLX", "AMD",
        "PEP", "ADBE", "CSCO", "TMUS", "LIN", "QCOM",
        "INTU", "TXN", "AMGN", "ISRG", "BKNG", "HON",
        "AMAT", "VRTX", "PANW", "ADP", "GILD", "SBUX"
    ]


def get_dow_symbols():
    try:
        tables = pd.read_html(
            "https://en.wikipedia.org/wiki/Dow_Jones_Industrial_Average",
            storage_options={"User-Agent": "Mozilla/5.0"}
        )

        for table in tables:
            column = next(
                (
                    c for c in table.columns
                    if str(c).strip().lower() in ("symbol", "ticker")
                ),
                None
            )

            if column is not None:
                symbols = sorted({
                    str(value).strip().replace(".", "-")
                    for value in table[column].dropna()
                    if str(value).strip().lower() not in ("symbol", "ticker")
                })

                if 25 <= len(symbols) <= 35:
                    return symbols

    except Exception:
        logger.exception("Dow constituents request failed")

    return [
        "AAPL", "AMGN", "AMZN", "AXP", "BA", "CAT",
        "CRM", "CSCO", "CVX", "DIS", "GS", "HD",
        "HON", "IBM", "JNJ", "JPM", "KO", "MCD",
        "MMM", "MRK", "MSFT", "NKE", "NVDA", "PG",
        "SHW", "TRV", "UNH", "V", "VZ", "WMT"
    ]


def get_market_universe():
    universe = {}

    for symbol in get_nasdaq_symbols():
        universe.setdefault(symbol, []).append("NASDAQ-100")

    for symbol in get_dow_symbols():
        universe.setdefault(symbol, []).append("DOW JONES")

    # Include user watchlists so newly listed symbols can use the early-history path.
    for symbols in watchlists.values():
        for symbol in symbols if isinstance(symbols, list) else []:
            normalized = str(symbol).strip().upper().replace(".", "-")
            if normalized:
                universe.setdefault(normalized, []).append("WATCHLIST")

    return universe


def market_label(item):
    return " + ".join(item.get("markets", [])) or "WATCHLIST"


# ==========================================================
# TECHNICAL ANALYSIS - V9 RULES
# ==========================================================

def normalize_data(df):
    if df is None or df.empty:
        return None

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [
            c[0] if isinstance(c, tuple) else c
            for c in df.columns
        ]

    required = ["Close", "High", "Low", "Volume"]

    if not all(column in df.columns for column in required):
        return None

    return df.dropna(subset=["Close", "High"])


def get_completed_data(df):
    if df is None or df.empty:
        return None

    try:
        now = datetime.now(NY)

        in_session = (
            now.weekday() < 5
            and (now.hour, now.minute) >= (9, 30)
            and (now.hour, now.minute) < (16, 0)
        )

        last = pd.Timestamp(df.index[-1])

        if last.tzinfo is not None:
            last = last.tz_convert(NY)

        if (
            in_session
            and last.date() == now.date()
            and len(df) > 1
        ):
            return df.iloc[:-1]

    except Exception:
        logger.exception("Completed candle check failed")

    return df


def calculate_rsi(series, period=14):
    delta = series.diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    rs = avg_gain / avg_loss.replace(0, float("nan"))

    return (100 - 100 / (1 + rs)).fillna(100)


def classify_rsi(value):
    if value < 50:
        return {
            "status": "WEAK",
            "label": "زخم RSI ضعيف - انتظار تحسن المؤشر"
        }

    if value <= 68:
        return {
            "status": "READY",
            "label": "RSI ضمن النطاق المطلوب"
        }

    if value < 70:
        return {
            "status": "CAUTION",
            "label": "RSI مرتفع نسبياً - يلزم الحذر"
        }

    if value <= 75:
        return {
            "status": "WAIT",
            "label": "RSI مرتفع - انتظار التراجع"
        }

    return {
        "status": "BLOCK",
        "label": "تشبع شرائي مرتفع - لا دخول جديد"
    }


def analyze_stock(symbol):
    analysis_failure_reasons.pop(symbol, None)
    try:
        raw_df = download_history(
            symbol, period="6mo", interval="1d", auto_adjust=True
        )

        if raw_df is None or raw_df.empty:
            analysis_failure_reasons[symbol] = "NO_HISTORY_DATA"
            return None

        df = normalize_data(raw_df)
        if df is None:
            analysis_failure_reasons[symbol] = "INVALID_OHLCV_SCHEMA_OR_EMPTY_CANDLES"
            return None

        if len(df) < 15:
            analysis_failure_reasons[symbol] = f"INSUFFICIENT_HISTORY_{len(df)}_BARS_MIN_15"
            return None

        df = get_completed_data(df)
        if df is None or len(df) < 15:
            count = 0 if df is None else len(df)
            analysis_failure_reasons[symbol] = f"INSUFFICIENT_COMPLETED_HISTORY_{count}_BARS_MIN_15"
            return None

        if len(df) < 60:
            from swing_early_opportunity import analyze_early_opportunity
            early_result = analyze_early_opportunity(symbol, df, calculate_rsi)
            if early_result is None:
                analysis_failure_reasons[symbol] = "EARLY_ANALYSIS_RETURNED_NO_RESULT"
            return early_result

        close = df["Close"].astype(float)
        high = df["High"].astype(float)
        low = df["Low"].astype(float)
        volume = df["Volume"].astype(float)

        ema20 = close.ewm(span=20, adjust=False).mean()
        ema50 = close.ewm(span=50, adjust=False).mean()

        rsi = calculate_rsi(close)

        macd = (
            close.ewm(span=12, adjust=False).mean()
            - close.ewm(span=26, adjust=False).mean()
        )

        signal_line = macd.ewm(span=9, adjust=False).mean()

        price = float(close.iloc[-1])
        e20 = float(ema20.iloc[-1])
        e50 = float(ema50.iloc[-1])

        rv = float(rsi.iloc[-1])
        mv = float(macd.iloc[-1])
        sv = float(signal_line.iloc[-1])

        avg_volume = float(volume.iloc[-21:-1].mean())

        volume_ratio = (
            float(volume.iloc[-1]) / avg_volume
            if avg_volume > 0 else 0
        )

        resistance = float(high.iloc[-21:-1].max())
        support = float(low.iloc[-21:-1].min())
        price_action = price_action_confirmation(close, high, low)
        rebound_guard = reject_sharp_selloff_rebound(close)
        structural_levels = structural_trade_levels(price, high, low, close)

        if min(price, resistance, support) <= 0:
            analysis_failure_reasons[symbol] = "INVALID_PRICE_OR_SUPPORT_RESISTANCE"
            return None

        trend = price > e20 and e20 > e50
        mixed = price > e20 and price > e50
        bullish = mv > sv

        distance_resistance = (resistance - price) / price
        distance_ema = (price - e20) / e20 if e20 else 0

        details = {
            "trend": (
                25 if trend
                else 15 if mixed
                else 0
            ),

            "macd": 20 if bullish else 0,

            "rsi": (
                15 if 50 <= rv <= 68
                else 8 if 45 <= rv < 50 or 68 < rv <= 70
                else 4 if 40 <= rv < 45
                else 0
            ),

            "volume": (
                15 if volume_ratio >= 1.20
                else 10 if volume_ratio >= 0.80
                else 5 if volume_ratio >= 0.50
                else 0
            ),

            # Empty room below resistance is not a bullish signal.
            # Location points require an actual resistance breakout.
            "location": location_score(price, resistance, distance_ema),

            "breakout": (
                10 if price > resistance and volume_ratio >= 1.20
                else 5 if price > resistance
                else 0
            )
        }

        score = int(sum(details.values()))

        rsi_info = classify_rsi(rv)

        near_resistance = (
            price <= resistance
            and distance_resistance < 0.015
        )

        extended = distance_ema > 0.12

        allowed = (
            standard_entry_allowed(
                score=score,
                trend=trend,
                bullish=bullish,
                rsi=rv,
                volume_ratio=volume_ratio,
                near_resistance=near_resistance,
                extended=extended,
                rebound_blocked=rebound_guard["blocked"],
                price_action=price_action,
            )
            and structural_levels is not None
        )

        signal = (
            "STRONG BUY" if allowed
            else "MEDIUM"
            if (trend or mixed or bullish) and score >= 50
            else "NO SIGNAL"
        )

        return {
            "symbol": symbol,
            "price": price,
            "candle_date": str(pd.Timestamp(df.index[-1]).date()),
            "score": score,
            "signal": signal,

            "rsi": rv,
            "rsi_status": rsi_info["status"],
            "rsi_label": rsi_info["label"],

            "entry_allowed": allowed,

            "ema20": e20,
            "ema50": e50,

            "macd": mv,
            "macd_signal": sv,

            "volume_ratio": volume_ratio,

            "resistance": resistance,
            "support": support,

            "details": details,

            "distance_to_resistance": distance_resistance,
            "distance_from_ema20": distance_ema,

            "trend_up": trend,
            "trend_down": price < e20 and e20 < e50,
            "macd_bullish": bullish,

            "near_resistance": near_resistance,
            "extended": extended,
            "price_action": price_action,
            "rebound_guard": rebound_guard,
            "target_price": structural_levels["target_price"] if structural_levels else None,
            "stop_price": structural_levels["stop_price"] if structural_levels else None,
            "structural_levels": structural_levels
        }

    except Exception as error:
        analysis_failure_reasons[symbol] = f"ANALYSIS_EXCEPTION_{type(error).__name__}"
        logger.exception("Analysis failed for %s", symbol)
        return None


# ==========================================================
# VIRTUAL POSITION SYNCHRONIZATION
# Neon is the source of truth for active recommendations.
# ==========================================================

def sync_virtual_positions():
    global positions

    changed = False
    records = load_recommendations()

    active_records = [
        r for r in records
        if r.get("status") == "ACTIVE"
    ]

    active_symbols = set()

    for record in active_records:
        symbol = record["symbol"]
        entry = float(record.get("entry_price") or 0)
        target = float(record.get("target_price") or 0)
        stop = float(record.get("stop_price") or 0)
        if not (entry > 0 and target > entry > stop > 0):
            logger.warning(
                "Not syncing legacy ACTIVE recommendation without valid structural levels: %s (%s)",
                symbol, record.get("id")
            )
            continue
        active_symbols.add(symbol)

        # Do not overwrite existing original entry or levels.
        if symbol not in positions:
            positions[symbol] = {
                "entry": float(record["entry_price"]),
                "target": float(record["target_price"]),
                "stop": float(record["stop_price"]),
                "markets": record.get("markets", []),
                "opened_at": record.get("created_at"),
                "recommendation_id": record.get("id")
            }

            changed = True

    # Remove positions that no longer have an ACTIVE recommendation.
    for symbol in list(positions.keys()):
        if symbol not in active_symbols:
            positions.pop(symbol, None)
            changed = True

    if changed:
        save_json(POSITIONS_FILE, positions)

    logger.info(
        "Positions synchronized: active recommendations=%s, positions=%s",
        len(active_records),
        len(positions)
    )

    return len(positions)


# ==========================================================
# RECOMMENDATION ALERTS
# ==========================================================

def send_once(record, flag, message):
    flags = record.setdefault("alert_flags", {})

    if flags.get(flag):
        return False

    sent = False

    for chat_id in list(chat_ids):
        result = send_message(chat_id, message)

        if result and result.get("ok"):
            sent = True

    # Do not mark the alert as sent if Telegram did not accept it.
    if sent:
        flags[flag] = True

    return sent


def active_recommendation(symbol):
    return next(
        (
            r for r in load_recommendations()
            if r["symbol"] == symbol
            and r["status"] == "ACTIVE"
        ),
        None
    )


def close_virtual_position(symbol):
    if symbol in positions:
        positions.pop(symbol, None)
        save_json(POSITIONS_FILE, positions)


def check_open_positions(analysis_results):
    alerts = []

    # Restore missing active positions before checking.
    sync_virtual_positions()

    for symbol, position in list(positions.items()):

        analysis = analysis_results.get(symbol)

        if not analysis:
            continue

        record = active_recommendation(symbol)

        if not record:
            continue

        entry = float(position.get("entry", 0) or 0)
        price = float(analysis["price"])

        reason = (
            "Price below EMA20"
            if price < analysis["ema20"]
            else "MACD bearish"
            if analysis["macd"] < analysis["macd_signal"]
            else "RSI below 40"
            if analysis["rsi"] < 40
            else None
        )

        if not reason:
            continue

        pnl = (
            (price - entry) / entry * 100
            if entry else 0
        )

        message = (
            f"⚠️ SELL WARNING: {symbol}\n"
            f"الدخول: ${entry:.2f}\n"
            f"السعر الحالي: ${price:.2f}\n"
            f"النتيجة: {pnl:+.2f}%\n"
            f"السبب: {reason}\n"
            "تنبيه فني فقط. التوصية ما زالت ACTIVE "
            "والمتابعة مستمرة. لم يتم إرسال أمر بيع."
        )

        if send_once(record, "sell_warning", message):
            record["sell_alerted_at"] = (
                datetime.now(timezone.utc).isoformat()
            )
            record["sell_alert_reason"] = reason
            save_recommendation(record)

        # Important:
        # A technical SELL warning does NOT close the position.
        # Target, stop and expiry are handled by the lifecycle updater.

    return alerts


# ==========================================================
# UPDATE RECOMMENDATION PRICES
# ==========================================================

def update_recommendation_prices():
    updated = 0
    failed = 0

    today = datetime.now(NY).date().isoformat()

    with database_lock:

        records = load_recommendations()

        for record in records:

            if record["status"] != "ACTIVE":
                continue

            symbol = record["symbol"]
            try:
                entry = float(record.get("entry_price") or 0)
                target = float(record.get("target_price") or 0)
                stop = float(record.get("stop_price") or 0)
            except (TypeError, ValueError, OverflowError):
                entry = target = stop = 0.0
            if not (entry > 0 and target > entry > stop > 0):
                failed += 1
                logger.warning(
                    "Skipping legacy ACTIVE recommendation with invalid structural levels: %s (%s)",
                    symbol, record.get("id")
                )
                continue

            try:
                df = download_history(
                    symbol, period="3mo", interval="1d", auto_adjust=True
                )

                df = normalize_data(df)

                if df is None or df.empty:
                    continue

                df = get_completed_data(df)

                if df is None or df.empty:
                    continue

                created = pd.Timestamp(record["created_at"])

                if created.tzinfo is None:
                    created = created.tz_localize("UTC")

                entry_day = (
                    record.get("entry_session")
                    or created.tz_convert(NY).date().isoformat()
                )

                last_checked = (
                    record.get("last_checked_session")
                    or entry_day
                )

                bars = []

                for index, row in df.iterrows():

                    day = pd.Timestamp(index)

                    if day.tzinfo is not None:
                        day = day.tz_convert(NY)

                    day_text = day.date().isoformat()

                    if (
                        day_text > entry_day
                        and day_text > last_checked
                    ):
                        bars.append((day_text, row))

                for day_text, row in bars:

                    high = float(row["High"])
                    low = float(row["Low"])
                    close = float(row["Close"])

                    if close <= 0:
                        record["last_checked_session"] = day_text
                        continue

                    # Preserve session extremes for the daily Swing report.
                    previous_high = float(record.get("highest_price") or entry)
                    previous_low = float(record.get("lowest_price") or entry)
                    record["highest_price"] = max(previous_high, high)
                    record["lowest_price"] = min(previous_low, low)

                    record["current_price"] = close
                    record["price"] = close

                    record["profit_loss_pct"] = round(
                        (close - entry) / entry * 100,
                        2
                    ) if entry else 0.0

                    hit_target = high >= target
                    hit_stop = low <= stop

                    if hit_target and hit_stop:

                        record["status"] = "AMBIGUOUS"
                        record["result"] = "AMBIGUOUS"
                        record["closed_at"] = datetime.now(timezone.utc).isoformat()
                        record["result_date"] = day_text
                        record["result_price"] = close
                        record["result_high"] = high
                        record["result_low"] = low
                        record["days_remaining"] = 0

                        send_once(
                            record,
                            "ambiguous",
                            f"⚠️ نتيجة ملتبسة: {symbol}\n"
                            "خلال الجلسة نفسها لامس السعر الهدف والوقف؛ "
                            "لا يمكن الجزم بترتيب حدوثهما. "
                            "أغلقت المتابعة الافتراضية كملتبسة."
                        )

                        close_virtual_position(symbol)

                    elif hit_target:

                        record["status"] = "TARGET_HIT"
                        record["result"] = "WIN"
                        record["closed_at"] = datetime.now(timezone.utc).isoformat()
                        record["result_date"] = day_text
                        record["result_price"] = target
                        record["result_high"] = high
                        record["result_low"] = low
                        record["days_remaining"] = 0
                        record["current_price"] = target
                        record["price"] = target
                        record["profit_loss_pct"] = round(
                            (target - entry) / entry * 100, 2
                        ) if entry else 0.0

                        send_once(
                            record,
                            "target",
                            f"🎯 تحقق الهدف: {symbol}\n"
                            f"الدخول: ${entry:.2f}\n"
                            f"إغلاق الجلسة: ${close:.2f}\n"
                            f"النتيجة: {record['profit_loss_pct']:+.2f}%\n"
                            "تم إغلاق المتابعة الافتراضية؛ "
                            "لا يوجد أمر تداول حقيقي."
                        )

                        close_virtual_position(symbol)

                    elif hit_stop:

                        record["status"] = "STOP_HIT"
                        record["result"] = "LOSS"
                        record["closed_at"] = datetime.now(timezone.utc).isoformat()
                        record["result_date"] = day_text
                        record["result_price"] = stop
                        record["result_high"] = high
                        record["result_low"] = low
                        record["days_remaining"] = 0
                        record["current_price"] = stop
                        record["price"] = stop
                        record["profit_loss_pct"] = round(
                            (stop - entry) / entry * 100, 2
                        ) if entry else 0.0

                        send_once(
                            record,
                            "stop",
                            f"🛑 تحقق وقف الخسارة: {symbol}\n"
                            f"الدخول: ${entry:.2f}\n"
                            f"إغلاق الجلسة: ${close:.2f}\n"
                            f"النتيجة: {record['profit_loss_pct']:+.2f}%\n"
                            "تم إغلاق المتابعة الافتراضية؛ "
                            "لا يوجد أمر تداول حقيقي."
                        )

                        close_virtual_position(symbol)

                    record["last_checked_session"] = day_text

                    if record["status"] != "ACTIVE":
                        break

                # Refresh from the latest completed daily candle.
                latest = df.iloc[-1]
                latest_close = float(latest["Close"])

                if latest_close > 0 and record["status"] == "ACTIVE":

                    record["current_price"] = latest_close
                    record["price"] = latest_close

                    record["profit_loss_pct"] = round(
                        (latest_close - entry) / entry * 100,
                        2
                    ) if entry else 0.0

                elapsed = trading_days_between(entry_day, today)

                record["trading_days_elapsed"] = elapsed

                validity = int(
                    record.get(
                        "valid_trading_days",
                        DEFAULT_VALIDITY_DAYS
                    )
                )

                if record["status"] == "ACTIVE":
                    record["days_remaining"] = max(
                        0,
                        validity - elapsed
                    )
                else:
                    # Closed recommendations have no remaining validity.
                    record["days_remaining"] = 0

                if (
                    record["status"] == "ACTIVE"
                    and elapsed >= validity
                ):

                    record["status"] = "EXPIRED"
                    record["result"] = "EXPIRED"
                    record["closed_at"] = datetime.now(timezone.utc).isoformat()
                    record["result_date"] = today
                    record["result_price"] = float(
                        record.get("current_price", record.get("price", entry))
                    )
                    record["days_remaining"] = 0

                    send_once(
                        record,
                        "expired",
                        f"⏳ انتهت صلاحية توصية {symbol} "
                        f"بعد {validity} جلسات تداول.\n"
                        f"النتيجة: {record['profit_loss_pct']:+.2f}%.\n"
                        "لم يتم تنفيذ أي صفقة حقيقية."
                    )

                    close_virtual_position(symbol)

                record["updated_at"] = (
                    datetime.now(timezone.utc).isoformat()
                )

                save_recommendation(record)

                updated += 1

            except Exception:
                failed += 1
                logger.exception(
                    "Price update failed for %s",
                    symbol
                )

    logger.info(
        "V10 recommendation updates completed: %s updated, %s failed",
        updated,
        failed,
    )

    sync_virtual_positions()

    # A partial failure must remain retryable by the daily scheduler.
    return False if failed else updated


# ==========================================================
# EXTEND RECOMMENDATION
# ==========================================================

def recommendation_extension_conditions(df):
    """
    Strict extension gate:
    - Completed daily data only.
    - Price > EMA20 > EMA50.
    - RSI between 50 and 68 inclusive.
    - MACD above its signal line.
    - Latest completed volume >= 80% of prior 20-session average.
    """
    if df is None or df.empty or len(df) < 55:
        return False

    try:
        close = pd.to_numeric(df["Close"], errors="coerce").dropna()
        volume = pd.to_numeric(df["Volume"], errors="coerce")

        if len(close) < 55 or len(volume) < 21:
            return False

        ema20 = close.ewm(span=20, adjust=False).mean()
        ema50 = close.ewm(span=50, adjust=False).mean()

        rsi_values = calculate_rsi(close)
        rsi = float(rsi_values.iloc[-1])

        macd_line = (
            close.ewm(span=12, adjust=False).mean()
            - close.ewm(span=26, adjust=False).mean()
        )
        macd_signal = macd_line.ewm(
            span=9,
            adjust=False
        ).mean()

        latest_volume = float(volume.iloc[-1])
        average_volume = float(volume.iloc[-21:-1].mean())

        values = (
            float(close.iloc[-1]),
            float(ema20.iloc[-1]),
            float(ema50.iloc[-1]),
            rsi,
            float(macd_line.iloc[-1]),
            float(macd_signal.iloc[-1]),
            latest_volume,
            average_volume,
        )

        if not all(pd.notna(value) and value == value and abs(value) != float("inf") for value in values):
            return False

        if average_volume <= 0 or latest_volume < 0:
            return False

        volume_ratio = latest_volume / average_volume

        return (
            values[0] > values[1] > values[2]
            and 50 <= rsi <= 68
            and values[4] > values[5]
            and volume_ratio >= 0.80
        )

    except (KeyError, TypeError, ValueError, IndexError):
        logger.exception("Could not evaluate recommendation extension conditions")
        return False


def extend_recommendation(symbol):
    symbol = str(symbol).upper().strip()

    record = active_recommendation(symbol)

    if not record:
        return False, "لا توجد توصية نشطة لهذا السهم."

    if int(record.get("extension_count", 0)) >= 1 or record.get("extended"):
        return False, "تم تمديد هذه التوصية مسبقاً."

    try:
        current_validity = int(
            record.get(
                "valid_trading_days",
                record.get("validity_days", DEFAULT_VALIDITY_DAYS)
            )
        )
        current_validity = max(1, min(current_validity, MAX_VALIDITY_DAYS))

        entry_day = (
            record.get("entry_session")
            or pd.Timestamp(record["created_at"]).date().isoformat()
        )
        today = datetime.now(NY).date().isoformat()
        elapsed = max(
            int(record.get("trading_days_elapsed", 0)),
            trading_days_between(entry_day, today)
        )

        if elapsed >= current_validity:
            return False, "انتهت صلاحية التوصية ولا يمكن تمديدها."

        if current_validity >= MAX_VALIDITY_DAYS:
            return False, "وصلت التوصية إلى الحد الأقصى للصلاحية."

        df = download_history(
            symbol, period="3mo", interval="1d", auto_adjust=True
        )
        df = normalize_data(df)

        if df is None or df.empty:
            return False, "البيانات الفنية غير كافية."

        df = get_completed_data(df)

        if not recommendation_extension_conditions(df):
            return False, "شروط التمديد الفنية غير مكتملة (الاتجاه، RSI، MACD، أو الحجم)."

        record["validity_days"] = MAX_VALIDITY_DAYS
        record["valid_trading_days"] = MAX_VALIDITY_DAYS
        record["trading_days_elapsed"] = elapsed
        record["days_remaining"] = max(0, MAX_VALIDITY_DAYS - elapsed)
        record["extended"] = True
        record["extension_count"] = 1
        record["extension_checked_at"] = datetime.now(timezone.utc).isoformat()
        record["updated_at"] = datetime.now(timezone.utc).isoformat()

        save_recommendation(record)

        return True, (
            "تم تمديد التوصية إلى 10 جلسات تداول "
            "بعد تحقق جميع الشروط الفنية."
        )

    except Exception:
        logger.exception("Extension failed for %s", symbol)
        return False, "تعذر إكمال التحليل الفني."


# ==========================================================
# PERFORMANCE
# ==========================================================

def success_rate(records):
    wins = sum(
        r["status"] == "TARGET_HIT"
        for r in records
    )

    losses = sum(
        r["status"] == "STOP_HIT"
        for r in records
    )

    return (
        round(wins / (wins + losses) * 100, 2)
        if wins + losses else 0.0
    )


def get_recommendation_summary():
    records = load_recommendations()
    now = datetime.now(timezone.utc)

    def recent(days):
        return [
            r for r in records
            if trading_days_between(
                r["created_at"],
                now.isoformat()
            ) <= days
        ]

    weekly = recent(5)
    monthly = recent(22)
    early_records = [r for r in records if r.get("recommendation_type") == "EARLY"]
    standard_records = [r for r in records if r.get("recommendation_type") != "EARLY"]

    return {
        "total": len(records),

        "active": sum(
            r["status"] == "ACTIVE"
            for r in records
        ),

        "target_hit": sum(
            r["status"] == "TARGET_HIT"
            for r in records
        ),

        "stop_hit": sum(
            r["status"] == "STOP_HIT"
            for r in records
        ),

        "expired": sum(
            r["status"] == "EXPIRED"
            for r in records
        ),

        "ambiguous": sum(
            r["status"] == "AMBIGUOUS"
            for r in records
        ),

        "success_rate": success_rate(records),
        "standard_success_rate": success_rate(standard_records),
        "standard_closed": sum(r.get("status") in ("TARGET_HIT", "STOP_HIT") for r in standard_records),
        "early_success_rate": success_rate(early_records),
        "early_closed": sum(r.get("status") in ("TARGET_HIT", "STOP_HIT") for r in early_records),

        "weekly": {
            "total": len(weekly),
            "success_rate": success_rate(weekly),
            "target_hit": sum(
                r["status"] == "TARGET_HIT"
                for r in weekly
            ),
            "stop_hit": sum(
                r["status"] == "STOP_HIT"
                for r in weekly
            )
        },

        "monthly": {
            "total": len(monthly),
            "success_rate": success_rate(monthly),
            "target_hit": sum(
                r["status"] == "TARGET_HIT"
                for r in monthly
            ),
            "stop_hit": sum(
                r["status"] == "STOP_HIT"
                for r in monthly
            )
        }
    }


# ==========================================================
# RECOMMENDATION CARDS
# ==========================================================

def recommendation_keyboard(symbol):
    return {
        "inline_keyboard": [
            [
                {
                    "text": "📊 تفاصيل السهم",
                    "callback_data": f"details:{symbol}"
                },
                {
                    "text": "📈 الرسم البياني",
                    "url": f"https://www.tradingview.com/symbols/{symbol}/"
                }
            ],
            [
                {
                    "text": "⭐ إضافة للمراقبة",
                    "callback_data": f"watch:{symbol}"
                }
            ]
        ]
    }


def send_recommendation_card(chat_id, item):
    symbol = item["symbol"]
    price = float(item["price"])
    target_price = float(item["target_price"])
    stop_price = float(item["stop_price"])
    price_label_en = "Entry" if item.get("entry_from_record") else "Price"
    price_label_ar = "الدخول" if item.get("entry_from_record") else "السعر"

    english = language_of(chat_id) == "en"
    early_warning = (
        "⚠️ Limited history; early opportunity, not a full Swing signal.\n"
        if item["signal"] == "EARLY OPPORTUNITY" else ""
    )
    early_warning_ar = (
        "⚠️ بيانات تاريخية محدودة؛ فرصة مبكرة وليست توصية Swing مكتملة.\n"
        if item["signal"] == "EARLY OPPORTUNITY" else ""
    )

    if english:

        message = (
            f"<b>{'🟢 STRONG BUY' if item['signal'] == 'STRONG BUY' else '🟣 EARLY OPPORTUNITY' if item['signal'] == 'EARLY OPPORTUNITY' else '🟡 MEDIUM - WATCH'}</b>\n"
            f"<b>{html.escape(symbol)}</b> | {html.escape(market_label(item))}\n"
            "━━━━━━━━━━━━━━\n"
            f"💵 {price_label_en}: ${price:.2f}\n"
            f"🎯 Indicative target: ${target_price:.2f}\n"
            f"🛑 Indicative stop: ${stop_price:.2f}\n"
            f"{early_warning}"
            "━━━━━━━━━━━━━━\n"
            f"📊 Score: {item['score']}/100\n"
            f"📈 RSI: {item['rsi']:.1f}\n"
            f"📦 Volume: {item['volume_ratio']:.2f}x\n"
            f"🕌 AAOIFI: {item.get('sharia', 'UNKNOWN')}\n"
            f"🔎 {'Entry conditions met' if item['entry_allowed'] else 'Wait - entry conditions incomplete'}\n\n"
            "<i>Illustrative levels only. No real orders are placed.</i>"
        )

    else:

        message = (
            f"<b>{'🟢 STRONG BUY' if item['signal'] == 'STRONG BUY' else '🟣 فرصة مبكرة' if item['signal'] == 'EARLY OPPORTUNITY' else '🟡 MEDIUM - للمراقبة'}</b>\n"
            f"<b>{html.escape(symbol)}</b> | {html.escape(market_label(item))}\n"
            "━━━━━━━━━━━━━━\n"
            f"💵 {price_label_ar}: ${price:.2f}\n"
            f"🎯 الهدف النظري: ${target_price:.2f}\n"
            f"🛑 وقف الخسارة النظري: ${stop_price:.2f}\n"
            f"{early_warning_ar}"
            "━━━━━━━━━━━━━━\n"
            f"📊 التقييم: {item['score']}/100\n"
            f"📈 RSI: {item['rsi']:.1f}\n"
            f"📦 الحجم: {item['volume_ratio']:.2f}x\n"
            f"🕌 AAOIFI: {sharia_label(item.get('sharia', 'UNKNOWN'))}\n"
            f"📌 {html.escape(item['rsi_label'])}\n"
            f"🔎 {'اكتملت جميع شروط الدخول' if item['entry_allowed'] else 'انتظار - شروط الدخول غير مكتملة'}\n\n"
            "<i>مستويات نظرية وليست ضماناً للنتيجة. لا يتم إرسال أوامر تداول فعلية.</i>"
        )

    result = send_message(
        chat_id,
        message,
        recommendation_keyboard(symbol),
        "HTML"
    )
    return bool(result and result.get("ok"))


# ==========================================================
# MARKET SCAN
# ==========================================================

def filter_persisted_scan_recommendations(candidates):
    """Only return candidates backed by a persisted ACTIVE recommendation."""
    return [
        item for item in candidates
        if isinstance(item, dict)
        and item.get("entry_allowed") is True
        and item.get("entry_from_record") is True
    ]


def scan_market():
    global latest_results, latest_swing_scan_id

    if not scan_lock.acquire(blocking=False):
        return "⏳ يوجد فحص آخر قيد التنفيذ.", []

    try:
        universe = get_market_universe()
        scan_id = str(uuid.uuid4())
        latest_swing_scan_id = scan_id

        results = []
        by_symbol = {}
        failed = 0
        analysis_failures = {}

        for symbol, markets in universe.items():

            analysis = analyze_stock(symbol)

            if not analysis:
                failed += 1
                analysis_failures[symbol] = analysis_failure_reasons.get(symbol, "ANALYSIS_UNAVAILABLE")
                logger.warning(
                    "Swing symbol diagnostic symbol=%s outcome=%s markets=%s",
                    symbol, analysis_failures[symbol], ",".join(markets or [])
                )
                continue

            logger.info(
                "Swing symbol diagnostic symbol=%s outcome=ANALYZED candle_date=%s "
                "score=%s signal=%s entry_allowed=%s trend_up=%s macd_bullish=%s "
                "rsi=%s volume_ratio=%s near_resistance=%s extended=%s "
                "price_action=%s rebound_blocked=%s structural_target=%s structural_stop=%s",
                symbol,
                analysis.get("candle_date"),
                analysis.get("score"),
                analysis.get("signal"),
                analysis.get("entry_allowed"),
                analysis.get("trend_up"),
                analysis.get("macd_bullish"),
                analysis.get("rsi"),
                analysis.get("volume_ratio"),
                analysis.get("near_resistance"),
                analysis.get("extended"),
                (analysis.get("price_action") or {}).get("confirmed")
                    if isinstance(analysis.get("price_action"), dict) else analysis.get("price_action"),
                (analysis.get("rebound_guard") or {}).get("blocked")
                    if isinstance(analysis.get("rebound_guard"), dict) else None,
                analysis.get("target_price"),
                analysis.get("stop_price"),
            )

            analysis["markets"] = markets

            results.append(analysis)
            by_symbol[symbol] = analysis

        latest_results = by_symbol.copy()

        # Technical warnings only. They do not close positions.
        for message in check_open_positions(by_symbol):
            broadcast(message)

        # Fail closed on materially incomplete market data: do not create
        # fresh recommendations from a partial universe scan.
        core_symbols = {
            symbol for symbol, markets in universe.items()
            if any(market in ("NASDAQ-100", "DOW JONES") for market in markets)
        }
        core_analyzed = sum(symbol in by_symbol for symbol in core_symbols)
        coverage = core_analyzed / len(core_symbols) if core_symbols else 0.0
        if coverage < 0.80:
            report = (
                "⚠️ فحص السوق غير مكتمل - لم يتم إصدار توصيات جديدة.\n\n"
                f"الأسهم المطلوبة: {len(universe)}\n"
                f"الأسهم التي تم تحليلها: {len(results)}\n"
                f"التحميلات الفاشلة: {failed}\n"
                f"نسبة اكتمال البيانات: {coverage * 100:.1f}%\n\n"
                "سيتم استئناف إصدار التوصيات عند توفر بيانات كافية."
            )
            logger.warning(
                "Market scan skipped: data coverage %.1f%% (%s/%s)",
                coverage * 100, len(results), len(universe)
            )
            persist_scan_diagnostics(scan_id, universe, by_symbol, analysis_failures)
            return report, []

        strong = [
            x for x in results
            if x["signal"] == "STRONG BUY"
        ]

        medium = [
            x for x in results
            if x["signal"] == "MEDIUM"
        ]

        early = [x for x in results if x["signal"] == "EARLY OPPORTUNITY"]
        candidates = strong + medium + early

        for item in candidates:
            item["sharia"] = check_sharia(item["symbol"])

        halal_strong = [
            x for x in strong
            if x["sharia"] == "HALAL"
        ]

        halal_medium = [
            x for x in medium
            if x["sharia"] == "HALAL"
        ]

        halal_early = [
            x for x in early
            if x["sharia"] == "HALAL"
        ]

        haram = [
            x for x in candidates
            if x["sharia"] == "HARAM"
        ]

        unknown = [
            x for x in candidates
            if x["sharia"] == "UNKNOWN"
        ]

        halal_strong.sort(
            key=lambda x: x["score"],
            reverse=True
        )

        halal_medium.sort(
            key=lambda x: x["score"],
            reverse=True
        )

        ready = [
            x for x in halal_strong + halal_early
            if x["entry_allowed"]
            and isinstance(x.get("structural_levels"), dict)
            and float(x.get("target_price") or 0) > float(x.get("price") or 0) > float(x.get("stop_price") or 0)
        ]
        for item in halal_strong:
            if item["entry_allowed"] and not isinstance(item.get("structural_levels"), dict):
                item["entry_allowed"] = False
                item["entry_quote_blocked"] = True
                item["entry_block_reason"] = "NO_VALID_STRUCTURAL_LEVELS"
                logger.info("Entry blocked for %s: no structural target with minimum 2R", item["symbol"])
        validated_ready_count = 0

        for item in ready:
            quote_timestamp = None
            quote_gap = None
            now_ny = datetime.now(NY)
            if not is_nyse_trading_day(now_ny.date()):
                item["entry_allowed"] = False
                item["entry_quote_blocked"] = True
                item["entry_block_reason"] = "MARKET_CLOSED"
                logger.info("Entry blocked for %s: market holiday/weekend", item["symbol"])
                continue

            # Daily indicators are based on the last completed candle. A new
            # recommendation needs a fresh regular-session quote and a small gap.
            quote_df = download_history(
                item["symbol"], period="1d", interval="1m", auto_adjust=True
            )
            quote_df = normalize_data(quote_df)
            if quote_df is None or quote_df.empty:
                item["entry_allowed"] = False
                item["entry_quote_blocked"] = True
                item["entry_block_reason"] = "LIVE_QUOTE_UNAVAILABLE"
                logger.info("Entry blocked for %s: live quote unavailable", item["symbol"])
                continue

            quote_timestamp = pd.Timestamp(quote_df.index[-1])
            quote_price = float(quote_df["Close"].iloc[-1])
            quote_ok, quote_reason, quote_gap = validate_entry_quote(
                item["price"], quote_price, quote_timestamp, now=now_ny,
                max_gap_pct=0.015, max_age_minutes=10
            )
            if not quote_ok:
                item["entry_allowed"] = False
                item["entry_quote_blocked"] = True
                item["entry_block_reason"] = quote_reason
                logger.info(
                    "Entry blocked for %s: %s (gap=%s)",
                    item["symbol"], quote_reason, quote_gap
                )
                continue

            if item["signal"] == "EARLY OPPORTUNITY":
                early_target = float(item.get("target_price") or 0)
                early_stop = float(item.get("stop_price") or 0)
                quote_risk = (quote_price - early_stop) / quote_price if quote_price > 0 else float("inf")
                quote_reward = early_target - quote_price
                quote_rr = quote_reward / (quote_price - early_stop) if quote_price > early_stop else 0.0
                if not (early_target > quote_price > early_stop > 0
                        and 0.01 <= quote_risk <= 0.06
                        and quote_rr >= 2.0):
                    item["entry_allowed"] = False
                    item["entry_quote_blocked"] = True
                    item["entry_block_reason"] = "EARLY_STRUCTURAL_LEVELS_INVALID_AT_LIVE_QUOTE"
                    logger.info(
                        "Early opportunity blocked for %s: live quote invalidates structural levels "
                        "(target=%.4f quote=%.4f stop=%.4f risk=%.4f rr=%.3f)",
                        item["symbol"], early_target, quote_price, early_stop, quote_risk, quote_rr
                    )
                    continue
                item["target_price"] = round(early_target, 2)
                item["stop_price"] = round(early_stop, 2)

            record, state = create_recommendation({
                "symbol": item["symbol"],
                "price": quote_price,
                "reference_close": item["price"],
                "entry_quote_timestamp": quote_timestamp.isoformat(),
                "analysis_snapshot": {
                    "score": item.get("score"),
                    "ema20": item.get("ema20"),
                    "ema50": item.get("ema50"),
                    "rsi": item.get("rsi"),
                    "macd": item.get("macd"),
                    "macd_signal": item.get("macd_signal"),
                    "volume_ratio": item.get("volume_ratio"),
                    "resistance": item.get("resistance"),
                    "support": item.get("support"),
                    "price_action": item.get("price_action"),
                    "rebound_guard": item.get("rebound_guard"),
                    "reference_candle_date": item.get("candle_date"),
                    "entry_gap_pct": quote_gap,
                    "recommendation_type": item.get("recommendation_type", "STANDARD"),
                },
                "signal": item["signal"],
                "target_price": item.get("target_price"),
                "stop_price": item.get("stop_price"),
                "markets": item.get("markets", []),
                "sharia": item.get("sharia"),
                "score": item.get("score", 0)
            })

            if record:
                # Telegram card levels must match the persisted virtual position.
                # For an already-active symbol, retain its original entry/target/stop.
                reference_close = float(item["price"])
                levels = recommendation_card_levels(record, quote_price)
                item["price"] = levels["entry_price"]
                item["target_price"] = levels["target_price"]
                item["stop_price"] = levels["stop_price"]
                item["signal"] = record.get("signal", item["signal"])
                item["recommendation_type"] = record.get("recommendation_type", item.get("recommendation_type", "STANDARD"))
                item["entry_from_record"] = True
                validated_ready_count += 1
            else:
                item["entry_allowed"] = False
                item["entry_quote_blocked"] = True
                item["entry_block_reason"] = state
                item["persistence_state"] = state

            if record:
                item["recommendation_id"] = record.get("id")
            item["entry_quote_timestamp"] = quote_timestamp.isoformat() if quote_timestamp is not None else None
            item["entry_quote_gap"] = quote_gap

            logger.info(
                "Recommendation %s: %s | card_entry=%.4f | live_quote=%.4f | reference_close=%.4f",
                item["symbol"], state, item["price"], quote_price, reference_close if record else item["price"]
            )

        # Important: also restores ALREADY_ACTIVE records.
        sync_virtual_positions()

        waiting = [
            x for x in halal_strong + halal_medium + halal_early
            if not x["entry_allowed"] or x.get("entry_quote_blocked")
        ]

        caution = [
            x for x in halal_strong + halal_medium
            if x["rsi_status"] == "CAUTION"
        ]

        report = (
            "📊 Nasdaq-100 + Dow Jones Swing Scanner V10\n\n"
            f"🔵 Nasdaq-100: {sum('NASDAQ-100' in v for v in universe.values())}\n"
            f"🟣 Dow Jones: {sum('DOW JONES' in v for v in universe.values())}\n"
            f"⭐ Watchlist symbols: {sum('WATCHLIST' in v for v in universe.values())}\n"
            f"🔍 Unique analyzed: {len(results)}\n"
            f"⚠️ Failed downloads: {failed}\n\n"
            f"🟢 Strong BUY (AAOIFI): {len(halal_strong)}\n"
            f"🟡 Medium (AAOIFI): {len(halal_medium)}\n"
            f"🟣 Early Opportunity (AAOIFI): {len(halal_early)}\n"
            f"🎯 Entry Ready: {validated_ready_count}\n"
            f"🟡 RSI Caution: {len(caution)}\n"
            f"🟠 Waiting: {len(waiting)}\n\n"
            f"🕌 AAOIFI eligible: {len(halal_strong) + len(halal_medium) + len(halal_early)}\n"
            f"🔴 Excluded: {len(haram)}\n"
            f"🟡 Unknown: {len(unknown)}\n"
            f"📂 Open virtual positions: {len(positions)}\n\n"
            "ℹ️ التداول الفعلي غير مفعّل."
        )

        # Early opportunities are user-facing only after both technical
        # confirmation and fresh-quote validation. Unconfirmed early setups
        # remain internal and are counted in the scan report.
        confirmed_early = [
            x for x in halal_early
            if x["entry_allowed"] and not x.get("entry_quote_blocked")
        ]
        alert_candidates = halal_strong + halal_medium + confirmed_early
        eligible = sorted(
            filter_persisted_scan_recommendations(alert_candidates),
            key=lambda x: (x["score"], x["entry_allowed"]),
            reverse=True
        )
        excluded_unpersisted = [
            item for item in alert_candidates
            if not (
                isinstance(item, dict)
                and item.get("entry_allowed") is True
                and item.get("entry_from_record") is True
            )
        ]
        logger.info(
            "Swing scan delivery filter: persisted=%s excluded_unpersisted=%s",
            len(eligible), len(excluded_unpersisted)
        )

        persist_scan_diagnostics(scan_id, universe, by_symbol, analysis_failures)
        selected = eligible[:MAX_ALERTS]
        for item in selected:
            item["_diagnostic_scan_id"] = scan_id
        return report, selected

    except Exception as error:
        logger.exception("Market scan failed")

        return (
            f"❌ حدث خطأ أثناء الفحص: {str(error)[:200]}",
            []
        )

    finally:
        scan_lock.release()


def send_scan_results(report, recommendations):
    """Deliver one market-scan report and its recommendation cards to all chats."""
    if not chat_ids:
        logger.warning("Market scan results not sent: no registered Telegram chats.")
        for item in recommendations:
            update_scan_delivery_diagnostic(
                item.get("_diagnostic_scan_id", latest_swing_scan_id),
                item.get("symbol"), False, 0, 0, 0,
            )
        return False

    complete = True
    delivery_by_symbol = {
        item.get("symbol"): {
            "attempted": 0, "failures": 0, "report_failures": 0,
            "scan_id": item.get("_diagnostic_scan_id", latest_swing_scan_id),
        }
        for item in recommendations
    }
    for chat_id in list(chat_ids):
        report_result = send_message(chat_id, report)
        if not report_result or not report_result.get("ok"):
            complete = False
            for stats in delivery_by_symbol.values():
                stats["report_failures"] += 1
            logger.warning("Market scan report delivery failed for chat %s", chat_id)
            continue

        for item in recommendations:
            symbol = item.get("symbol")
            if symbol in delivery_by_symbol:
                delivery_by_symbol[symbol]["attempted"] += 1
            if not send_recommendation_card(chat_id, item):
                complete = False
                if symbol in delivery_by_symbol:
                    delivery_by_symbol[symbol]["failures"] += 1
                logger.warning(
                    "Market scan recommendation delivery failed: chat=%s symbol=%s",
                    chat_id, symbol
                )

    for symbol, stats in delivery_by_symbol.items():
        update_scan_delivery_diagnostic(
            stats["scan_id"], symbol,
            stats["attempted"] > 0 and stats["failures"] == 0 and stats["report_failures"] == 0,
            stats["attempted"], stats["failures"], stats["report_failures"],
        )

    return complete


def run_scan_and_send():
    report, recommendations = scan_market()
    return send_scan_results(report, recommendations)


# ==========================================================
# INDIVIDUAL STOCK ANALYSIS
# ==========================================================

def send_stock_details(chat_id, symbol):
    analysis = (
        latest_results.get(symbol)
        or analyze_stock(symbol)
    )

    if not analysis:
        send_message(
            chat_id,
            f"تعذر جلب بيانات {symbol} حالياً."
        )
        return

    sharia = check_sharia(symbol)

    ema50_text = (
        f"${analysis['ema50']:.2f}"
        if analysis.get("ema50") is not None
        else "غير متاح بسبب قصر التاريخ"
    )

    message = (
        f"📊 <b>تفاصيل {html.escape(symbol)}</b>\n"
        "━━━━━━━━━━━━━━\n"
        f"💵 السعر: ${analysis['price']:.2f}\n"
        f"📊 التقييم: {analysis['score']}/100\n"
        f"📈 RSI: {analysis['rsi']:.1f}\n"
        f"📉 EMA20: ${analysis['ema20']:.2f}\n"
        f"📉 EMA50: {ema50_text}\n"
        f"📈 MACD: {analysis['macd']:.4f}\n"
        f"📦 Volume: {analysis['volume_ratio']:.2f}x\n"
        f"🟢 الدعم: ${analysis['support']:.2f}\n"
        f"🔴 المقاومة: ${analysis['resistance']:.2f}\n"
        f"🕌 AAOIFI: {sharia_label(sharia)}\n"
        f"قرار الدخول: {'مكتملة الشروط' if analysis['entry_allowed'] else 'غير مكتملة الشروط'}"
    )

    send_message(chat_id, message, parse_mode="HTML")


def send_individual_analysis(chat_id, symbol):
    symbol = symbol.strip().upper().replace("$", "")

    if (
        not symbol
        or len(symbol) > 10
        or not symbol.replace("-", "").replace(".", "").isalnum()
    ):
        send_message(
            chat_id,
            "رمز السهم غير صحيح. أرسل رمزاً مثل AAPL."
        )
        return

    send_message(chat_id, f"⏳ جاري تحليل {symbol}...")

    analysis = analyze_stock(symbol)

    if not analysis:
        send_message(chat_id, f"تعذر جلب بيانات {symbol}.")
        return

    sharia = check_sharia(symbol)
    price = analysis["price"]

    if analysis["entry_allowed"] and sharia == "HALAL":

        if analysis.get("signal") == "EARLY OPPORTUNITY":
            decision = "🟣 فرصة مبكرة | EARLY OPPORTUNITY"
            levels = (
                f"الدخول المرجعي: ${price:.2f}\n"
                f"المقاومة الهيكلية: ${float(analysis['target_price']):.2f}\n"
                f"الدعم/وقف الخسارة الهيكلي: ${float(analysis['stop_price']):.2f}\n"
                "⚠️ تاريخ التداول محدود؛ ليست توصية Swing مكتملة."
            )
        else:
            decision = "🟢 شراء | BUY"
            levels = (
                f"الدخول: ${price:.2f}\n"
                f"المقاومة الهيكلية: ${float(analysis['target_price']):.2f}\n"
                f"الدعم/وقف الخسارة الهيكلي: ${float(analysis['stop_price']):.2f}"
            )

    elif (
        analysis["trend_down"]
        and analysis["macd"] < analysis["macd_signal"]
        and analysis["rsi"] < 45
    ):

        decision = "🔴 بيع / تجنب | SELL / AVOID"
        levels = "⛔ لا توجد فرصة دخول حالياً."

    else:

        decision = "🟡 انتظار | WAIT"
        levels = "انتظر اكتمال شروط الشراء والفلترة الشرعية."

    message = (
        f"📊 <b>تحليل {html.escape(symbol)} — Swing V10</b>\n"
        "━━━━━━━━━━━━━━\n"
        f"💵 السعر: ${price:.2f}\n"
        f"📈 الاتجاه: {'صاعد' if analysis['trend_up'] else 'هابط' if analysis['trend_down'] else 'عرضي / مختلط'}\n"
        f"📊 التقييم: {analysis['score']}/100\n"
        f"📉 RSI(14): {analysis['rsi']:.1f}\n"
        f"📈 MACD: {analysis['macd']:.4f} | Signal: {analysis['macd_signal']:.4f}\n"
        f"📦 الحجم: {analysis['volume_ratio']:.2f}x\n"
        f"🟢 الدعم: ${analysis['support']:.2f}\n"
        f"🔴 المقاومة: ${analysis['resistance']:.2f}\n"
        "━━━━━━━━━━━━━━\n"
        f"🎯 القرار: <b>{decision}</b>\n"
        f"{levels}\n"
        f"🕌 AAOIFI: {sharia_label(sharia)}\n\n"
        "<i>تحليل فني فقط؛ لا يتم إرسال أوامر تداول فعلية.</i>"
    )

    send_message(chat_id, message, parse_mode="HTML")


# ==========================================================
# WATCHLIST ALERTS
# ==========================================================

def check_watchlist_alerts():
    if not scan_lock.acquire(blocking=False):
        return False

    try:
        symbols = sorted({
            symbol.upper()
            for values in watchlists.values()
            for symbol in values
        })

        for symbol in symbols:

            analysis = analyze_stock(symbol)

            if not analysis:
                continue

            analysis["markets"] = []
            analysis["sharia"] = check_sharia(symbol)

            eligible = (
                analysis["sharia"] == "HALAL"
                and analysis["signal"] in ("STRONG BUY", "MEDIUM", "EARLY OPPORTUNITY")
                and analysis["entry_allowed"]
            )

            for chat_id, items in list(watchlists.items()):

                if symbol not in items:
                    continue

                key = f"{chat_id}:{symbol}"

                previous = watch_alert_state.get(key, {})

                if (
                    eligible
                    and not previous.get("entry_allowed", False)
                ):
                    delivered = send_recommendation_card(
                        chat_id,
                        analysis
                    )
                    if not delivered:
                        logger.warning(
                            "Watchlist alert delivery failed for %s to chat %s",
                            symbol,
                            chat_id,
                        )
                        return False

                watch_alert_state[key] = {
                    "entry_allowed": bool(eligible),
                    "last_checked": datetime.now(
                        timezone.utc
                    ).isoformat(),
                    "sharia": analysis["sharia"]
                }

        if not save_json(WATCH_STATE_FILE, watch_alert_state):
            logger.error("Watchlist alert state could not be persisted")
            return False

        return True

    except Exception:
        logger.exception("Watchlist scan failed")
        return False

    finally:
        scan_lock.release()


# ==========================================================
# HISTORY
# ==========================================================

def _handle_recommendation_view(chat_id, view):
    records = filter_recommendation_view(load_recommendations(), view)
    english = language_of(chat_id) == "en"

    if not records:
        if view == "active":
            message = (
                "No active recommendations at the moment."
                if english else "لا توجد توصيات نشطة حالياً."
            )
        else:
            message = (
                "No completed recommendations in history yet."
                if english else "لا توجد توصيات مغلقة في السجل حتى الآن."
            )
        send_message(chat_id, message)
        return

    selected = records[:25] if view == "active" else records[:15]
    closed_statuses = {"TARGET_HIT", "STOP_HIT", "EXPIRED", "AMBIGUOUS"}

    header = (
        f"{'SYMBOL':<7} {'SIGNAL':<10} {'STATUS':<12} "
        f"{'NOW/TARGET':<17} {'DAYS':<5}"
    )
    lines = [header, "-" * len(header)]

    for record in selected:
        symbol = str(record.get("symbol", "-")).upper()[:7]
        signal = str(record.get("signal", "BUY")).upper()
        signal = (
            "EARLY" if record.get("recommendation_type") == "EARLY"
            else "STRONG BUY" if signal == "STRONG BUY"
            else "BUY"
        )
        status = str(record.get("status", "-")).upper()
        icon = (
            "🎯" if status == "TARGET_HIT"
            else "🛑" if status == "STOP_HIT"
            else "⏳" if status == "ACTIVE"
            else "⚠️" if status == "AMBIGUOUS"
            else "⌛"
        )
        current = float(
            record.get("current_price", record.get("price", record.get("entry_price", 0))) or 0
        )
        target = float(record.get("target_price", 0) or 0)
        remaining = (
            0 if status in closed_statuses
            else int(record.get("days_remaining", 0) or 0)
        )
        validity = int(
            record.get(
                "valid_trading_days",
                record.get("validity_days", DEFAULT_VALIDITY_DAYS)
            ) or DEFAULT_VALIDITY_DAYS
        )
        price_pair = (
            f"{current:.2f}/{target:.2f}"
            if current > 0 and target > 0 else "-"
        )
        days_pair = f"{remaining}/{validity}"
        lines.append(
            f"{symbol:<7} {signal:<10} "
            f"{(icon + ' ' + status):<12} "
            f"{price_pair:<17} {days_pair:<5}"
        )

    if view == "active":
        title = (
            "🟢 Active Recommendations — latest 25"
            if english else "🟢 التوصيات النشطة — آخر 25 توصية"
        )
        footer = (
            "Price: current/target | Days: remaining/validity"
            if english else "السعر: الحالي/الهدف | الأيام: المتبقي/الصلاحية"
        )
    else:
        title = (
            "📚 Recommendation History — latest 15 closed"
            if english else "📚 سجل التوصيات — آخر 15 توصية مغلقة"
        )
        footer = (
            "Closed records only: target, stop, expiry or ambiguous."
            if english else "يعرض الصفقات المغلقة فقط: هدف أو وقف أو انتهاء أو حالة ملتبسة."
        )

    message = (
        f"<b>{title}</b>\n"
        "<pre>" + html.escape("\n".join(lines)) + "</pre>\n"
        + footer
    )

    if view == "active" and is_admin(chat_id) and any(
        str(record.get("status", "")).upper() == "ACTIVE"
        and int(record.get("extension_count", 0)) < 1
        for record in selected
    ):
        message += (
            "\nيمكن طلب التمديد المشروط قبل انتهاء الصلاحية: "
            "/extend SYMBOL"
        )

    send_message(chat_id, message, parse_mode="HTML")


def handle_recommendations(chat_id):
    """Compatibility handler for /recommendations: ACTIVE records only."""
    _handle_recommendation_view(chat_id, "active")


def handle_recommendation_history(chat_id):
    """Show completed/closed recommendations only."""
    _handle_recommendation_view(chat_id, "history")

# ==========================================================
# PERFORMANCE REPORT
# ==========================================================

def handle_performance(chat_id):
    summary = get_recommendation_summary()

    weekly = summary["weekly"]
    monthly = summary["monthly"]

    message = (
        "📊 إحصائيات أداء التوصيات\n"
        "━━━━━━━━━━━━━━\n"
        f"📂 الإجمالي: {summary['total']}\n"
        f"🟢 النشطة: {summary['active']}\n"
        f"🎯 حققت الهدف: {summary['target_hit']}\n"
        f"🛑 وقف الخسارة: {summary['stop_hit']}\n"
        f"⏳ المنتهية: {summary['expired']}\n"
        f"⚠️ الملتبسة: {summary['ambiguous']}\n"
        f"🏆 نسبة النجاح الإجمالية: {summary['success_rate']:.2f}%\n"
        f"🟢 Swing التقليدي: {summary['standard_closed']} مغلقة | نجاح {summary['standard_success_rate']:.2f}%\n"
        f"🟣 الفرص المبكرة: {summary['early_closed']} مغلقة | نجاح {summary['early_success_rate']:.2f}%\n\n"
        f"📅 آخر 5 جلسات: {weekly['total']} | "
        f"هدف {weekly['target_hit']} | "
        f"وقف {weekly['stop_hit']} | "
        f"نجاح {weekly['success_rate']:.2f}%\n"
        f"🗓 آخر 22 جلسة: {monthly['total']} | "
        f"هدف {monthly['target_hit']} | "
        f"وقف {monthly['stop_hit']} | "
        f"نجاح {monthly['success_rate']:.2f}%\n\n"
        "الحالات الملتبسة والمنتهية لا تدخل في نسبة النجاح."
    )

    send_message(chat_id, message)


# ==========================================================
# BOT STATUS
# ==========================================================

def handle_status(chat_id):
    # Always synchronize before displaying the number.
    sync_virtual_positions()

    summary = get_recommendation_summary()

    send_message(
        chat_id,
        "📊 US Stocks Scanner V10\n\n"
        f"👥 المشتركون: {len(chat_ids)}\n"
        f"📂 المراكز الافتراضية: {len(positions)}\n"
        f"⭐ قائمة المراقبة: {len(get_watchlist(chat_id))}\n"
        f"📋 التوصيات المسجلة: {summary['total']}\n"
        f"🟢 النشطة: {summary['active']}\n"
        f"🎯 الأهداف: {summary['target_hit']}\n"
        f"🛑 الوقف: {summary['stop_hit']}\n"
        f"⏳ المنتهية: {summary['expired']}\n"
        f"⚠️ الملتبسة: {summary['ambiguous']}\n"
        "🕌 AAOIFI: Mizan\n"
        "💾 Database: Neon PostgreSQL\n"
        "⚠️ لا يوجد تنفيذ تداول فعلي."
    )


def handle_extend(chat_id, symbol):
    success, message = extend_recommendation(symbol)

    send_message(
        chat_id,
        ("✅ " if success else "⚠️ ") + message
    )


# ==========================================================
# TELEGRAM MENU
# ==========================================================

def main_menu_keyboard(chat_id):
    if language_of(chat_id) == "en":

        rows = [
            [
                {"text": "🔎 Scan Market"},
                {"text": "📊 Analyze Stock"}
            ],
            [
                {"text": "⭐ Watchlist"},
                {"text": "🟢 Active Recommendations"}
            ],
            [
                {"text": "📚 Recommendation History"},
                {"text": "📊 Performance"}
            ],
        ] + (
            [[{"text": "📈 Bot Status"}, {"text": "⚙️ Settings"}]]
            if is_admin(chat_id) else
            [[{"text": "⚙️ Settings"}]]
        )

    else:

        rows = [
            [
                {"text": "🔎 فحص السوق"},
                {"text": "📊 تحليل سهم"}
            ],
            [
                {"text": "⭐ قائمة المراقبة"},
                {"text": "🟢 التوصيات النشطة"}
            ],
            [
                {"text": "📚 سجل التوصيات"},
                {"text": "📊 أداء التوصيات"}
            ],
        ] + (
            [[{"text": "📈 حالة البوت"}, {"text": "⚙️ الإعدادات"}]]
            if is_admin(chat_id) else
            [[{"text": "⚙️ الإعدادات"}]]
        )

    return {
        "keyboard": rows,
        "resize_keyboard": True,
        "is_persistent": True
    }


def show_main_menu(chat_id):
    english = language_of(chat_id) == "en"

    message = (
        "👋 Welcome to US Stocks Scanner V10\n"
        "Markets: Nasdaq-100 + Dow Jones\n"
        "Strategy: Swing Trading\n"
        "Sharia: AAOIFI\n"
        "Paper tracking only; no live orders."
        if english
        else
        "👋 أهلاً بك في US Stocks Scanner V10\n\n"
        "📊 الأسواق: Nasdaq-100 + Dow Jones\n"
        "📈 الاستراتيجية: Swing Trading\n"
        "🕌 الفلترة الشرعية: AAOIFI\n"
        "📋 سجل التوصيات وأداؤها متاحان من القائمة.\n"
        "⚠️ التداول الفعلي غير مفعّل."
    )

    send_message(
        chat_id,
        message,
        reply_markup=main_menu_keyboard(chat_id)
    )


def handle_start(chat_id):
    register_chat(chat_id)
    show_main_menu(chat_id)


def request_stock_analysis(chat_id):
    key = str(chat_id)
    previous = pending_analysis.get(key)
    pending_analysis[key] = True

    if not save_json(PENDING_ANALYSIS_FILE, pending_analysis):
        if previous is None:
            pending_analysis.pop(key, None)
        else:
            pending_analysis[key] = previous
        logger.error("Pending stock-analysis request could not be persisted: %s", key)
        send_message(
            chat_id,
            "تعذر حفظ طلب التحليل. حاول مرة أخرى."
            if language_of(chat_id) == "ar"
            else "Could not save your analysis request. Please try again.",
        )
        return False

    message = (
        "Send a US ticker (e.g. AAPL or NVDA)."
        if language_of(chat_id) == "en"
        else "أرسل رمز السهم الأمريكي، مثال: AAPL أو NVDA."
    )

    send_message(chat_id, message)
    return True


def handle_scan(chat_id):
    register_chat(chat_id)

    if scan_lock.locked():
        send_message(chat_id, "⏳ الفحص قيد التنفيذ.")
        return

    send_message(
        chat_id,
        "🔎 بدأ فحص السوق. ستصلك النتائج بعد اكتمال التحليل."
    )

    threading.Thread(
        target=run_scan_and_send,
        daemon=True
    ).start()


# ==========================================================
# CALLBACKS
# ==========================================================

def handle_callback(callback):
    callback_id = callback.get("id")

    chat = (
        callback.get("message", {})
        .get("chat", {})
        .get("id")
    )

    data = callback.get("data", "")

    if not callback_id or not chat:
        return

    if data in ("lang:ar", "lang:en"):
        answer_callback(callback_id, "تم إلغاء تغيير اللغة؛ الواجهة بالعربية.")
        show_main_menu(chat)
        return

    parts = data.split(":", 1)

    if len(parts) != 2:
        answer_callback(callback_id, "Unknown request")
        return

    action, symbol = parts
    symbol = symbol.upper()

    if action == "details":

        answer_callback(callback_id, "Loading details...")
        send_stock_details(chat, symbol)

    elif action == "watch":

        added = add_to_watchlist(chat, symbol)

        if added is True:
            answer_callback(callback_id, f"Added {symbol}")
        elif added is False:
            answer_callback(callback_id, f"{symbol} already exists")
        else:
            answer_callback(callback_id, f"Could not save {symbol}; try again")

    else:
        answer_callback(callback_id, "Unknown request")


# ==========================================================
# UPDATE HANDLER
# ==========================================================

def handle_update(update):
    try:
        callback = update.get("callback_query")

        if callback:
            handle_callback(callback)
            return

        message = update.get("message")

        if not message:
            return

        chat = message["chat"]["id"]
        text = message.get("text", "").strip()

        if not text:
            return

        command = text.split()[0].split("@")[0].lower()

        if command == "/myid":
            send_message(chat, f"Telegram Chat ID: {chat}")
            return

        if command == "/start":
            handle_start(chat)
            return

        if command == "/role":
            send_message(chat, f"صلاحيتك الحالية: {role_of(chat)}")
            return

        if command == "/addadmin":
            if not is_owner(chat):
                send_message(chat, "⛔ هذا الأمر متاح للمالك فقط.")
                return
            parts = text.split()
            if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
                send_message(chat, "الاستخدام: /addadmin TELEGRAM_CHAT_ID")
                return
            if add_admin(parts[1]):
                send_message(chat, f"✅ تم منح صلاحية Admin للحساب {parts[1]}.")
            else:
                send_message(chat, "⚠️ تعذر إضافة الحساب.")
            return

        if command == "/removeadmin":
            if not is_owner(chat):
                send_message(chat, "⛔ هذا الأمر متاح للمالك فقط.")
                return
            parts = text.split()
            if len(parts) != 2:
                send_message(chat, "الاستخدام: /removeadmin TELEGRAM_CHAT_ID")
                return
            if remove_admin(parts[1]):
                send_message(chat, f"✅ تم سحب صلاحية Admin من الحساب {parts[1]}.")
            else:
                send_message(chat, "⚠️ الحساب غير موجود ضمن المديرين أو لا يمكن سحب صلاحية المالك.")
            return

        if command == "/testphoto":
            if not is_admin(chat):
                send_message(chat, "⛔ هذا الأمر متاح للمالك والمدير فقط.")
                return
            sample_summary = {
                "total": 3, "active": 1, "target_hit": 1,
                "stop_hit": 1, "expired": 0, "ambiguous": 0,
                "success_rate": 50.0,
            }
            sample_records = [
                {
                    "symbol": "AAPL", "signal": "STRONG BUY",
                    "status": "TARGET_HIT", "entry_price": 250.00,
                    "current_price": 275.00, "result_price": 275.00,
                    "highest_price": 278.40, "target_price": 275.00,
                    "stop_price": 237.50, "days_remaining": 0,
                },
                {
                    "symbol": "NVDA", "signal": "STRONG BUY",
                    "status": "ACTIVE", "entry_price": 180.00,
                    "current_price": 183.20, "highest_price": 186.10,
                    "target_price": 198.00, "stop_price": 171.00,
                    "days_remaining": 4,
                },
                {
                    "symbol": "MSFT", "signal": "STRONG BUY",
                    "status": "STOP_HIT", "entry_price": 420.00,
                    "current_price": 399.00, "result_price": 399.00,
                    "highest_price": 423.50, "target_price": 462.00,
                    "stop_price": 399.00, "days_remaining": 0,
                },
            ]
            try:
                photo = create_swing_daily_report_image(
                    sample_records, sample_summary,
                    datetime.now(NY).date().isoformat(),
                )
                sent = send_telegram_photo(
                    photo, "🧪 SWING TEST IMAGE — sample data only.",
                    chat,
                )
            except Exception:
                logger.exception("Swing test image generation failed")
                sent = False
            if not sent:
                send_message(chat, "تعذر إرسال الصورة التجريبية. راجع سجلات Render.")
            return

        if text in ("⚙️ الإعدادات", "⚙️ Settings"):
            send_message(chat, "⚙️ الإعدادات\\nلغة الواجهة: العربية\\nوضع التداول: متابعة فقط — لا توجد أوامر تداول فعلية.")
            return

        if (
            command == "/scan"
            or text in ("🔎 فحص السوق", "🔎 Scan Market")
        ):
            handle_scan(chat)
            return

        if (
            command == "/status"
            or text in ("📈 حالة البوت", "📈 Bot Status")
        ):
            if not is_admin(chat):
                send_message(chat, "⛔ تفاصيل حالة النظام متاحة للمالك والمدير فقط.")
                return
            register_chat(chat)
            handle_status(chat)
            return

        if command == "/watch":
            parts = text.split(maxsplit=1)
            if len(parts) != 2:
                send_message(
                    chat,
                    "الاستخدام: /watch AAPL"
                    if language_of(chat) == "ar"
                    else "Usage: /watch AAPL",
                )
                return

            symbol = parts[1].strip().upper().replace("$", "")
            if (
                not symbol
                or len(symbol) > 10
                or not symbol.replace("-", "").replace(".", "").isalnum()
            ):
                send_message(
                    chat,
                    "رمز السهم غير صحيح."
                    if language_of(chat) == "ar"
                    else "Invalid ticker symbol.",
                )
                return

            added = add_to_watchlist(chat, symbol)
            if added is True:
                message = (
                    f"✅ تمت إضافة {symbol} إلى قائمة المراقبة."
                    if language_of(chat) == "ar"
                    else f"✅ Added {symbol} to your watchlist."
                )
            elif added is False:
                message = (
                    f"ℹ️ {symbol} موجود بالفعل في قائمة المراقبة."
                    if language_of(chat) == "ar"
                    else f"ℹ️ {symbol} is already on your watchlist."
                )
            else:
                message = (
                    f"⚠️ تعذر حفظ {symbol}. لم يتم تأكيد الإضافة."
                    if language_of(chat) == "ar"
                    else f"⚠️ Could not save {symbol}; the addition was not confirmed."
                )
            send_message(chat, message)
            return

        if (
            command == "/watchlist"
            or text in ("⭐ قائمة المراقبة", "⭐ Watchlist")
        ):
            register_chat(chat)
            send_watchlist(chat)
            return

        if (
            command == "/recommendations"
            or text in (
                "🟢 التوصيات النشطة",
                "📋 التوصيات النشطة",
                "🟢 Active Recommendations",
                "📋 Recommendations",
            )
        ):
            register_chat(chat)
            handle_recommendations(chat)
            return

        if (
            command in ("/history", "/recommendation_history")
            or text in (
                "📚 سجل التوصيات",
                "📋 سجل التوصيات",
                "📚 Recommendation History",
            )
        ):
            register_chat(chat)
            handle_recommendation_history(chat)
            return

        if (
            command == "/performance"
            or text in ("📊 أداء التوصيات", "📊 Performance")
        ):
            register_chat(chat)
            handle_performance(chat)
            return

        if command == "/extend":

            if not is_admin(chat):
                send_message(chat, "⛔ تمديد التوصيات متاح للمالك والمدير فقط.")
                return

            parts = text.split()

            if len(parts) != 2:
                send_message(
                    chat,
                    "الاستخدام: /extend AAPL"
                )
            else:
                handle_extend(chat, parts[1].upper())

            return

        if text in ("📊 تحليل سهم", "📊 Analyze Stock"):
            request_stock_analysis(chat)
            return

        if text in ("🌐 English", "🌐 العربية"):
            send_message(chat, "تم إلغاء تغيير اللغة؛ الواجهة بالعربية.", reply_markup=main_menu_keyboard(chat))
            return

        pending_key = str(chat)
        if pending_analysis.get(pending_key):
            previous_pending = pending_analysis.pop(pending_key, None)

            if not save_json(PENDING_ANALYSIS_FILE, pending_analysis):
                pending_analysis[pending_key] = previous_pending
                logger.error(
                    "Pending stock-analysis request could not be cleared: %s",
                    pending_key,
                )
                send_message(
                    chat,
                    "تعذر حفظ حالة الطلب. أعد إرسال رمز السهم بعد قليل."
                    if language_of(chat) == "ar"
                    else "Could not update the request state. Please resend the ticker shortly.",
                )
                return

            send_individual_analysis(chat, text)
            return

        if command == "/help":
            show_main_menu(chat)

    except Exception:
        logger.exception("Telegram update handling failed")


def create_swing_daily_report_image(records, summary, session_date):
    """Render a Swing-only daily report image; sample data is never persisted."""
    width, margin, gap = 1200, 38, 18
    background, panel = "#FFFFFF", "#F3F6FA"
    ink, muted, blue = "#17212F", "#667085", "#1677C8"
    green, red, yellow = "#168A50", "#D64545", "#B7791F"

    def font(size, bold=False):
        path = (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
            if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        )
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            return ImageFont.load_default()

    title_font = font(38, True)
    section_font = font(27, True)
    label_font = font(21, True)
    body_font = font(19)
    small_font = font(17)
    value_font = font(34, True)

    def number(value):
        try:
            parsed = float(value)
            return parsed if pd.notna(parsed) else None
        except (TypeError, ValueError, OverflowError):
            return None

    def money(value):
        parsed = number(value)
        return f"${parsed:,.2f}" if parsed is not None else "N/A"

    rows = [dict(row) for row in records if isinstance(row, dict)]
    rows.sort(
        key=lambda row: (
            0 if str(row.get("signal", "STRONG BUY")).upper() == "STRONG BUY" else 1,
            -float(row.get("profit_loss_pct") or 0),
        )
    )
    rows = rows[:8]

    row_height = 128
    header_h, summary_h, footer_h = 130, 170, 75
    detail_h = 65 + max(1, len(rows)) * row_height
    height = margin + header_h + gap + summary_h + gap + detail_h + gap + footer_h + margin
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)

    def card(y, h, fill=panel):
        draw.rounded_rectangle((margin, y, width-margin, y+h), radius=22, fill=fill)

    def txt(x, y, value, color=ink, face=body_font):
        draw.text((x, y), str(value), fill=color, font=face)

    y = margin
    card(y, header_h, "#EEF5FC")
    txt(66, y+22, "SWING DAILY PERFORMANCE", blue, title_font)
    txt(68, y+82, f"SESSION: {session_date}  |  NASDAQ-100 + DOW JONES", muted, label_font)
    y += header_h + gap

    card(y, summary_h)
    txt(66, y+18, "RECOMMENDATION SUMMARY", blue, section_font)
    summary_items = [
        ("TOTAL", summary.get("total", 0), blue),
        ("ACTIVE", summary.get("active", 0), yellow),
        ("TARGET HIT", summary.get("target_hit", 0), green),
        ("STOP HIT", summary.get("stop_hit", 0), red),
    ]
    cell_w = (width - 2*margin - 40) // 4
    for idx, (label, value, color) in enumerate(summary_items):
        x = 66 + idx * cell_w
        txt(x, y+78, label, color, small_font)
        txt(x, y+108, value, ink, value_font)
    txt(66, y+145, f"Success rate: {float(summary.get('success_rate', 0)):.2f}%  |  Expired: {summary.get('expired', 0)}  |  Ambiguous: {summary.get('ambiguous', 0)}", muted, small_font)
    y += summary_h + gap

    card(y, detail_h)
    txt(66, y+16, "RANKED RECOMMENDATIONS", blue, section_font)
    if not rows:
        txt(70, y+88, "No recommendations recorded.", muted, body_font)
    else:
        for idx, row in enumerate(rows):
            row_y = y + 65 + idx * row_height
            if idx:
                draw.line((66, row_y-8, width-66, row_y-8), fill="#D9E1EA", width=2)
            symbol = str(row.get("symbol") or "N/A").upper()[:12]
            status = str(row.get("status") or "ACTIVE").upper()
            entry = number(row.get("entry_price"))
            current = number(row.get("current_price", row.get("price")))
            highest = number(row.get("highest_price"))
            result_price = number(row.get("result_price"))
            current_pct = ((current / entry)-1)*100 if entry and current is not None else None
            realized_pct = ((result_price / entry)-1)*100 if entry and result_price is not None else None
            status_color = green if status == "TARGET_HIT" else red if status == "STOP_HIT" else yellow if status == "ACTIVE" else muted
            days = 0 if status != "ACTIVE" else int(row.get("days_remaining", 0) or 0)
            txt(70, row_y, f"{idx+1}. {symbol}", ink, label_font)
            txt(330, row_y+2, status, status_color, label_font)
            txt(720, row_y+2, f"Days left: {days}", muted, small_font)
            txt(70, row_y+36, f"Entry {money(entry)}   Current/Exit {money(current)}   High {money(highest)}", muted, small_font)
            txt(70, row_y+66, f"Target {money(row.get('target_price'))}   Stop {money(row.get('stop_price'))}", muted, small_font)
            current_text = f"{current_pct:+.2f}%" if current_pct is not None else "N/A"
            realized_text = f"{realized_pct:+.2f}%" if realized_pct is not None else "—"
            txt(70, row_y+94, f"Current return: {current_text}   |   Realized return: {realized_text}", ink, small_font)

    y += detail_h + gap
    card(y, footer_h)
    txt(66, y+12, "Virtual recommendation tracking only — no trades executed.", muted, small_font)
    txt(66, y+40, "Current return uses last tracked price; realized return uses recorded result price.", muted, small_font)

    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output


def send_telegram_photo(photo, caption, chat_id):
    if not TELEGRAM_TOKEN:
        return False
    try:
        response = requests.post(
            f"{TELEGRAM_API}/sendPhoto",
            data={"chat_id": str(chat_id), "caption": str(caption)[:1024]},
            files={"photo": ("swing_daily_report.png", photo, "image/png")},
            timeout=30,
        )
        response.raise_for_status()
        return response.json().get("ok", False) is True
    except Exception:
        logger.exception("Swing Telegram photo sending failed")
        return False


# ==========================================================
# DAILY PERFORMANCE REPORT
# ==========================================================


def publish_swing_task_reference(task_type, result_summary, report_date):
    """Publish a completed Swing task to the shared Intraday task registry."""
    if not TASK_REGISTRY_SHARED_SECRET:
        logger.warning("Shared task registry is not configured; Swing reference skipped.")
        return None
    try:
        response = requests.post(
            f"{TASK_REGISTRY_URL}/tasks/external",
            headers={"X-Task-Registry-Secret": TASK_REGISTRY_SHARED_SECRET},
            json={
                "project": "Swing",
                "task_type": task_type,
                "status": "completed",
                "symbols": [],
                "result": {
                    "report_date": str(report_date),
                    "report_type": task_type,
                    "source": "swing-production",
                    **(result_summary or {}),
                },
            },
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
        reference = payload.get("reference_code") if isinstance(payload, dict) else None
        return str(reference) if reference else None
    except Exception:
        logger.exception("Could not publish Swing task reference.")
        return None

def send_daily_performance_report():
    records = load_recommendations()
    today = datetime.now(NY).date()
    today_text = today.isoformat()

    todays = []
    for record in records:
        try:
            created = pd.Timestamp(record.get("created_at"))
            if created.tzinfo is None:
                created = created.tz_localize("UTC")
            if created.tz_convert(NY).date() == today:
                todays.append(record)
        except Exception:
            continue

    summary = get_recommendation_summary()
    dollar = "$"
    lines = [
        "📊 تقرير Swing Analytics V1",
        "━━━━━━━━━━━━━━━━",
        f"📅 التاريخ: {today_text} | بعد إغلاق السوق الأمريكي",
        f"🆕 توصيات اليوم: {len(todays)}",
        f"📂 الإجمالي: {summary['total']} | 🟢 نشطة: {summary['active']}",
        f"🎯 الهدف: {summary['target_hit']} | 🛑 الوقف: {summary['stop_hit']}",
        f"⏳ منتهية: {summary['expired']} | ⚠️ ملتبسة: {summary['ambiguous']}",
        f"🏆 نسبة النجاح: {summary['success_rate']:.2f}%",
        "━━━━━━━━━━━━━━━━",
        "تفاصيل التوصيات (الأسعار بالدولار):",
    ]

    status_labels = {
        "ACTIVE": "🟢 نشطة",
        "TARGET_HIT": "🎯 تحقق الهدف",
        "STOP_HIT": "🛑 وقف الخسارة",
        "EXPIRED": "⏳ منتهية",
        "AMBIGUOUS": "⚠️ ملتبسة",
    }

    if not records:
        lines.append("لا توجد توصيات مسجلة.")

    for record in records:
        symbol = str(record.get("symbol", "N/A")).upper()
        status = str(record.get("status", "UNKNOWN")).upper()
        entry = float(record.get("entry_price") or 0)
        target = float(record.get("target_price") or 0)
        stop = float(record.get("stop_price") or 0)
        current = float(record.get("current_price") or 0)
        highest = record.get("highest_price") or record.get("result_high")
        lowest = record.get("lowest_price") or record.get("result_low")
        result_pct = float(record.get("profit_loss_pct") or 0)

        max_gain = (
            (float(highest) / entry - 1) * 100
            if highest is not None and entry > 0 else None
        )
        max_drawdown = (
            (float(lowest) / entry - 1) * 100
            if lowest is not None and entry > 0 else None
        )
        remaining_to_target = (
            max((target / current - 1) * 100, 0)
            if target > 0 and current > 0 and status == "ACTIVE"
            else 0 if status == "TARGET_HIT" else None
        )

        created_text = "N/A"
        try:
            created = pd.Timestamp(record.get("created_at"))
            if created.tzinfo is None:
                created = created.tz_localize("UTC")
            created_text = created.tz_convert(NY).strftime("%m-%d %H:%M")
        except Exception:
            pass

        lines.extend([
            "",
            f"📌 {symbol} — {status_labels.get(status, status)}",
            f"📅 {created_text} NY | دخول {dollar}{entry:.2f} | هدف {dollar}{target:.2f} | وقف {dollar}{stop:.2f}",
            f"📈 أعلى: {dollar}{float(highest):.2f} ({max_gain:+.2f}%)" if max_gain is not None else "📈 أعلى: N/A",
            f"📉 أدنى: {dollar}{float(lowest):.2f} ({max_drawdown:+.2f}%)" if max_drawdown is not None else "📉 أدنى: N/A",
            f"💵 الحالي: {dollar}{current:.2f} | الأداء: {result_pct:+.2f}%",
            (
                f"🎯 المتبقي للهدف: {remaining_to_target:.2f}%"
                if remaining_to_target is not None
                else "🎯 المتبقي للهدف: N/A"
            ),
            f"⏳ الصلاحية المتبقية: {int(record.get('days_remaining', 0))} جلسة تداول",
        ])

    lines.extend([
        "",
        "━━━━━━━━━━━━━━━━",
        "الأداء متابعة افتراضية للتوصيات وليس سجلاً لصفقات منفذة.",
    ])

    # Keep each Telegram message below the 4096-character platform limit.
    chunks = []
    current_chunk = ""
    for line in lines:
        candidate = f"{current_chunk}\n{line}" if current_chunk else line
        if len(candidate) > 3800:
            if current_chunk:
                chunks.append(current_chunk)
            current_chunk = line
        else:
            current_chunk = candidate
    if current_chunk:
        chunks.append(current_chunk)

    photo = None
    try:
        photo = create_swing_daily_report_image(records, summary, today_text)
    except Exception:
        logger.exception("Swing daily performance image generation failed")

    sent = 0
    delivery_state = watch_schedule.get("daily_report_delivery", {})
    if not isinstance(delivery_state, dict):
        delivery_state = {}
    sent_for_day = set(delivery_state.get(today_text, []))

    for chat_id in list(chat_ids):
        chat_key = str(chat_id)
        if chat_key in sent_for_day:
            continue

        chat_sent = False
        if photo is not None:
            try:
                photo.seek(0)
                chat_sent = send_telegram_photo(
                    photo,
                    f"SWING DAILY PERFORMANCE | {today_text}",
                    chat_id,
                )
            except Exception:
                logger.exception("Swing daily image delivery failed for chat")
        text_sent = True
        for chunk in chunks:
            result = send_message(chat_id, chunk)
            if not result or not result.get("ok"):
                text_sent = False
                break
        if text_sent:
            sent += 1
            previous_day_state = delivery_state.get(today_text)
            sent_for_day.add(chat_key)
            delivery_state[today_text] = sorted(sent_for_day)
            watch_schedule["daily_report_delivery"] = delivery_state

            if not save_json(WATCH_SCHEDULE_FILE, watch_schedule):
                if previous_day_state is None:
                    delivery_state.pop(today_text, None)
                else:
                    delivery_state[today_text] = previous_day_state
                logger.error(
                    "Daily report delivery marker could not be persisted for chat %s",
                    chat_key,
                )
                return False
        else:
            logger.warning(
                "Swing daily report text delivery incomplete for chat %s; "
                "photo_sent=%s; delivery marker left unset for retry",
                chat_key,
                chat_sent,
            )

    logger.info(
        "Swing Analytics daily Telegram report sent to %s/%s chats; chunks=%s",
        len(sent_for_day),
        len(chat_ids),
        len(chunks),
    )
    complete = len(sent_for_day) >= len({str(chat_id) for chat_id in chat_ids})
    if complete:
        reference_state = watch_schedule.setdefault("shared_task_references", {})
        reference_key = f"SWING_DAILY_REPORT_{today_text}"
        reference_code = reference_state.get(reference_key)
        if not reference_code:
            reference_code = publish_swing_task_reference(
                "DAILY_PERFORMANCE_REPORT",
                {
                    "recommendations_count": len(todays),
                    "total_recommendations": summary.get("total", 0),
                    "active": summary.get("active", 0),
                    "target_hit": summary.get("target_hit", 0),
                    "stop_hit": summary.get("stop_hit", 0),
                    "expired": summary.get("expired", 0),
                    "ambiguous": summary.get("ambiguous", 0),
                    "success_rate_pct": summary.get("success_rate", 0),
                },
                today_text,
            )
            if reference_code:
                reference_state[reference_key] = reference_code
                if save_json(WATCH_SCHEDULE_FILE, watch_schedule):
                    for chat_id in list(chat_ids):
                        send_message(
                            chat_id,
                            "✅ اكتمل تقرير Swing اليومي.\n"
                            f"رمز المهمة: <code>{reference_code}</code>\n"
                            "انسخ الرمز وأرسله إلى ChatGPT لاسترجاع النتائج.",
                            parse_mode="HTML",
                        )
                else:
                    reference_state.pop(reference_key, None)
                    logger.error("Swing task reference could not be persisted.")
    return complete


def monitor_active_recommendations_intraday():
    """Check active Swing targets/stops from completed 1-minute bars."""
    now = datetime.now(NY)
    records = [
        r for r in load_recommendations()
        if r.get("status") == "ACTIVE"
    ]
    failed = 0
    updated = 0

    for record in records:
        symbol = str(record.get("symbol", "")).upper()
        try:
            df = download_history(
                symbol, period="1d", interval="1m", auto_adjust=True
            )
            df = normalize_data(df)
            if df is None or df.empty:
                failed += 1
                logger.warning("Intraday lifecycle data unavailable for %s", symbol)
                continue

            bars = []
            latest_timestamp = None
            cutoff = now - timedelta(minutes=1)
            for index, row in df.iterrows():
                stamp = pd.Timestamp(index)
                if stamp.tzinfo is None:
                    stamp = stamp.tz_localize(NY)
                else:
                    stamp = stamp.tz_convert(NY)
                bar_time = stamp.to_pydatetime()
                if bar_time > cutoff:
                    continue
                latest_timestamp = bar_time
                bars.append((
                    bar_time,
                    float(row["High"]),
                    float(row["Low"]),
                    float(row["Close"]),
                ))

            if latest_timestamp is None or now - latest_timestamp > timedelta(minutes=10):
                failed += 1
                logger.warning(
                    "Intraday lifecycle data stale for %s; latest_bar=%s",
                    symbol, latest_timestamp
                )
                continue

            updated_record, event = evaluate_intraday_bars(record, bars, now)
            if event:
                messages = {
                    "TARGET_HIT": (
                        f"🎯 تحقق الهدف: {symbol}\n"
                        f"الدخول: ${float(record['entry_price']):.2f}\n"
                        f"الهدف: ${float(record['target_price']):.2f}\n"
                        f"النتيجة الافتراضية: {updated_record['profit_loss_pct']:+.2f}%\n"
                        "تم إغلاق متابعة التوصية. لا يوجد أمر تداول حقيقي."
                    ),
                    "STOP_HIT": (
                        f"🛑 تحقق وقف الخسارة: {symbol}\n"
                        f"الدخول: ${float(record['entry_price']):.2f}\n"
                        f"الوقف: ${float(record['stop_price']):.2f}\n"
                        f"النتيجة الافتراضية: {updated_record['profit_loss_pct']:+.2f}%\n"
                        "تم إغلاق متابعة التوصية. لا يوجد أمر تداول حقيقي."
                    ),
                    "AMBIGUOUS": (
                        f"⚠️ نتيجة ملتبسة: {symbol}\n"
                        "شمعة الدقيقة نفسها لامست الهدف والوقف؛ لا يمكن تحديد الترتيب.\n"
                        "أغلقت المتابعة الافتراضية كملتبسة دون افتراض نتيجة."
                    ),
                }
                flag = {
                    "TARGET_HIT": "target",
                    "STOP_HIT": "stop",
                    "AMBIGUOUS": "ambiguous",
                }[event]
                already_sent = bool(updated_record.get("alert_flags", {}).get(flag))
                if not already_sent and not send_once(updated_record, flag, messages[event]):
                    failed += 1
                    logger.error("Intraday lifecycle alert delivery failed for %s", symbol)
                    continue

                save_recommendation(updated_record)
                close_virtual_position(symbol)
                updated += 1
                logger.info("Intraday lifecycle closed %s as %s", symbol, event)
            else:
                if updated_record.get("last_intraday_bar_at") != record.get("last_intraday_bar_at"):
                    if not save_recommendation(updated_record):
                        failed += 1
                        continue
                    updated += 1

        except Exception:
            failed += 1
            logger.exception("Intraday lifecycle monitoring failed for %s", symbol)

    logger.info(
        "Swing intraday lifecycle monitor: active=%s updated=%s failed=%s",
        len(records), updated, failed
    )
    sync_virtual_positions()
    return failed == 0


# ==========================================================
# SCHEDULER
# ==========================================================

def _run_scheduled_task(marker, today, callback, success_check):
    if watch_schedule.get(marker) == today:
        return True

    try:
        result = callback()
    except Exception:
        logger.exception("Scheduled task failed: %s", marker)
        return False

    if not success_check(result):
        logger.warning("Scheduled task did not complete: %s", marker)
        return False

    previous = watch_schedule.get(marker)
    watch_schedule[marker] = today

    if not save_json(WATCH_SCHEDULE_FILE, watch_schedule):
        if previous is None:
            watch_schedule.pop(marker, None)
        else:
            watch_schedule[marker] = previous
        logger.error("Could not persist scheduler completion marker: %s", marker)
        return False

    return True


def run_scheduled_market_scan(today):
    """
    Run the full Nasdaq-100 + Dow Jones scan during the US session.
    The analyzer uses the last completed daily candle, excluding today's
    still-forming candle. Failed scans/deliveries remain retryable.
    """
    now = datetime.now(NY)
    last_attempt_value = watch_schedule.get("market_scan_last_attempt_at")
    if last_attempt_value:
        try:
            last_attempt = pd.Timestamp(last_attempt_value)
            if last_attempt.tzinfo is None:
                last_attempt = last_attempt.tz_localize("UTC")
            last_attempt = last_attempt.tz_convert(NY)
            if (
                last_attempt.date().isoformat() == today
                and now - last_attempt.to_pydatetime() < timedelta(minutes=30)
            ):
                return False
        except Exception:
            logger.warning("Invalid market scan retry timestamp; allowing a new attempt.")

    previous_attempt = watch_schedule.get("market_scan_last_attempt_at")
    watch_schedule["market_scan_last_attempt_at"] = now.isoformat()
    if not save_json(WATCH_SCHEDULE_FILE, watch_schedule):
        if previous_attempt is None:
            watch_schedule.pop("market_scan_last_attempt_at", None)
        else:
            watch_schedule["market_scan_last_attempt_at"] = previous_attempt
        logger.error("Could not persist market scan attempt timestamp.")
        return False

    logger.info(
        "Scheduled Swing market scan started: date=%s time_ny=%s",
        today, now.isoformat()
    )
    report, recommendations = scan_market()
    if (
        report.startswith("⚠️ فحص السوق غير مكتمل")
        or report.startswith("❌ حدث خطأ")
        or report.startswith("⏳")
    ):
        logger.warning("Scheduled market scan not complete; retry will be throttled.")
        return False

    delivered = send_scan_results(report, recommendations)
    logger.info(
        "Scheduled Swing market scan: delivered=%s recommendations=%s date=%s",
        delivered, len(recommendations), today
    )
    return delivered


def run_scheduled_tasks(today, include_market_scan=True):
    """
    Run after-close maintenance tasks independently. The optional market-scan
    path remains for compatibility with existing callers and tests; the live
    scheduler runs it separately during the session.
    """
    market_scan_ok = True
    if include_market_scan:
        market_scan_ok = _run_scheduled_task(
            "market_scan_date",
            today,
            lambda: run_scheduled_market_scan(today),
            lambda result: result is True,
        )
    recommendation_ok = _run_scheduled_task(
        "recommendation_update_date",
        today,
        update_recommendation_prices,
        lambda result: result is not False,
    )
    watchlist_ok = _run_scheduled_task(
        "watchlist_scan_date",
        today,
        check_watchlist_alerts,
        lambda result: result is True,
    )
    report_ok = _run_scheduled_task(
        "daily_report_date",
        today,
        send_daily_performance_report,
        lambda result: result is True,
    )

    all_complete = market_scan_ok and recommendation_ok and watchlist_ok and report_ok
    if all_complete and watch_schedule.get("last_run_date") != today:
        previous = watch_schedule.get("last_run_date")
        watch_schedule["last_run_date"] = today
        if not save_json(WATCH_SCHEDULE_FILE, watch_schedule):
            if previous is None:
                watch_schedule.pop("last_run_date", None)
            else:
                watch_schedule["last_run_date"] = previous
            return False

    return all_complete


def scheduler_loop():
    logger.info("Swing calendar-driven scheduler started")

    while True:
        try:
            now = datetime.now(NY)
            today = now.strftime("%Y-%m-%d")
            session = get_nyse_market_session(now.date())

            if session:
                market_open = session["open"]
                market_close = session["close"]

                # Monitor active recommendation levels every five minutes,
                # anchored to the actual exchange open and bounded by close.
                elapsed_seconds = (now - market_open).total_seconds()
                if 0 <= elapsed_seconds and now < market_close:
                    elapsed_minutes = int(elapsed_seconds // 60)
                    if elapsed_minutes % 5 == 0:
                        slot = f"{today}:session-{elapsed_minutes}"
                        if watch_schedule.get("intraday_monitor_slot") != slot:
                            monitor_ok = monitor_active_recommendations_intraday()
                            previous_slot = watch_schedule.get("intraday_monitor_slot")
                            watch_schedule["intraday_monitor_slot"] = slot
                            if not save_json(WATCH_SCHEDULE_FILE, watch_schedule):
                                if previous_slot is None:
                                    watch_schedule.pop("intraday_monitor_slot", None)
                                else:
                                    watch_schedule["intraday_monitor_slot"] = previous_slot
                                logger.error("Could not persist intraday monitor slot: %s", slot)
                            if not monitor_ok:
                                logger.warning(
                                    "Swing intraday monitor had partial failures in slot %s.",
                                    slot,
                                )

                # Daily technical scan after the 30-minute stabilization window,
                # but never after the actual regular-session close.
                if (
                    market_open + timedelta(minutes=30) <= now < market_close
                ):
                    _run_scheduled_task(
                        "market_scan_date",
                        today,
                        lambda: run_scheduled_market_scan(today),
                        lambda result: result is True,
                    )

                # Maintenance and daily report are scheduled relative to
                # the official close, including early-close sessions.
                if now >= market_close + timedelta(minutes=15):
                    run_scheduled_tasks(today, include_market_scan=False)

        except Exception:
            logger.exception("Swing scheduler loop error")

        time.sleep(60)


def start_scheduler():
    global scheduler_started

    if scheduler_started:
        return

    scheduler_started = True

    threading.Thread(
        target=scheduler_loop,
        daemon=True,
        name="V10Scheduler"
    ).start()


# ==========================================================
# FLASK WEBHOOK
# ==========================================================

@app.route("/", methods=["GET"])
def home():
    return "US Stocks Scanner V10 is running.", 200


@app.route("/status", methods=["GET"])
def health_status():
    try:
        current_session = get_nyse_market_session(datetime.now(NY).date())
        session_status = (
            {
                "date": current_session["date"],
                "open": current_session["open"].isoformat(),
                "close": current_session["close"].isoformat(),
                "source": current_session["source"],
            }
            if current_session else None
        )
        return {
            "ok": True,
            "version": "V10",
            "market_calendar_source": "NYSE exchange calendar",
            "dynamic_market_schedule": True,
            "market_session": session_status,
            "database": (
                "configured"
                if os.getenv("DATABASE_URL")
                else "missing"
            ),
            "recommendations": len(load_recommendations())
        }, 200

    except Exception as error:
        logger.exception("Health check failed")

        return {
            "ok": False,
            "version": "V10",
            "error": str(error)[:200]
        }, 503


@app.route("/webhook", methods=["POST"])
def webhook():

    if not TELEGRAM_WEBHOOK_SECRET:
        logger.error("TELEGRAM_WEBHOOK_SECRET is not configured; rejecting webhook")
        return "Webhook secret is not configured", 503

    if request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token", ""
    ) != TELEGRAM_WEBHOOK_SECRET:
        return "Forbidden", 403

    try:
        update = request.get_json(silent=True)

        if update:
            handle_update(update)

        return "OK", 200

    except Exception:
        logger.exception("Webhook error")
        return "ERROR", 500


# ==========================================================
# WEBHOOK SETUP
# ==========================================================

def setup_webhook():

    if not TELEGRAM_TOKEN or not RENDER_EXTERNAL_URL:
        logger.error(
            "Missing TELEGRAM_BOT_TOKEN or RENDER_EXTERNAL_URL"
        )
        return

    if not TELEGRAM_WEBHOOK_SECRET:
        logger.error(
            "Missing TELEGRAM_WEBHOOK_SECRET; refusing insecure webhook setup"
        )
        return

    try:
        payload = {
            "url": f"{RENDER_EXTERNAL_URL}/webhook",
            "allowed_updates": [
                "message",
                "callback_query"
            ]
        }

        if TELEGRAM_WEBHOOK_SECRET:
            payload["secret_token"] = TELEGRAM_WEBHOOK_SECRET

        response = requests.post(
            f"{TELEGRAM_API}/setWebhook",
            json=payload,
            timeout=20
        )

        response.raise_for_status()

        logger.info(
            "Webhook configured: %s",
            response.json().get("description", "OK")
        )

    except Exception:
        logger.exception("Webhook setup failed")


# ==========================================================
# STARTUP
# ==========================================================

def startup():
    logger.info("Starting US Stocks Scanner V10...")

    if not TELEGRAM_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing"
        )

    if not RENDER_EXTERNAL_URL:
        raise RuntimeError(
            "RENDER_EXTERNAL_URL is missing"
        )

    try:
        count = initialize_database()

        # Restore active virtual positions from Neon.
        sync_virtual_positions()

        logger.info(
            "Neon startup verification successful. "
            "Recommendations: %s | Positions: %s",
            count,
            len(positions)
        )

    except Exception:
        logger.exception(
            "Neon initialization failed; startup aborted"
        )
        raise

    setup_webhook()
    start_scheduler()

    logger.info(
        "US Stocks Scanner V10 startup completed"
    )


if os.getenv("DISABLE_STARTUP_FOR_TESTS") != "1":
    startup()
