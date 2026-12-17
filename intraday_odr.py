"""Independent ODR Opening Dip Reversal engine. Long-only, READ_ONLY, separate storage."""
import json, logging, math, os, time
from collections.abc import Mapping
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo
import pandas as pd
import requests

log = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")
TABLE = "intraday_odr_observations"
DATA_URL = os.getenv("ALPACA_DATA_URL", "https://data.alpaca.markets").rstrip("/")
FEED = os.getenv("ALPACA_DATA_FEED", "iex").strip().lower()


def _resolve_feed(feed=None):
    value = str(feed if feed is not None else FEED).strip().lower()
    if value not in {"iex", "sip"}:
        raise ValueError("feed must be either 'iex' or 'sip'")
    return value


PAGE_LIMIT = 10000
MAX_PAGES = 20
HISTORY_DAYS = 183
MIN_HISTORY_SESSIONS = 100
MIN_HISTORY_BARS = 30000
MIN_HISTORY_SPAN_DAYS = 150
SLIPPAGE_BPS = float(os.getenv("ODR_BACKTEST_SLIPPAGE_BPS", "5"))
FEE_BPS = float(os.getenv("ODR_BACKTEST_FEE_BPS", "0"))


def _ny(value=None):
    value = value or datetime.now(NY)
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("Timezone-aware datetime required")
    return value.astimezone(NY)


def _odr_signal_start(signal_at):
    """Normalize DB timestamp values (datetime or ISO string) before adding one minute."""
    parsed = pd.Timestamp(signal_at)
    if pd.isna(parsed) or parsed.tzinfo is None:
        raise ValueError("Timezone-aware ODR signal_at timestamp required")
    return parsed.tz_convert("UTC") + pd.Timedelta(minutes=1)


def _odr_monitor_start(signal_at, now):
    """Return the first eligible bar time, or None until that window has opened."""
    start = _odr_signal_start(signal_at)
    end = pd.Timestamp(_ny(now)).tz_convert("UTC")
    return None if start >= end else start


def _headers():
    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise RuntimeError("Missing Alpaca API credentials")
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Accept": "application/json"}


def _frame(bars):
    if not bars:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    df = pd.DataFrame(bars).rename(columns={"o":"Open","h":"High","l":"Low","c":"Close","v":"Volume","t":"Timestamp"})
    required = ["Open","High","Low","Close","Volume","Timestamp"]
    if not all(c in df.columns for c in required):
        raise ValueError("Unexpected Alpaca bar schema")
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], utc=True, errors="coerce")
    for c in required[:-1]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=required)
    df = df[(df.Open > 0) & (df.High >= df.Low) & (df.High >= df.Open) &
            (df.High >= df.Close) & (df.Low <= df.Open) & (df.Low <= df.Close) & (df.Volume >= 0)]
    if df.empty:
        return pd.DataFrame(columns=required[:-1])
    return df.sort_values("Timestamp").drop_duplicates("Timestamp", keep="last").set_index("Timestamp")[required[:-1]].sort_index()


def fetch_alpaca_bars(symbol, start, end, page_limit=PAGE_LIMIT, max_pages=MAX_PAGES, progress_callback=None, feed=None):
    """Paginated historical 1-minute bars; fails closed on pagination gaps."""
    symbol = str(symbol).strip().upper()
    if not symbol or not symbol.replace(".", "").replace("-", "").isalnum():
        raise ValueError("Invalid symbol")
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise ValueError("Timezone-aware start/end with start < end required")
    if not 1 <= int(page_limit) <= PAGE_LIMIT:
        raise ValueError("page_limit must be 1..10000")
    selected_feed = _resolve_feed(feed)
    params = {"timeframe":"1Min","start":start.tz_convert("UTC").isoformat().replace("+00:00","Z"),
              "end":end.tz_convert("UTC").isoformat().replace("+00:00","Z"),
              "limit":int(page_limit),"feed":selected_feed,"adjustment":"raw","sort":"asc"}
    url = f"{DATA_URL}/v2/stocks/{symbol}/bars"
    bars, tokens, pages = [], set(), 0
    while True:
        page_number = pages + 1
        started = time.monotonic()
        if progress_callback:
            progress_callback({"event":"page_started","symbol":symbol,"page":page_number,
                               "pages_received":pages,"bars_received":len(bars)})
        log.info("ODR history fetch start symbol=%s page=%s", symbol, page_number)
        response = requests.get(url, headers=_headers(), params=params, timeout=(8, 25))
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("bars", []), list):
            raise ValueError("Invalid Alpaca historical response")
        page_bars = payload.get("bars") or []
        bars.extend(page_bars)
        pages += 1
        elapsed = round(time.monotonic() - started, 2)
        log.info("ODR history page received symbol=%s page=%s page_bars=%s total_bars=%s elapsed_s=%s",
                 symbol, pages, len(page_bars), len(bars), elapsed)
        if progress_callback:
            progress_callback({"event":"page_received","symbol":symbol,"page":pages,
                               "pages_received":pages,"page_bars":len(page_bars),
                               "bars_received":len(bars),"elapsed_seconds":elapsed})
        token = payload.get("next_page_token")
        if not token:
            break
        if token in tokens:
            raise RuntimeError("Repeated Alpaca page token")
        if pages >= max_pages:
            raise RuntimeError("Historical pagination safety limit exceeded")
        tokens.add(token)
        params["page_token"] = token
        time.sleep(0.02)
    df = _frame(bars)
    if not df.empty:
        df = df[(df.index >= start.tz_convert("UTC")) & (df.index < end.tz_convert("UTC"))]
    return df, {"symbol":symbol,"feed":selected_feed,"pages":pages,"bars":len(df),
                "first_bar":df.index[0].isoformat() if len(df) else None,
                "last_bar":df.index[-1].isoformat() if len(df) else None}


