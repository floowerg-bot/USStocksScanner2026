import json
import logging
import os
import threading
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)
RECOMMENDATIONS_FILE = os.getenv("RECOMMENDATIONS_FILE", "recommendations.json")
RECOMMENDATION_LOCK = threading.RLock()
NY = ZoneInfo("America/New_York")
ACTIVE_STATUSES = ("ACTIVE",)


def _now():
    return datetime.now(timezone.utc)


def _parse_dt(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)
        return result
    except Exception:
        return None


def load_recommendations():
    try:
        with open(RECOMMENDATIONS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
            return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def save_recommendations(data):
    temp_file = RECOMMENDATIONS_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temp_file, RECOMMENDATIONS_FILE)


def create_recommendation(item):
    symbol = str(item["symbol"]).upper().strip()
    price = float(item["price"])
    if price <= 0:
        return None, "INVALID_PRICE"
    if item.get("signal") != "STRONG BUY" or item.get("sharia") != "HALAL":
        return None, "NOT_QUALIFIED"

    with RECOMMENDATION_LOCK:
        records = load_recommendations()
        for record in records.values():
            if record.get("symbol") == symbol and record.get("status") in ACTIVE_STATUSES:
                return record, "ALREADY_ACTIVE"

        now = _now()
        recommendation_id = f"{symbol}_{now.strftime('%Y%m%d%H%M%S%f')}"
        record = {
            "id": recommendation_id,
            "symbol": symbol,
            "signal": "STRONG BUY",
            "entry": round(price, 4),
            "target": round(price * 1.10, 4),
            "stop": round(price * 0.95, 4),
            "current_price": round(price, 4),
            "profit_loss_pct": 0.0,
            "status": "ACTIVE",
            "created_at": now.isoformat(),
            "last_updated": now.isoformat(),
            "last_processed_session": None,
            "trading_days_elapsed": 0,
            "valid_trading_days": 6,
            "extended": False,
            "extension_days": 0,
            "markets": item.get("markets", []),
            "sharia": "HALAL",
            "score": int(item.get("score", 0)),
            "target_touched": False,
            "stop_touched": False,
            "ambiguous_exit": False,
            "exit_date": None,
            "exit_price": None,
            "exit_reason": None,
        }
        records[recommendation_id] = record
        save_recommendations(records)
        return record, "CREATED"


def _normalize_history(data):
    if data is None or data.empty:
        return None
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)
    required = {"High", "Low", "Close"}
    if not required.issubset(set(data.columns)):
        return None
    data = data.dropna(subset=["High", "Low", "Close"]).copy()
    if data.empty:
        return None
    # Daily yfinance bars are normally dated in the exchange timezone.
    return data


