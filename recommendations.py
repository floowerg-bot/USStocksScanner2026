
"""
RECOMMENDATIONS V2.0

Persistent recommendation management using Neon PostgreSQL.

Rules:
- STRONG BUY only.
- AAOIFI eligible / halal only.
- Standard targets/stops: structural daily resistance/support with minimum 2R.
- Early-opportunity levels: prevalidated structural levels.
- Default validity: 6 US market sessions.
- One conditional extension up to 10 sessions.
- No broker connection. No orders submitted.
"""

import json
import logging
import math
import os
import threading
import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
from market_data import download_history
import psycopg
from psycopg.types.json import Jsonb


logger = logging.getLogger(__name__)

RECOMMENDATIONS_FILE = os.getenv(
    "RECOMMENDATIONS_FILE", "recommendations.json"
)

RECOMMENDATION_LOCK = threading.RLock()
DB_INIT_LOCK = threading.Lock()
DB_READY = False

NY = ZoneInfo("America/New_York")

# Yahoo Finance daily OHLC values can lag the official close. Keep a
# 15-minute finalization buffer before treating today's daily candle as final.
DAILY_BAR_FINALIZATION_TIME = time(16, 15)

DEFAULT_VALIDITY_DAYS = 6
MAX_VALIDITY_DAYS = 10

CLOSED_STATUSES = (
    "TARGET_HIT",
    "STOP_HIT",
    "EXPIRED",
    "AMBIGUOUS",
)


# ==========================================================
# TIME AND VALIDATION
# ==========================================================

def _now():
    return datetime.now(timezone.utc)


def _now_ny():
    return datetime.now(NY)


def _parse_dt(value):
    if not value:
        return None

    try:
        result = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)

        return result.astimezone(timezone.utc)

    except (TypeError, ValueError):
        return None


def _parse_market_date(value):
    try:
        stamp = pd.Timestamp(value)

        if stamp.tzinfo is not None:
            stamp = stamp.tz_convert(NY)

        return stamp.date()

    except Exception:
        return None


def _finite_positive(value):
    try:
        number = float(value)

        return (
            math.isfinite(number)
            and number > 0
        )

    except (TypeError, ValueError):
        return False


def _database_url():
    value = os.getenv("DATABASE_URL", "").strip()

    if not value:
        raise RuntimeError(
            "DATABASE_URL is missing. Neon database is required."
        )

    return value


def _connect():
    return psycopg.connect(
        _database_url(),
        connect_timeout=15,
    )


# ==========================================================
# US MARKET CALENDAR
# ==========================================================

def _observed_fixed_holiday(year, month, day):
    holiday = date(year, month, day)

    if holiday.weekday() == 5:
        return holiday - timedelta(days=1)

    if holiday.weekday() == 6:
        return holiday + timedelta(days=1)

    return holiday


def _nth_weekday(year, month, weekday, occurrence):
    first = date(year, month, 1)

    offset = (weekday - first.weekday()) % 7

    return first + timedelta(
        days=offset + (occurrence - 1) * 7
    )


def _last_weekday(year, month, weekday):
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)

    last_day = next_month - timedelta(days=1)

    offset = (last_day.weekday() - weekday) % 7

    return last_day - timedelta(days=offset)


def _easter_sunday(year):
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451

    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1

    return date(year, month, day)


def _market_holidays(year):
    holidays = {
        _observed_fixed_holiday(year, 1, 1),
        _nth_weekday(year, 1, 0, 3),
        _nth_weekday(year, 2, 0, 3),
        _easter_sunday(year) - timedelta(days=2),
        _last_weekday(year, 5, 0),
        _observed_fixed_holiday(year, 7, 4),
        _nth_weekday(year, 9, 0, 1),
        _nth_weekday(year, 11, 3, 4),
        _observed_fixed_holiday(year, 12, 25),
    }

    if year >= 2022:
        holidays.add(
            _observed_fixed_holiday(year, 6, 19)
        )

    return holidays


def _is_market_session(day):
    if isinstance(day, datetime):
        day = day.date()

    if day.weekday() >= 5:
        return False

    return day not in _market_holidays(day.year)


def _trading_day_distance(start, end):
    """
    Count market sessions strictly after start and through end.
    """

    start_date = pd.Timestamp(start).date()
    end_date = pd.Timestamp(end).date()

    if end_date <= start_date:
        return 0

    current = start_date + timedelta(days=1)
    count = 0

    while current <= end_date:

        if _is_market_session(current):
            count += 1

        current += timedelta(days=1)

    return count


