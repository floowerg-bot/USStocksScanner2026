import json
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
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

TARGET_PCT = 0.10
STOP_PCT = 0.05
DEFAULT_VALIDITY_DAYS = 6
MAX_VALIDITY_DAYS = 10

ACTIVE_STATUSES = ("ACTIVE",)


def _now():
    return datetime.now(timezone.utc)


def _now_ny():
    return datetime.now(NY)


def _iso(value):
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _parse_dt(value):
    if not value:
        return None

    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)
        return result.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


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


def _read_legacy_file():
    if not os.path.exists(RECOMMENDATIONS_FILE):
        return {}

    try:
        with open(RECOMMENDATIONS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        return data if isinstance(data, dict) else {}

    except Exception:
        logger.exception("Could not read legacy recommendations file")
        return {}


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

                cur.execute("""
                    SELECT COUNT(*)
                    FROM recommendations
                """)

                count = cur.fetchone()[0]

                if count == 0:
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
        logger.info("Neon database initialized successfully")


def initialize_database():
    """Initialize Neon and verify the recommendations table."""

    _ensure_database()

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM recommendations")
            count = cur.fetchone()[0]

    logger.info(
        "Neon database ready; recommendations=%s",
        count,
    )

    return count


def load_recommendations():
    _ensure_database()

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, record_data
                FROM recommendations
                ORDER BY created_at DESC
            """)

            rows = cur.fetchall()

    result = {}

    for record_id, record in rows:
        if isinstance(record, str):
            try:
                record = json.loads(record)
            except json.JSONDecodeError:
                continue

        if isinstance(record, dict):
            result[str(record_id)] = record

    return result


def save_recommendations(records):
    """Save a complete recommendations dictionary to Neon."""

    if not isinstance(records, dict):
        raise ValueError("Recommendations must be a dictionary")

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

    symbol = str(record.get("symbol", "")).upper().strip()
    status = str(record.get("status", "ACTIVE")).upper()

    if not symbol:
        raise ValueError("Recommendation symbol is missing")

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


def _trading_day_distance(start, end):
    start_date = pd.Timestamp(start).date()
    end_date = pd.Timestamp(end).date()

    if end_date <= start_date:
        return 0

    return len(pd.bdate_range(
        start=start_date,
        end=end_date,
        inclusive="right",
    ))


def _expiry_date(created_at, validity_days):
    created = _parse_dt(created_at)

    if not created:
        created = _now()

    start_date = pd.Timestamp(created.astimezone(NY).date())

    return (
        start_date
        + pd.offsets.BDay(int(validity_days))
    ).date().isoformat()


def _record_id():
    return uuid.uuid4().hex[:16]


def create_recommendation(item):
    """
    Create a recommendation.

    Returns:
        (record, status)
    """

    if not isinstance(item, dict):
        return None, "INVALID_DATA"

    symbol = str(item.get("symbol", "")).upper().strip()

    if not symbol:
        return None, "INVALID_SYMBOL"

    signal = str(item.get("signal", "")).upper().strip()
    sharia = str(item.get("sharia", "")).upper().strip()

    if signal != "STRONG BUY":
        return None, "NOT_STRONG_BUY"

    halal_values = {
        "HALAL",
        "ELIGIBLE",
        "AAOIFI ELIGIBLE",
        "🟢 شرعي",
    }

    if sharia not in halal_values:
        return None, "NOT_HALAL"

    try:
        entry_price = float(item.get("price", 0))
    except (TypeError, ValueError):
        return None, "INVALID_PRICE"

    if entry_price <= 0:
        return None, "INVALID_PRICE"

    existing = load_recommendations()

    for record in existing.values():
        if (
            str(record.get("symbol", "")).upper() == symbol
            and str(record.get("status", "")).upper() == "ACTIVE"
        ):
            return record, "ALREADY_ACTIVE"

    created_at = _now().isoformat()
    record_id = _record_id()

    target_price = round(entry_price * (1 + TARGET_PCT), 4)
    stop_price = round(entry_price * (1 - STOP_PCT), 4)

    record = {
        "id": record_id,
        "symbol": symbol,
        "signal": signal,
        "markets": item.get("markets", []),
        "sharia": item.get("sharia"),
        "score": item.get("score"),
        "entry_price": entry_price,
        "price": entry_price,
        "target_price": target_price,
        "stop_price": stop_price,
        "target_pct": TARGET_PCT,
        "stop_pct": STOP_PCT,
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
        "result": None,
    }

    with RECOMMENDATION_LOCK:
        _save_one(record_id, record)

    logger.info("Recommendation created: %s", symbol)

    return record, "CREATED"


def _extension_conditions(symbol):
    """
    Check whether market conditions still support extending
    an active recommendation.
    """

    try:
        ticker = yf.Ticker(symbol)
        df = ticker.history(
            period="3mo",
            interval="1d",
            auto_adjust=True,
        )

        if df is None or df.empty or len(df) < 55:
            return False, "لا توجد بيانات كافية للتحقق من السهم"

        df = df.dropna(subset=["Close"])

        close = df["Close"]
        ema20 = close.ewm(span=20, adjust=False).mean()
        ema50 = close.ewm(span=50, adjust=False).mean()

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

        rs = avg_gain / avg_loss.replace(0, float("nan"))
        rsi = 100 - (100 / (1 + rs))

        latest_price = float(close.iloc[-1])
        latest_ema20 = float(ema20.iloc[-1])
        latest_ema50 = float(ema50.iloc[-1])
        latest_rsi = float(rsi.iloc[-1])

        conditions_ok = (
            latest_price > latest_ema20
            and latest_ema20 > latest_ema50
            and 45 <= latest_rsi <= 70
        )

        if not conditions_ok:
            return False, "شروط الاتجاه أو RSI لم تعد مناسبة للتمديد"

        return True, "الشروط الفنية ما زالت إيجابية"

    except Exception:
        logger.exception(
            "Extension check failed for %s",
            symbol,
        )
        return False, "تعذر التحقق من الشروط الفنية"


def extend_recommendation(symbol):
    """
    Manually extend an active recommendation.
    Maximum total validity is 10 trading days.

    Returns:
        (success, Arabic message)
    """

    symbol = str(symbol).upper().strip()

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

    current_validity = int(
        selected_record.get(
            "validity_days",
            DEFAULT_VALIDITY_DAYS,
        )
    )

    if current_validity >= MAX_VALIDITY_DAYS:
        return False, "وصلت التوصية إلى الحد الأقصى للصلاحية"

    if selected_record.get("extended"):
        return False, "تم تمديد هذه التوصية مسبقًا"

    allowed, message = _extension_conditions(symbol)

    if not allowed:
        return False, message

    new_validity = min(
        MAX_VALIDITY_DAYS,
        current_validity + (MAX_VALIDITY_DAYS - DEFAULT_VALIDITY_DAYS),
    )

    selected_record["validity_days"] = new_validity
    selected_record["extended"] = True
    selected_record["extension_count"] = (
        int(selected_record.get("extension_count", 0)) + 1
    )
    selected_record["expires_at"] = _expiry_date(
        selected_record.get("created_at"),
        new_validity,
    )
    selected_record["updated_at"] = _now().isoformat()

    _save_one(selected_id, selected_record)

    return True, (
        f"تم تمديد توصية {symbol} إلى {new_validity} جلسات تداول"
    )


def _get_market_data(symbol):
    ticker = yf.Ticker(symbol)

    df = ticker.history(
        period="1mo",
        interval="1d",
        auto_adjust=True,
    )

    if df is None or df.empty:
        return None

    df = df.dropna(subset=["Close"])

    if df.empty:
        return None

    return df


def _update_record(record_id, record):
    record["updated_at"] = _now().isoformat()
    _save_one(record_id, record)


def update_recommendation_prices():
    """
    Update active recommendations using daily market data.
    """

    records = load_recommendations()
    today_ny = _now_ny().date()

    for record_id, record in records.items():
        if str(record.get("status", "")).upper() != "ACTIVE":
            continue

        symbol = str(record.get("symbol", "")).upper()

        try:
            df = _get_market_data(symbol)

            if df is None:
                logger.warning(
                    "No price data available for %s",
                    symbol,
                )
                continue

            entry = float(record.get("entry_price", record.get("price", 0)))
            target = float(record.get("target_price", 0))
            stop = float(record.get("stop_price", 0))

            if entry <= 0 or target <= 0 or stop <= 0:
                logger.warning(
                    "Invalid recommendation prices for %s",
                    symbol,
                )
                continue

            latest = df.iloc[-1]
            current_price = float(latest["Close"])
            high = float(latest.get("High", current_price))
            low = float(latest.get("Low", current_price))

            record["current_price"] = current_price
            record["price"] = current_price

            target_hit = high >= target
            stop_hit = low <= stop

            if target_hit and stop_hit:
                record["status"] = "AMBIGUOUS"
                record["result"] = "AMBIGUOUS"
                record["closed_at"] = _now().isoformat()

            elif target_hit:
                record["status"] = "TARGET_HIT"
                record["result"] = "TARGET_HIT"
                record["closed_at"] = _now().isoformat()

            elif stop_hit:
                record["status"] = "STOP_HIT"
                record["result"] = "STOP_HIT"
                record["closed_at"] = _now().isoformat()

            else:
                created = _parse_dt(record.get("created_at"))

                if created:
                    elapsed = _trading_day_distance(
                        created.astimezone(NY).date(),
                        today_ny,
                    )
                else:
                    elapsed = 0

                validity = int(
                    record.get(
                        "validity_days",
                        DEFAULT_VALIDITY_DAYS,
                    )
                )

                record["days_remaining"] = max(
                    0,
                    validity - elapsed,
                )

                if elapsed >= validity:
                    record["status"] = "EXPIRED"
                    record["result"] = "EXPIRED"
                    record["closed_at"] = _now().isoformat()

            _update_record(record_id, record)

        except Exception:
            logger.exception(
                "Could not update recommendation for %s",
                symbol,
            )

    return load_recommendations()


def _completed_history(records):
    completed = []

    for record in records.values():
        status = str(record.get("status", "")).upper()

        if status in (
            "TARGET_HIT",
            "STOP_HIT",
            "EXPIRED",
            "AMBIGUOUS",
        ):
            completed.append(record)

    return completed


def _success_rate(records):
    target_hits = sum(
        1 for record in records
        if str(record.get("status", "")).upper() == "TARGET_HIT"
    )

    stop_hits = sum(
        1 for record in records
        if str(record.get("status", "")).upper() == "STOP_HIT"
    )

    decided = target_hits + stop_hits

    if decided == 0:
        return 0.0

    return round((target_hits / decided) * 100, 2)


def _within_days(record, days):
    created = _parse_dt(record.get("created_at"))

    if not created:
        return False

    age = _now() - created

    return age.total_seconds() <= days * 86400


def get_recommendation_summary():
    records = load_recommendations()

    all_records = list(records.values())
    completed = _completed_history(records)

    active = sum(
        1 for record in all_records
        if str(record.get("status", "")).upper() == "ACTIVE"
    )

    target_hit = sum(
        1 for record in all_records
        if str(record.get("status", "")).upper() == "TARGET_HIT"
    )

    stop_hit = sum(
        1 for record in all_records
        if str(record.get("status", "")).upper() == "STOP_HIT"
    )

    expired = sum(
        1 for record in all_records
        if str(record.get("status", "")).upper() == "EXPIRED"
    )

    ambiguous = sum(
        1 for record in all_records
        if str(record.get("status", "")).upper() == "AMBIGUOUS"
    )

    weekly = [
        record for record in completed
        if _within_days(record, 7)
    ]

    monthly = [
        record for record in completed
        if _within_days(record, 30)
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