def fetch_alpaca_1m_history(symbol, now=None, days=HISTORY_DAYS, progress_callback=None, feed=None):
    end = pd.Timestamp(_ny(now))
    selected_feed = _resolve_feed(feed)
    # Alpaca Basic can access historical SIP data only when the requested
    # end time is outside the most recent 15-minute SIP window. Keep a
    # one-minute safety margin; IEX behavior remains unchanged.
    if selected_feed == "sip":
        end -= pd.Timedelta(minutes=16)
    start = end - pd.Timedelta(days=int(days))
    df, diag = fetch_alpaca_bars(symbol, start, end, progress_callback=progress_callback, feed=selected_feed)
    if not df.empty:
        ny = df.index.tz_convert(NY)
        mins = ny.hour * 60 + ny.minute
        df = df.loc[(mins >= 570) & (mins < 960)]
    sessions = int(pd.Index(df.index.tz_convert(NY).date).nunique()) if len(df) else 0
    span_days = int((df.index[-1] - df.index[0]).total_seconds() // 86400) if len(df) > 1 else 0
    diag.update({"calendar_days_requested":int(days),"sessions_found":sessions,"span_days":span_days,
                 "coverage_complete":sessions >= MIN_HISTORY_SESSIONS and len(df) >= MIN_HISTORY_BARS and span_days >= MIN_HISTORY_SPAN_DAYS,
                 "minimum_sessions_required":MIN_HISTORY_SESSIONS,"minimum_bars_required":MIN_HISTORY_BARS,
                 "minimum_span_days_required":MIN_HISTORY_SPAN_DAYS})
    # DatetimeIndex.date returns a NumPy array, not a pandas Series.
    # Convert it to an Index before counting unique NYSE sessions.
    return df, diag


def _clean(data, now=None, history=False):
    if not isinstance(data, pd.DataFrame) or data.empty:
        return None
    cols = ["Open","High","Low","Close","Volume"]
    if not all(c in data.columns for c in cols) or not isinstance(data.index, pd.DatetimeIndex) or data.index.tz is None:
        return None
    df = data[cols].copy()
    df.index = df.index.tz_convert("UTC")
    for c in cols:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna()
    df = df[(df.Open > 0) & (df.High >= df.Low) & (df.High >= df.Open) &
            (df.High >= df.Close) & (df.Low <= df.Open) & (df.Low <= df.Close) & (df.Volume >= 0)]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.empty:
        return None
    ny = df.index.tz_convert(NY)
    mins = ny.hour * 60 + ny.minute
    mask = (mins >= 570) & (mins < 960)
    if not history:
        mask = mask & (ny.date == ny[-1].date())
    df = df.loc[mask]
    if now is not None and not history:
        cutoff = pd.Timestamp(_ny(now)).tz_convert("UTC") - pd.Timedelta(minutes=1)
        df = df.loc[df.index <= cutoff]
    return df if len(df) else None


def _atr(df, n=14):
    prev = df.Close.shift()
    tr = pd.concat([df.High-df.Low,(df.High-prev).abs(),(df.Low-prev).abs()],axis=1).max(axis=1)
    return tr.ewm(alpha=1/n,min_periods=n,adjust=False).mean()


def _rsi(s, n=14):
    d=s.diff()
    up=d.clip(lower=0).ewm(alpha=1/n,min_periods=n,adjust=False).mean()
    dn=(-d.clip(upper=0)).ewm(alpha=1/n,min_periods=n,adjust=False).mean()
    rs=up/dn.replace(0,float("nan"))
    out=100-(100/(1+rs))
    return out.mask((dn==0)&(up>0),100).mask((up==0)&(dn>0),0)


def _is_vwap_reclaim(previous_close, close, previous_vwap, current_vwap, prior_reclaim=False):
    """A reclaim remains valid while price holds above VWAP after crossing it."""
    try:
        previous_close, close, previous_vwap, current_vwap = map(
            float, (previous_close, close, previous_vwap, current_vwap)
        )
    except (TypeError, ValueError, OverflowError):
        return False
    values = (previous_close, close, previous_vwap, current_vwap)
    return (
        all(math.isfinite(value) for value in values)
        and close > current_vwap
        and (bool(prior_reclaim) or previous_close <= previous_vwap)
    )


def _higher_low(df, from_idx):
    pivots=[]
    for i in range(max(1,from_idx+1),len(df)-1):
        if df.Low.iloc[i] <= df.Low.iloc[i-1] and df.Low.iloc[i] < df.Low.iloc[i+1]:
            pivots.append(float(df.Low.iloc[i]))
    return (len(pivots)>=2 and pivots[-1]>pivots[-2], pivots[-1] if pivots else None)


def _ifvg(df):
    for i in range(max(2,len(df)-30),len(df)):
        lo, hi = float(df.High.iloc[i]), float(df.Low.iloc[i-2])
        if lo < hi and float(df.Close.iloc[-1]) > hi and float(df.Close.iloc[-2]) <= hi:
            return True, {"lower":lo,"upper":hi}
    return False, None


def analyze_odr(data, now=None):
    """WATCH after a real opening dip; CONFIRMED only after reversal structure + VWAP + breakout."""
    df=_clean(data,now)
    if df is None or len(df)<15:
        return {"status":"NO_SETUP","reason":"Insufficient closed 1m candles","order_submitted":False,"execution_mode":"READ_ONLY"}
    ny=df.index.tz_convert(NY)
    if (ny[-1]-ny[0]).total_seconds()<600:
        return {"status":"NO_SETUP","reason":"First ten minutes are observation only","order_submitted":False,"execution_mode":"READ_ONLY"}
    op=float(df.Open.iloc[0]); li=int(df.Low.values.argmin()); opening_low=float(df.Low.iloc[li])
    dip=(op-opening_low)/op
    if dip<0.0035:
        return {"status":"NO_SETUP","reason":"Opening dip below 0.35%","dip_pct":round(dip*100,4),"order_submitted":False,"execution_mode":"READ_ONLY"}
    atrs=_atr(df); rsis=_rsi(df.Close)
    atr=float(atrs.iloc[-1]) if pd.notna(atrs.iloc[-1]) else None
    if atr is None or not math.isfinite(atr) or atr<=0:
        return {"status":"NO_SETUP","reason":"ATR unavailable","order_submitted":False,"execution_mode":"READ_ONLY"}
    close=float(df.Close.iloc[-1]); bars_after=len(df)-li-1
    recovery=close>=opening_low+0.5*atr
    no_new_low=float(df.Low.tail(3).min())>opening_low
    higher, pivot=_higher_low(df,li)
    typical=(df.High+df.Low+df.Close)/3
    cumulative_volume=df.Volume.cumsum()
    vwap_series=(typical*df.Volume).cumsum()/cumulative_volume.replace(0,float("nan"))
    vwap=float(vwap_series.iloc[-1]) if pd.notna(vwap_series.iloc[-1]) else None
    previous_vwap=float(vwap_series.iloc[-2]) if len(vwap_series)>1 and pd.notna(vwap_series.iloc[-2]) else None
    previous_close=float(df.Close.iloc[-2])
    reclaim_start=max(1,li+1)
    prior_reclaim=any(
        _is_vwap_reclaim(
            df.Close.iloc[i-1], df.Close.iloc[i],
            vwap_series.iloc[i-1], vwap_series.iloc[i]
        )
        for i in range(reclaim_start, len(df)-1)
        if pd.notna(vwap_series.iloc[i-1]) and pd.notna(vwap_series.iloc[i])
    )
    vwap_reclaim=_is_vwap_reclaim(
        previous_close, close, previous_vwap, vwap, prior_reclaim=prior_reclaim
    )
    swing=float(df.High.iloc[-6:-1].max())
    breakout=close>swing
    rnow=float(rsis.iloc[-1]) if pd.notna(rsis.iloc[-1]) else None
    rprev=float(rsis.iloc[-2]) if pd.notna(rsis.iloc[-2]) else None
    momentum=bool(rnow is not None and rprev is not None and rnow>rprev and close>float(df.Close.iloc[-2]))
    five=df.resample("5min",label="left",closed="left").agg({"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"}).dropna()
    five=five.loc[five.index+pd.Timedelta(minutes=5)<=df.index[-1]+pd.Timedelta(minutes=1)]
    e9=five.Close.ewm(span=9,adjust=False).mean()
    e20=five.Close.ewm(span=20,adjust=False).mean()
    trend=bool(len(five)>=3 and e9.iloc[-1]>e20.iloc[-1])
    ifvg,zone=_ifvg(df)
    recent=df.tail(5); down=float(recent.loc[recent.Close<recent.Open,"Volume"].sum())
    total=float(recent.Volume.sum())
    absorption_proxy=bool(total>0 and down/total>=.55 and no_new_low and recovery)
    watch=bars_after>=3 and recovery and no_new_low
    score=(15 if dip>=.005 else 10)+(20 if higher else 0)+(20 if vwap_reclaim else 0)+(20 if breakout else 0)+(10 if momentum else 0)+(10 if trend else 0)+(5 if ifvg else 0)
    status="WATCH" if watch else "NO_SETUP"
    failed_conditions=[]
    if not watch:
        if bars_after<3: failed_conditions.append("need_three_bars_after_opening_low")
        if not recovery: failed_conditions.append("recovery_below_half_atr")
        if not no_new_low: failed_conditions.append("new_low_in_last_three_bars")
    else:
        if not higher: failed_conditions.append("higher_low_not_confirmed")
        if not vwap_reclaim: failed_conditions.append("vwap_reclaim_not_confirmed_on_latest_bar")
        if not breakout: failed_conditions.append("swing_high_breakout_missing")
        if not momentum: failed_conditions.append("momentum_not_improving")
        if score<70: failed_conditions.append("score_below_70")
    reason="Opening dip stabilised; waiting for confirmed reversal"
    entry=stop=target=rr=None
    if watch and higher and vwap_reclaim and breakout and momentum and score>=70:
        entry=close
        reversal_low=min(pivot if pivot is not None else opening_low,float(df.Low.tail(3).min()))
        stop=reversal_low-.25*atr
        candidates=[x for x in (op,swing) if x>entry]
        target=min(candidates) if candidates else None
        if stop>0 and target and entry>stop:
            rr=(target-entry)/(entry-stop)
            if rr>=2.0:
                status="CONFIRMED"; reason="Higher low + VWAP reclaim + swing breakout + improving momentum with at least 2R"
                failed_conditions=[]
            else:
                entry=stop=target=rr=None
                failed_conditions.append("risk_reward_below_2")
        else:
            failed_conditions.append("valid_structural_target_or_stop_missing")
    if status!="CONFIRMED" and failed_conditions:
        reason="Blocked by: "+", ".join(failed_conditions)
    return {"status":status,"reason":reason,"timestamp":df.index[-1].isoformat(),
        "opening_price":round(op,6),"opening_low":round(opening_low,6),"dip_pct":round(dip*100,4),
        "bars_after_low":bars_after,"higher_low":bool(higher),"latest_pivot_low":pivot,
        "last_price":round(close,6),"vwap":round(vwap,6) if vwap else None,
        "vwap_reclaimed":vwap_reclaim,"vwap_reclaim_prior_event":prior_reclaim,
        "vwap_holding":bool(vwap is not None and close>vwap),
        "swing_high":round(swing,6),"breakout":bool(breakout),
        "rsi":round(rnow,3) if rnow is not None else None,"momentum_up":momentum,
        "trend_bullish_5m":trend,"atr":round(atr,6),"ifvg_reclaimed":ifvg,"ifvg_zone":zone,
        "seller_absorption_estimate":absorption_proxy,
        "seller_absorption_note":"Price/volume proxy only; hidden liquidity and order-book absorption are not directly observed",
        "score":score,"failed_conditions":failed_conditions,"entry_price":round(entry,6) if entry else None,
        "stop_loss":round(stop,6) if stop else None,"target_price":round(target,6) if target else None,
        "risk_reward":round(rr,3) if rr else None,"direction":"BUY" if status=="CONFIRMED" else "NONE",
        "order_submitted":False,"execution_candidate":False,"execution_mode":"READ_ONLY"}


def initialize_odr_storage():
    import intraday_state as state
    sqls=[
    """CREATE TABLE IF NOT EXISTS intraday_odr_observations(
    id BIGSERIAL PRIMARY KEY,account_scope TEXT NOT NULL,session_date DATE NOT NULL,symbol TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN('WATCH','CONFIRMED','TARGET_HIT','STOP_HIT','EXPIRED')),
    observed_at TIMESTAMPTZ NOT NULL,signal_at TIMESTAMPTZ,opening_price NUMERIC(20,6),opening_low NUMERIC(20,6),
    last_price NUMERIC(20,6),dip_pct NUMERIC(12,6),entry_price NUMERIC(20,6),
    target_price NUMERIC(20,6),stop_loss NUMERIC(20,6),highest_price NUMERIC(20,6),
    lowest_price NUMERIC(20,6),exit_price NUMERIC(20,6),realized_return_pct NUMERIC(12,6),
    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,signal_metrics JSONB,alert_sent_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(account_scope,session_date,symbol),
    CHECK(entry_price IS NULL OR stop_loss<entry_price),
    CHECK(entry_price IS NULL OR target_price>entry_price))""",
    "ALTER TABLE intraday_odr_observations ADD COLUMN IF NOT EXISTS signal_at TIMESTAMPTZ",
    "ALTER TABLE intraday_odr_observations ADD COLUMN IF NOT EXISTS signal_metrics JSONB",
    "CREATE INDEX IF NOT EXISTS idx_odr_session ON intraday_odr_observations(account_scope,session_date,status)",
    "CREATE INDEX IF NOT EXISTS idx_odr_status ON intraday_odr_observations(account_scope,status,observed_at)",
    """CREATE TABLE IF NOT EXISTS intraday_odr_alert_deliveries(
    account_scope TEXT NOT NULL, session_date DATE NOT NULL, symbol TEXT NOT NULL,
    delivery_state TEXT NOT NULL CHECK(delivery_state IN('SENDING','SENT','UNKNOWN')),
    claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), sent_at TIMESTAMPTZ,
    last_error TEXT, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY(account_scope,session_date,symbol))""",
    """CREATE TABLE IF NOT EXISTS intraday_odr_backtest_symbols(
    job_id TEXT NOT NULL, symbol TEXT NOT NULL, status TEXT NOT NULL,
    coverage JSONB NOT NULL DEFAULT '{}'::jsonb, result JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(job_id,symbol))"""]
    with state._connect() as conn:
        with conn.cursor() as cur:
            for sql in sqls: cur.execute(sql)
            # Preserve previously confirmed deliveries when introducing the
            # cross-process atomic delivery guard. Idempotent on every startup.
            cur.execute("""INSERT INTO intraday_odr_alert_deliveries(
                account_scope,session_date,symbol,delivery_state,claimed_at,sent_at)
                SELECT account_scope,session_date,symbol,'SENT',
                       COALESCE(alert_sent_at,updated_at),alert_sent_at
                FROM intraday_odr_observations WHERE alert_sent_at IS NOT NULL
                ON CONFLICT(account_scope,session_date,symbol) DO NOTHING""")
    return {"success":True,"table":TABLE}


def _odr_row_to_dict(row, columns):
    """Normalize psycopg tuple rows and mapping rows without assuming numeric keys."""
    if row is None:
        return None
    if isinstance(row, Mapping):
        return dict(row)
    return dict(zip(columns, row))


def _previous_odr_status(row):
    """Read status from psycopg tuple_row or any Mapping row."""
    if row is None:
        return None
    if isinstance(row, Mapping):
        return row.get("status")
    try:
        return row[0]
    except (KeyError, IndexError, TypeError):
        return None


def save_odr_observation(symbol, obs, now=None):
    import intraday_state as state
    now=_ny(now); status=obs.get("status")
    if status not in ("WATCH","CONFIRMED"): return {"saved":False,"alert_required":False}
    symbol=str(symbol).strip().upper()
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT status,alert_sent_at FROM intraday_odr_observations WHERE account_scope=%s AND session_date=%s AND symbol=%s",(state._account_scope(),now.date(),symbol))
            row=cur.fetchone()
            if row is None:
                previous_status = previous_alert_sent_at = None
            elif isinstance(row, Mapping):
                previous_status = row.get("status")
                previous_alert_sent_at = row.get("alert_sent_at")
            else:
                previous_status = row[0]
                previous_alert_sent_at = row[1] if len(row) > 1 else None
            # A symbol gets one ODR opportunity per session. A terminal outcome
            # cannot be reopened by later WATCH/CONFIRMED scans.
            if previous_status in ("TARGET_HIT", "STOP_HIT", "EXPIRED"):
                return {"saved": True, "alert_required": False,
                        "status": previous_status, "terminal": True}
            alert = should_emit_odr_alert(previous_status, previous_alert_sent_at, status)
            cur.execute("""INSERT INTO intraday_odr_observations(account_scope,session_date,symbol,status,observed_at,signal_at,opening_price,opening_low,last_price,dip_pct,entry_price,target_price,stop_loss,highest_price,lowest_price,metrics,signal_metrics)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)
            ON CONFLICT(account_scope,session_date,symbol) DO UPDATE SET
            status=CASE WHEN intraday_odr_observations.status IN('TARGET_HIT','STOP_HIT','EXPIRED') THEN intraday_odr_observations.status WHEN EXCLUDED.status='CONFIRMED' THEN 'CONFIRMED' ELSE intraday_odr_observations.status END,
            observed_at=EXCLUDED.observed_at,
            signal_at=CASE WHEN intraday_odr_observations.status='WATCH' AND EXCLUDED.status='CONFIRMED' THEN EXCLUDED.observed_at ELSE COALESCE(intraday_odr_observations.signal_at,EXCLUDED.signal_at) END,
            opening_price=EXCLUDED.opening_price,
            opening_low=LEAST(COALESCE(intraday_odr_observations.opening_low,EXCLUDED.opening_low),EXCLUDED.opening_low),
            last_price=EXCLUDED.last_price,dip_pct=EXCLUDED.dip_pct,
            entry_price=COALESCE(intraday_odr_observations.entry_price,EXCLUDED.entry_price),
            target_price=COALESCE(intraday_odr_observations.target_price,EXCLUDED.target_price),
            stop_loss=COALESCE(intraday_odr_observations.stop_loss,EXCLUDED.stop_loss),
            highest_price=GREATEST(COALESCE(intraday_odr_observations.highest_price,EXCLUDED.highest_price),EXCLUDED.highest_price),
            lowest_price=LEAST(COALESCE(intraday_odr_observations.lowest_price,EXCLUDED.lowest_price),EXCLUDED.lowest_price),
            metrics=EXCLUDED.metrics,
            signal_metrics=COALESCE(intraday_odr_observations.signal_metrics,EXCLUDED.signal_metrics),
            updated_at=NOW()""",
            (state._account_scope(),now.date(),symbol,status,now,now,obs.get("opening_price"),obs.get("opening_low"),obs.get("last_price"),obs.get("dip_pct"),obs.get("entry_price"),obs.get("target_price"),obs.get("stop_loss"),obs.get("last_price"),obs.get("opening_low"),json.dumps(obs,default=str),json.dumps(obs,default=str) if status == "CONFIRMED" else None))
    return {"saved":True,"alert_required":alert,"status":status}


def should_emit_odr_alert(previous_status, alert_sent_at, incoming_status):
    """Only a newly confirmed ODR setup is alertable; terminal sessions stay closed."""
    if incoming_status != "CONFIRMED":
        return False
    if previous_status in ("TARGET_HIT", "STOP_HIT", "EXPIRED"):
        return False
    if previous_status == "CONFIRMED":
        return alert_sent_at is None
    return True


def record_odr_alert_sent(symbol, now=None):
    """Persist Telegram delivery only after Telegram confirms the message."""
    import intraday_state as state
    now = _ny(now)
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE intraday_odr_observations
                   SET alert_sent_at=COALESCE(alert_sent_at,%s), updated_at=NOW()
                   WHERE account_scope=%s AND session_date=%s AND symbol=%s
                     AND status='CONFIRMED'""",
                (now, state._account_scope(), now.date(), str(symbol).strip().upper()),
            )
            updated = cur.rowcount
    return {"saved": updated == 1, "updated": updated}


def claim_odr_alert_delivery(symbol, now=None):
    """Atomically claim one ODR alert per symbol/session across all processes."""
    import intraday_state as state
    now = _ny(now)
    symbol = str(symbol).strip().upper()
    if not symbol:
        return False
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO intraday_odr_alert_deliveries(
                       account_scope,session_date,symbol,delivery_state,claimed_at)
                   VALUES(%s,%s,%s,'SENDING',%s)
                   ON CONFLICT(account_scope,session_date,symbol) DO NOTHING
                   RETURNING symbol""",
                (state._account_scope(), now.date(), symbol, now),
            )
            return cur.fetchone() is not None