def _expiry_date(created_at, validity_days):
    created = _parse_dt(created_at)

    if not created:
        created = _now()

    current = created.astimezone(NY).date()
    remaining = max(1, int(validity_days))

    while remaining:
        current += timedelta(days=1)

        if _is_market_session(current):
            remaining -= 1

    return current.isoformat()


def _record_id():
    return uuid.uuid4().hex[:16]


# ==========================================================
# LEGACY JSON
# ==========================================================

def _read_legacy_file():

    if not os.path.exists(RECOMMENDATIONS_FILE):
        return {}

    try:

        with open(
            RECOMMENDATIONS_FILE,
            "r",
            encoding="utf-8",
        ) as file:

            data = json.load(file)

        return data if isinstance(data, dict) else {}

    except Exception:

        logger.exception(
            "Could not read legacy recommendations file"
        )

        return {}


# ==========================================================
# DATABASE INITIALIZATION
# ==========================================================

def _ensure_database():
    global DB_READY

    if DB_READY:
        return

    with DB_INIT_LOCK:

        if DB_READY:
            return

        with _connect() as conn:

            with conn.cursor() as cur:

                cur.execute("""
                    CREATE TABLE IF NOT EXISTS recommendations (
                        id TEXT PRIMARY KEY,
                        symbol TEXT NOT NULL,
                        status TEXT NOT NULL,
                        record_data JSONB NOT NULL,
                        created_at TIMESTAMPTZ DEFAULT NOW()
                    )
                """)

                cur.execute("""
                    CREATE INDEX IF NOT EXISTS
                    recommendations_symbol_idx
                    ON recommendations(symbol)
                """)

                # Idempotent legacy migration.
                legacy = _read_legacy_file()

                for record_id, record in legacy.items():

                    if not isinstance(record, dict):
                        continue

                    symbol = str(
                        record.get("symbol", "")
                    ).upper().strip()

                    if not symbol:
                        continue

                    status = str(
                        record.get("status", "ACTIVE")
                    ).upper()

                    record = dict(record)
                    record.setdefault("id", str(record_id))

                    cur.execute("""
                        INSERT INTO recommendations
                            (id, symbol, status, record_data)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (id) DO NOTHING
                    """, (
                        str(record_id),
                        symbol,
                        status,
                        Jsonb(record),
                    ))

        DB_READY = True

        logger.info(
            "Neon database initialized successfully"
        )


def initialize_database():
    _ensure_database()

    with _connect() as conn:

        with conn.cursor() as cur:

            cur.execute(
                "SELECT COUNT(*) FROM recommendations"
            )

            count = cur.fetchone()[0]

    logger.info(
        "Neon database ready; recommendations=%s",
        count,
    )

    return count


# ==========================================================
# DATABASE READ / WRITE
# ==========================================================

def load_recommendations():

    _ensure_database()

    with _connect() as conn:

        with conn.cursor() as cur:

            cur.execute("""
                SELECT id, record_data, created_at
                FROM recommendations
                ORDER BY created_at DESC
            """)

            rows = cur.fetchall()

    result = {}

    for record_id, record, db_created_at in rows:

        if isinstance(record, str):

            try:
                record = json.loads(record)

            except json.JSONDecodeError:
                continue

        if not isinstance(record, dict):
            continue

        record = dict(record)

        record.setdefault("id", str(record_id))

        if not record.get("created_at") and db_created_at:
            record["created_at"] = db_created_at.isoformat()

        result[str(record_id)] = record

    return result


def save_recommendations(records):
    """
    Upsert records without deleting historical database records.
    """

    if not isinstance(records, dict):
        raise ValueError(
            "Recommendations must be a dictionary"
        )

    _ensure_database()

    with RECOMMENDATION_LOCK:

        with _connect() as conn:

            with conn.cursor() as cur:

                for record_id, record in records.items():

                    if not isinstance(record, dict):
                        continue

                    symbol = str(
                        record.get("symbol", "")
                    ).upper().strip()

                    if not symbol:
                        continue

                    status = str(
                        record.get("status", "ACTIVE")
                    ).upper()

                    cur.execute("""
                        INSERT INTO recommendations
                            (id, symbol, status, record_data)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (id)
                        DO UPDATE SET
                            symbol = EXCLUDED.symbol,
                            status = EXCLUDED.status,
                            record_data = EXCLUDED.record_data
                    """, (
                        str(record_id),
                        symbol,
                        status,
                        Jsonb(record),
                    ))


