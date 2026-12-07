"""Strong Strong Buy promotion and Telegram image-card helpers.

Presentation/promotion only. This module never submits or prepares orders.
The promotion is deliberately conservative and only upgrades an existing
STRONG BUY when all listed confirmations are present.
"""
from __future__ import annotations

import io
import math
from datetime import datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont


NY = ZoneInfo("America/New_York")
GREEN = (0, 145, 48)
DARK = (15, 39, 83)
BLUE = (18, 91, 170)
RED = (225, 35, 35)
GREY = (226, 233, 243)
BLACK = (20, 27, 38)


def _number(value):
    try:
        if isinstance(value, bool):
            return None
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError, OverflowError):
        return None


def qualifies_strong_strong_buy(item):
    """Return True only when all exceptional BUY confirmation gates pass."""
    if not isinstance(item, dict):
        return False
    # The exceptional tier is based on the current analysis gates, not the
    # previous display label. This allows a direct jump from BUY, WAIT, or
    # another prior state when every confirmation is independently satisfied.
    score = _number(item.get("score"))
    rsi = _number(item.get("rsi"))
    volume = _number(item.get("volume_ratio"))
    return bool(
        score is not None and score >= 95
        and item.get("direction") == "BUY"
        and item.get("entry_ready") is True
        and item.get("trend_aligned") is True
        and item.get("breakout") is True
        and item.get("candle_confirmation") is True
        and volume is not None and volume >= 1.20
        and rsi is not None and 50 <= rsi <= 68
        and item.get("near_resistance") is False
    )


def should_send_strong_strong_buy_card(symbol, current_signal, last_signals):
    """Detect entry into STRONG STRONG BUY using caller-owned state.

    The caller records STRONG STRONG BUY only after Telegram confirms delivery,
    allowing a failed send to retry on the next scan.
    """
    if not isinstance(last_signals, dict):
        return False
    symbol = str(symbol or "").strip().upper()
    signal = str(current_signal or "").strip().upper()
    if not symbol or not signal:
        return False
    previous = str(last_signals.get(symbol) or "").strip().upper()
    if signal == "STRONG STRONG BUY":
        return previous != "STRONG STRONG BUY"
    last_signals[symbol] = signal
    return False

def promote_signal(item):
    """Return a copy promoted from any prior label when strict gates pass."""
    result = dict(item) if isinstance(item, dict) else {}
    if qualifies_strong_strong_buy(result):
        result["signal"] = "STRONG STRONG BUY"
        result["strong_strong_buy"] = True
    else:
        result["strong_strong_buy"] = False
    return result


def entry_zone(item):
    """Calculate a narrow ATR-based range around the confirmed 1m entry."""
    if not isinstance(item, dict):
        return None
    entry = _number(item.get("entry_price"))
    atr = _number(item.get("atr"))
    if entry is None or atr is None or entry <= 0 or atr <= 0:
        return None
    half_width = atr * 0.10
    low, high = entry - half_width, entry + half_width
    if low <= 0 or high <= low:
        return None
    return round(low, 4), round(high, 4)