def finish_odr_alert_delivery(symbol, delivery_state, error=None, now=None):
    """Finalize a claimed alert; UNKNOWN is deliberately not auto-retried."""
    import intraday_state as state
    if delivery_state not in ("SENT", "UNKNOWN"):
        raise ValueError("Invalid ODR delivery state")
    now = _ny(now)
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE intraday_odr_alert_deliveries
                   SET delivery_state=%s,
                       sent_at=CASE WHEN %s='SENT' THEN %s ELSE sent_at END,
                       last_error=%s, updated_at=NOW()
                   WHERE account_scope=%s AND session_date=%s AND symbol=%s
                     AND delivery_state='SENDING'
                   RETURNING symbol""",
                (delivery_state, delivery_state, now, str(error)[:500] if error else None,
                 state._account_scope(), now.date(), str(symbol).strip().upper()),
            )
            return cur.fetchone() is not None


def recover_stale_odr_alert_claims(now=None):
    """Quarantine abandoned claims after a worker crash; never resend blindly."""
    import intraday_state as state
    now = _ny(now)
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE intraday_odr_alert_deliveries
                   SET delivery_state='UNKNOWN',
                       last_error='Stale SENDING claim quarantined; delivery outcome unknown',
                       updated_at=NOW()
                   WHERE account_scope=%s
                     AND delivery_state='SENDING'
                     AND claimed_at < %s - INTERVAL '2 minutes'""",
                (state._account_scope(), now),
            )
            return cur.rowcount