def _save_one(record_id, record):

    _ensure_database()

    if not isinstance(record, dict):
        raise ValueError(
            "Recommendation record must be a dictionary"
        )

    symbol = str(
        record.get("symbol", "")
    ).upper().strip()

    status = str(
        record.get("status", "ACTIVE")
    ).upper()

    if not symbol:
        raise ValueError(
            "Recommendation symbol is missing"
        )

    with _connect() as conn:

        with conn.cursor() as cur:

            cur.execute("""
                INSERT INTO recommendations
                    (id, symbol, status, record_data)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (id)
                DO UPDATE SET
                    symbol = EXCLUDED.symbol,
                    status = EXCLUDED.status,
                    record_data = EXCLUDED.record_data
            """, (
                str(record_id),
                symbol,
                status,
                Jsonb(record),
            ))


def _get_record_from_row(row):

    if not row:
        return None

    record = row[0]

    if isinstance(record, str):

        try:
            record = json.loads(record)

        except json.JSONDecodeError:
            return None

    return record if isinstance(record, dict) else None


# ==========================================================
# CREATE RECOMMENDATION
# ==========================================================

def create_recommendation(item):
    """
    Returns:
        (record, status)
    """

    if not isinstance(item, dict):
        return None, "INVALID_DATA"

    symbol = str(
        item.get("symbol", "")
    ).upper().strip()

    if not symbol:
        return None, "INVALID_SYMBOL"

    signal = str(
        item.get("signal", "")
    ).upper().strip()
    recommendation_type = str(
        item.get("recommendation_type", "EARLY" if signal == "EARLY OPPORTUNITY" else "STANDARD")
    ).upper().strip()

    sharia = str(
        item.get("sharia", "")
    ).upper().strip()

    is_early = signal == "EARLY OPPORTUNITY" and recommendation_type == "EARLY"
    if signal != "STRONG BUY" and not is_early:
        return None, "NOT_STRONG_BUY"

    halal_values = {
        "HALAL",
        "ELIGIBLE",
        "AAOIFI ELIGIBLE",
        "🟢 شرعي",
    }

    if sharia not in halal_values:
        return None, "NOT_HALAL"

    if not _finite_positive(item.get("price", 0)):
        return None, "INVALID_PRICE"

    entry_price = float(item["price"])

    created_at = _now().isoformat()
    record_id = _record_id()

    if is_early:
        if not _finite_positive(item.get("target_price")) or not _finite_positive(item.get("stop_price")):
            return None, "INVALID_EARLY_LEVELS"
        target_price = round(float(item["target_price"]), 4)
        stop_price = round(float(item["stop_price"]), 4)
        if not (target_price > entry_price > stop_price):
            return None, "INVALID_EARLY_LEVELS"
        modeled_reward = target_price - entry_price
        modeled_risk = entry_price - stop_price
        if modeled_risk <= 0 or modeled_reward / modeled_risk < 2.0:
            return None, "EARLY_RR_BELOW_2"
        target_pct = round((target_price - entry_price) / entry_price, 6)
        stop_pct = round((entry_price - stop_price) / entry_price, 6)
    else:
        if not _finite_positive(item.get("target_price")) or not _finite_positive(item.get("stop_price")):
            return None, "INVALID_STRUCTURAL_LEVELS"
        target_price = round(float(item["target_price"]), 4)
        stop_price = round(float(item["stop_price"]), 4)
        if not (target_price > entry_price > stop_price):
            return None, "INVALID_STRUCTURAL_LEVELS"
        modeled_reward = target_price - entry_price
        modeled_risk = entry_price - stop_price
        if modeled_reward / modeled_risk < 2.0:
            return None, "STRUCTURAL_RR_BELOW_2"
        target_pct = round((target_price - entry_price) / entry_price, 6)
        stop_pct = round((entry_price - stop_price) / entry_price, 6)
        recommendation_type = "STANDARD"

    record = {
        "id": record_id,
        "symbol": symbol,
        "signal": signal,
        "recommendation_type": recommendation_type,
        "markets": item.get("markets", []),
        "sharia": item.get("sharia"),
        "score": item.get("score"),
        "entry_price": entry_price,
        "price": entry_price,
        "current_price": entry_price,
        "target_price": target_price,
        "stop_price": stop_price,
        "target_pct": target_pct,
        "stop_pct": stop_pct,
        "status": "ACTIVE",
        "created_at": created_at,
        "updated_at": created_at,
        "validity_days": DEFAULT_VALIDITY_DAYS,
        "max_validity_days": MAX_VALIDITY_DAYS,
        "expires_at": _expiry_date(
            created_at,
            DEFAULT_VALIDITY_DAYS,
        ),
        "extended": False,
        "extension_count": 0,
        "days_remaining": DEFAULT_VALIDITY_DAYS,
        "last_checked_date": None,
        "result": None,
    }

    _ensure_database()

    # Prevent duplicate active recommendations across Render workers.
    with RECOMMENDATION_LOCK:

        with _connect() as conn:

            with conn.cursor() as cur:

                cur.execute(
                    """
                    SELECT pg_advisory_xact_lock(
                        hashtext('recommendations_active_symbol'),
                        hashtext(%s)
                    )
                    """,
                    (symbol,),
                )

                cur.execute("""
                    SELECT record_data
                    FROM recommendations
                    WHERE symbol = %s
                    AND status = 'ACTIVE'
                    ORDER BY created_at DESC
                    LIMIT 1
                """, (symbol,))

                existing = _get_record_from_row(
                    cur.fetchone()
                )

                if existing:
                    return existing, "ALREADY_ACTIVE"

                cur.execute("""
                    INSERT INTO recommendations
                        (id, symbol, status, record_data)
                    VALUES (%s, %s, %s, %s)
                """, (
                    record_id,
                    symbol,
                    "ACTIVE",
                    Jsonb(record),
                ))

    logger.info(
        "Recommendation created: %s",
        symbol,
    )

    return record, "CREATED"