def _session_date(index_value):
    ts = pd.Timestamp(index_value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(NY)
    return ts.date()


def _completed_history(data):
    if data is None or data.empty:
        return None
    now_ny = datetime.now(NY)
    if now_ny.weekday() < 5 and (now_ny.hour, now_ny.minute) >= (9, 30) and (now_ny.hour, now_ny.minute) < (16, 0):
        if _session_date(data.index[-1]) == now_ny.date():
            return data.iloc[:-1]
    return data


def _extension_conditions(data):
    """Conservative continuation check used only after explicit user approval."""
    if data is None or len(data) < 55:
        return False, "بيانات غير كافية"
    close = data["Close"].astype(float)
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    signal = macd.ewm(span=9, adjust=False).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    rsi = (100 - 100 / (1 + rs)).fillna(100)
    ok = (
        float(close.iloc[-1]) > float(ema20.iloc[-1])
        and float(ema20.iloc[-1]) > float(ema50.iloc[-1])
        and float(macd.iloc[-1]) > float(signal.iloc[-1])
        and 50 <= float(rsi.iloc[-1]) <= 70
    )
    return ok, "الشروط الفنية مستمرة" if ok else "الشروط الفنية لم تعد إيجابية"


def extend_recommendation(symbol):
    """User-invoked approval: adds up to two sessions, never exceeding ten total."""
    symbol = str(symbol).upper().strip()
    with RECOMMENDATION_LOCK:
        records = load_recommendations()
        matches = [
            r for r in records.values()
            if r.get("symbol") == symbol and r.get("status") == "ACTIVE"
        ]
        if not matches:
            return False, "لا توجد توصية نشطة لهذا السهم"
        record = max(matches, key=lambda r: r.get("created_at", ""))
        elapsed = int(record.get("trading_days_elapsed", 0))
        valid = int(record.get("valid_trading_days", 6))
        extension_days = int(record.get("extension_days", 0))
        if elapsed < 4:
            return False, "يمكن طلب التمديد بعد مرور 4 جلسات تداول"
        if valid >= 10 or extension_days >= 4:
            return False, "وصلت التوصية إلى الحد الأقصى 10 جلسات"
        try:
            history = yf.download(
                symbol, period="6mo", interval="1d", auto_adjust=True,
                progress=False, threads=False
            )
            history = _completed_history(_normalize_history(history))
            if history is None:
                return False, "تعذر جلب البيانات للتحقق من شروط التمديد"
            eligible, reason = _extension_conditions(history)
            if not eligible:
                return False, reason
        except Exception:
            logger.exception("Extension check failed for %s", symbol)
            return False, "تعذر التحقق من شروط التمديد"
        add_days = min(2, 10 - valid)
        record["valid_trading_days"] = valid + add_days
        record["extension_days"] = extension_days + add_days
        record["extended"] = True
        record["last_updated"] = _now().isoformat()
        record["extension_approved_at"] = _now().isoformat()
        save_recommendations(records)
        return True, f"تم تمديد {symbol} لمدة {add_days} جلستين كحد أقصى"


def update_recommendation_prices():
    """
    Processes every completed daily candle strictly after the recommendation date.
    If TP and SL occur in the same candle, marks AMBIGUOUS. If they occur on
    different candles, the first chronological event wins.
    """
    with RECOMMENDATION_LOCK:
        records = load_recommendations()
        active_symbols = sorted({
            r.get("symbol") for r in records.values()
            if r.get("status") == "ACTIVE" and r.get("symbol")
        })
        market_data = {}
        for symbol in active_symbols:
            try:
                data = yf.download(
                    symbol, period="6mo", interval="1d", auto_adjust=True,
                    progress=False, threads=False
                )
                data = _completed_history(_normalize_history(data))
                if data is not None and not data.empty:
                    market_data[symbol] = data
            except Exception:
                logger.exception("Recommendation history download failed: %s", symbol)

        changed = False
        now_iso = _now().isoformat()

        for record in records.values():
            if record.get("status") != "ACTIVE":
                continue
            symbol = record.get("symbol")
            data = market_data.get(symbol)
            created = _parse_dt(record.get("created_at"))
            if data is None or created is None:
                continue

            entry = float(record["entry"])
            target = float(record["target"])
            stop = float(record["stop"])
            creation_date_ny = created.astimezone(NY).date()
            sessions = []
            for idx, row in data.iterrows():
                session_date = _session_date(idx)
                # Exclude the recommendation's creation session to avoid
                # counting price action that may have happened before entry.
                if session_date > creation_date_ny:
                    sessions.append((session_date, row))

            valid_days = int(record.get("valid_trading_days", 6))
            elapsed = 0
            for session_date, row in sessions:
                elapsed += 1
                high = float(row["High"])
                low = float(row["Low"])
                close = float(row["Close"])
                record["current_price"] = round(close, 4)
                record["profit_loss_pct"] = round((close - entry) / entry * 100, 2)
                record["trading_days_elapsed"] = elapsed
                record["last_processed_session"] = session_date.isoformat()

                target_hit = high >= target
                stop_hit = low <= stop
                record["target_touched"] = bool(record.get("target_touched")) or target_hit
                record["stop_touched"] = bool(record.get("stop_touched")) or stop_hit

                if target_hit and stop_hit:
                    record["status"] = "AMBIGUOUS"
                    record["ambiguous_exit"] = True
                    record["exit_date"] = session_date.isoformat()
                    record["exit_reason"] = "TP and SL touched in the same daily candle"
                    record["exit_price"] = None
                    break
                if target_hit:
                    record["status"] = "TP HIT"
                    record["exit_date"] = session_date.isoformat()
                    record["exit_price"] = round(target, 4)
                    record["exit_reason"] = "TARGET"
                    break
                if stop_hit:
                    record["status"] = "SL HIT"
                    record["exit_date"] = session_date.isoformat()
                    record["exit_price"] = round(stop, 4)
                    record["exit_reason"] = "STOP"
                    break

                if elapsed >= valid_days:
                    record["status"] = "EXPIRED"
                    record["exit_date"] = session_date.isoformat()
                    record["exit_price"] = round(close, 4)
                    record["exit_reason"] = "VALIDITY_EXPIRED"
                    break

            record["last_updated"] = now_iso
            changed = True

        if changed:
            save_recommendations(records)
        return records


def get_recommendation_summary():
    records = load_recommendations()
    summary = {
        "total": len(records),
        "active": 0,
        "target_hit": 0,
        "stop_hit": 0,
        "expired": 0,
        "ambiguous": 0,
        "success_rate": None,
        "weekly": {},
        "monthly": {},
    }
    for record in records.values():
        status = record.get("status")
        if status == "ACTIVE":
            summary["active"] += 1
        elif status == "TP HIT":
            summary["target_hit"] += 1
        elif status == "SL HIT":
            summary["stop_hit"] += 1
        elif status == "EXPIRED":
            summary["expired"] += 1
        elif status == "AMBIGUOUS":
            summary["ambiguous"] += 1

        if status in ("TP HIT", "SL HIT"):
            exit_dt = _parse_dt(record.get("exit_date") or record.get("last_updated"))
            if exit_dt is None:
                try:
                    exit_dt = datetime.fromisoformat(record["exit_date"]).replace(tzinfo=timezone.utc)
                except Exception:
                    exit_dt = None
            if exit_dt:
                iso = exit_dt.isocalendar()
                week_key = f"{iso.year}-W{iso.week:02d}"
                month_key = exit_dt.strftime("%Y-%m")
                for bucket, key in ((summary["weekly"], week_key), (summary["monthly"], month_key)):
                    bucket.setdefault(key, {"target_hit": 0, "stop_hit": 0, "completed": 0, "success_rate": None})
                    bucket[key]["target_hit" if status == "TP HIT" else "stop_hit"] += 1
                    bucket[key]["completed"] += 1

    completed = summary["target_hit"] + summary["stop_hit"]
    if completed:
        summary["success_rate"] = round(summary["target_hit"] / completed * 100, 2)
    for bucket in (summary["weekly"], summary["monthly"]):
        for item in bucket.values():
            if item["completed"]:
                item["success_rate"] = round(item["target_hit"] / item["completed"] * 100, 2)
    return summary