def get_odr_observations(session_date=None, limit=100):
    import intraday_state as state
    columns=["session_date","symbol","status","observed_at","signal_at","alert_sent_at","opening_price","opening_low","last_price","dip_pct",
             "entry_price","target_price","stop_loss","exit_price","realized_return_pct","metrics","signal_metrics"]
    with state._connect() as conn:
        with conn.cursor() as cur:
            if session_date is None:
                cur.execute("SELECT session_date,symbol,status,observed_at,signal_at,alert_sent_at,opening_price,opening_low,last_price,dip_pct,entry_price,target_price,stop_loss,exit_price,realized_return_pct,metrics,signal_metrics FROM intraday_odr_observations WHERE account_scope=%s ORDER BY observed_at DESC LIMIT %s",(state._account_scope(),int(limit)))
            else:
                cur.execute("SELECT session_date,symbol,status,observed_at,signal_at,alert_sent_at,opening_price,opening_low,last_price,dip_pct,entry_price,target_price,stop_loss,exit_price,realized_return_pct,metrics,signal_metrics FROM intraday_odr_observations WHERE account_scope=%s AND session_date=%s ORDER BY observed_at DESC LIMIT %s",(state._account_scope(),session_date,int(limit)))
            rows=cur.fetchall()
    return [_odr_row_to_dict(row, columns) for row in rows]



