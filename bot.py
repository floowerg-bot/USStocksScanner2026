
import os
import json
import html
import logging
import threading
import time
import uuid

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import requests
import pandas as pd
import yfinance as yf
import psycopg

from psycopg.types.json import Jsonb
from flask import Flask, request


# ==================================================
# APPLICATION
# ==================================================

app = Flask(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

RENDER_EXTERNAL_URL = os.getenv(
    "RENDER_EXTERNAL_URL", ""
).rstrip("/")

TELEGRAM_API = (
    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"
    if TELEGRAM_TOKEN else ""
)

TELEGRAM_WEBHOOK_SECRET = os.getenv(
    "TELEGRAM_WEBHOOK_SECRET", ""
)

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

MIZAN_URL = "https://askmizan.com/api/v1/screen/{}"

DEFAULT_VALIDITY_DAYS = 6
MAX_VALIDITY_DAYS = 10

MAX_ALERTS = 10
SHARIA_CACHE_HOURS = 24

WATCH_SCAN_HOUR = 16
WATCH_SCAN_MINUTE = 15

NY = ZoneInfo("America/New_York")

scan_lock = threading.Lock()
database_lock = threading.RLock()
scheduler_started = False


# ==================================================
# DATABASE - NEON POSTGRESQL
# ==================================================

def get_database_url():

    value = os.getenv("DATABASE_URL", "").strip()

    value = value.strip('"').strip("'")

    logger.info(
        "DATABASE_URL environment check: %s",
        "FOUND" if value else "MISSING"
    )

    if not value:
        raise RuntimeError(
            "DATABASE_URL is missing. "
            "Check Render Environment Variables."
        )

    if value.startswith("postgres://"):
        value = value.replace(
            "postgres://",
            "postgresql://",
            1
        )

    return value


def db_connect():

    return psycopg.connect(
        get_database_url(),
        connect_timeout=20,
        sslmode="require"
    )


def normalize_record(record):

    record = dict(record)

    record.setdefault("id", str(uuid.uuid4()))

    record["symbol"] = str(
        record.get("symbol", "")
    ).upper()

    record.setdefault(
        "entry_price",
        record.get("entry", record.get("price", 0))
    )

    record.setdefault(
        "target_price",
        record.get("target", 0)
    )

    record.setdefault(
        "stop_price",
        record.get("stop", 0)
    )

    entry = float(record.get("entry_price") or 0)

    if entry > 0:

        if not record.get("target_price"):
            record["target_price"] = round(
                entry * 1.10, 2
            )

        if not record.get("stop_price"):
            record["stop_price"] = round(
                entry * 0.95, 2
            )

    record["entry"] = record["entry_price"]
    record["target"] = record["target_price"]
    record["stop"] = record["stop_price"]

    record.setdefault("price", entry)
    record.setdefault("current_price", entry)

    record.setdefault("target_pct", 10.0)
    record.setdefault("stop_pct", 5.0)

    record.setdefault("status", "ACTIVE")

    record.setdefault(
        "created_at",
        datetime.now(timezone.utc).isoformat()
    )

    record.setdefault(
        "updated_at",
        datetime.now(timezone.utc).isoformat()
    )

    record.setdefault("validity_days", 6)
    record.setdefault("valid_trading_days", 6)
    record.setdefault("max_validity_days", 10)

    record.setdefault("trading_days_elapsed", 0)
    record.setdefault("days_remaining", 6)

    record.setdefault("extended", False)
    record.setdefault("extension_count", 0)

    record.setdefault("profit_loss_pct", 0.0)
    record.setdefault("result", None)

    return record


def initialize_database():

    with database_lock:

        logger.info("Connecting to Neon PostgreSQL...")

        with db_connect() as conn:

            with conn.cursor() as cur:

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
                    CREATE INDEX IF NOT EXISTS
                    idx_recommendations_symbol
                    ON recommendations(symbol)
                """)

                cur.execute("""
                    CREATE INDEX IF NOT EXISTS
                    idx_recommendations_status
                    ON recommendations(status)
                """)

                cur.execute("""
                    SELECT COUNT(*)
                    FROM recommendations
                """)

                count = cur.fetchone()[0]

                if count == 0:

                    legacy_file = os.getenv(
                        "RECOMMENDATIONS_FILE",
                        "recommendations.json"
                    )

                    if os.path.exists(legacy_file):

                        try:

                            with open(
                                legacy_file,
                                "r",
                                encoding="utf-8"
                            ) as f:

                                old_records = json.load(f)

                            if isinstance(old_records, dict):
                                old_records = list(
                                    old_records.values()
                                )

                            for old in old_records:

                                if not isinstance(old, dict):
                                    continue

                                record = normalize_record(old)

                                cur.execute("""
                                    INSERT INTO recommendations
                                    (id, symbol, status, record_data)
                                    VALUES (%s, %s, %s, %s)
                                    ON CONFLICT (id) DO NOTHING
                                """, (
                                    record["id"],
                                    record["symbol"],
                                    record["status"],
                                    Jsonb(record)
                                ))

                            logger.info(
                                "Legacy recommendations migration completed."
                            )

                        except Exception:

                            logger.exception(
                                "Legacy migration failed."
                            )

        records = load_recommendations()

        logger.info(
            "Neon database initialized. Recommendations: %s",
            len(records)
        )

        return len(records)


def load_recommendations():

    with db_connect() as conn:

        with conn.cursor() as cur:

            cur.execute("""
                SELECT record_data
                FROM recommendations
                ORDER BY created_at DESC
            """)

            rows = cur.fetchall()

    records = []

    for row in rows:

        data = row[0]

        if isinstance(data, str):
            data = json.loads(data)

        if isinstance(data, dict):
            records.append(normalize_record(data))

    return records


def save_recommendation(record):

    record = normalize_record(record)

    with db_connect() as conn:

        with conn.cursor() as cur:

            cur.execute("""
                INSERT INTO recommendations
                (
                    id,
                    symbol,
                    status,
                    record_data,
                    updated_at
                )
                VALUES (%s, %s, %s, %s, NOW())

                ON CONFLICT (id)
                DO UPDATE SET
                    symbol = EXCLUDED.symbol,
                    status = EXCLUDED.status,
                    record_data = EXCLUDED.record_data,
                    updated_at = NOW()
            """, (
                record["id"],
                record["symbol"],
                record["status"],
                Jsonb(record)
            ))

    return record


def create_recommendation(data):

    data = dict(data)

    symbol = str(
        data.get("symbol", "")
    ).upper()

    signal = str(
        data.get("signal", "")
    ).upper()

    sharia = str(
        data.get("sharia", "UNKNOWN")
    ).upper()

    if not symbol:
        return None, "INVALID_SYMBOL"

    if signal != "STRONG BUY":
        return None, "SIGNAL_NOT_ELIGIBLE"

    if sharia != "HALAL":
        return None, "SHARIA_NOT_ELIGIBLE"

    price = float(data.get("price") or 0)

    if price <= 0:
        return None, "INVALID_PRICE"

    with database_lock:

        records = load_recommendations()

        for old in records:

            if (
                old["symbol"] == symbol
                and old["status"] == "ACTIVE"
            ):
                return old, "ALREADY_ACTIVE"

        now = datetime.now(timezone.utc).isoformat()

        record = {

            "id": str(uuid.uuid4()),

            "symbol": symbol,

            "signal": signal,

            "markets": data.get("markets", []),

            "sharia": sharia,

            "score": data.get("score", 0),

            "entry_price": price,

            "target_price": round(price * 1.10, 2),

            "stop_price": round(price * 0.95, 2),

            "entry": price,

            "target": round(price * 1.10, 2),

            "stop": round(price * 0.95, 2),

            "price": price,

            "current_price": price,

            "target_pct": 10.0,

            "stop_pct": 5.0,

            "status": "ACTIVE",

            "created_at": now,

            "updated_at": now,

            "validity_days": DEFAULT_VALIDITY_DAYS,

            "valid_trading_days": DEFAULT_VALIDITY_DAYS,

            "max_validity_days": MAX_VALIDITY_DAYS,

            "trading_days_elapsed": 0,

            "days_remaining": DEFAULT_VALIDITY_DAYS,

            "extended": False,

            "extension_count": 0,

            "profit_loss_pct": 0.0,

            "result": None
        }

        save_recommendation(record)

        logger.info(
            "Recommendation created: %s",
            symbol
        )

        return record, "CREATED"


def trading_days_between(start_value, end_value):

    try:

        start = pd.Timestamp(start_value).date()
        end = pd.Timestamp(end_value).date()

        if end <= start:
            return 0

        return max(
            0,
            len(
                pd.bdate_range(
                    start=start + timedelta(days=1),
                    end=end
                )
            )
        )

    except Exception:

        return 0


def extend_recommendation(symbol):

    symbol = str(symbol).upper()

    with database_lock:

        records = load_recommendations()

        record = next(
            (
                item for item in records
                if item["symbol"] == symbol
                and item["status"] == "ACTIVE"
            ),
            None
        )

        if not record:
            return False, "لا توجد توصية نشطة لهذا السهم."

        if record.get("extension_count", 0) >= 1:
            return False, "تم تمديد هذه التوصية مسبقاً."

        try:

            data = yf.download(
                symbol,
                period="3mo",
                interval="1d",
                auto_adjust=True,
                progress=False
            )

            data = normalize_data(data)

            if data is None or len(data) < 50:
                return False, "البيانات الفنية غير كافية."

            close = data["Close"]

            if isinstance(close, pd.DataFrame):
                close = close.iloc[:, 0]

            ema20 = close.ewm(
                span=20,
                adjust=False
            ).mean().iloc[-1]

            ema50 = close.ewm(
                span=50,
                adjust=False
            ).mean().iloc[-1]

            delta = close.diff()

            gain = delta.clip(lower=0).rolling(14).mean()

            loss = -delta.clip(upper=0).rolling(14).mean()

            rs = gain / loss.replace(0, float("nan"))

            rsi = 100 - (100 / (1 + rs))

            current_rsi = float(rsi.iloc[-1])

            current_price = float(close.iloc[-1])

            if not (
                current_price > ema20
                and ema20 > ema50
                and 45 <= current_rsi <= 70
            ):

                return False, (
                    "شروط التمديد الفنية غير مكتملة."
                )

            record["validity_days"] = MAX_VALIDITY_DAYS

            record["valid_trading_days"] = MAX_VALIDITY_DAYS

            record["days_remaining"] = max(
                0,
                MAX_VALIDITY_DAYS
                - int(record.get("trading_days_elapsed", 0))
            )

            record["extended"] = True

            record["extension_count"] = 1

            record["updated_at"] = (
                datetime.now(timezone.utc).isoformat()
            )

            save_recommendation(record)

            return True, (
                "تم تمديد التوصية إلى 10 جلسات تداول."
            )

        except Exception:

            logger.exception(
                "Recommendation extension failed: %s",
                symbol
            )

            return False, "تعذر إكمال التحليل الفني."


def update_recommendation_prices():

    with database_lock:

        records = load_recommendations()

        updated = 0

        for record in records:

            if record["status"] != "ACTIVE":
                continue

            symbol = record["symbol"]

            try:

                data = yf.download(
                    symbol,
                    period="1mo",
                    interval="1d",
                    auto_adjust=True,
                    progress=False
                )

                data = normalize_data(data)

                if data is None or data.empty:
                    continue

                latest = data.iloc[-1]

                high = float(latest["High"])
                low = float(latest["Low"])
                close = float(latest["Close"])

                if close <= 0:
                    continue

                entry = float(record["entry_price"])
                target = float(record["target_price"])
                stop = float(record["stop_price"])

                record["current_price"] = close
                record["price"] = close

                record["profit_loss_pct"] = round(
                    (close - entry) / entry * 100,
                    2
                )

                target_hit = high >= target
                stop_hit = low <= stop

                if target_hit and stop_hit:

                    record["status"] = "AMBIGUOUS"
                    record["result"] = "AMBIGUOUS"

                elif target_hit:

                    record["status"] = "TARGET_HIT"
                    record["result"] = "WIN"

                elif stop_hit:

                    record["status"] = "STOP_HIT"
                    record["result"] = "LOSS"

                elapsed = trading_days_between(
                    record["created_at"],
                    datetime.now(timezone.utc).date().isoformat()
                )

                record["trading_days_elapsed"] = elapsed

                validity = int(
                    record.get("valid_trading_days", 6)
                )

                record["days_remaining"] = max(
                    0,
                    validity - elapsed
                )

                if (
                    record["status"] == "ACTIVE"
                    and elapsed >= validity
                ):

                    record["status"] = "EXPIRED"
                    record["result"] = "EXPIRED"

                record["updated_at"] = (
                    datetime.now(timezone.utc).isoformat()
                )

                save_recommendation(record)

                updated += 1

            except Exception:

                logger.exception(
                    "Price update failed for %s",
                    symbol
                )

        logger.info(
            "Recommendation updates completed: %s",
            updated
        )

        return updated


def success_rate(records):

    wins = sum(
        1 for r in records
        if r["status"] == "TARGET_HIT"
    )

    losses = sum(
        1 for r in records
        if r["status"] == "STOP_HIT"
    )

    decided = wins + losses

    if not decided:
        return 0.0

    return round(wins / decided * 100, 2)


def get_recommendation_summary():

    records = load_recommendations()

    active = [
        r for r in records
        if r["status"] == "ACTIVE"
    ]

    weekly = [
        r for r in records
        if trading_days_between(
            r["created_at"],
            datetime.now(timezone.utc).isoformat()
        ) <= 5
    ]

    monthly = [
        r for r in records
        if trading_days_between(
            r["created_at"],
            datetime.now(timezone.utc).isoformat()
        ) <= 22
    ]

    return {

        "total": len(records),

        "active": len(active),

        "target_hit": sum(
            1 for r in records
            if r["status"] == "TARGET_HIT"
        ),

        "stop_hit": sum(
            1 for r in records
            if r["status"] == "STOP_HIT"
        ),

        "expired": sum(
            1 for r in records
            if r["status"] == "EXPIRED"
        ),

        "ambiguous": sum(
            1 for r in records
            if r["status"] == "AMBIGUOUS"
        ),

        "success_rate": success_rate(records),

        "weekly": {
            "total": len(weekly),
            "success_rate": success_rate(weekly),
            "target_hit": sum(
                1 for r in weekly
                if r["status"] == "TARGET_HIT"
            ),
            "stop_hit": sum(
                1 for r in weekly
                if r["status"] == "STOP_HIT"
            )
        },

        "monthly": {
            "total": len(monthly),
            "success_rate": success_rate(monthly),
            "target_hit": sum(
                1 for r in monthly
                if r["status"] == "TARGET_HIT"
            ),
            "stop_hit": sum(
                1 for r in monthly
                if r["status"] == "STOP_HIT"
            )
        }
    }


# ==================================================
# JSON STORAGE
# ==================================================

CHAT_FILE = "chats.json"
POSITIONS_FILE = "positions.json"
SHARIA_CACHE_FILE = "sharia_cache.json"
WATCHLIST_FILE = "watchlist.json"
WATCH_STATE_FILE = "watch_alert_state.json"
WATCH_SCHEDULE_FILE = "watch_schedule.json"
LANGUAGE_FILE = "user_languages.json"
PENDING_ANALYSIS_FILE = "pending_analysis.json"


def load_json(filename, default):

    try:

        with open(filename, "r", encoding="utf-8") as f:
            return json.load(f)

    except (OSError, json.JSONDecodeError):

        return default


def save_json(filename, data):

    temp = filename + ".tmp"

    try:

        with open(temp, "w", encoding="utf-8") as f:

            json.dump(
                data,
                f,
                ensure_ascii=False,
                indent=4
            )

            f.flush()
            os.fsync(f.fileno())

        os.replace(temp, filename)

    except Exception:

        logger.exception(
            "Could not save %s",
            filename
        )


chat_ids = load_json(CHAT_FILE, [])
positions = load_json(POSITIONS_FILE, {})
sharia_cache = load_json(SHARIA_CACHE_FILE, {})
watchlists = load_json(WATCHLIST_FILE, {})
watch_alert_state = load_json(WATCH_STATE_FILE, {})
watch_schedule = load_json(WATCH_SCHEDULE_FILE, {})
user_languages = load_json(LANGUAGE_FILE, {})
pending_analysis = load_json(PENDING_ANALYSIS_FILE, {})

latest_results = {}


# ==================================================
# TELEGRAM
# ==================================================

def telegram_request(method, payload):

    if not TELEGRAM_TOKEN:
        logger.error("Missing TELEGRAM_BOT_TOKEN")
        return None

    try:

        response = requests.post(
            f"{TELEGRAM_API}/{method}",
            json=payload,
            timeout=25
        )

        response.raise_for_status()

        result = response.json()

        if not result.get("ok"):
            logger.error(
                "Telegram API error: %s",
                result
            )

        return result

    except Exception:

        logger.exception(
            "Telegram request failed"
        )

        return None


def send_message(
    chat_id,
    message,
    reply_markup=None,
    parse_mode=None
):

    payload = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True
    }

    if reply_markup:
        payload["reply_markup"] = reply_markup

    if parse_mode:
        payload["parse_mode"] = parse_mode

    return telegram_request(
        "sendMessage",
        payload
    )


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

    if value not in chat_ids:

        chat_ids.append(value)

        save_json(CHAT_FILE, chat_ids)


def broadcast(message):

    for chat_id in list(chat_ids):
        send_message(chat_id, message)


# ==================================================
# WATCHLIST
# ==================================================

def get_watchlist(chat_id):

    return watchlists.get(str(chat_id), [])


def add_to_watchlist(chat_id, symbol):

    key = str(chat_id)

    watchlists.setdefault(key, [])

    if symbol not in watchlists[key]:

        watchlists[key].append(symbol)

        save_json(WATCHLIST_FILE, watchlists)

        return True

    return False


def send_watchlist(chat_id):

    items = get_watchlist(chat_id)

    if not items:

        send_message(
            chat_id,
            "⭐ قائمة المراقبة فارغة حالياً."
        )

        return

    send_message(
        chat_id,
        "⭐ قائمة الأسهم للمراقبة\n\n"
        + "\n".join("• " + s for s in items)
    )


# ==================================================
# SHARIA SCREENING
# ==================================================

def check_sharia(symbol):

    now = datetime.now(timezone.utc).timestamp()

    cached = sharia_cache.get(symbol)

    if cached:

        try:

            age = (
                now - float(cached["timestamp"])
            ) / 3600

            if (
                age < SHARIA_CACHE_HOURS
                and cached["status"] in (
                    "HALAL",
                    "HARAM"
                )
            ):

                return cached["status"]

        except Exception:
            pass

    try:

        response = requests.get(
            MIZAN_URL.format(symbol),
            headers={
                "User-Agent": "Mozilla/5.0"
            },
            timeout=20
        )

        response.raise_for_status()

        data = response.json()

        status = None

        for screen in data.get("screens", []):

            if (
                isinstance(screen, dict)
                and str(
                    screen.get("standard", "")
                ).upper() == "AAOIFI"
            ):

                if screen.get("compliant") is True:
                    status = "HALAL"

                elif screen.get("compliant") is False:
                    status = "HARAM"

                break

        if status is None:

            result = str(
                data.get("by_standard", {}).get(
                    "AAOIFI", ""
                )
            ).lower()

            if result in ("pass", "compliant"):
                status = "HALAL"

            elif result in ("fail", "non-compliant"):
                status = "HARAM"

        if status not in ("HALAL", "HARAM"):
            return "UNKNOWN"

        sharia_cache[symbol] = {
            "status": status,
            "timestamp": now
        }

        save_json(
            SHARIA_CACHE_FILE,
            sharia_cache
        )

        return status

    except Exception:

        logger.exception(
            "Mizan check failed for %s",
            symbol
        )

        return "UNKNOWN"


def sharia_label(status):

    return {
        "HALAL": "🟢 شرعي",
        "HARAM": "🔴 غير شرعي",
        "UNKNOWN": "🟡 غير محسوم"
    }.get(status, "🟡 غير محسوم")


# ==================================================
# MARKET CONSTITUENTS
# ==================================================

def get_nasdaq_symbols():

    url = (
        "https://api.nasdaq.com/api/quote/"
        "list-type/nasdaq100"
    )

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/"
    }

    try:

        response = requests.get(
            url,
            headers=headers,
            timeout=20
        )

        response.raise_for_status()

        data = response.json().get("data", {})

        rows = data.get("rows", [])

        if (
            not rows
            and isinstance(data.get("data"), dict)
        ):

            rows = data["data"].get("rows", [])

        symbols = sorted({
            r["symbol"].strip().replace(".", "-")
            for r in rows
            if r.get("symbol")
        })

        if len(symbols) >= 90:
            return symbols

    except Exception:

        logger.exception(
            "Nasdaq constituents request failed"
        )

    return [
        "AAPL", "MSFT", "NVDA", "AMZN", "META",
        "GOOGL", "GOOG", "AVGO", "TSLA", "COST",
        "NFLX", "AMD", "PEP", "ADBE", "CSCO",
        "TMUS", "LIN", "QCOM", "INTU", "TXN",
        "AMGN", "ISRG", "BKNG", "HON", "AMAT",
        "VRTX", "PANW", "ADP", "GILD", "SBUX"
    ]


def get_dow_symbols():

    try:

        tables = pd.read_html(
            "https://en.wikipedia.org/wiki/"
            "Dow_Jones_Industrial_Average",
            storage_options={
                "User-Agent": "Mozilla/5.0"
            }
        )

        for table in tables:

            col = next(
                (
                    c for c in table.columns
                    if str(c).strip().lower()
                    in ("symbol", "ticker")
                ),
                None
            )

            if col is not None:

                symbols = sorted({
                    str(v).strip().replace(".", "-")
                    for v in table[col].dropna()
                    if str(v).strip().lower()
                    not in ("symbol", "ticker")
                })

                if 25 <= len(symbols) <= 35:
                    return symbols

    except Exception:

        logger.exception(
            "Dow constituents request failed"
        )

    return [
        "AAPL", "AMGN", "AMZN", "AXP", "BA",
        "CAT", "CRM", "CSCO", "CVX", "DIS",
        "GS", "HD", "HON", "IBM", "JNJ",
        "JPM", "KO", "MCD", "MMM", "MRK",
        "MSFT", "NKE", "NVDA", "PG", "SHW",
        "TRV", "UNH", "V", "VZ", "WMT"
    ]


def get_market_universe():

    universe = {}

    for symbol in get_nasdaq_symbols():

        universe.setdefault(
            symbol, []
        ).append("NASDAQ-100")

    for symbol in get_dow_symbols():

        universe.setdefault(
            symbol, []
        ).append("DOW JONES")

    return universe


def market_label(item):

    return (
        " + ".join(item.get("markets", []))
        or "WATCHLIST"
    )


# ==================================================
# TECHNICAL ANALYSIS
# ==================================================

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

    rs = avg_gain / avg_loss.replace(
        0, float("nan")
    )

    return (
        100 - 100 / (1 + rs)
    ).fillna(100)


def normalize_data(df):

    if df is None or df.empty:
        return None

    if isinstance(df.columns, pd.MultiIndex):

        df.columns = [
            col[0] if isinstance(col, tuple) else col
            for col in df.columns
        ]

    required = [
        "Close", "High", "Low", "Volume"
    ]

    if not all(c in df.columns for c in required):
        return None

    return df.dropna(
        subset=["Close", "High"]
    )


def get_completed_data(df):

    if df is None or df.empty:
        return None

    try:

        now = datetime.now(NY)

        market_open = (
            (now.hour, now.minute) >= (9, 30)
            and (now.hour, now.minute) < (16, 0)
        )

        if now.weekday() < 5 and market_open:

            last_date = pd.Timestamp(df.index[-1])

            if last_date.tzinfo is not None:

                last_date = last_date.tz_convert(NY)

            if (
                last_date.date() == now.date()
                and len(df) > 60
            ):

                return df.iloc[:-1]

    except Exception:

        logger.exception(
            "Completed-candle check failed"
        )

    return df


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

    try:

        df = yf.download(
            symbol,
            period="6mo",
            interval="1d",
            auto_adjust=True,
            progress=False,
            threads=False
        )

        df = normalize_data(df)

        if df is None or len(df) < 60:
            return None

        df = get_completed_data(df)

        if df is None or len(df) < 60:
            return None

        close = df["Close"].astype(float)
        high = df["High"].astype(float)
        low = df["Low"].astype(float)
        volume = df["Volume"].astype(float)

        ema20 = close.ewm(
            span=20,
            adjust=False
        ).mean()

        ema50 = close.ewm(
            span=50,
            adjust=False
        ).mean()

        rsi = calculate_rsi(close)

        macd = (
            close.ewm(span=12, adjust=False).mean()
            - close.ewm(span=26, adjust=False).mean()
        )

        signal_line = macd.ewm(
            span=9,
            adjust=False
        ).mean()

        price = float(close.iloc[-1])

        e20 = float(ema20.iloc[-1])
        e50 = float(ema50.iloc[-1])

        current_rsi = float(rsi.iloc[-1])

        current_macd = float(macd.iloc[-1])
        current_signal = float(signal_line.iloc[-1])

        average_volume = float(
            volume.iloc[-21:-1].mean()
        )

        volume_ratio = (
            float(volume.iloc[-1]) / average_volume
            if average_volume > 0 else 0.0
        )

        resistance = float(
            high.iloc[-21:-1].max()
        )

        support = float(
            low.iloc[-21:-1].min()
        )

        if min(price, resistance, support) <= 0:
            return None

        trend_up = price > e20 and e20 > e50

        trend_mixed_up = (
            price > e20 and price > e50
        )

        macd_bullish = (
            current_macd > current_signal
        )

        distance_to_resistance = (
            resistance - price
        ) / price

        distance_from_ema20 = (
            (price - e20) / e20 if e20 else 0
        )

        details = {

            "trend": (
                25 if trend_up
                else 15 if trend_mixed_up
                else 0
            ),

            "macd": 20 if macd_bullish else 0,

            "rsi": (
                15 if 50 <= current_rsi <= 68
                else 8 if (
                    45 <= current_rsi < 50
                    or 68 < current_rsi <= 70
                )
                else 4 if 40 <= current_rsi < 45
                else 0
            ),

            "volume": (
                15 if volume_ratio >= 1.20
                else 10 if volume_ratio >= 0.80
                else 5 if volume_ratio >= 0.50
                else 0
            ),

            "location": (
                15 if (
                    price > resistance
                    or (
                        distance_to_resistance >= 0.03
                        and distance_from_ema20 <= 0.08
                    )
                )
                else 8 if (
                    distance_to_resistance >= 0.015
                    and distance_from_ema20 <= 0.12
                )
                else 0
            ),

            "breakout": (
                10 if (
                    price > resistance
                    and volume_ratio >= 1.20
                )
                else 5 if price > resistance
                else 0
            )
        }

        score = int(sum(details.values()))

        rsi_info = classify_rsi(current_rsi)

        near_resistance = (
            price <= resistance
            and distance_to_resistance < 0.015
        )

        extended = distance_from_ema20 > 0.12

        entry_allowed = (
            score >= 75
            and trend_up
            and macd_bullish
            and 50 <= current_rsi <= 68
            and volume_ratio >= 0.80
            and not near_resistance
            and not extended
        )

        signal = (
            "STRONG BUY"
            if entry_allowed
            else (
                "MEDIUM"
                if (
                    trend_up
                    or trend_mixed_up
                    or macd_bullish
                ) and score >= 50
                else "NO SIGNAL"
            )
        )

        return {

            "symbol": symbol,

            "price": price,

            "score": score,

            "signal": signal,

            "rsi": current_rsi,

            "rsi_status": rsi_info["status"],

            "rsi_label": rsi_info["label"],

            "entry_allowed": entry_allowed,

            "ema20": e20,

            "ema50": e50,

            "macd": current_macd,

            "macd_signal": current_signal,

            "volume_ratio": volume_ratio,

            "resistance": resistance,

            "support": support,

            "details": details,

            "distance_to_resistance": distance_to_resistance,

            "distance_from_ema20": distance_from_ema20,

            "trend_up": trend_up,

            "trend_down": price < e20 and e20 < e50,

            "macd_bullish": macd_bullish,

            "near_resistance": near_resistance,

            "extended": extended
        }

    except Exception:

        logger.exception(
            "Analysis failed for %s",
            symbol
        )

        return None


# ==================================================
# RECOMMENDATION DISPLAY
# ==================================================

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
                    "url": (
                        "https://www.tradingview.com/"
                        f"symbols/{symbol}/"
                    )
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
    price = item["price"]

    title = (
        "🟢 STRONG BUY"
        if item["signal"] == "STRONG BUY"
        else "🟡 MEDIUM - للمراقبة"
    )

    decision = (
        "اكتملت جميع شروط الدخول"
        if item["entry_allowed"]
        else "انتظار - شروط الدخول غير مكتملة"
    )

    message = (

        f"<b>{title}</b>\n"

        f"<b>{html.escape(symbol)}</b> | "
        f"{html.escape(market_label(item))}\n"

        "━━━━━━━━━━━━━━\n"

        f"💵 السعر: ${price:.2f}\n"

        f"🎯 الهدف النظري: ${price * 1.10:.2f}\n"

        f"🛑 وقف الخسارة النظري: ${price * 0.95:.2f}\n"

        "━━━━━━━━━━━━━━\n"

        f"📊 التقييم: {item['score']}/100\n"

        f"📈 RSI: {item['rsi']:.1f}\n"

        f"📦 الحجم: {item['volume_ratio']:.2f}x\n"

        f"🕌 AAOIFI: "
        f"{sharia_label(item.get('sharia', 'UNKNOWN'))}\n"

        f"📌 {html.escape(item['rsi_label'])}\n"

        f"🔎 {decision}\n\n"

        "<i>الهدف والوقف مستويات نظرية وليسا ضماناً للنتيجة. "
        "لا يتم إرسال أوامر تداول فعلية.</i>"
    )

    send_message(
        chat_id,
        message,
        recommendation_keyboard(symbol),
        "HTML"
    )


# ==================================================
# VIRTUAL POSITIONS
# ==================================================

def check_open_positions(analysis_results):

    messages = []

    for symbol in list(positions):

        result = analysis_results.get(symbol)

        if not result:
            continue

        pos = positions[symbol]

        entry = float(pos["entry"])
        target = float(pos["target"])
        stop = float(pos["stop"])

        price = result["price"]

        reason = None

        if price >= target:
            reason = "Target reached"

        elif price <= stop:
            reason = "Stop loss reached"

        elif price < result["ema20"]:
            reason = "Price below EMA20"

        elif result["macd"] < result["macd_signal"]:
            reason = "MACD bearish"

        elif result["rsi"] < 40:
            reason = "RSI below 40"

        if reason:

            pnl = (price - entry) / entry * 100

            messages.append(

                f"🔴 SELL ALERT: {symbol}\n"

                f"الدخول: ${entry:.2f}\n"

                f"الخروج النظري: ${price:.2f}\n"

                f"النتيجة: {pnl:+.2f}%\n"

                f"السبب: {reason}\n"

                "تنبيه افتراضي فقط؛ لم يتم إرسال أمر بيع."
            )

            del positions[symbol]

    save_json(
        POSITIONS_FILE,
        positions
    )

    return messages


# ==================================================
# MARKET SCAN
# ==================================================

def scan_market():

    global latest_results

    if not scan_lock.acquire(blocking=False):

        return "⏳ يوجد فحص آخر قيد التنفيذ.", []

    try:

        universe = get_market_universe()

        results = []
        analysis_results = {}

        failed = 0

        for symbol, markets in universe.items():

            result = analyze_stock(symbol)

            if result is None:

                failed += 1
                continue

            result["markets"] = markets

            results.append(result)

            analysis_results[symbol] = result

        latest_results = analysis_results.copy()

        for msg in check_open_positions(
            analysis_results
        ):

            broadcast(msg)

        strong = [
            x for x in results
            if x["signal"] == "STRONG BUY"
        ]

        medium = [
            x for x in results
            if x["signal"] == "MEDIUM"
        ]

        candidates = strong + medium

        for item in candidates:

            item["sharia"] = check_sharia(
                item["symbol"]
            )

        halal_strong = [
            x for x in strong
            if x["sharia"] == "HALAL"
        ]

        halal_medium = [
            x for x in medium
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

        entry_ready = [
            x for x in halal_strong
            if x["entry_allowed"]
        ]

        for item in entry_ready:

            record, state = create_recommendation({

                "symbol": item["symbol"],

                "price": item["price"],

                "signal": "STRONG BUY",

                "markets": item.get("markets", []),

                "sharia": item.get("sharia", "UNKNOWN"),

                "score": item.get("score", 0)
            })

            logger.info(
                "Recommendation %s: %s",
                item["symbol"],
                state
            )

        for item in entry_ready:

            symbol = item["symbol"]

            if symbol not in positions:

                price = item["price"]

                positions[symbol] = {

                    "entry": round(price, 2),

                    "target": round(price * 1.10, 2),

                    "stop": round(price * 0.95, 2),

                    "markets": item["markets"],

                    "opened_at": datetime.now(
                        timezone.utc
                    ).isoformat()
                }

        save_json(
            POSITIONS_FILE,
            positions
        )

        waiting = [
            x for x in halal_strong + halal_medium
            if not x["entry_allowed"]
        ]

        caution = [
            x for x in halal_strong + halal_medium
            if x["rsi_status"] == "CAUTION"
        ]

        report = (

            "📊 Nasdaq-100 + Dow Jones Swing Scanner V9\n\n"

            "📚 Index Coverage\n"

            f"🔵 Nasdaq-100: "
            f"{sum('NASDAQ-100' in v for v in universe.values())}\n"

            f"🟣 Dow Jones: "
            f"{sum('DOW JONES' in v for v in universe.values())}\n"

            f"🔍 Unique symbols analyzed: {len(results)}\n"

            f"⚠️ Failed downloads: {failed}\n\n"

            "📊 Technical Signals (AAOIFI eligible)\n"

            f"🟢 Strong BUY: {len(halal_strong)}\n"

            f"🟡 Medium: {len(halal_medium)}\n\n"

            "🎯 Entry Conditions\n"

            f"🟢 Entry Ready: {len(entry_ready)}\n"

            f"🟡 RSI Caution: {len(caution)}\n"

            f"🟠 Waiting: {len(waiting)}\n\n"

            "🕌 AAOIFI Screening\n"

            f"🟢 Eligible: "
            f"{len(halal_strong) + len(halal_medium)}\n"

            f"🔴 Excluded: {len(haram)}\n"

            f"🟡 Unknown: {len(unknown)}\n"

            f"📂 Open virtual positions: {len(positions)}\n\n"

            "ℹ️ التوصيات والصفقات الافتراضية "
            "لا تنفذ تداولاً حقيقياً."
        )

        all_eligible = sorted(
            halal_strong + halal_medium,
            key=lambda x: (
                x["score"],
                x["entry_allowed"]
            ),
            reverse=True
        )

        return report, all_eligible[:MAX_ALERTS]

    except Exception as error:

        logger.exception(
            "Market scan failed"
        )

        return (
            f"❌ حدث خطأ أثناء الفحص: {str(error)[:250]}",
            []
        )

    finally:

        scan_lock.release()


def send_scan_results(report, recommendations):

    for chat_id in list(chat_ids):

        send_message(
            chat_id,
            report
        )

        for item in recommendations:

            send_recommendation_card(
                chat_id,
                item
            )


def run_scan_and_send():

    report, recs = scan_market()

    send_scan_results(
        report,
        recs
    )


# ==================================================
# STOCK DETAILS
# ==================================================

def send_stock_details(chat_id, symbol):

    result = (
        latest_results.get(symbol)
        or analyze_stock(symbol)
    )

    if not result:

        send_message(
            chat_id,
            f"تعذر جلب بيانات {symbol} حالياً."
        )

        return

    sharia = check_sharia(symbol)

    message = (

        f"📊 <b>تفاصيل {html.escape(symbol)}</b>\n"

        "━━━━━━━━━━━━━━\n"

        f"💵 السعر: ${result['price']:.2f}\n"

        f"📊 التقييم: {result['score']}/100\n"

        f"📈 RSI: {result['rsi']:.1f}\n"

        f"📉 EMA20: ${result['ema20']:.2f}\n"

        f"📉 EMA50: ${result['ema50']:.2f}\n"

        f"📈 MACD: {result['macd']:.4f}\n"

        f"📦 Volume: {result['volume_ratio']:.2f}x\n"

        f"🟢 الدعم: ${result['support']:.2f}\n"

        f"🔴 المقاومة: ${result['resistance']:.2f}\n"

        f"🕌 AAOIFI: {sharia_label(sharia)}\n"

        f"{html.escape(result['rsi_label'])}\n"

        "🔎 قرار الدخول: "

        + (
            "مكتملة الشروط"
            if result["entry_allowed"]
            else "غير مكتملة الشروط"
        )
    )

    send_message(
        chat_id,
        message,
        parse_mode="HTML"
    )


# ==================================================
# WATCHLIST ALERTS
# ==================================================

def check_watchlist_alerts():

    if not scan_lock.acquire(blocking=False):
        return False

    try:

        symbols = sorted({
            s.upper()
            for values in watchlists.values()
            for s in values
        })

        for symbol in symbols:

            result = analyze_stock(symbol)

            if not result:
                continue

            result["markets"] = []

            result["sharia"] = check_sharia(symbol)

            eligible = (
                result["sharia"] == "HALAL"
                and result["signal"] in (
                    "STRONG BUY",
                    "MEDIUM"
                )
                and result["entry_allowed"]
            )

            for chat_id, items in list(watchlists.items()):

                if symbol not in items:
                    continue

                key = f"{chat_id}:{symbol}"

                previous = watch_alert_state.get(
                    key, {}
                )

                if (
                    eligible
                    and not previous.get(
                        "entry_allowed", False
                    )
                ):

                    send_recommendation_card(
                        chat_id,
                        result
                    )

                watch_alert_state[key] = {

                    "entry_allowed": bool(eligible),

                    "last_checked": datetime.now(
                        timezone.utc
                    ).isoformat(),

                    "sharia": result["sharia"]
                }

        save_json(
            WATCH_STATE_FILE,
            watch_alert_state
        )

        return True

    except Exception:

        logger.exception(
            "Watchlist scan failed"
        )

        return False

    finally:

        scan_lock.release()


# ==================================================
# RECOMMENDATION HISTORY
# ==================================================

def handle_recommendations(chat_id):

    records = load_recommendations()

    if not records:

        send_message(
            chat_id,
            "📂 لا توجد توصيات مسجلة حتى الآن."
        )

        return

    ordered = sorted(
        records,
        key=lambda r: r.get("created_at", ""),
        reverse=True
    )

    lines = [
        "📋 سجل التوصيات السابقة",
        "━━━━━━━━━━━━━━"
    ]

    for r in ordered[:15]:

        entry = float(r.get("entry_price", 0) or 0)
        current = float(r.get("current_price", entry) or entry)
        target = float(r.get("target_price", 0) or 0)
        stop = float(r.get("stop_price", 0) or 0)

        lines.extend([

            f"\n📌 {r.get('symbol', '-')}",

            f"الحالة: {r.get('status', '-')}",

            f"الدخول: ${entry:.2f}",

            f"السعر الحالي: ${current:.2f}",

            f"الهدف: ${target:.2f}",

            f"الوقف: ${stop:.2f}",

            f"النتيجة: {float(r.get('profit_loss_pct', 0)):+.2f}%",

            (
                f"مدة التوصية: "
                f"{int(r.get('trading_days_elapsed', 0))}/"
                f"{int(r.get('valid_trading_days', 6))} جلسات"
            ),

            (
                f"المتبقي: "
                f"{int(r.get('days_remaining', 0))} جلسات تداول"
            ),

            f"آخر تحديث: {r.get('updated_at', '-')}",

            "──────────────"
        ])

    send_message(
        chat_id,
        "\n".join(lines)
    )


def handle_performance(chat_id):

    s = get_recommendation_summary()

    message = (

        "📊 إحصائيات أداء التوصيات\n"

        "━━━━━━━━━━━━━━\n"

        f"📂 الإجمالي: {s['total']}\n"

        f"🟢 النشطة: {s['active']}\n"

        f"🎯 حققت الهدف: {s['target_hit']}\n"

        f"🛑 وقف الخسارة: {s['stop_hit']}\n"

        f"⏳ المنتهية: {s['expired']}\n"

        f"⚠️ الملتبسة: {s['ambiguous']}\n"

        f"🏆 نسبة النجاح: {s['success_rate']:.2f}%\n\n"

        "الحالات الملتبسة والمنتهية لا تدخل في حساب "
        "نسبة النجاح."
    )

    w = s["weekly"]

    message += (

        "\n\n📅 آخر 5 جلسات تداول\n"

        f"إجمالي: {w['total']}\n"

        f"🎯 هدف: {w['target_hit']}\n"

        f"🛑 وقف: {w['stop_hit']}\n"

        f"🏆 نجاح: {w['success_rate']:.2f}%"
    )

    m = s["monthly"]

    message += (

        "\n\n🗓 آخر 22 جلسة تداول\n"

        f"إجمالي: {m['total']}\n"

        f"🎯 هدف: {m['target_hit']}\n"

        f"🛑 وقف: {m['stop_hit']}\n"

        f"🏆 نجاح: {m['success_rate']:.2f}%"
    )

    send_message(
        chat_id,
        message
    )


def handle_extend(chat_id, symbol):

    ok, message = extend_recommendation(symbol)

    send_message(
        chat_id,
        ("✅ " if ok else "⚠️ ") + message
    )


# ==================================================
# INDIVIDUAL STOCK ANALYSIS
# ==================================================

def send_individual_analysis(chat_id, symbol):

    symbol = (
        symbol.strip()
        .upper()
        .replace("$", "")
    )

    if (
        not symbol
        or len(symbol) > 10
        or not symbol.replace("-", "")
        .replace(".", "").isalnum()
    ):

        send_message(
            chat_id,
            "رمز السهم غير صحيح. أرسل رمزاً مثل AAPL."
        )

        return

    send_message(
        chat_id,
        f"⏳ جاري تحليل {symbol}..."
    )

    result = analyze_stock(symbol)

    if not result:

        send_message(
            chat_id,
            f"تعذر جلب بيانات {symbol}."
        )

        return

    sharia = check_sharia(symbol)

    price = result["price"]

    if (
        result["entry_allowed"]
        and sharia == "HALAL"
    ):

        decision = "🟢 شراء | BUY"

        levels = (

            f"الدخول: ${price:.2f}\n"

            f"الهدف النظري: ${price * 1.10:.2f} (+10%)\n"

            f"وقف الخسارة النظري: ${price * 0.95:.2f} (-5%)"
        )

    elif (
        result["trend_down"]
        and result["macd"] < result["macd_signal"]
        and result["rsi"] < 45
    ):

        decision = "🔴 بيع / تجنب | SELL / AVOID"

        levels = "⛔ لا توجد فرصة دخول حالياً."

    else:

        decision = "🟡 انتظار | WAIT"

        levels = (
            "⏳ انتظر اكتمال شروط الشراء "
            "أو تحقق الفلترة الشرعية."
        )

    message = (

        f"📊 <b>تحليل {html.escape(symbol)} — Swing V9</b>\n"

        "━━━━━━━━━━━━━━\n"

        f"💵 السعر: ${price:.2f}\n"

        f"📈 الاتجاه: "
        f"{'صاعد' if result['trend_up'] else ('هابط' if result['trend_down'] else 'عرضي / مختلط')}\n"

        f"📊 التقييم: {result['score']}/100\n"

        f"📉 RSI(14): {result['rsi']:.1f}\n"

        f"📈 MACD: {result['macd']:.4f} "
        f"| Signal: {result['macd_signal']:.4f}\n"

        f"📦 الحجم: {result['volume_ratio']:.2f}x من المتوسط\n"

        f"🟢 الدعم: ${result['support']:.2f}\n"

        f"🔴 المقاومة: ${result['resistance']:.2f}\n"

        "━━━━━━━━━━━━━━\n"

        f"🎯 القرار: <b>{decision}</b>\n"

        f"{levels}\n"

        f"🕌 الفلترة الشرعية AAOIFI: {sharia_label(sharia)}\n\n"

        "<i>تحليل فني وليس ضماناً للربح. "
        "لا يتم إرسال أوامر تداول فعلية.</i>"
    )

    send_message(
        chat_id,
        message,
        parse_mode="HTML"
    )


# ==================================================
# CALLBACKS
# ==================================================

def handle_callback(callback):

    callback_id = callback.get("id")

    data = callback.get("data", "")

    chat_id = (
        callback.get("message", {})
        .get("chat", {})
        .get("id")
    )

    if not callback_id or not chat_id:
        return

    if data in ("lang:ar", "lang:en"):

        user_languages[str(chat_id)] = (
            data.split(":")[1]
        )

        save_json(
            LANGUAGE_FILE,
            user_languages
        )

        answer_callback(
            callback_id,
            "تم تغيير اللغة"
        )

        show_main_menu(chat_id)

        return

    parts = data.split(":", 1)

    if len(parts) != 2:

        answer_callback(
            callback_id,
            "طلب غير معروف"
        )

        return

    action, symbol = parts

    symbol = symbol.upper()

    if action == "details":

        answer_callback(
            callback_id,
            "جاري جلب التفاصيل..."
        )

        send_stock_details(
            chat_id,
            symbol
        )

    elif action == "watch":

        added = add_to_watchlist(
            chat_id,
            symbol
        )

        answer_callback(
            callback_id,
            f"تمت إضافة {symbol}"
            if added
            else f"{symbol} موجود مسبقاً"
        )

    else:

        answer_callback(
            callback_id,
            "طلب غير معروف"
        )


# ==================================================
# MENU
# ==================================================

def language_of(chat_id):

    return user_languages.get(
        str(chat_id),
        "ar"
    )


def main_menu_keyboard(chat_id):

    if language_of(chat_id) == "en":

        rows = [

            [
                {"text": "🔎 Scan Market"},
                {"text": "📊 Analyze Stock"}
            ],

            [
                {"text": "⭐ Watchlist"},
                {"text": "📋 Recommendations"}
            ],

            [
                {"text": "📊 Performance"},
                {"text": "📈 Bot Status"}
            ],

            [
                {"text": "🌐 العربية"}
            ]
        ]

    else:

        rows = [

            [
                {"text": "🔎 فحص السوق"},
                {"text": "📊 تحليل سهم"}
            ],

            [
                {"text": "⭐ قائمة المراقبة"},
                {"text": "📋 سجل التوصيات"}
            ],

            [
                {"text": "📊 أداء التوصيات"},
                {"text": "📈 حالة البوت"}
            ],

            [
                {"text": "🌐 English"}
            ]
        ]

    return {

        "keyboard": rows,

        "resize_keyboard": True,

        "is_persistent": True
    }


def show_main_menu(chat_id):

    send_message(

        chat_id,

        "👋 أهلاً بك في US Stocks Scanner V9\n\n"

        "📊 الأسواق: Nasdaq-100 + Dow Jones\n"

        "📈 الاستراتيجية: Swing Trading\n"

        "🕌 الفلترة الشرعية: AAOIFI\n"

        "📋 سجل التوصيات وأداؤها متاحان من القائمة.\n"

        "⚠️ التداول الفعلي غير مفعّل.",

        reply_markup=main_menu_keyboard(chat_id)
    )


def handle_start(chat_id):

    register_chat(chat_id)

    if str(chat_id) not in user_languages:

        send_message(

            chat_id,

            "اختر اللغة / Choose your language",

            {

                "inline_keyboard": [[

                    {
                        "text": "🇸🇦 العربية",
                        "callback_data": "lang:ar"
                    },

                    {
                        "text": "🇬🇧 English",
                        "callback_data": "lang:en"
                    }

                ]]
            }
        )

    else:

        show_main_menu(chat_id)


def request_stock_analysis(chat_id):

    pending_analysis[str(chat_id)] = True

    save_json(
        PENDING_ANALYSIS_FILE,
        pending_analysis
    )

    send_message(
        chat_id,
        "أرسل رمز السهم الأمريكي، مثال: AAPL أو NVDA."
    )


def handle_status(chat_id):

    s = get_recommendation_summary()

    send_message(

        chat_id,

        "📊 US Stocks Scanner V9\n\n"

        f"👥 المشتركون: {len(chat_ids)}\n"

        f"📂 المراكز الافتراضية: {len(positions)}\n"

        f"⭐ قائمة المراقبة: {len(get_watchlist(chat_id))}\n"

        f"📋 التوصيات المسجلة: {s['total']}\n"

        f"🟢 التوصيات النشطة: {s['active']}\n"

        "🕌 AAOIFI: Mizan\n"

        "⚠️ لا يوجد تنفيذ تداول فعلي."
    )


def handle_scan(chat_id):

    register_chat(chat_id)

    if scan_lock.locked():

        send_message(
            chat_id,
            "⏳ الفحص قيد التنفيذ."
        )

        return

    send_message(

        chat_id,

        "🔎 بدأ فحص Nasdaq-100 وDow Jones. "
        "ستصلك النتائج بعد اكتمال التحليل."
    )

    threading.Thread(
        target=run_scan_and_send,
        daemon=True
    ).start()


# ==================================================
# TELEGRAM UPDATE HANDLER
# ==================================================

def handle_update(update):

    try:

        callback = update.get("callback_query")

        if callback:

            handle_callback(callback)

            return

        message = update.get("message")

        if not message:
            return

        chat_id = message["chat"]["id"]

        text = message.get("text", "").strip()

        if not text:
            return

        command = (
            text.split()[0]
            .split("@")[0]
            .lower()
        )

        if command == "/start":

            handle_start(chat_id)

            return

        if (
            command == "/scan"
            or text in (
                "🔎 فحص السوق",
                "🔎 Scan Market"
            )
        ):

            handle_scan(chat_id)

            return

        if (
            command == "/status"
            or text in (
                "📈 حالة البوت",
                "📈 Bot Status"
            )
        ):

            register_chat(chat_id)

            handle_status(chat_id)

            return

        if (
            command == "/watchlist"
            or text in (
                "⭐ قائمة المراقبة",
                "⭐ Watchlist"
            )
        ):

            register_chat(chat_id)

            send_watchlist(chat_id)

            return

        if (
            command == "/recommendations"
            or text in (
                "📋 سجل التوصيات",
                "📋 Recommendations"
            )
        ):

            register_chat(chat_id)

            handle_recommendations(chat_id)

            return

        if (
            command == "/performance"
            or text in (
                "📊 أداء التوصيات",
                "📊 Performance"
            )
        ):

            register_chat(chat_id)

            handle_performance(chat_id)

            return

        if command == "/extend":

            if len(text.split()) != 2:

                send_message(
                    chat_id,
                    "الاستخدام: /extend AAPL"
                )

            else:

                handle_extend(
                    chat_id,
                    text.split()[1]
                )

            return

        if text in (
            "📊 تحليل سهم",
            "📊 Analyze Stock"
        ):

            request_stock_analysis(chat_id)

            return

        if text in (
            "🌐 English",
            "🌐 العربية"
        ):

            send_message(

                chat_id,

                "اختر اللغة / Choose your language",

                {

                    "inline_keyboard": [[

                        {
                            "text": "🇸🇦 العربية",
                            "callback_data": "lang:ar"
                        },

                        {
                            "text": "🇬🇧 English",
                            "callback_data": "lang:en"
                        }

                    ]]
                }
            )

            return

        if pending_analysis.get(str(chat_id)):

            pending_analysis.pop(
                str(chat_id),
                None
            )

            save_json(
                PENDING_ANALYSIS_FILE,
                pending_analysis
            )

            send_individual_analysis(
                chat_id,
                text
            )

            return

        if command == "/help":

            show_main_menu(chat_id)

    except Exception:

        logger.exception(
            "Telegram update handling failed"
        )


# ==================================================
# SCHEDULER
# ==================================================

def scheduler_loop():

    logger.info("V9 scheduler started")

    while True:

        try:

            now = datetime.now(NY)

            today = now.strftime("%Y-%m-%d")

            due = (

                now.hour > WATCH_SCAN_HOUR

                or (

                    now.hour == WATCH_SCAN_HOUR

                    and now.minute >= WATCH_SCAN_MINUTE
                )
            )

            if (

                now.weekday() < 5

                and due

                and watch_schedule.get("last_run_date") != today
            ):

                if check_watchlist_alerts():

                    watch_schedule["last_run_date"] = today

                    save_json(
                        WATCH_SCHEDULE_FILE,
                        watch_schedule
                    )

                    try:

                        update_recommendation_prices()

                    except Exception:

                        logger.exception(
                            "Recommendation price update failed"
                        )

        except Exception:

            logger.exception(
                "Scheduler loop error"
            )

        time.sleep(60)


def start_scheduler():

    global scheduler_started

    if scheduler_started:
        return

    scheduler_started = True

    threading.Thread(
        target=scheduler_loop,
        daemon=True,
        name="V9Scheduler"
    ).start()


# ==================================================
# FLASK WEBHOOK
# ==================================================

@app.route("/", methods=["GET"])
def home():

    return "US Stocks Scanner V9 is running."


@app.route("/webhook", methods=["POST"])
def webhook():

    if TELEGRAM_WEBHOOK_SECRET:

        supplied = request.headers.get(
            "X-Telegram-Bot-Api-Secret-Token",
            ""
        )

        if supplied != TELEGRAM_WEBHOOK_SECRET:
            return "Forbidden", 403

    try:

        update = request.get_json(silent=True)

        if update:
            handle_update(update)

        return "OK", 200

    except Exception:

        logger.exception("Webhook error")

        return "ERROR", 500


# ==================================================
# WEBHOOK SETUP
# ==================================================

def setup_webhook():

    if not TELEGRAM_TOKEN or not RENDER_EXTERNAL_URL:

        logger.error(
            "Missing TELEGRAM_BOT_TOKEN or RENDER_EXTERNAL_URL"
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

            payload["secret_token"] = (
                TELEGRAM_WEBHOOK_SECRET
            )

        response = requests.post(

            f"{TELEGRAM_API}/setWebhook",

            json=payload,

            timeout=20
        )

        response.raise_for_status()

        logger.info(
            "Webhook configured successfully."
        )

    except Exception:

        logger.exception(
            "Webhook setup failed"
        )


# ==================================================
# STARTUP
# ==================================================

def startup():

    logger.info(
        "Starting US Stocks Scanner V9..."
    )

    if not TELEGRAM_TOKEN:

        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing"
        )

    if not RENDER_EXTERNAL_URL:

        raise RuntimeError(
            "RENDER_EXTERNAL_URL is missing"
        )

    # Database must be available before bot startup.

    try:

        count = initialize_database()

        logger.info(
            "Neon startup verification successful. "
            "Recommendations: %s",
            count
        )

    except Exception:

        logger.exception(
            "Neon database initialization failed. "
            "Bot startup aborted."
        )

        raise

    setup_webhook()

    start_scheduler()

    logger.info(
        "US Stocks Scanner V9 startup completed."
    )


startup()