def _font(size, bold=False):
    paths = (
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"]
        if bold else
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"]
    )
    for path in paths:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def create_strong_strong_buy_card(item, signal_time=None):
    """Render a white PNG card from verified analysis fields; no sample values."""
    if not isinstance(item, dict) or not qualifies_strong_strong_buy(item):
        raise ValueError("Signal does not qualify as STRONG STRONG BUY")

    zone = entry_zone(item)
    levels = item.get("trade_levels")
    levels = levels if isinstance(levels, dict) else {}
    target = _number(item.get("target_price"))
    if target is None:
        target = _number(levels.get("target"))
    stop = _number(item.get("stop_price"))
    if stop is None:
        stop = _number(levels.get("stop_loss"))
    if zone is None or target is None or stop is None:
        raise ValueError("Reliable entry zone, target and stop are required")
    low, high = zone
    if not (stop < low < high < target):
        raise ValueError("Trade levels are inconsistent with the entry zone")

    symbol = str(item.get("symbol") or "").strip().upper()
    if not symbol:
        raise ValueError("Stock symbol is missing")

    image = Image.new("RGB", (1200, 1200), "white")
    draw = ImageDraw.Draw(image)
    f_title = _font(48, True)
    f_banner = _font(58, True)
    f_symbol = _font(76, True)
    f_label = _font(27, True)
    f_value = _font(42, True)
    f_small = _font(25, True)

    draw.text((600, 34), "INTRADAY INTELLIGENCE", fill=DARK, font=f_title, anchor="mt")
    draw.line((35, 100, 1165, 100), fill=DARK, width=5)
    draw.rounded_rectangle((28, 125, 1172, 245), radius=28, fill=GREEN)
    draw.text((600, 184), "STRONG STRONG BUY", fill="white", font=f_banner, anchor="mm")

    draw.text((55, 275), symbol, fill=DARK, font=f_symbol)
    draw.text((60, 365), "EXCEPTIONAL BUY CONFIRMATION", fill=GREEN, font=f_label)

    # Compact, clearly labelled trend illustration; actual values are shown below.
    draw.rounded_rectangle((45, 425, 1155, 665), radius=24, fill=(248, 250, 253), outline=GREY, width=4)
    draw.text((75, 445), "TREND CONFIRMATION", fill=DARK, font=f_label)
    points = [(100, 610), (235, 585), (365, 600), (500, 545), (630, 555), (760, 505), (900, 490), (1080, 465)]
    draw.line(points, fill=BLUE, width=9, joint="curve")
    draw.polygon([(1080, 465), (1035, 467), (1068, 505)], fill=GREEN)
    draw.text((80, 625), "15m BULLISH  |  5m BREAKOUT  |  1m ENTRY CONFIRMED", fill=DARK, font=f_small)

    cards = [
        (35, 700, 390, 900, BLUE, "ENTRY ZONE", f"${low:,.2f} – ${high:,.2f}"),
        (427, 700, 772, 900, GREEN, "TARGET", f"${target:,.2f}"),
        (809, 700, 1165, 900, RED, "STOP LOSS", f"${stop:,.2f}"),
    ]
    for x1, y1, x2, y2, color, label, value in cards:
        draw.rounded_rectangle((x1, y1, x2, y2), radius=22, fill="white", outline=color, width=5)
        draw.rounded_rectangle((x1, y1, x2, y1 + 62), radius=18, fill=color)
        draw.text(((x1 + x2) // 2, y1 + 31), label, fill="white", font=f_label, anchor="mm")
        draw.text(((x1 + x2) // 2, y1 + 132), value, fill=BLACK, font=f_value, anchor="mm")

    rsi = _number(item.get("rsi"))
    volume = _number(item.get("volume_ratio"))
    score = _number(item.get("score"))
    vwap = item.get("vwap")
    draw.rounded_rectangle((35, 930, 1165, 1060), radius=20, fill=(239, 244, 251), outline=GREY, width=3)
    stats = [
        f"SCORE: {score:.0f}/100",
        f"RSI: {rsi:.1f}",
        f"VOLUME: {volume:.2f}x",
        f"VWAP: ${float(vwap):,.2f}" if _number(vwap) is not None else "VWAP: N/A",
    ]
    for index, label in enumerate(stats):
        x = 65 + index * 275
        draw.text((x, 978), label, fill=DARK, font=f_small)

    stamp = signal_time or item.get("timestamp") or datetime.now(NY).strftime("%Y-%m-%d %H:%M ET")
    draw.text((55, 1090), f"Signal time: {stamp}", fill=DARK, font=f_small)
    draw.text((600, 1150), "ANALYTICAL SIGNAL ONLY  ·  NO ORDERS", fill=RED, font=f_label, anchor="mm")

    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output