def get_pending_odr_alerts(session_date=None, now=None, max_age_minutes=10, limit=100):
    """Return confirmed, unsent ODR alerts from immutable snapshots."""
    import intraday_state as state
    now = _ny(now)
    session_date = session_date or now.date()
    columns = ("symbol", "signal_metrics")
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT o.symbol, o.signal_metrics
                   FROM intraday_odr_observations o
                   WHERE o.account_scope=%s AND o.session_date=%s
                     AND o.status='CONFIRMED' AND o.alert_sent_at IS NULL
                     AND o.signal_metrics IS NOT NULL
                     AND o.signal_at >= %s - (%s * INTERVAL '1 minute')
                     AND NOT EXISTS (
                         SELECT 1 FROM intraday_odr_alert_deliveries d
                         WHERE d.account_scope=o.account_scope
                           AND d.session_date=o.session_date
                           AND d.symbol=o.symbol
                     )
                   ORDER BY o.signal_at NULLS LAST, o.symbol LIMIT %s""",
                (state._account_scope(), session_date, now, int(max_age_minutes), int(limit)),
            )
            rows = cur.fetchall()
    pending = []
    for raw_row in rows:
        row = _odr_row_to_dict(raw_row, columns)
        snapshot = row.get("signal_metrics")
        if not isinstance(snapshot, Mapping):
            continue
        alert = dict(snapshot)
        alert["symbol"] = str(row.get("symbol") or alert.get("symbol") or "").strip().upper()
        if alert["symbol"]:
            pending.append(alert)
    return pending

def monitor_odr_outcomes(now=None):
    import intraday_state as state
    now=_ny(now)
    expired_watch=0
    if now.time()>=dt_time(16,0):
        with state._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE intraday_odr_observations SET status='EXPIRED',updated_at=NOW() WHERE account_scope=%s AND session_date=%s AND status='WATCH'",(state._account_scope(),now.date()))
                expired_watch=cur.rowcount
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT symbol,entry_price,target_price,stop_loss,COALESCE(signal_at,observed_at) AS signal_at,highest_price,lowest_price FROM intraday_odr_observations WHERE account_scope=%s AND session_date=%s AND status='CONFIRMED'",(state._account_scope(),now.date()))
            rows=cur.fetchall()
    resolved=[]
    outcome_columns=("symbol","entry_price","target_price","stop_loss","signal_at","highest_price","lowest_price")
    for raw_row in rows:
        symbol="UNKNOWN"
        try:
            outcome = _odr_row_to_dict(raw_row, outcome_columns)
            symbol=outcome["symbol"]
            entry=outcome["entry_price"]
            target=outcome["target_price"]
            stop=outcome["stop_loss"]
            signal_at=outcome["signal_at"]
            high_seen=outcome["highest_price"]
            low_seen=outcome["lowest_price"]
            start=_odr_monitor_start(signal_at,now)
            if start is None:
                # A confirmation can occur before the next one-minute bar window opens.
                # Wait for a later monitor cycle instead of issuing an invalid start>=end request.
                continue
            frame,_=fetch_alpaca_bars(symbol,start,now,page_limit=1000,max_pages=2)
            if len(frame):
                frame=frame.loc[frame.index+pd.Timedelta(minutes=1)<=pd.Timestamp(now).tz_convert("UTC")]
            status=None; exit_price=None
            for _,bar in frame.iterrows():
                high_seen=max(float(high_seen or entry),float(bar.High))
                low_seen=min(float(low_seen or entry),float(bar.Low))
                if float(bar.Low)<=float(stop):
                    status,exit_price="STOP_HIT",float(stop)
                    break
                if float(bar.High)>=float(target):
                    status,exit_price="TARGET_HIT",float(target)
                    break
            if status:
                ret=(exit_price/float(entry)-1)*100
                with state._connect() as conn:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE intraday_odr_observations SET status=%s,exit_price=%s,realized_return_pct=%s,highest_price=%s,lowest_price=%s,updated_at=NOW() WHERE account_scope=%s AND session_date=%s AND symbol=%s AND status='CONFIRMED'",(status,exit_price,ret,high_seen,low_seen,state._account_scope(),now.date(),symbol))
                resolved.append({"symbol":symbol,"status":status,"return_pct":round(ret,4)})
            elif now.time()>=dt_time(16,0):
                with state._connect() as conn:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE intraday_odr_observations SET status='EXPIRED',highest_price=%s,lowest_price=%s,updated_at=NOW() WHERE account_scope=%s AND session_date=%s AND symbol=%s AND status='CONFIRMED'",(high_seen,low_seen,state._account_scope(),now.date(),symbol))
                resolved.append({"symbol":symbol,"status":"EXPIRED","return_pct":None})
        except Exception:
            log.exception("ODR outcome monitor failed for %s",symbol)
    return {"success":True,"checked":len(rows),"resolved":resolved,"expired_watch":expired_watch}

def scan_odr_market(symbols, now=None):
    now=_ny(now)
    if now.weekday()>=5 or not (dt_time(9,40)<=now.time()<dt_time(16,0)):
        return {"success":True,"skipped":True,"reason":"Outside ODR window","scanned":0,"watch":0,"confirmed":0,"alerts":[]}
    symbols=list(dict.fromkeys(str(s).strip().upper() for s in symbols if s))[:30]
    start=datetime.combine(now.date(),dt_time(9,30),tzinfo=NY)
    results,alerts,errors=[],[],[]
    for symbol in symbols:
        try:
            frame,_=fetch_alpaca_bars(symbol,start,now,page_limit=1000,max_pages=2)
            if len(frame): frame=frame.loc[frame.index+pd.Timedelta(minutes=1)<=pd.Timestamp(now).tz_convert("UTC")]
            obs=analyze_odr(frame,now=now); obs["symbol"]=symbol; obs["data_bars"]=len(frame)
            log.info(
                "ODR symbol diagnostic symbol=%s status=%s reason=%s data_bars=%s "
                "timestamp=%s dip_pct=%s bars_after_low=%s higher_low=%s "
                "vwap_reclaimed=%s breakout=%s momentum_up=%s trend_bullish_5m=%s "
                "score=%s risk_reward=%s failed_conditions=%s entry=%s target=%s stop=%s",
                symbol, obs.get("status"), obs.get("reason"), obs.get("data_bars"),
                obs.get("timestamp"), obs.get("dip_pct"), obs.get("bars_after_low"),
                obs.get("higher_low"), obs.get("vwap_reclaimed"), obs.get("breakout"),
                obs.get("momentum_up"), obs.get("trend_bullish_5m"), obs.get("score"),
                obs.get("risk_reward"), obs.get("failed_conditions"), obs.get("entry_price"),
                obs.get("target_price"), obs.get("stop_loss"),
            )
            if obs["status"] in ("WATCH","CONFIRMED"):
                saved=save_odr_observation(symbol,obs,now)
                if saved.get("alert_required"): alerts.append(obs)
            results.append(obs)
        except Exception as exc:
            log.exception("ODR scan failed for %s",symbol); errors.append({"symbol":symbol,"error":str(exc)[:300]})
    return {"success":not errors or bool(results),"skipped":False,"scanned":len(results)+len(errors),
            "watch":sum(x["status"]=="WATCH" for x in results),"confirmed":sum(x["status"]=="CONFIRMED" for x in results),
            "alerts":alerts,"results":results,"errors":errors,"feed":FEED,"execution_mode":"READ_ONLY","orders_submitted":0}


def format_odr_alert(obs, signal=None):
    """Compact user-facing ODR alert; only BUY and STRONG BUY are deliverable."""
    if signal not in ("BUY", "STRONG BUY"):
        return ""
    return "\n".join([
        "🟢 " + signal,
        str(obs.get("symbol", "N/A")),
        "Entry: " + str(obs.get("entry_price")),
        "Target: " + str(obs.get("target_price")),
        "Stop: " + str(obs.get("stop_loss")),
    ])

def _simulate_odr_exit(day, entry_i, entry_fill, stop, target, cost_rate, max_bars=None):
    """Replay one exit policy on the same entry; stop wins when stop and target touch together."""
    status = "EXPIRED"
    exit_raw = float(day.Close.iloc[-1])
    exit_i = len(day) - 1
    final_i = len(day) - 1
    if max_bars is not None:
        final_i = min(final_i, entry_i + int(max_bars) - 1)
    for j in range(entry_i, final_i + 1):
        bar = day.iloc[j]
        if float(bar.Low) <= stop:
            status, exit_raw, exit_i = "STOP_HIT", float(stop), j
            break
        if float(bar.High) >= target:
            status, exit_raw, exit_i = "TARGET_HIT", float(target), j
            break
        if max_bars is not None and j - entry_i + 1 >= int(max_bars):
            status, exit_raw, exit_i = "TIME_EXIT", float(bar.Close), j
            break
    if status == "EXPIRED" and max_bars is not None and final_i < len(day) - 1:
        status, exit_raw, exit_i = "TIME_EXIT", float(day.Close.iloc[final_i]), final_i
    exit_fill = exit_raw * (1 - cost_rate)
    net_return = (exit_fill / float(entry_fill) - 1) * 100
    window = day.iloc[entry_i:exit_i + 1]
    mfe = (float(window.High.max()) / float(entry_fill) - 1) * 100
    mae = (float(window.Low.min()) / float(entry_fill) - 1) * 100
    return {
        "status": status,
        "return_pct": round(net_return, 5),
        "mfe_pct": round(mfe, 5),
        "mae_pct": round(mae, 5),
        "bars_held": exit_i - entry_i + 1,
    }


def _summarize_odr_exit_variants(variant_trades):
    summary = {}
    for name, trades in variant_trades.items():
        resolved = [x for x in trades if x["status"] in ("TARGET_HIT", "STOP_HIT")]
        targets = sum(x["status"] == "TARGET_HIT" for x in trades)
        stops = sum(x["status"] == "STOP_HIT" for x in trades)
        returns = [x["return_pct"] for x in trades]
        summary[name] = {
            "trades": len(trades),
            "targets": targets,
            "stops": stops,
            "time_exits": sum(x["status"] == "TIME_EXIT" for x in trades),
            "expired": sum(x["status"] == "EXPIRED" for x in trades),
            "resolved_win_rate_pct": round(targets / len(resolved) * 100, 3) if resolved else None,
            "average_net_return_pct": round(sum(returns) / len(returns), 5) if returns else None,
            "expectancy_resolved_pct": round(sum(x["return_pct"] for x in resolved) / len(resolved), 5) if resolved else None,
            "average_mfe_pct": round(sum(x["mfe_pct"] for x in trades) / len(trades), 5) if trades else None,
            "average_bars_held": round(sum(x["bars_held"] for x in trades) / len(trades), 2) if trades else None,
        }
    return summary




def _summarize_odr_signal_filter(trades):
    """Summarize a diagnostic subset of identical historical entries and exits."""
    resolved = [x for x in trades if x.get("status") in ("TARGET_HIT", "STOP_HIT")]
    returns = [float(x["return_pct"]) for x in trades if x.get("return_pct") is not None]
    cumulative = peak = max_drawdown = 0.0
    for trade in sorted(trades, key=lambda x: (x.get("session_date", ""), x.get("signal_at", ""), x.get("symbol", ""))):
        cumulative += float(trade.get("return_pct") or 0.0)
        peak = max(peak, cumulative)
        max_drawdown = min(max_drawdown, cumulative - peak)
    targets = sum(x.get("status") == "TARGET_HIT" for x in resolved)
    return {
        "trades": len(trades),
        "resolved": len(resolved),
        "targets": targets,
        "stops": sum(x.get("status") == "STOP_HIT" for x in resolved),
        "win_rate_pct": round(targets / len(resolved) * 100, 3) if resolved else None,
        "average_net_return_pct": round(sum(returns) / len(returns), 5) if returns else None,
        "expectancy_resolved_pct": round(sum(float(x["return_pct"]) for x in resolved) / len(resolved), 5) if resolved else None,
        "average_mfe_pct": round(sum(float(x.get("mfe_pct") or 0) for x in trades) / len(trades), 5) if trades else None,
        "average_mae_pct": round(sum(float(x.get("mae_pct") or 0) for x in trades) / len(trades), 5) if trades else None,
        "max_drawdown_pct": round(max_drawdown, 5),
        "symbols": len({x.get("symbol") for x in trades}),
        "sessions": len({x.get("session_date") for x in trades}),
    }


def _odr_signal_filter_analysis(trades):
    """Paired, exploratory signal-filter study; never changes production eligibility."""
    filters = {
        "baseline_all_confirmed": lambda x: True,
        "trend_5m_bullish": lambda x: x.get("trend_bullish_5m_at_signal") is True,
        "rsi_at_most_65": lambda x: x.get("rsi_at_signal") is not None and float(x["rsi_at_signal"]) <= 65,
        "rsi_at_most_70": lambda x: x.get("rsi_at_signal") is not None and float(x["rsi_at_signal"]) <= 70,
        "trend_5m_and_rsi_at_most_65": lambda x: x.get("trend_bullish_5m_at_signal") is True and x.get("rsi_at_signal") is not None and float(x["rsi_at_signal"]) <= 65,
        "trend_5m_and_rsi_at_most_70": lambda x: x.get("trend_bullish_5m_at_signal") is True and x.get("rsi_at_signal") is not None and float(x["rsi_at_signal"]) <= 70,
    }
    session_dates = sorted({str(x.get("session_date")) for x in trades if x.get("session_date")})
    split_index = max(1, int(len(session_dates) * 0.7)) if len(session_dates) >= 2 else len(session_dates)
    train_dates = set(session_dates[:split_index])
    test_dates = set(session_dates[split_index:])
    results = {}
    for name, predicate in filters.items():
        subset = [trade for trade in trades if predicate(trade)]
        train = [trade for trade in subset if str(trade.get("session_date")) in train_dates]
        test = [trade for trade in subset if str(trade.get("session_date")) in test_dates]
        results[name] = {
            **_summarize_odr_signal_filter(subset),
            "chronological_validation": {
                "method": "first 70% of unique sessions train; final 30% held out",
                "train": _summarize_odr_signal_filter(train),
                "out_of_sample": _summarize_odr_signal_filter(test),
                "sufficient_sessions": len(train_dates) >= 3 and len(test_dates) >= 2,
            },
        }
    return results


def backtest_odr_symbol(symbol, frame, progress_callback=None):
    """Six-month simulation with optional per-session progress; trading rules remain unchanged."""
    df=_clean(frame,history=True)
    if df is None:
        return {"symbol":symbol,"trades":[],"sessions":0,"bars":0}
    if not math.isfinite(SLIPPAGE_BPS) or not math.isfinite(FEE_BPS) or SLIPPAGE_BPS<0 or FEE_BPS<0:
        raise ValueError("Backtest slippage/fee basis points must be finite and non-negative")
    cost_rate=(SLIPPAGE_BPS+FEE_BPS)/10000.0
    ny=df.index.tz_convert(NY)
    temp=df.copy()
    temp["_session"]=ny.date
    trades=[]
    variant_trades = {
        "baseline": [], "target_1r": [], "target_1_25r": [], "target_1_5r": [],
        "stop_1_25x": [], "stop_1_5x": [],
        "time_exit_15m": [], "time_exit_30m": [], "time_exit_45m": [],
    }
    sessions=list(temp.groupby("_session",sort=True))
    total_sessions=len(sessions)

    def emit_session_progress(day_date, session_index):
        if progress_callback:
            try:
                progress_callback({
                    "event":"backtest_session_complete",
                    "completed_sessions":session_index,
                    "total_sessions":total_sessions,
                    "current_session":str(day_date),
                    "trades_found":len(trades),
                })
            except Exception:
                log.exception("ODR backtest session progress callback failed for %s", symbol)

    for session_index,(day_date,day) in enumerate(sessions,start=1):
        day=day.drop(columns=["_session"])
        if len(day)<20:
            emit_session_progress(day_date,session_index)
            continue
        signal=None
        signal_i=None
        entry_i=None
        entry_raw=None
        entry_fill=None
        stop=target=None
        # Production ODR is evaluated every five minutes; replay the same cadence.
        for i in range(15,len(day)-1,5):
            candidate=analyze_odr(day.iloc[:i+1])
            if candidate.get("status")!="CONFIRMED":
                continue
            candidate_entry=float(day.Open.iloc[i+1])
            candidate_fill=candidate_entry*(1+cost_rate)
            candidate_stop=float(candidate["stop_loss"])
            candidate_target=float(candidate["target_price"])
            if not (candidate_stop<candidate_fill<candidate_target):
                continue
            if (candidate_target-candidate_fill)/(candidate_fill-candidate_stop)<2.0:
                continue
            signal,signal_i,entry_i=candidate,i,i+1
            entry_raw,entry_fill=candidate_entry,candidate_fill
            stop,target=candidate_stop,candidate_target
            break
        if signal is None:
            emit_session_progress(day_date,session_index)
            continue
        status="EXPIRED"
        exit_raw=float(day.Close.iloc[-1])
        exit_i=len(day)-1
        for j in range(entry_i,len(day)):
            bar=day.iloc[j]
            # If stop and target are both touched in one 1m candle, stop wins.
            if float(bar.Low)<=stop:
                status,exit_raw,exit_i="STOP_HIT",stop,j
                break
            if float(bar.High)>=target:
                status,exit_raw,exit_i="TARGET_HIT",target,j
                break
        exit_fill=exit_raw*(1-cost_rate)
        window=day.iloc[entry_i:exit_i+1]
        mfe=((float(window.High.max())/entry_raw)-1)*100
        mae=((float(window.Low.min())/entry_raw)-1)*100
        gross_return=((exit_raw/entry_raw)-1)*100
        net_return=((exit_fill/entry_fill)-1)*100
        trades.append({
            "symbol":symbol,"session_date":str(day_date),
            "signal_at":day.index[signal_i].isoformat(),
            "entry_at":day.index[entry_i].isoformat(),
            "signal_close":float(signal.get("last_price")),
            "entry":round(entry_fill,6),"raw_entry_open":round(entry_raw,6),
            "target":target,"stop":stop,"exit":round(exit_fill,6),
            "raw_exit_trigger":round(exit_raw,6),"status":status,
            "gross_return_pct":round(gross_return,5),
            "return_pct":round(net_return,5),
            "mfe_pct":round(mfe,5),"mae_pct":round(mae,5),
            "bars_held":exit_i-entry_i+1,
            "time_to_target_minutes":(exit_i-entry_i+1) if status=="TARGET_HIT" else None,
            "score":signal.get("score"),
            "confidence_bucket":("70-79" if signal.get("score",0)<80 else "80-89" if signal.get("score",0)<90 else "90-100"),
            # Immutable entry-time features enable valid post-hoc filter studies.
            "rsi_at_signal":signal.get("rsi"),
            "trend_bullish_5m_at_signal":signal.get("trend_bullish_5m"),
            "ifvg_reclaimed_at_signal":signal.get("ifvg_reclaimed"),
            "higher_low_at_signal":signal.get("higher_low"),
            "vwap_reclaimed_at_signal":signal.get("vwap_reclaimed"),
            "breakout_at_signal":signal.get("breakout"),
            "momentum_up_at_signal":signal.get("momentum_up"),
            "dip_pct_at_signal":signal.get("dip_pct"),
            "risk_reward_at_signal":signal.get("risk_reward"),
        })
        risk = entry_fill - stop
        variant_specs = {
            "baseline": (stop, target, None),
            "target_1r": (stop, entry_fill + risk, None),
            "target_1_25r": (stop, entry_fill + 1.25 * risk, None),
            "target_1_5r": (stop, entry_fill + 1.5 * risk, None),
            "stop_1_25x": (entry_fill - 1.25 * risk, target, None),
            "stop_1_5x": (entry_fill - 1.5 * risk, target, None),
            "time_exit_15m": (stop, target, 15),
            "time_exit_30m": (stop, target, 30),
            "time_exit_45m": (stop, target, 45),
        }
        for variant_name, (variant_stop, variant_target, max_bars) in variant_specs.items():
            variant_trades[variant_name].append(
                _simulate_odr_exit(day, entry_i, entry_fill, variant_stop, variant_target, cost_rate, max_bars)
            )
        emit_session_progress(day_date,session_index)
    return {"symbol":symbol,"trades":trades,
            "exit_variant_analysis":_summarize_odr_exit_variants(variant_trades),
            "signal_filter_analysis":_odr_signal_filter_analysis(trades),
            "sessions":int(temp["_session"].nunique()),"bars":len(df)}


def save_odr_backtest_symbol(job_id, symbol, status, coverage=None, result=None):
    """Persist completed ODR backtest results per symbol across service restarts."""
    import intraday_state as state
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO intraday_odr_backtest_symbols(job_id,symbol,status,coverage,result,updated_at)
                VALUES(%s,%s,%s,%s::jsonb,%s::jsonb,NOW())
                ON CONFLICT(job_id,symbol) DO UPDATE SET status=EXCLUDED.status,
                coverage=EXCLUDED.coverage,result=EXCLUDED.result,updated_at=NOW()""",
                (str(job_id),str(symbol).upper(),str(status),
                 json.dumps(coverage or {},default=str),json.dumps(result or {},default=str))
            )
    return True