# ==========================================================
# EXTENSION CONDITIONS
# ==========================================================

def _extension_conditions(symbol):
    """
    Extension requires:
    - Price > EMA20 > EMA50
    - RSI 50 to 68
    - MACD > signal
    - Volume >= 80% of 20-day average
    """

    try:

        ticker = yf.Ticker(symbol)

        df = ticker.history(
            period="3mo",
            interval="1d",
            auto_adjust=True,
        )

        if df is None or df.empty:
            return False, "لا توجد بيانات كافية للتحقق من السهم"

        df = df.dropna(subset=["Close"])

        if len(df) < 55:
            return False, "لا توجد بيانات كافية للتحقق من السهم"

        close = df["Close"].astype(float)

        ema20 = close.ewm(
            span=20,
            adjust=False,
        ).mean()

        ema50 = close.ewm(
            span=50,
            adjust=False,
        ).mean()

        delta = close.diff()

        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)

        avg_gain = gain.ewm(
            alpha=1 / 14,
            min_periods=14,
            adjust=False,
        ).mean()

        avg_loss = loss.ewm(
            alpha=1 / 14,
            min_periods=14,
            adjust=False,
        ).mean()

        rs = avg_gain / avg_loss.replace(
            0,
            float("nan"),
        )

        rsi = 100 - (100 / (1 + rs))

        macd_line = (
            close.ewm(span=12, adjust=False).mean()
            - close.ewm(span=26, adjust=False).mean()
        )

        macd_signal = macd_line.ewm(
            span=9,
            adjust=False,
        ).mean()

        latest_price = float(close.iloc[-1])
        latest_ema20 = float(ema20.iloc[-1])
        latest_ema50 = float(ema50.iloc[-1])
        latest_rsi = float(rsi.iloc[-1])
        latest_macd = float(macd_line.iloc[-1])
        latest_macd_signal = float(macd_signal.iloc[-1])

        volume_ok = True

        if "Volume" in df.columns:

            volumes = pd.to_numeric(
                df["Volume"],
                errors="coerce",
            ).dropna()

            if len(volumes) >= 20:

                average_volume = float(
                    volumes.tail(20).mean()
                )

                latest_volume = float(
                    volumes.iloc[-1]
                )

                if average_volume > 0:

                    volume_ok = (
                        latest_volume / average_volume >= 0.80
                    )

        conditions_ok = (
            all(
                math.isfinite(value)
                for value in (
                    latest_price,
                    latest_ema20,
                    latest_ema50,
                    latest_rsi,
                    latest_macd,
                    latest_macd_signal,
                )
            )
            and latest_price > latest_ema20 > latest_ema50
            and 50 <= latest_rsi <= 68
            and latest_macd > latest_macd_signal
            and volume_ok
        )

        if not conditions_ok:

            return False, (
                "شروط الاتجاه أو RSI أو MACD أو الحجم "
                "لم تعد مناسبة للتمديد"
            )

        return True, "الشروط الفنية ما زالت إيجابية"

    except Exception:

        logger.exception(
            "Extension check failed for %s",
            symbol,
        )

        return False, "تعذر التحقق من الشروط الفنية"


