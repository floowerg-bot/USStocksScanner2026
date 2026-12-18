"""Centralized Yahoo Finance access with bounded retries and process cache.

This module does not alter scanner indicators or recommendation rules.
"""
import logging
import threading
import time
from copy import deepcopy

import yfinance as yf

logger = logging.getLogger(__name__)
_LOCK = threading.RLock()
_CACHE = {}
_LAST_REQUEST = 0.0
_CACHE_TTL_SECONDS = 900
_EMPTY_TTL_SECONDS = 60
_MIN_REQUEST_INTERVAL = 0.25


def download_history(symbol, period="6mo", interval="1d", auto_adjust=True):
    """Return cached OHLCV history; retry transient Yahoo throttling safely."""
    global _LAST_REQUEST
    key = (str(symbol).upper().strip(), period, interval, bool(auto_adjust))
    now = time.monotonic()

    with _LOCK:
        cached = _CACHE.get(key)
        cache_ttl = (
            60 if interval.endswith("m") and interval[:-1].isdigit()
            else _CACHE_TTL_SECONDS
        )
        if cached and now - cached["at"] < (
            cache_ttl if cached["data"] is not None else _EMPTY_TTL_SECONDS
        ):
            data = cached["data"]
            return deepcopy(data) if data is not None else None

        last_error = None
        empty_retry_used = False
        for attempt in range(3):
            wait = _MIN_REQUEST_INTERVAL - (time.monotonic() - _LAST_REQUEST)
            if wait > 0:
                time.sleep(wait)
            try:
                _LAST_REQUEST = time.monotonic()
                data = yf.download(
                    key[0],
                    period=period,
                    interval=interval,
                    auto_adjust=auto_adjust,
                    progress=False,
                    threads=False,
                    timeout=20,
                )
                if data is None or data.empty:
                    # yfinance may return an empty frame instead of raising when
                    # Yahoo throttles its crumb/chart request. Retry once before
                    # caching the miss, so a transient response does not suppress
                    # the symbol for the full empty-cache TTL.
                    if not empty_retry_used and attempt < 2:
                        empty_retry_used = True
                        logger.info(
                            "Yahoo returned empty history for %s; retrying once",
                            key[0],
                        )
                        time.sleep(1.5)
                        continue
                    _CACHE[key] = {"at": time.monotonic(), "data": None}
                    return None
                snapshot = data.copy(deep=True)
                _CACHE[key] = {"at": time.monotonic(), "data": snapshot}
                return snapshot.copy(deep=True)
            except Exception as exc:
                last_error = exc
                message = str(exc).lower()
                throttled = "429" in message or "too many requests" in message or "rate limit" in message
                if not throttled or attempt == 2:
                    break
                time.sleep(1.5 * (2 ** attempt))

        logger.warning("Yahoo history unavailable for %s after retries: %s", key[0], last_error)
        return None


def clear_cache():
    with _LOCK:
        _CACHE.clear()