def _odr_backtest_record(row):
    """Normalize psycopg mapping rows and positional tuple rows."""
    record = _odr_row_to_dict(row, ("status", "coverage", "result", "updated_at"))
    if record is None:
        return None
    return {key: record.get(key) for key in ("status", "coverage", "result", "updated_at")}


def get_odr_backtest_symbol(job_id, symbol):
    import intraday_state as state
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT status,coverage,result,updated_at FROM intraday_odr_backtest_symbols WHERE job_id=%s AND symbol=%s",
                        (str(job_id),str(symbol).upper()))
            row=cur.fetchone()
    return _odr_backtest_record(row)


def _merge_odr_exit_variant_summaries(per_symbol_results):
    names = (
        "baseline", "target_1r", "target_1_25r", "target_1_5r",
        "stop_1_25x", "stop_1_5x",
        "time_exit_15m", "time_exit_30m", "time_exit_45m",
    )
    merged = {}
    for name in names:
        parts = [x.get("exit_variant_analysis", {}).get(name, {}) for x in per_symbol_results]
        trades = sum(int(x.get("trades", 0)) for x in parts)
        resolved = sum(int(x.get("targets", 0)) + int(x.get("stops", 0)) for x in parts)
        targets = sum(int(x.get("targets", 0)) for x in parts)
        def weighted(field, weight_field):
            values = [(float(x[field]), int(x.get(weight_field, 0))) for x in parts
                      if x.get(field) is not None and int(x.get(weight_field, 0)) > 0]
            denom = sum(w for _, w in values)
            return round(sum(v * w for v, w in values) / denom, 5) if denom else None
        merged[name] = {
            "trades": trades,
            "targets": targets,
            "stops": sum(int(x.get("stops", 0)) for x in parts),
            "time_exits": sum(int(x.get("time_exits", 0)) for x in parts),
            "expired": sum(int(x.get("expired", 0)) for x in parts),
            "resolved_win_rate_pct": round(targets / resolved * 100, 3) if resolved else None,
            "average_net_return_pct": weighted("average_net_return_pct", "trades"),
            "expectancy_resolved_pct": None,
            "average_mfe_pct": weighted("average_mfe_pct", "trades"),
            "average_bars_held": weighted("average_bars_held", "trades"),
        }
        expectancy_parts = [
            (x.get("expectancy_resolved_pct"), int(x.get("targets", 0)) + int(x.get("stops", 0)))
            for x in parts if x.get("expectancy_resolved_pct") is not None
            and int(x.get("targets", 0)) + int(x.get("stops", 0)) > 0
        ]
        denom = sum(w for _, w in expectancy_parts)
        merged[name]["expectancy_resolved_pct"] = (
            round(sum(float(v) * w for v, w in expectancy_parts) / denom, 5) if denom else None
        )
    return merged