# ==========================================================
# EXTEND RECOMMENDATION
# ==========================================================

def extend_recommendation(symbol):
    """
    Manual extension once, up to 10 market sessions.

    Returns:
        (success, Arabic message)
    """

    symbol = str(symbol).upper().strip()

    if not symbol:
        return False, "رمز السهم غير صحيح"

    records = load_recommendations()

    selected_id = None
    selected_record = None

    for record_id, record in records.items():

        if (
            str(record.get("symbol", "")).upper() == symbol
            and str(record.get("status", "")).upper() == "ACTIVE"
        ):

            selected_id = record_id
            selected_record = record
            break

    if not selected_record:
        return False, "لا توجد توصية نشطة لهذا السهم"

    created = _parse_dt(
        selected_record.get("created_at")
    )

    if not created:
        return False, "تاريخ إنشاء التوصية غير متوفر"

    current_validity = int(
        selected_record.get(
            "validity_days",
            DEFAULT_VALIDITY_DAYS,
        )
    )

    now_ny = _now_ny()
    today_ny = now_ny.date()

    expiry_session_date = date.fromisoformat(
        _expiry_date(
            selected_record.get("created_at"),
            current_validity,
        )
    )

    expiry_completed = (
        today_ny > expiry_session_date
        or (
            today_ny == expiry_session_date
            and now_ny.time() >= DAILY_BAR_FINALIZATION_TIME
        )
    )

    if expiry_completed:
        return False, "انتهت صلاحية التوصية ولا يمكن تمديدها"

    elapsed = _trading_day_distance(
        created.astimezone(NY).date(),
        today_ny,
    )

    if current_validity >= MAX_VALIDITY_DAYS:
        return False, "وصلت التوصية إلى الحد الأقصى للصلاحية"

    if selected_record.get("extended"):
        return False, "تم تمديد هذه التوصية مسبقًا"

    allowed, message = _extension_conditions(symbol)

    if not allowed:
        return False, message

    new_validity = MAX_VALIDITY_DAYS

    selected_record["validity_days"] = new_validity
    selected_record["extended"] = True

    selected_record["extension_count"] = (
        int(selected_record.get("extension_count", 0)) + 1
    )

    selected_record["expires_at"] = _expiry_date(
        selected_record.get("created_at"),
        new_validity,
    )

    selected_record["days_remaining"] = max(
        0,
        new_validity - elapsed,
    )

    selected_record["updated_at"] = _now().isoformat()

    _save_one(
        selected_id,
        selected_record,
    )

    return True, (
        f"تم تمديد توصية {symbol} إلى "
        f"{new_validity} جلسات تداول"
    )


# ==========================================================
# MARKET DATA
# ==========================================================

def _get_market_data(symbol):
    """Use the shared cached/retrying Yahoo client for all Swing history."""
    df = download_history(
        symbol, period="3mo", interval="1d", auto_adjust=True
    )
    if df is None or df.empty:
        return None
    df = df.dropna(subset=["Close"])
    return df.sort_index() if not df.empty else None



def _update_record(record_id, record):

    record["updated_at"] = _now().isoformat()

    _save_one(
        record_id,
        record,
    )


# ==========================================================
# PROCESS DAILY BAR
# ==========================================================

def _close_recommendation(
    record,
    status,
    session_date,
    current_price,
    high,
    low,
):

    record["status"] = status
    record["result"] = status
    record["closed_at"] = _now().isoformat()
    record["result_date"] = session_date.isoformat()
    record["result_price"] = float(current_price)
    record["result_high"] = float(high)
    record["result_low"] = float(low)
    record["days_remaining"] = 0


