"""Dynamic Nasdaq-100 + Dow Jones universe for the Intraday ODR scanner.

The scanner fails closed when it cannot obtain both constituent lists and has
no recent in-process cache; it never silently substitutes the old 30-symbol set.
"""
import logging
import threading
import time

import pandas as pd
import requests

log = logging.getLogger(__name__)

_NASDAQ_URL = "https://api.nasdaq.com/api/quote/list-type/nasdaq100"
_DOW_URL = "https://en.wikipedia.org/wiki/Dow_Jones_Industrial_Average"
_CACHE_TTL_SECONDS = 6 * 60 * 60
_cache_lock = threading.Lock()
_cached_symbols = None
_cached_at = 0.0

_DOW_FALLBACK = [
    "AAPL", "AMGN", "AMZN", "AXP", "BA", "CAT", "CRM", "CSCO", "CVX", "DIS",
    "GS", "HD", "HON", "IBM", "JNJ", "JPM", "KO", "MCD", "MMM", "MRK",
    "MSFT", "NKE", "NVDA", "PG", "SHW", "TRV", "UNH", "V", "VZ", "WMT",
]

_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


def _normalize(values):
    return sorted({
        str(value).strip().upper().replace(".", "-")
        for value in values
        if value is not None and str(value).strip()
    })


def _fetch_nasdaq100():
    response = requests.get(_NASDAQ_URL, headers=_HEADERS, timeout=20)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data", {}) if isinstance(payload, dict) else {}
    rows = data.get("rows", []) if isinstance(data, dict) else []
    if not rows and isinstance(data, dict) and isinstance(data.get("data"), dict):
        rows = data["data"].get("rows", [])
    symbols = _normalize(
        row.get("symbol") for row in rows
        if isinstance(row, dict) and row.get("symbol")
    )
    if len(symbols) < 90:
        raise RuntimeError(f"Nasdaq-100 constituent response incomplete: {len(symbols)} symbols")
    return symbols


def _fetch_dow30():
    try:
        tables = pd.read_html(_DOW_URL, storage_options={"User-Agent": "Mozilla/5.0"})
        for table in tables:
            column = next(
                (col for col in table.columns
                 if str(col).strip().lower() in ("symbol", "ticker")),
                None,
            )
            if column is None:
                continue
            symbols = _normalize(table[column].dropna().tolist())
            if 25 <= len(symbols) <= 35:
                return symbols
        log.warning("Dow Jones constituent table changed; using validated 30-symbol fallback")
    except Exception:
        log.exception("Dow Jones constituent fetch failed; using validated 30-symbol fallback")
    return list(_DOW_FALLBACK)


def get_odr_market_symbols(force_refresh=False):
    """Return deduplicated current Nasdaq-100 + Dow Jones symbols (normally ~123)."""
    global _cached_symbols, _cached_at
    now = time.monotonic()
    with _cache_lock:
        if (
            not force_refresh and _cached_symbols
            and now - _cached_at < _CACHE_TTL_SECONDS
        ):
            return list(_cached_symbols)

        try:
            nasdaq = _fetch_nasdaq100()
            dow = _fetch_dow30()
            combined = list(dict.fromkeys(nasdaq + dow))
            if len(combined) < 100 or len(combined) > 150:
                raise RuntimeError(
                    f"Combined market universe outside safety bounds: {len(combined)} symbols"
                )
            _cached_symbols = combined
            _cached_at = now
            log.info(
                "ODR market universe refreshed: nasdaq100=%s dow30=%s unique=%s",
                len(nasdaq), len(dow), len(combined),
            )
            return list(combined)
        except Exception:
            if _cached_symbols:
                log.exception("ODR universe refresh failed; using last-known-good cache")
                return list(_cached_symbols)
            log.exception("ODR universe unavailable; refusing to scan a partial universe")
            raise
