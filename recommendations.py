import json
import os
import threading
from datetime import datetime, timezone

import yfinance as yf
import pandas as pd

RECOMMENDATIONS_FILE = "recommendations.json"
RECOMMENDATION_LOCK = threading.Lock()

ACTIVE_STATUSES = ("ACTIVE",)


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
    symbol = item["symbol"].upper()
    price = float(item["price"])

    if price <= 0:
        return None, "INVALID_PRICE"

    with RECOMMENDATION_LOCK:
        records = load_recommendations()

        for record in records.values():
            if (
                record.get("symbol") == symbol
                and record.get("status") in ACTIVE_STATUSES
            ):
                return record, "ALREADY_ACTIVE"

        now = datetime.now(timezone.utc)
        recommendation_id = (
            f"{symbol}_{now.strftime('%Y%m%d%H%M%S%f')}"
        )

        record = {
            "id": recommendation_id,
            "symbol": symbol,
            "signal": item.get("signal", "STRONG BUY"),
            "entry": round(price, 4),
            "target": round(price * 1.10, 4),
            "stop": round(price * 0.95, 4),
            "current_price": round(price, 4),
            "profit_loss_pct": 0.0,
            "status": "ACTIVE",
            "created_at": now.isoformat(),
            "last_updated": now.isoformat(),
            "trading_days_elapsed": 0,
            "valid_trading_days": 6,
            "extended": False,
            "extension_days": 0,
            "markets": item.get("markets", []),
            "sharia": item.get("sharia", "UNKNOWN"),
            "score": item.get("score", 0),
            "target_touched": False,
            "stop_touched": False,
            "ambiguous_exit": False
        }

        records[recommendation_id] = record
        save_recommendations(records)

        return record, "CREATED"


def update_recommendation_prices():
    with RECOMMENDATION_LOCK:
        records = load_recommendations()
        changed = False

        active_symbols = sorted({
            record["symbol"]
            for record in records.values()
            if record.get("status") == "ACTIVE"
        })

        market_data = {}

        for symbol in active_symbols:
            try:
                data = yf.download(
                    symbol,
                    period="1mo",
                    interval="1d",
                    auto_adjust=True,
                    progress=False,
                    threads=False
                )

                if data is None or data.empty:
                    continue

                if isinstance(data.columns, pd.MultiIndex):
                    data.columns = data.columns.get_level_values(0)

                market_data[symbol] = data

            except Exception:
                continue

        now = datetime.now(timezone.utc).isoformat()

        for record in records.values():
            if record.get("status") != "ACTIVE":
                continue

            symbol = record["symbol"]
            data = market_data.get(symbol)

            if data is None or data.empty:
                continue

            entry = float(record["entry"])
            target = float(record["target"])
            stop = float(record["stop"])

            latest = data.iloc[-1]

            high = float(latest["High"])
            low = float(latest["Low"])
            close = float(latest["Close"])

            record["current_price"] = round(close, 4)
            record["profit_loss_pct"] = round(
                ((close - entry) / entry) * 100, 2
            )
            record["last_updated"] = now

            target_hit = high >= target
            stop_hit = low <= stop

            record["target_touched"] = (
                record.get("target_touched", False) or target_hit
            )
            record["stop_touched"] = (
                record.get("stop_touched", False) or stop_hit
            )

            if target_hit and stop_hit:
                record["status"] = "AMBIGUOUS"
                record["ambiguous_exit"] = True

            elif target_hit:
                record["status"] = "TP HIT"

            elif stop_hit:
                record["status"] = "SL HIT"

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
        "ambiguous": 0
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

    completed = summary["target_hit"] + summary["stop_hit"]

    summary["success_rate"] = (
        round(summary["target_hit"] / completed * 100, 2)
        if completed else None
    )

    return summary