def run_odr_six_month_backtest(symbols, now=None, progress_callback=None, feed=None):
    """Run the unchanged ODR simulation with an explicitly selectable historical feed."""
    selected_feed = _resolve_feed(feed)
    now=_ny(now)
    symbols=list(dict.fromkeys(str(s).strip().upper() for s in symbols if s))[:30]
    per,errors=[],[]
    total=len(symbols)
    for index,symbol in enumerate(symbols, start=1):
        symbol_error=None
        coverage_ok=False
        symbol_trades=0
        coverage={}
        result=None
        try:
            if progress_callback:
                progress_callback({"event":"symbol_started","completed":index-1,"total":total,
                                   "current_symbol":symbol,"phase":"history_download",
                                   "coverage_ok":False,"symbol_trades":0})
            log.info("ODR backtest symbol started %s/%s symbol=%s", index, total, symbol)
            frame,coverage=fetch_alpaca_1m_history(
                symbol,now,HISTORY_DAYS,
                progress_callback=(lambda event: progress_callback({
                    **event,"completed":index-1,"total":total,"current_symbol":symbol,
                    "phase":"history_download","coverage_ok":False,"symbol_trades":0
                })) if progress_callback else None,
                feed=selected_feed,
            )
            coverage_ok=bool(coverage.get("coverage_complete"))
            if not coverage_ok:
                errors.append(coverage)
                symbol_error=coverage.get("error") or "Insufficient six-month coverage"
            else:
                def on_backtest_progress(event):
                    if progress_callback:
                        progress_callback({
                            **event,"completed":index-1,"total":total,
                            "current_symbol":symbol,"phase":"backtest",
                            "coverage_ok":True,"symbol_trades":event.get("trades_found",0),
                        })
                result=backtest_odr_symbol(
                    symbol,frame,
                    progress_callback=on_backtest_progress if progress_callback else None,
                )
                result["coverage"]=coverage
                per.append(result)
                symbol_trades=len(result.get("trades",[]))
        except Exception as exc:
            log.exception("ODR backtest failed for %s",symbol)
            symbol_error=str(exc)[:400]
            errors.append({"symbol":symbol,"error":symbol_error})
        finally:
            progress={
                "event":"symbol_complete",
                "completed":index,"total":total,"current_symbol":symbol,
                "coverage_ok":coverage_ok,"symbol_trades":symbol_trades,
                "error":symbol_error,
                "coverage":coverage if "coverage" in locals() else {},
                "result":result if "result" in locals() and coverage_ok else None,
                "phase":"symbol_complete",
            }
            log.info("ODR backtest progress %s/%s symbol=%s coverage_ok=%s trades=%s error=%s",
                     index,total,symbol,coverage_ok,symbol_trades,symbol_error or "-")
            if progress_callback:
                try:
                    progress_callback(progress)
                except Exception:
                    log.exception("ODR backtest progress callback failed for %s",symbol)
    trades=[t for x in per for t in x["trades"]]
    resolved=[t for t in trades if t["status"] in ("TARGET_HIT","STOP_HIT")]
    wins=[t for t in resolved if t["status"]=="TARGET_HIT"]
    stops=[t for t in resolved if t["status"]=="STOP_HIT"]
    returns=[t["return_pct"] for t in trades]
    mfe=[t["mfe_pct"] for t in trades]
    mae=[t["mae_pct"] for t in trades]
    target_times=[t["time_to_target_minutes"] for t in wins if t.get("time_to_target_minutes") is not None]
    confidence={}
    for bucket in ("70-79","80-89","90-100"):
        subset=[t for t in trades if t.get("confidence_bucket")==bucket]
        subset_resolved=[t for t in subset if t["status"] in ("TARGET_HIT","STOP_HIT")]
        subset_wins=[t for t in subset_resolved if t["status"]=="TARGET_HIT"]
        confidence[bucket]={
            "trades":len(subset),
            "targets":len(subset_wins),
            "stops":len(subset_resolved)-len(subset_wins),
            "expired":sum(t["status"]=="EXPIRED" for t in subset),
            "win_rate_pct":round(len(subset_wins)/len(subset_resolved)*100,3) if subset_resolved else None,
            "expectancy_pct":round(sum(t["return_pct"] for t in subset_resolved)/len(subset_resolved),5) if subset_resolved else None,
        }
    return {
        "success":bool(per) and not errors,
        "period_days":HISTORY_DAYS,"feed":selected_feed,
        "symbols_requested":len(symbols),"symbols_backtested":len(per),
        "coverage_errors":errors,
        "total_trades":len(trades),"resolved_trades":len(resolved),
        "target_hits":len(wins),"stop_hits":len(stops),
        "failed_signal_rate_pct":round(len(stops)/len(resolved)*100,3) if resolved else None,
        "expired":sum(t["status"]=="EXPIRED" for t in trades),
        "win_rate_pct":round(len(wins)/len(resolved)*100,3) if resolved else None,
        "average_return_pct":round(sum(returns)/len(returns),5) if returns else None,
        "expectancy_pct_per_trade":round(sum(t["return_pct"] for t in resolved)/len(resolved),5) if resolved else None,
        "average_mfe_pct":round(sum(mfe)/len(mfe),5) if mfe else None,
        "average_mae_pct":round(sum(mae)/len(mae),5) if mae else None,
        "average_time_to_target_minutes":round(sum(target_times)/len(target_times),2) if target_times else None,
        "confidence_breakdown":confidence,
        "exit_variant_analysis":_merge_odr_exit_variant_summaries(per),
        "signal_filter_analysis":_odr_signal_filter_analysis(trades),
        "slippage_bps_per_side":SLIPPAGE_BPS,
        "fee_bps_per_side":FEE_BPS,
        "trades":trades,"per_symbol":per,
        "methodology":{
            "lookahead":False,
            "scan_cadence":"Every five minutes, matching production ODR scan cadence",
            "entry":"Next 1-minute bar open after confirmed signal",
            "costs":"Configured slippage and fees applied on both entry and exit",
            "same_bar_target_stop":"STOP_HIT takes precedence",
            "failed_signal_proxy":"STOP_HIT rate among resolved confirmations; not a claim about every false WATCH",
            "unresolved":"Expired at session close and excluded from resolved win rate",
            "exit_variants":"Exploratory paired replay on identical confirmed entries: baseline, 1R/1.25R/1.5R targets, 1.25x/1.5x wider structural stop distances, and 15/30/45-minute time exits. Entry signals are unchanged; stop takes precedence when stop and target touch in the same 1m bar. These are diagnostic scenarios, not approved strategy changes.",
        },
        "execution_mode":"READ_ONLY","orders_submitted":0,
    }

