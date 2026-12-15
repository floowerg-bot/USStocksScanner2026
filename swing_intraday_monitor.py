"""Pure intraday OHLCV lifecycle evaluation for Swing recommendations."""
from datetime import datetime


def evaluate_intraday_bars(record, bars, now):
    """Apply unseen completed 1-minute bars to one active recommendation.

    bars: iterable of (timestamp, high, low, close), timestamps must be
    timezone-aware ISO-compatible datetimes. Both target and stop in one
    minute are classified AMBIGUOUS because their order cannot be inferred.
    """
    if record.get("status") != "ACTIVE":
        return record, None

    entry = float(record.get("entry_price") or record.get("entry") or 0)
    target = float(record.get("target_price") or record.get("target") or 0)
    stop = float(record.get("stop_price") or record.get("stop") or 0)
    if entry <= 0 or target <= 0 or stop <= 0:
        raise ValueError("Active recommendation has invalid entry/target/stop")

    created_at = datetime.fromisoformat(str(record["created_at"]).replace("Z", "+00:00"))
    last_value = record.get("last_intraday_bar_at")
    last_checked = (
        datetime.fromisoformat(str(last_value).replace("Z", "+00:00"))
        if last_value else None
    )

    event = None
    for timestamp, high, low, close in bars:
        if timestamp.tzinfo is None:
            raise ValueError("Intraday bar timestamp must be timezone-aware")
        if timestamp <= created_at or (last_checked and timestamp <= last_checked):
            continue

        high, low, close = float(high), float(low), float(close)
        if min(high, low, close) <= 0 or high < low:
            continue

        record["highest_price"] = max(float(record.get("highest_price") or entry), high)
        record["lowest_price"] = min(float(record.get("lowest_price") or entry), low)
        record["current_price"] = close
        record["price"] = close
        record["profit_loss_pct"] = round((close - entry) / entry * 100, 2)
        record["last_intraday_bar_at"] = timestamp.isoformat()
        last_checked = timestamp

        hit_target = high >= target
        hit_stop = low <= stop
        if not (hit_target or hit_stop):
            continue

        event = "AMBIGUOUS" if hit_target and hit_stop else "TARGET_HIT" if hit_target else "STOP_HIT"
        record["status"] = event
        record["result"] = "AMBIGUOUS" if event == "AMBIGUOUS" else "WIN" if event == "TARGET_HIT" else "LOSS"
        record["closed_at"] = now.isoformat()
        record["result_date"] = timestamp.date().isoformat()
        record["result_high"] = high
        record["result_low"] = low
        record["result_price"] = close if event == "AMBIGUOUS" else target if event == "TARGET_HIT" else stop
        record["days_remaining"] = 0
        if event == "TARGET_HIT":
            record["current_price"] = target
            record["price"] = target
            record["profit_loss_pct"] = round((target - entry) / entry * 100, 2)
        elif event == "STOP_HIT":
            record["current_price"] = stop
            record["price"] = stop
            record["profit_loss_pct"] = round((stop - entry) / entry * 100, 2)
        break

    return record, event


def evaluate_intraday_bars_with_change(record, bars, now):
    """Evaluate bars and report watermark changes despite in-place record mutation."""
    previous_bar_at = record.get("last_intraday_bar_at")
    updated_record, event = evaluate_intraday_bars(record, bars, now)
    watermark_changed = updated_record.get("last_intraday_bar_at") != previous_bar_at
    return updated_record, event, watermark_changed
