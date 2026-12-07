"""Read-only market context helpers shared by the Swing and Intraday bots.

TradingView is used only as a chart link. Alpaca News is optional and never
changes a strategy signal, entry, exit, risk approval, or order state.
"""
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
import logging
import os
import re

import requests

logger = logging.getLogger(__name__)
NEWS_URL = "https://data.alpaca.markets/v1beta1/news"
NEWS_TIMEOUT_SECONDS = 6
NEWS_DELAY_MINUTES = 15  # stay within Basic-plan delayed news access
MAX_NEWS_ITEMS = 50
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,9}$")

_HIGH_RISK_TERMS = (
    "investigation", "fraud", "restatement", "accounting probe",
    "sec charges", "bankruptcy", "chapter 11", "going concern",
    "dilution", "secondary offering", "share offering", "trading halt",
    "halted", "guidance cut", "cuts forecast", "recall",
)
_EVENT_TERMS = (
    "earnings", "quarterly results", "guidance", "fomc", "federal reserve",
    "interest rate decision", "cpi", "ppi", "jobs report", "merger",
    "acquisition", "fda", "antitrust", "downgrade", "upgrade",
)


def normalize_symbols(symbols):
    if isinstance(symbols, str):
        symbols = [symbols]
    clean = []
    for raw in symbols or []:
        symbol = str(raw or "").strip().upper()
        if _SYMBOL_RE.fullmatch(symbol) and symbol not in clean:
            clean.append(symbol)
    return clean


def tradingview_chart_url(symbol):
    clean = normalize_symbols([symbol])
    if not clean:
        raise ValueError("Invalid ticker symbol")
    return "https://www.tradingview.com/chart/?symbol=" + quote(clean[0], safe="")


def sec_company_search_url(symbol):
    clean = normalize_symbols([symbol])
    if not clean:
        raise ValueError("Invalid ticker symbol")
    return "https://www.sec.gov/edgar/search/#/q=" + quote(clean[0], safe="")


def classify_news_risk(articles):
    """Conservative headline keyword screen; not sentiment or investment advice."""
    headlines = [
        str(item.get("headline") or "").strip()
        for item in (articles or [])
        if isinstance(item, dict)
    ]
    combined = " ".join(headlines).lower()
    high = [term for term in _HIGH_RISK_TERMS if term in combined]
    events = [term for term in _EVENT_TERMS if term in combined]
    if high:
        return {"level": "HIGH", "reasons": high[:3]}
    if events:
        return {"level": "EVENT", "reasons": events[:3]}
    if headlines:
        return {"level": "NO_KEYWORD_FLAG", "reasons": []}
    return {"level": "NO_HEADLINES", "reasons": []}


def fetch_alpaca_news(symbols, api_key=None, secret_key=None, session=None):
    """Fetch one batched, read-only 24h news window. Never raises to callers."""
    clean = normalize_symbols(symbols)
    if not clean:
        return {"status": "invalid_symbols", "by_symbol": {}, "error": None}

    api_key = (api_key or os.getenv("ALPACA_API_KEY", "")).strip()
    secret_key = (secret_key or os.getenv("ALPACA_SECRET_KEY", "")).strip()
    if not api_key or not secret_key:
        return {"status": "not_configured", "by_symbol": {}, "error": None}

    now = datetime.now(timezone.utc)
    # Alpaca documents a 15-minute delay for accounts without real-time feed access.
    # Explicitly end the query at that boundary rather than requesting the live window.
    end_time = now - timedelta(minutes=NEWS_DELAY_MINUTES)
    start_time = end_time - timedelta(hours=24)
    params = {
        "symbols": ",".join(clean),
        "start": start_time.isoformat().replace("+00:00", "Z"),
        "end": end_time.isoformat().replace("+00:00", "Z"),
        "sort": "desc",
        "limit": MAX_NEWS_ITEMS,
        "include_content": "false",
    }
    headers = {
        "APCA-API-KEY-ID": api_key,
        "APCA-API-SECRET-KEY": secret_key,
    }
    client = session or requests
    try:
        response = client.get(
            NEWS_URL, params=params, headers=headers,
            timeout=NEWS_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        rows = payload.get("news", []) if isinstance(payload, dict) else []
        grouped = {symbol: [] for symbol in clean}
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            item = {
                "id": row.get("id"),
                "headline": str(row.get("headline") or "").strip()[:500],
                "summary": str(row.get("summary") or "").strip()[:700],
                "created_at": row.get("created_at"),
                "source": row.get("source"),
                "url": row.get("url"),
                "symbols": normalize_symbols(row.get("symbols", [])),
            }
            if not item["headline"]:
                continue
            for symbol in item["symbols"]:
                if symbol in grouped:
                    grouped[symbol].append(item)
        return {"status": "available", "by_symbol": grouped, "error": None}
    except Exception as exc:
        logger.warning("Optional Alpaca news request unavailable: %s", exc)
        status_code = getattr(getattr(exc, "response", None), "status_code", None)
        return {
            "status": "unavailable",
            "by_symbol": {symbol: [] for symbol in clean},
            "error": type(exc).__name__,
            "http_status": status_code,
        }


def format_market_context(symbol, news_result=None):
    """Create informational links and news status; never outputs a trade signal."""
    clean = normalize_symbols([symbol])
    if not clean:
        return ""
    symbol = clean[0]
    result = news_result if isinstance(news_result, dict) else {}
    status = result.get("status", "not_configured")
    by_symbol = result.get("by_symbol", {})
    articles = by_symbol.get(symbol, []) if isinstance(by_symbol, dict) else []
    risk = classify_news_risk(articles)
    lines = [
        "🔗 TradingView: " + tradingview_chart_url(symbol),
        "📄 SEC filings: " + sec_company_search_url(symbol),
    ]
    if status == "available":
        lines.append("📰 News screen (last 24h): " + risk["level"])
        if risk["reasons"]:
            lines.append("News keywords: " + ", ".join(risk["reasons"]))
        for article in articles[:2]:
            lines.append("• " + article["headline"][:180])
            if article.get("url"):
                lines.append("  " + str(article["url"])[:500])
    elif status == "unavailable":
        http_status = result.get("http_status")
        if http_status == 401:
            lines.append("📰 News feed: authentication rejected (HTTP 401)")
        elif http_status == 403:
            lines.append("📰 News feed: account subscription does not permit this request (HTTP 403)")
        else:
            lines.append("📰 News feed: temporarily unavailable")
    else:
        lines.append("📰 News feed: not configured")
    lines.append("ℹ️ News is informational only; it does not change the signal.")
    return "\n".join(lines)