def _process_session_bar(
    record,
    session_date,
    bar,
):

    close_price = float(bar["Close"])

    high = float(
        bar.get("High", close_price)
    )

    low = float(
        bar.get("Low", close_price)
    )

    entry = float(
        record.get(
            "entry_price",
            record.get("price", 0),
        )
    )

    target = float(
        record.get("target_price", 0)
    )

    stop = float(
        record.get("stop_price", 0)
    )

    values = (
        entry,
        target,
        stop,
        close_price,
        high,
        low,
    )

    if not all(
        math.isfinite(value) and value > 0
        for value in values
    ):
        return False

    target_hit = high >= target
    stop_hit = low <= stop

    if target_hit and stop_hit:

        _close_recommendation(
            record,
            "AMBIGUOUS",
            session_date,
            close_price,
            high,
            low,
        )

        return True

    if target_hit:

        _close_recommendation(
            record,
            "TARGET_HIT",
            session_date,
            close_price,
            high,
            low,
        )

        return True

    if stop_hit:

        _close_recommendation(
            record,
            "STOP_HIT",
            session_date,
            close_price,
            high,
            low,
        )

        return True

    return False


# ==========================================================
# UPDATE RECOMMENDATIONS
# ==========================================================

def update_recommendation_prices():
    """
    Update active recommendations.

    Processes unprocessed daily candles chronologically.
    Checks expiry even if market data cannot be downloaded.
    """

    records = load_recommendations()

    now_ny = _now_ny()
    today_ny = now_ny.date()
    # Daily OHLC bars may not be final at the exact exchange close.
    # Apply a short buffer so partial/stale High/Low values cannot trigger
    # a target, stop, or expiry prematurely.
    current_session_complete = (
        now_ny.time() >= DAILY_BAR_FINALIZATION_TIME
    )

    for record_id, record in records.items():

        if str(
            record.get("status", "")
        ).upper() != "ACTIVE":
            continue

        symbol = str(
            record.get("symbol", "")
        ).upper().strip()

        try:

            entry = record.get(
                "entry_price",
                record.get("price", 0),
            )

            target = record.get("target_price", 0)
            stop = record.get("stop_price", 0)

            if not all(
                _finite_positive(value)
                for value in (entry, target, stop)
            ):

                logger.warning(
                    "Invalid recommendation prices for %s",
                    symbol,
                )

                continue

            created = _parse_dt(
                record.get("created_at")
            )

            if not created:

                logger.warning(
                    "Missing created_at for %s",
                    symbol,
                )

                continue

            created_date = created.astimezone(NY).date()

            validity = int(
                record.get(
                    "validity_days",
                    DEFAULT_VALIDITY_DAYS,
                )
            )

            validity = max(
                1,
                min(validity, MAX_VALIDITY_DAYS),
            )

            last_checked = record.get(
                "last_checked_date"
            )

            last_checked_date = None

            if last_checked:

                try:

                    last_checked_date = date.fromisoformat(
                        str(last_checked)[:10]
                    )

                except ValueError:
                    last_checked_date = None

            start_after = max(
                created_date,
                last_checked_date or created_date,
            )

            df = None

            try:

                df = _get_market_data(symbol)

            except Exception:

                logger.exception(
                    "Market data request failed for %s",
                    symbol,
                )

            if df is not None and not df.empty:

                for index, bar in df.iterrows():

                    session_date = _parse_market_date(index)

                    if not session_date:
                        continue

                    if session_date <= start_after:
                        continue

                    if session_date > today_ny:
                        continue

                    # yfinance may expose today's still-forming daily candle.
                    # Ignore it until 16:00 New York time to avoid premature
                    # target/stop decisions from partial High/Low values.
                    if (
                        session_date == today_ny
                        and not current_session_complete
                    ):
                        continue

                    if not _is_market_session(session_date):
                        continue

                    closed = _process_session_bar(
                        record,
                        session_date,
                        bar,
                    )

                    record["last_checked_date"] = (
                        session_date.isoformat()
                    )

                    if closed:
                        break

                    record["current_price"] = float(
                        bar["Close"]
                    )

                    record["price"] = float(
                        bar["Close"]
                    )

            elapsed = _trading_day_distance(
                created_date,
                today_ny,
            )

            if str(
                record.get("status", "")
            ).upper() == "ACTIVE":

                record["days_remaining"] = max(
                    0,
                    validity - elapsed,
                )

                # On the sixth session before the close, the recommendation
                # is still active and that session is still in progress.
                if elapsed == validity and not current_session_complete:
                    record["days_remaining"] = 1

                # Expiry is effective only after the final required
                # trading session has completed. During that session, keep
                # the recommendation active until the regular close.
                expiry_session_date = date.fromisoformat(
                    _expiry_date(
                        record.get("created_at"),
                        validity,
                    )
                )

                # If the updater missed the expiry-day run (for example,
                # it next runs on a weekend), record the actual final
                # trading session rather than the later processing date.
                final_session_completed = (
                    today_ny > expiry_session_date
                    or (
                        today_ny == expiry_session_date
                        and current_session_complete
                    )
                )

                if final_session_completed:

                    record["status"] = "EXPIRED"
                    record["result"] = "EXPIRED"
                    record["closed_at"] = _now().isoformat()
                    record["result_date"] = expiry_session_date.isoformat()
                    record["days_remaining"] = 0

            _update_record(
                record_id,
                record,
            )

        except Exception:

            logger.exception(
                "Could not update recommendation for %s",
                symbol,
            )

    return load_recommendations()


# ==========================================================
# HISTORY AND STATISTICS
# ==========================================================

def filter_recommendation_view(records, view):
    """Return active recommendations or closed history without mutating records."""
    values = list(records.values()) if isinstance(records, dict) else list(records or [])
    if view == "active":
        allowed_statuses = {"ACTIVE"}
    elif view == "history":
        allowed_statuses = set(CLOSED_STATUSES)
    else:
        raise ValueError("view must be 'active' or 'history'")
    selected = [
        record for record in values
        if isinstance(record, dict)
        and str(record.get("status", "")).upper() in allowed_statuses
    ]
    return sorted(
        selected,
        key=lambda record: str(record.get("created_at", "")),
        reverse=True,
    )


def _completed_history(records):

    completed = []

    for record in records.values():

        status = str(
            record.get("status", "")
        ).upper()

        if status in CLOSED_STATUSES:
            completed.append(record)

    return completed


def _success_rate(records):

    target_hits = sum(
        1
        for record in records
        if str(
            record.get("status", "")
        ).upper() == "TARGET_HIT"
    )

    stop_hits = sum(
        1
        for record in records
        if str(
            record.get("status", "")
        ).upper() == "STOP_HIT"
    )

    decided = target_hits + stop_hits

    if decided == 0:
        return 0.0

    return round(
        (target_hits / decided) * 100,
        2,
    )


def _closed_within_days(record, days):

    closed = _parse_dt(
        record.get("closed_at")
    )

    if not closed:
        return False

    age = _now() - closed

    return (
        timedelta(0)
        <= age
        <= timedelta(days=days)
    )


def get_recommendation_summary():

    records = load_recommendations()

    all_records = list(records.values())

    completed = _completed_history(records)

    active = sum(
        1
        for record in all_records
        if str(
            record.get("status", "")
        ).upper() == "ACTIVE"
    )

    target_hit = sum(
        1
        for record in all_records
        if str(
            record.get("status", "")
        ).upper() == "TARGET_HIT"
    )

    stop_hit = sum(
        1
        for record in all_records
        if str(
            record.get("status", "")
        ).upper() == "STOP_HIT"
    )

    expired = sum(
        1
        for record in all_records
        if str(
            record.get("status", "")
        ).upper() == "EXPIRED"
    )

    ambiguous = sum(
        1
        for record in all_records
        if str(
            record.get("status", "")
        ).upper() == "AMBIGUOUS"
    )

    weekly = [
        record
        for record in completed
        if _closed_within_days(record, 7)
    ]

    monthly = [
        record
        for record in completed
        if _closed_within_days(record, 30)
    ]

    return {
        "total": len(all_records),
        "active": active,
        "target_hit": target_hit,
        "stop_hit": stop_hit,
        "expired": expired,
        "ambiguous": ambiguous,
        "success_rate": _success_rate(completed),
        "weekly": {
            "total": len(weekly),
            "success_rate": _success_rate(weekly),
        },
        "monthly": {
            "total": len(monthly),
            "success_rate": _success_rate(monthly),
        },
    }
