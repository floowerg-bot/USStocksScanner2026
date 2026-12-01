import os, json, html, logging, threading, time, uuid
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import requests
import pandas as pd
import yfinance as yf
import psycopg
from psycopg.types.json import Jsonb
from flask import Flask, request

# ==================================================
# US STOCKS SCANNER V10 - Render Webhook + Neon
# Preserves V9 technical entry rules and AAOIFI eligibility.
# ==================================================
app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}" if TELEGRAM_TOKEN else ""
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
MIZAN_URL = "https://askmizan.com/api/v1/screen/{}"
DEFAULT_VALIDITY_DAYS, MAX_VALIDITY_DAYS = 6, 10
MAX_ALERTS, SHARIA_CACHE_HOURS = 10, 24
WATCH_SCAN_HOUR, WATCH_SCAN_MINUTE = 16, 15
NY = ZoneInfo("America/New_York")
scan_lock = threading.Lock()
database_lock = threading.RLock()
scheduler_started = False

# -------------------- Neon database --------------------
def get_database_url():
    value = os.getenv("DATABASE_URL", "").strip().strip('"').strip("'")
    if not value:
        raise RuntimeError("DATABASE_URL is missing. Check Render Environment Variables.")
    if value.startswith("postgres://"):
        value = value.replace("postgres://", "postgresql://", 1)
    return value

def db_connect():
    return psycopg.connect(get_database_url(), connect_timeout=20, sslmode="require")

def normalize_record(record):
    r = dict(record)
    r.setdefault("id", str(uuid.uuid4()))
    r["symbol"] = str(r.get("symbol", "")).upper()
    entry = float(r.get("entry_price", r.get("entry", r.get("price", 0))) or 0)
    r["entry_price"] = entry
    r.setdefault("target_price", r.get("target", round(entry * 1.10, 2) if entry else 0))
    r.setdefault("stop_price", r.get("stop", round(entry * .95, 2) if entry else 0))
    r["target_price"] = float(r.get("target_price") or 0)
    r["stop_price"] = float(r.get("stop_price") or 0)
    r.update(entry=entry, target=r["target_price"], stop=r["stop_price"])
    r.setdefault("price", entry); r.setdefault("current_price", entry)
    r.setdefault("target_pct", 10.0); r.setdefault("stop_pct", 5.0)
    r.setdefault("status", "ACTIVE")
    r.setdefault("created_at", datetime.now(timezone.utc).isoformat())
    r.setdefault("updated_at", datetime.now(timezone.utc).isoformat())
    r.setdefault("validity_days", DEFAULT_VALIDITY_DAYS)
    r.setdefault("valid_trading_days", DEFAULT_VALIDITY_DAYS)
    r.setdefault("max_validity_days", MAX_VALIDITY_DAYS)
    r.setdefault("trading_days_elapsed", 0)
    r.setdefault("days_remaining", DEFAULT_VALIDITY_DAYS)
    r.setdefault("extended", False); r.setdefault("extension_count", 0)
    r.setdefault("profit_loss_pct", 0.0); r.setdefault("result", None)
    r.setdefault("entry_session", None)
    r.setdefault("last_checked_session", None)
    r.setdefault("alert_flags", {})
    return r

def initialize_database():
    with database_lock, db_connect() as conn, conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS recommendations (
            id TEXT PRIMARY KEY, symbol TEXT NOT NULL, status TEXT NOT NULL,
            record_data JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_recommendations_symbol ON recommendations(symbol)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_recommendations_status ON recommendations(status)")
        cur.execute("SELECT COUNT(*) FROM recommendations")
        count = cur.fetchone()[0]
        if count == 0:
            legacy = os.getenv("RECOMMENDATIONS_FILE", "recommendations.json")
            if os.path.exists(legacy):
                try:
                    with open(legacy, encoding="utf-8") as f: old_records = json.load(f)
                    if isinstance(old_records, dict): old_records = list(old_records.values())
                    for old in old_records if isinstance(old_records, list) else []:
                        if isinstance(old, dict):
                            r = normalize_record(old)
                            cur.execute("INSERT INTO recommendations(id,symbol,status,record_data) VALUES(%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING", (r["id"],r["symbol"],r["status"],Jsonb(r)))
                    logger.info("Legacy recommendations migration completed")
                except Exception: logger.exception("Legacy migration failed")
    n = len(load_recommendations())
    logger.info("Neon initialized; recommendations=%s", n)
    return n

def load_recommendations():
    with db_connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT record_data FROM recommendations ORDER BY created_at DESC")
        rows = cur.fetchall()
    out = []
    for (data,) in rows:
        if isinstance(data, str): data = json.loads(data)
        if isinstance(data, dict): out.append(normalize_record(data))
    return out

def save_recommendation(record):
    r = normalize_record(record)
    with db_connect() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO recommendations(id,symbol,status,record_data,updated_at)
            VALUES(%s,%s,%s,%s,NOW()) ON CONFLICT(id) DO UPDATE SET
            symbol=EXCLUDED.symbol,status=EXCLUDED.status,record_data=EXCLUDED.record_data,updated_at=NOW()""",
            (r["id"],r["symbol"],r["status"],Jsonb(r)))
    return r

def create_recommendation(data):
    symbol = str(data.get("symbol", "")).upper()
    if not symbol: return None, "INVALID_SYMBOL"
    if str(data.get("signal", "")).upper() != "STRONG BUY": return None, "SIGNAL_NOT_ELIGIBLE"
    if str(data.get("sharia", "UNKNOWN")).upper() != "HALAL": return None, "SHARIA_NOT_ELIGIBLE"
    price = float(data.get("price") or 0)
    if price <= 0: return None, "INVALID_PRICE"
    with database_lock:
        for old in load_recommendations():
            if old["symbol"] == symbol and old["status"] == "ACTIVE": return old, "ALREADY_ACTIVE"
        now = datetime.now(timezone.utc).isoformat()
        r = normalize_record({"id":str(uuid.uuid4()),"symbol":symbol,"signal":"STRONG BUY","markets":data.get("markets",[]),"sharia":"HALAL","score":data.get("score",0),"entry_price":price,"target_price":round(price*1.10,2),"stop_price":round(price*.95,2),"price":price,"current_price":price,"status":"ACTIVE","created_at":now,"updated_at":now,"validity_days":6,"valid_trading_days":6,"max_validity_days":10,"trading_days_elapsed":0,"days_remaining":6,"entry_session":datetime.now(NY).date().isoformat(),"last_checked_session":datetime.now(NY).date().isoformat(),"alert_flags":{}})
        save_recommendation(r)
        return r, "CREATED"

def trading_days_between(start_value, end_value):
    try:
        start = pd.Timestamp(start_value).date(); end = pd.Timestamp(end_value).date()
        if end <= start: return 0
        return max(0, len(pd.bdate_range(start=start + timedelta(days=1), end=end)))
    except Exception: return 0

# -------------------- JSON persistence --------------------
CHAT_FILE="chats.json"; POSITIONS_FILE="positions.json"; SHARIA_CACHE_FILE="sharia_cache.json"
WATCHLIST_FILE="watchlist.json"; WATCH_STATE_FILE="watch_alert_state.json"; WATCH_SCHEDULE_FILE="watch_schedule.json"
LANGUAGE_FILE="user_languages.json"; PENDING_ANALYSIS_FILE="pending_analysis.json"

def load_json(filename, default):
    try:
        with open(filename, encoding="utf-8") as f: return json.load(f)
    except (OSError, json.JSONDecodeError): return default

def save_json(filename, data):
    tmp=filename+".tmp"
    try:
        with open(tmp,"w",encoding="utf-8") as f:
            json.dump(data,f,ensure_ascii=False,indent=2); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,filename)
    except Exception: logger.exception("Could not save %s",filename)

chat_ids=load_json(CHAT_FILE,[]); positions=load_json(POSITIONS_FILE,{})
sharia_cache=load_json(SHARIA_CACHE_FILE,{}); watchlists=load_json(WATCHLIST_FILE,{})
watch_alert_state=load_json(WATCH_STATE_FILE,{}); watch_schedule=load_json(WATCH_SCHEDULE_FILE,{})
user_languages=load_json(LANGUAGE_FILE,{}); pending_analysis=load_json(PENDING_ANALYSIS_FILE,{})
latest_results={}

# -------------------- Telegram --------------------
def telegram_request(method,payload):
    if not TELEGRAM_TOKEN: return None
    try:
        response=requests.post(f"{TELEGRAM_API}/{method}",json=payload,timeout=25); response.raise_for_status()
        result=response.json()
        if not result.get("ok"): logger.error("Telegram API error: %s",result)
        return result
    except Exception: logger.exception("Telegram request failed"); return None

def send_message(chat_id,message,reply_markup=None,parse_mode=None):
    p={"chat_id":chat_id,"text":message,"disable_web_page_preview":True}
    if reply_markup: p["reply_markup"]=reply_markup
    if parse_mode: p["parse_mode"]=parse_mode
    return telegram_request("sendMessage",p)

def answer_callback(callback_id,text=""):
    telegram_request("answerCallbackQuery",{"callback_query_id":callback_id,"text":text,"show_alert":False})

def register_chat(chat_id):
    v=str(chat_id)
    if v not in chat_ids: chat_ids.append(v); save_json(CHAT_FILE,chat_ids)

def broadcast(message):
    for cid in list(chat_ids): send_message(cid,message)

def language_of(chat_id): return user_languages.get(str(chat_id),"ar")

# -------------------- Watchlist --------------------
def get_watchlist(chat_id): return watchlists.get(str(chat_id),[])
def add_to_watchlist(chat_id,symbol):
    key=str(chat_id); watchlists.setdefault(key,[])
    if symbol not in watchlists[key]: watchlists[key].append(symbol); save_json(WATCHLIST_FILE,watchlists); return True
    return False

def send_watchlist(chat_id):
    items=get_watchlist(chat_id)
    if not items: send_message(chat_id,"⭐ قائمة المراقبة فارغة حالياً." if language_of(chat_id)=="ar" else "Your watchlist is empty."); return
    send_message(chat_id,"⭐ قائمة الأسهم للمراقبة\n\n"+"\n".join("• "+s for s in items))

# -------------------- AAOIFI / Mizan --------------------
def check_sharia(symbol):
    now=datetime.now(timezone.utc).timestamp(); cached=sharia_cache.get(symbol)
    if cached:
        try:
            age=(now-float(cached["timestamp"]))/3600
            if age<SHARIA_CACHE_HOURS and cached.get("status") in ("HALAL","HARAM"): return cached["status"]
        except Exception: pass
    try:
        res=requests.get(MIZAN_URL.format(symbol),headers={"User-Agent":"Mozilla/5.0"},timeout=20); res.raise_for_status(); data=res.json(); status=None
        for screen in data.get("screens",[]):
            if isinstance(screen,dict) and str(screen.get("standard"," ")).upper()=="AAOIFI":
                status="HALAL" if screen.get("compliant") is True else "HARAM" if screen.get("compliant") is False else None; break
        if status is None:
            val=str(data.get("by_standard",{}).get("AAOIFI"," ")).lower()
            status="HALAL" if val in ("pass","compliant") else "HARAM" if val in ("fail","non-compliant") else None
        if status not in ("HALAL","HARAM"): return "UNKNOWN"
        sharia_cache[symbol]={"status":status,"timestamp":now}; save_json(SHARIA_CACHE_FILE,sharia_cache); return status
    except Exception: logger.exception("Mizan check failed for %s",symbol); return "UNKNOWN"

def sharia_label(status): return {"HALAL":"🟢 شرعي","HARAM":"🔴 غير شرعي","UNKNOWN":"🟡 غير محسوم"}.get(status,"🟡 غير محسوم")

# -------------------- Market universe --------------------
def get_nasdaq_symbols():
    url="https://api.nasdaq.com/api/quote/list-type/nasdaq100"; headers={"User-Agent":"Mozilla/5.0","Accept":"application/json, text/plain, */*","Origin":"https://www.nasdaq.com","Referer":"https://www.nasdaq.com/"}
    try:
        res=requests.get(url,headers=headers,timeout=20); res.raise_for_status(); d=res.json().get("data",{}); rows=d.get("rows",[])
        if not rows and isinstance(d.get("data"),dict): rows=d["data"].get("rows",[])
        symbols=sorted({x["symbol"].strip().replace(".","-") for x in rows if x.get("symbol")})
        if len(symbols)>=90: return symbols
    except Exception: logger.exception("Nasdaq constituents request failed")
    return ["AAPL","MSFT","NVDA","AMZN","META","GOOGL","GOOG","AVGO","TSLA","COST","NFLX","AMD","PEP","ADBE","CSCO","TMUS","LIN","QCOM","INTU","TXN","AMGN","ISRG","BKNG","HON","AMAT","VRTX","PANW","ADP","GILD","SBUX"]

def get_dow_symbols():
    try:
        tables=pd.read_html("https://en.wikipedia.org/wiki/Dow_Jones_Industrial_Average",storage_options={"User-Agent":"Mozilla/5.0"})
        for t in tables:
            col=next((c for c in t.columns if str(c).strip().lower() in ("symbol","ticker")),None)
            if col is not None:
                syms=sorted({str(v).strip().replace(".","-") for v in t[col].dropna() if str(v).strip().lower() not in ("symbol","ticker")})
                if 25<=len(syms)<=35:return syms
    except Exception: logger.exception("Dow constituents request failed")
    return ["AAPL","AMGN","AMZN","AXP","BA","CAT","CRM","CSCO","CVX","DIS","GS","HD","HON","IBM","JNJ","JPM","KO","MCD","MMM","MRK","MSFT","NKE","NVDA","PG","SHW","TRV","UNH","V","VZ","WMT"]

def get_market_universe():
    u={}
    for s in get_nasdaq_symbols():u.setdefault(s,[]).append("NASDAQ-100")
    for s in get_dow_symbols():u.setdefault(s,[]).append("DOW JONES")
    return u

def market_label(item): return " + ".join(item.get("markets",[])) or "WATCHLIST"

# -------------------- Technical analysis: V9 rules unchanged --------------------
def normalize_data(df):
    if df is None or df.empty:return None
    if isinstance(df.columns,pd.MultiIndex):df.columns=[c[0] if isinstance(c,tuple) else c for c in df.columns]
    required=["Close","High","Low","Volume"]
    if not all(c in df.columns for c in required):return None
    return df.dropna(subset=["Close","High"])

def get_completed_data(df):
    if df is None or df.empty:return None
    try:
        now=datetime.now(NY); in_session=now.weekday()<5 and (now.hour,now.minute)>=(9,30) and (now.hour,now.minute)<(16,0)
        last=pd.Timestamp(df.index[-1])
        if last.tzinfo is not None:last=last.tz_convert(NY)
        if in_session and last.date()==now.date() and len(df)>60:return df.iloc[:-1]
    except Exception:logger.exception("Completed candle check failed")
    return df

def calculate_rsi(series,period=14):
    delta=series.diff(); gain=delta.clip(lower=0); loss=-delta.clip(upper=0)
    ag=gain.ewm(alpha=1/period,min_periods=period,adjust=False).mean(); al=loss.ewm(alpha=1/period,min_periods=period,adjust=False).mean()
    rs=ag/al.replace(0,float("nan")); return (100-100/(1+rs)).fillna(100)

def classify_rsi(v):
    if v<50:return {"status":"WEAK","label":"زخم RSI ضعيف - انتظار تحسن المؤشر"}
    if v<=68:return {"status":"READY","label":"RSI ضمن النطاق المطلوب"}
    if v<70:return {"status":"CAUTION","label":"RSI مرتفع نسبياً - يلزم الحذر"}
    if v<=75:return {"status":"WAIT","label":"RSI مرتفع - انتظار التراجع"}
    return {"status":"BLOCK","label":"تشبع شرائي مرتفع - لا دخول جديد"}

def analyze_stock(symbol):
    try:
        df=yf.download(symbol,period="6mo",interval="1d",auto_adjust=True,progress=False,threads=False)
        df=normalize_data(df)
        if df is None or len(df)<60:return None
        df=get_completed_data(df)
        if df is None or len(df)<60:return None
        close=df["Close"].astype(float); high=df["High"].astype(float); low=df["Low"].astype(float); volume=df["Volume"].astype(float)
        ema20=close.ewm(span=20,adjust=False).mean(); ema50=close.ewm(span=50,adjust=False).mean(); rsi=calculate_rsi(close)
        macd=close.ewm(span=12,adjust=False).mean()-close.ewm(span=26,adjust=False).mean(); sig=macd.ewm(span=9,adjust=False).mean()
        price=float(close.iloc[-1]); e20=float(ema20.iloc[-1]); e50=float(ema50.iloc[-1]); rv=float(rsi.iloc[-1]); mv=float(macd.iloc[-1]); sv=float(sig.iloc[-1])
        avgvol=float(volume.iloc[-21:-1].mean()); vr=float(volume.iloc[-1])/avgvol if avgvol>0 else 0
        resistance=float(high.iloc[-21:-1].max()); support=float(low.iloc[-21:-1].min())
        if min(price,resistance,support)<=0:return None
        trend=price>e20 and e20>e50; mixed=price>e20 and price>e50; bullish=mv>sv
        dres=(resistance-price)/price; dema=(price-e20)/e20 if e20 else 0
        details={"trend":25 if trend else 15 if mixed else 0,"macd":20 if bullish else 0,
          "rsi":15 if 50<=rv<=68 else 8 if 45<=rv<50 or 68<rv<=70 else 4 if 40<=rv<45 else 0,
          "volume":15 if vr>=1.20 else 10 if vr>=.80 else 5 if vr>=.50 else 0,
          "location":15 if price>resistance or (dres>=.03 and dema<=.08) else 8 if dres>=.015 and dema<=.12 else 0,
          "breakout":10 if price>resistance and vr>=1.20 else 5 if price>resistance else 0}
        score=int(sum(details.values())); ri=classify_rsi(rv); near=price<=resistance and dres<.015; extended=dema>.12
        allowed=score>=75 and trend and bullish and 50<=rv<=68 and vr>=.80 and not near and not extended
        signal="STRONG BUY" if allowed else "MEDIUM" if (trend or mixed or bullish) and score>=50 else "NO SIGNAL"
        return {"symbol":symbol,"price":price,"score":score,"signal":signal,"rsi":rv,"rsi_status":ri["status"],"rsi_label":ri["label"],"entry_allowed":allowed,"ema20":e20,"ema50":e50,"macd":mv,"macd_signal":sv,"volume_ratio":vr,"resistance":resistance,"support":support,"details":details,"distance_to_resistance":dres,"distance_from_ema20":dema,"trend_up":trend,"trend_down":price<e20 and e20<e50,"macd_bullish":bullish,"near_resistance":near,"extended":extended}
    except Exception:logger.exception("Analysis failed for %s",symbol);return None

# -------------------- Recommendation cards --------------------
def recommendation_keyboard(symbol):
    return {"inline_keyboard":[[{"text":"📊 تفاصيل السهم","callback_data":f"details:{symbol}"},{"text":"📈 الرسم البياني","url":f"https://www.tradingview.com/symbols/{symbol}/"}],[{"text":"⭐ إضافة للمراقبة","callback_data":f"watch:{symbol}"}]]}

def send_recommendation_card(chat_id,item):
    s=item["symbol"]; p=float(item["price"]); en=language_of(chat_id)=="en"
    if en:
        msg=(f"<b>{'🟢 STRONG BUY' if item['signal']=='STRONG BUY' else '🟡 MEDIUM - WATCH'}</b>\n<b>{html.escape(s)}</b> | {html.escape(market_label(item))}\n━━━━━━━━━━━━━━\n💵 Price: ${p:.2f}\n🎯 Indicative target: ${p*1.10:.2f}\n🛑 Indicative stop: ${p*.95:.2f}\n━━━━━━━━━━━━━━\n📊 Score: {item['score']}/100\n📈 RSI: {item['rsi']:.1f}\n📦 Volume: {item['volume_ratio']:.2f}x\n🕌 AAOIFI: {item.get('sharia','UNKNOWN')}\n🔎 {'Entry conditions met' if item['entry_allowed'] else 'Wait - entry conditions incomplete'}\n\n<i>Illustrative levels only. No real orders are placed.</i>")
    else:
        msg=(f"<b>{'🟢 STRONG BUY' if item['signal']=='STRONG BUY' else '🟡 MEDIUM - للمراقبة'}</b>\n<b>{html.escape(s)}</b> | {html.escape(market_label(item))}\n━━━━━━━━━━━━━━\n💵 السعر: ${p:.2f}\n🎯 الهدف النظري: ${p*1.10:.2f}\n🛑 وقف الخسارة النظري: ${p*.95:.2f}\n━━━━━━━━━━━━━━\n📊 التقييم: {item['score']}/100\n📈 RSI: {item['rsi']:.1f}\n📦 الحجم: {item['volume_ratio']:.2f}x\n🕌 AAOIFI: {sharia_label(item.get('sharia','UNKNOWN'))}\n📌 {html.escape(item['rsi_label'])}\n🔎 {'اكتملت جميع شروط الدخول' if item['entry_allowed'] else 'انتظار - شروط الدخول غير مكتملة'}\n\n<i>مستويات نظرية وليست ضماناً للنتيجة. لا يتم إرسال أوامر تداول فعلية.</i>")
    send_message(chat_id,msg,recommendation_keyboard(s),"HTML")

# -------------------- Recommendation lifecycle V10 --------------------
def send_once(record, flag, message):
    flags=record.setdefault("alert_flags",{})
    if flags.get(flag):return False
    for cid in list(chat_ids):send_message(cid,message)
    flags[flag]=True
    return True

def active_recommendation(symbol):
    return next((r for r in load_recommendations() if r["symbol"]==symbol and r["status"]=="ACTIVE"),None)

def close_virtual_position(symbol):
    if symbol in positions:positions.pop(symbol,None);save_json(POSITIONS_FILE,positions)

def check_open_positions(analysis_results):
    alerts=[]
    for symbol,pos in list(positions.items()):
        a=analysis_results.get(symbol)
        if not a:continue
        entry=float(pos.get("entry",0) or 0); target=float(pos.get("target",0) or 0); stop=float(pos.get("stop",0) or 0); price=float(a["price"])
        reason="Target reached" if target and price>=target else "Stop loss reached" if stop and price<=stop else "Price below EMA20" if price<a["ema20"] else "MACD bearish" if a["macd"]<a["macd_signal"] else "RSI below 40" if a["rsi"]<40 else None
        if reason:
            pnl=(price-entry)/entry*100 if entry else 0
            alerts.append(f"🔴 SELL ALERT: {symbol}\nالدخول: ${entry:.2f}\nالسعر الحالي: ${price:.2f}\nالنتيجة: {pnl:+.2f}%\nالسبب: {reason}\nتنبيه افتراضي فقط؛ لم يتم إرسال أمر بيع.")
            # Only technical SELL warnings remove the legacy virtual position; the Neon recommendation
            # remains ACTIVE unless its target/stop/expiry has independently been confirmed.
            close_virtual_position(symbol)
            rec=active_recommendation(symbol)
            if rec:
                rec["sell_alerted_at"]=datetime.now(timezone.utc).isoformat(); rec["sell_alert_reason"]=reason; save_recommendation(rec)
    return alerts

def update_recommendation_prices():
    """Update active records from every completed daily bar after the entry session."""
    updated = 0
    today = datetime.now(NY).date().isoformat()
    with database_lock:
        for r in load_recommendations():
            if r["status"] != "ACTIVE":
                continue
            symbol = r["symbol"]
            try:
                df = yf.download(symbol, period="3mo", interval="1d", auto_adjust=True,
                                 progress=False, threads=False)
                df = normalize_data(df)
                if df is None or df.empty:
                    continue
                df = get_completed_data(df)
                if df is None or df.empty:
                    continue

                entry = float(r["entry_price"])
                target = float(r["target_price"])
                stop = float(r["stop_price"])
                created = pd.Timestamp(r["created_at"])
                if created.tzinfo is None:
                    created = created.tz_localize("UTC")
                entry_day = r.get("entry_session") or created.tz_convert(NY).date().isoformat()
                last_checked = r.get("last_checked_session") or entry_day

                # Walk forward through all unprocessed sessions. This avoids missing a
                # target/stop touch if Render was asleep for several market sessions.
                bars = []
                for idx, row in df.iterrows():
                    day = pd.Timestamp(idx)
                    if day.tzinfo is not None:
                        day = day.tz_convert(NY)
                    day_text = day.date().isoformat()
                    if day_text > entry_day and day_text > last_checked:
                        bars.append((day_text, row))

                for day_text, row in bars:
                    high = float(row["High"])
                    low = float(row["Low"])
                    close = float(row["Close"])
                    if close <= 0:
                        r["last_checked_session"] = day_text
                        continue
                    r["current_price"] = close
                    r["price"] = close
                    r["profit_loss_pct"] = round((close - entry) / entry * 100, 2) if entry else 0.0
                    hit_target = high >= target
                    hit_stop = low <= stop
                    if hit_target and hit_stop:
                        r["status"] = "AMBIGUOUS"
                        r["result"] = "AMBIGUOUS"
                        send_once(r, "ambiguous", f"⚠️ نتيجة ملتبسة: {symbol}\nخلال الجلسة نفسها لامس السعر الهدف والوقف؛ لا يمكن الجزم بترتيب التنفيذ. أغلقت المتابعة كملتبسة.")
                        close_virtual_position(symbol)
                    elif hit_target:
                        r["status"] = "TARGET_HIT"
                        r["result"] = "WIN"
                        send_once(r, "target", f"🎯 تحقق الهدف: {symbol}\nالدخول: ${entry:.2f}\nإغلاق الجلسة: ${close:.2f}\nالنتيجة: {r['profit_loss_pct']:+.2f}%\nتم إغلاق المتابعة الافتراضية؛ لا يوجد أمر تداول حقيقي.")
                        close_virtual_position(symbol)
                    elif hit_stop:
                        r["status"] = "STOP_HIT"
                        r["result"] = "LOSS"
                        send_once(r, "stop", f"🛑 تحقق وقف الخسارة: {symbol}\nالدخول: ${entry:.2f}\nإغلاق الجلسة: ${close:.2f}\nالنتيجة: {r['profit_loss_pct']:+.2f}%\nتم إغلاق المتابعة الافتراضية؛ لا يوجد أمر تداول حقيقي.")
                        close_virtual_position(symbol)
                    r["last_checked_session"] = day_text
                    if r["status"] != "ACTIVE":
                        break

                # Always refresh current quote from the latest completed daily candle.
                latest = df.iloc[-1]
                latest_close = float(latest["Close"])
                if latest_close > 0:
                    r["current_price"] = latest_close
                    r["price"] = latest_close
                    r["profit_loss_pct"] = round((latest_close - entry) / entry * 100, 2) if entry else 0.0

                elapsed = trading_days_between(entry_day, today)
                r["trading_days_elapsed"] = elapsed
                validity = int(r.get("valid_trading_days", DEFAULT_VALIDITY_DAYS))
                r["days_remaining"] = max(0, validity - elapsed)
                if r["status"] == "ACTIVE" and elapsed >= validity:
                    r["status"] = "EXPIRED"
                    r["result"] = "EXPIRED"
                    send_once(r, "expired", f"⏳ انتهت صلاحية توصية {symbol} بعد {validity} جلسات تداول. النتيجة: {r['profit_loss_pct']:+.2f}%. لم يتم تنفيذ أي صفقة حقيقية.")
                    close_virtual_position(symbol)
                r["updated_at"] = datetime.now(timezone.utc).isoformat()
                save_recommendation(r)
                updated += 1
            except Exception:
                logger.exception("Price update failed for %s", symbol)
    logger.info("V10 recommendation updates completed: %s", updated)
    return updated

def extend_recommendation(symbol):
    symbol=symbol.upper(); r=active_recommendation(symbol)
    if not r:return False,"لا توجد توصية نشطة لهذا السهم."
    if int(r.get("extension_count",0))>=1:return False,"تم تمديد هذه التوصية مسبقاً."
    try:
        df=normalize_data(yf.download(symbol,period="3mo",interval="1d",auto_adjust=True,progress=False,threads=False))
        if df is None or len(df)<50:return False,"البيانات الفنية غير كافية."
        df=get_completed_data(df); c=df["Close"].astype(float)
        e20=c.ewm(span=20,adjust=False).mean().iloc[-1];e50=c.ewm(span=50,adjust=False).mean().iloc[-1];rv=calculate_rsi(c).iloc[-1];price=float(c.iloc[-1])
        if not(price>e20 and e20>e50 and 45<=rv<=70):return False,"شروط التمديد الفنية غير مكتملة."
        elapsed=int(r.get("trading_days_elapsed",0));r["validity_days"]=10;r["valid_trading_days"]=10;r["days_remaining"]=max(0,10-elapsed);r["extended"]=True;r["extension_count"]=1;r["extension_checked_at"]=datetime.now(timezone.utc).isoformat();r["updated_at"]=datetime.now(timezone.utc).isoformat();save_recommendation(r)
        return True,"تم تمديد التوصية إلى 10 جلسات تداول بعد تحقق الشروط الفنية."
    except Exception:logger.exception("Extension failed %s",symbol);return False,"تعذر إكمال التحليل الفني."

def success_rate(records):
    w=sum(x["status"]=="TARGET_HIT" for x in records);l=sum(x["status"]=="STOP_HIT" for x in records);return round(w/(w+l)*100,2) if w+l else 0.0

def get_recommendation_summary():
    recs=load_recommendations();now=datetime.now(timezone.utc)
    def recent(n):return [r for r in recs if trading_days_between(r["created_at"],now.isoformat())<=n]
    w=recent(5);m=recent(22)
    return {"total":len(recs),"active":sum(r["status"]=="ACTIVE" for r in recs),"target_hit":sum(r["status"]=="TARGET_HIT" for r in recs),"stop_hit":sum(r["status"]=="STOP_HIT" for r in recs),"expired":sum(r["status"]=="EXPIRED" for r in recs),"ambiguous":sum(r["status"]=="AMBIGUOUS" for r in recs),"success_rate":success_rate(recs),"weekly":{"total":len(w),"success_rate":success_rate(w),"target_hit":sum(r["status"]=="TARGET_HIT" for r in w),"stop_hit":sum(r["status"]=="STOP_HIT" for r in w)},"monthly":{"total":len(m),"success_rate":success_rate(m),"target_hit":sum(r["status"]=="TARGET_HIT" for r in m),"stop_hit":sum(r["status"]=="STOP_HIT" for r in m)}}

# -------------------- Scan --------------------
def scan_market():
    global latest_results
    if not scan_lock.acquire(blocking=False):return "⏳ يوجد فحص آخر قيد التنفيذ.",[]
    try:
        universe=get_market_universe();results=[];by_symbol={};failed=0
        for symbol,markets in universe.items():
            a=analyze_stock(symbol)
            if not a:failed+=1;continue
            a["markets"]=markets;results.append(a);by_symbol[symbol]=a
        latest_results=by_symbol.copy()
        for msg in check_open_positions(by_symbol):broadcast(msg)
        strong=[x for x in results if x["signal"]=="STRONG BUY"];medium=[x for x in results if x["signal"]=="MEDIUM"]
        candidates=strong+medium
        for x in candidates:x["sharia"]=check_sharia(x["symbol"])
        hs=[x for x in strong if x["sharia"]=="HALAL"];hm=[x for x in medium if x["sharia"]=="HALAL"]
        haram=[x for x in candidates if x["sharia"]=="HARAM"];unknown=[x for x in candidates if x["sharia"]=="UNKNOWN"]
        hs.sort(key=lambda x:x["score"],reverse=True);hm.sort(key=lambda x:x["score"],reverse=True)
        ready=[x for x in hs if x["entry_allowed"]]
        for x in ready:
            rec,state=create_recommendation({"symbol":x["symbol"],"price":x["price"],"signal":"STRONG BUY","markets":x.get("markets",[]),"sharia":x.get("sharia"),"score":x.get("score",0)})
            logger.info("Recommendation %s: %s",x["symbol"],state)
            if rec and state=="CREATED":positions[x["symbol"]]={"entry":round(x["price"],2),"target":round(x["price"]*1.10,2),"stop":round(x["price"]*.95,2),"markets":x["markets"],"opened_at":datetime.now(timezone.utc).isoformat()}
        save_json(POSITIONS_FILE,positions)
        waiting=[x for x in hs+hm if not x["entry_allowed"]];caution=[x for x in hs+hm if x["rsi_status"]=="CAUTION"]
        report=("📊 Nasdaq-100 + Dow Jones Swing Scanner V10\n\n"+f"🔵 Nasdaq-100: {sum('NASDAQ-100' in v for v in universe.values())}\n🟣 Dow Jones: {sum('DOW JONES' in v for v in universe.values())}\n🔍 Unique analyzed: {len(results)}\n⚠️ Failed downloads: {failed}\n\n"+f"🟢 Strong BUY (AAOIFI): {len(hs)}\n🟡 Medium (AAOIFI): {len(hm)}\n🎯 Entry Ready: {len(ready)}\n🟡 RSI Caution: {len(caution)}\n🟠 Waiting: {len(waiting)}\n\n🕌 AAOIFI eligible: {len(hs)+len(hm)}\n🔴 Excluded: {len(haram)}\n🟡 Unknown: {len(unknown)}\n📂 Open virtual positions: {len(positions)}\n\nℹ️ التداول الفعلي غير مفعّل.")
        eligible=sorted(hs+hm,key=lambda x:(x["score"],x["entry_allowed"]),reverse=True)
        return report,eligible[:MAX_ALERTS]
    except Exception as e:logger.exception("Market scan failed");return f"❌ حدث خطأ أثناء الفحص: {str(e)[:200]}",[]
    finally:scan_lock.release()

def send_scan_results(report,recs):
    for cid in list(chat_ids):
        send_message(cid,report)
        for item in recs:send_recommendation_card(cid,item)

def run_scan_and_send():
    report,recs=scan_market();send_scan_results(report,recs)

# -------------------- Details / single stock --------------------
def send_stock_details(chat_id,symbol):
    a=latest_results.get(symbol) or analyze_stock(symbol)
    if not a:send_message(chat_id,f"تعذر جلب بيانات {symbol} حالياً.");return
    sh=check_sharia(symbol)
    msg=(f"📊 <b>تفاصيل {html.escape(symbol)}</b>\n━━━━━━━━━━━━━━\n💵 السعر: ${a['price']:.2f}\n📊 التقييم: {a['score']}/100\n📈 RSI: {a['rsi']:.1f}\n📉 EMA20: ${a['ema20']:.2f}\n📉 EMA50: ${a['ema50']:.2f}\n📈 MACD: {a['macd']:.4f}\n📦 Volume: {a['volume_ratio']:.2f}x\n🟢 الدعم: ${a['support']:.2f}\n🔴 المقاومة: ${a['resistance']:.2f}\n🕌 AAOIFI: {sharia_label(sh)}\nقرار الدخول: {'مكتملة الشروط' if a['entry_allowed'] else 'غير مكتملة الشروط'}")
    send_message(chat_id,msg,parse_mode="HTML")

def send_individual_analysis(chat_id,symbol):
    symbol=symbol.strip().upper().replace("$","")
    if not symbol or len(symbol)>10 or not symbol.replace("-","").replace(".","").isalnum():send_message(chat_id,"رمز السهم غير صحيح. أرسل رمزاً مثل AAPL.");return
    send_message(chat_id,f"⏳ جاري تحليل {symbol}...");a=analyze_stock(symbol)
    if not a:send_message(chat_id,f"تعذر جلب بيانات {symbol}.");return
    sh=check_sharia(symbol);p=a["price"]
    if a["entry_allowed"] and sh=="HALAL":decision="🟢 شراء | BUY";levels=f"الدخول: ${p:.2f}\nالهدف النظري: ${p*1.10:.2f} (+10%)\nوقف الخسارة النظري: ${p*.95:.2f} (-5%)"
    elif a["trend_down"] and a["macd"]<a["macd_signal"] and a["rsi"]<45:decision="🔴 بيع / تجنب | SELL / AVOID";levels="⛔ لا توجد فرصة دخول حالياً."
    else:decision="🟡 انتظار | WAIT";levels="انتظر اكتمال شروط الشراء والفلترة الشرعية."
    msg=(f"📊 <b>تحليل {html.escape(symbol)} — Swing V10</b>\n━━━━━━━━━━━━━━\n💵 السعر: ${p:.2f}\n📈 الاتجاه: {'صاعد' if a['trend_up'] else 'هابط' if a['trend_down'] else 'عرضي / مختلط'}\n📊 التقييم: {a['score']}/100\n📉 RSI(14): {a['rsi']:.1f}\n📈 MACD: {a['macd']:.4f} | Signal: {a['macd_signal']:.4f}\n📦 الحجم: {a['volume_ratio']:.2f}x\n🟢 الدعم: ${a['support']:.2f}\n🔴 المقاومة: ${a['resistance']:.2f}\n━━━━━━━━━━━━━━\n🎯 القرار: <b>{decision}</b>\n{levels}\n🕌 AAOIFI: {sharia_label(sh)}\n\n<i>تحليل فني فقط؛ لا يتم إرسال أوامر تداول فعلية.</i>")
    send_message(chat_id,msg,parse_mode="HTML")

def check_watchlist_alerts():
    if not scan_lock.acquire(blocking=False):return False
    try:
        symbols=sorted({s.upper() for values in watchlists.values() for s in values})
        for symbol in symbols:
            a=analyze_stock(symbol)
            if not a:continue
            a["markets"]=[];a["sharia"]=check_sharia(symbol)
            eligible=a["sharia"]=="HALAL" and a["signal"] in ("STRONG BUY","MEDIUM") and a["entry_allowed"]
            for cid,items in list(watchlists.items()):
                if symbol not in items:continue
                key=f"{cid}:{symbol}";prev=watch_alert_state.get(key,{})
                if eligible and not prev.get("entry_allowed",False):send_recommendation_card(cid,a)
                watch_alert_state[key]={"entry_allowed":bool(eligible),"last_checked":datetime.now(timezone.utc).isoformat(),"sharia":a["sharia"]}
        save_json(WATCH_STATE_FILE,watch_alert_state);return True
    except Exception:logger.exception("Watchlist scan failed");return False
    finally:scan_lock.release()

# -------------------- History / performance --------------------
def handle_recommendations(chat_id):
    recs=load_recommendations()
    if not recs:send_message(chat_id,"📂 لا توجد توصيات مسجلة حتى الآن.");return
    for r in sorted(recs,key=lambda x:x.get("created_at",""),reverse=True)[:15]:
        entry=float(r.get("entry_price",0) or 0);cur=float(r.get("current_price",entry) or entry);target=float(r.get("target_price",0) or 0);stop=float(r.get("stop_price",0) or 0)
        status=r.get("status","-");icon="🎯" if status=="TARGET_HIT" else "🛑" if status=="STOP_HIT" else "⏳" if status=="ACTIVE" else "⚠️" if status=="AMBIGUOUS" else "⌛"
        msg=(f"{icon} <b>{html.escape(r['symbol'])} — {status}</b>\nالدخول: ${entry:.2f} | الحالي: ${cur:.2f}\nالهدف: ${target:.2f} | الوقف: ${stop:.2f}\nالنتيجة: {float(r.get('profit_loss_pct',0)):+.2f}%\nالمدة: {int(r.get('trading_days_elapsed',0))}/{int(r.get('valid_trading_days',6))} جلسات | المتبقي: {int(r.get('days_remaining',0))}\n")
        if status=="ACTIVE" and int(r.get("extension_count",0))<1:msg+="يمكن طلب تمديد مشروط عبر /extend SYMBOL."
        send_message(chat_id,msg,parse_mode="HTML")

def handle_performance(chat_id):
    s=get_recommendation_summary();w=s["weekly"];m=s["monthly"]
    msg=(f"📊 إحصائيات أداء التوصيات\n━━━━━━━━━━━━━━\n📂 الإجمالي: {s['total']}\n🟢 النشطة: {s['active']}\n🎯 حققت الهدف: {s['target_hit']}\n🛑 وقف الخسارة: {s['stop_hit']}\n⏳ المنتهية: {s['expired']}\n⚠️ الملتبسة: {s['ambiguous']}\n🏆 نسبة النجاح: {s['success_rate']:.2f}%\n\n📅 آخر 5 جلسات: {w['total']} | هدف {w['target_hit']} | وقف {w['stop_hit']} | نجاح {w['success_rate']:.2f}%\n🗓 آخر 22 جلسة: {m['total']} | هدف {m['target_hit']} | وقف {m['stop_hit']} | نجاح {m['success_rate']:.2f}%\n\nالحالات الملتبسة والمنتهية لا تدخل في نسبة النجاح.")
    send_message(chat_id,msg)

def handle_status(chat_id):
    s=get_recommendation_summary()
    send_message(chat_id,f"📊 US Stocks Scanner V10\n\n👥 المشتركون: {len(chat_ids)}\n📂 المراكز الافتراضية: {len(positions)}\n⭐ قائمة المراقبة: {len(get_watchlist(chat_id))}\n📋 التوصيات المسجلة: {s['total']}\n🟢 النشطة: {s['active']}\n🎯 الأهداف: {s['target_hit']}\n🛑 الوقف: {s['stop_hit']}\n🕌 AAOIFI: Mizan\n💾 Database: Neon PostgreSQL\n⚠️ لا يوجد تنفيذ تداول فعلي.")

def handle_extend(chat_id,symbol):
    ok,msg=extend_recommendation(symbol);send_message(chat_id,("✅ " if ok else "⚠️ ")+msg)

# -------------------- UI / callbacks --------------------
def main_menu_keyboard(chat_id):
    if language_of(chat_id)=="en":rows=[[{"text":"🔎 Scan Market"},{"text":"📊 Analyze Stock"}],[{"text":"⭐ Watchlist"},{"text":"📋 Recommendations"}],[{"text":"📊 Performance"},{"text":"📈 Bot Status"}],[{"text":"🌐 العربية"}]]
    else:rows=[[{"text":"🔎 فحص السوق"},{"text":"📊 تحليل سهم"}],[{"text":"⭐ قائمة المراقبة"},{"text":"📋 سجل التوصيات"}],[{"text":"📊 أداء التوصيات"},{"text":"📈 حالة البوت"}],[{"text":"🌐 English"}]]
    return {"keyboard":rows,"resize_keyboard":True,"is_persistent":True}

def show_main_menu(chat_id):
    en=language_of(chat_id)=="en"
    msg=("👋 Welcome to US Stocks Scanner V10\nMarkets: Nasdaq-100 + Dow Jones\nStrategy: Swing Trading\nSharia: AAOIFI\nPaper tracking only; no live orders." if en else "👋 أهلاً بك في US Stocks Scanner V10\n\n📊 الأسواق: Nasdaq-100 + Dow Jones\n📈 الاستراتيجية: Swing Trading\n🕌 الفلترة الشرعية: AAOIFI\n📋 سجل التوصيات وأداؤها متاحان من القائمة.\n⚠️ التداول الفعلي غير مفعّل.")
    send_message(chat_id,msg,reply_markup=main_menu_keyboard(chat_id))

def handle_start(chat_id):
    register_chat(chat_id)
    if str(chat_id) not in user_languages:
        send_message(chat_id,"اختر اللغة / Choose your language",{"inline_keyboard":[[{"text":"🇸🇦 العربية","callback_data":"lang:ar"},{"text":"🇬🇧 English","callback_data":"lang:en"}]]})
    else:show_main_menu(chat_id)

def request_stock_analysis(chat_id):
    pending_analysis[str(chat_id)]=True;save_json(PENDING_ANALYSIS_FILE,pending_analysis)
    send_message(chat_id,"Send a US ticker (e.g. AAPL or NVDA)." if language_of(chat_id)=="en" else "أرسل رمز السهم الأمريكي، مثال: AAPL أو NVDA.")

def handle_scan(chat_id):
    register_chat(chat_id)
    if scan_lock.locked():send_message(chat_id,"⏳ الفحص قيد التنفيذ.");return
    send_message(chat_id,"🔎 بدأ فحص السوق. ستصلك النتائج بعد اكتمال التحليل.")
    threading.Thread(target=run_scan_and_send,daemon=True).start()

def handle_callback(cb):
    cid=cb.get("id");chat=cb.get("message",{}).get("chat",{}).get("id");data=cb.get("data","")
    if not cid or not chat:return
    if data in ("lang:ar","lang:en"):
        user_languages[str(chat)]=data.split(":")[1];save_json(LANGUAGE_FILE,user_languages);answer_callback(cid,"Language updated");show_main_menu(chat);return
    parts=data.split(":",1)
    if len(parts)!=2:answer_callback(cid,"Unknown request");return
    action,symbol=parts;symbol=symbol.upper()
    if action=="details":answer_callback(cid,"Loading details...");send_stock_details(chat,symbol)
    elif action=="watch":
        added=add_to_watchlist(chat,symbol);answer_callback(cid,f"Added {symbol}" if added else f"{symbol} already exists")
    else:answer_callback(cid,"Unknown request")

def handle_update(update):
    try:
        cb=update.get("callback_query")
        if cb:handle_callback(cb);return
        msg=update.get("message")
        if not msg:return
        chat=msg["chat"]["id"];text=msg.get("text","").strip()
        if not text:return
        command=text.split()[0].split("@")[0].lower()
        if command=="/start":handle_start(chat);return
        if command=="/scan" or text in ("🔎 فحص السوق","🔎 Scan Market"):handle_scan(chat);return
        if command=="/status" or text in ("📈 حالة البوت","📈 Bot Status"):register_chat(chat);handle_status(chat);return
        if command=="/watchlist" or text in ("⭐ قائمة المراقبة","⭐ Watchlist"):register_chat(chat);send_watchlist(chat);return
        if command=="/recommendations" or text in ("📋 سجل التوصيات","📋 Recommendations"):register_chat(chat);handle_recommendations(chat);return
        if command=="/performance" or text in ("📊 أداء التوصيات","📊 Performance"):register_chat(chat);handle_performance(chat);return
        if command=="/extend":
            parts=text.split()
            if len(parts)!=2:send_message(chat,"الاستخدام: /extend AAPL")
            else:handle_extend(chat,parts[1].upper())
            return
        if text in ("📊 تحليل سهم","📊 Analyze Stock"):request_stock_analysis(chat);return
        if text in ("🌐 English","🌐 العربية"):
            send_message(chat,"اختر اللغة / Choose your language",{"inline_keyboard":[[{"text":"🇸🇦 العربية","callback_data":"lang:ar"},{"text":"🇬🇧 English","callback_data":"lang:en"}]]});return
        if pending_analysis.get(str(chat)):
            pending_analysis.pop(str(chat),None);save_json(PENDING_ANALYSIS_FILE,pending_analysis);send_individual_analysis(chat,text);return
        if command=="/help":show_main_menu(chat)
    except Exception:logger.exception("Telegram update handling failed")

# -------------------- Scheduler --------------------
def scheduler_loop():
    logger.info("V10 scheduler started")
    while True:
        try:
            now=datetime.now(NY);today=now.strftime("%Y-%m-%d")
            due=(now.hour>WATCH_SCAN_HOUR or (now.hour==WATCH_SCAN_HOUR and now.minute>=WATCH_SCAN_MINUTE))
            if now.weekday()<5 and due and watch_schedule.get("last_run_date")!=today:
                # Separate tasks: recommendation tracking must not depend on watchlist success.
                try:update_recommendation_prices()
                except Exception:logger.exception("Recommendation updater failed")
                try:check_watchlist_alerts()
                except Exception:logger.exception("Watchlist scheduler failed")
                watch_schedule["last_run_date"]=today;save_json(WATCH_SCHEDULE_FILE,watch_schedule)
        except Exception:logger.exception("Scheduler loop error")
        time.sleep(60)

def start_scheduler():
    global scheduler_started
    if scheduler_started:return
    scheduler_started=True
    threading.Thread(target=scheduler_loop,daemon=True,name="V10Scheduler").start()

# -------------------- Flask webhook --------------------
@app.route("/",methods=["GET"])
def home():return "US Stocks Scanner V10 is running.",200

@app.route("/status",methods=["GET"])
def health_status():
    try:return {"ok":True,"version":"V10","database":"configured" if os.getenv("DATABASE_URL") else "missing","recommendations":len(load_recommendations())},200
    except Exception as e:logger.exception("Health check failed");return {"ok":False,"version":"V10","error":str(e)[:200]},503

@app.route("/webhook",methods=["POST"])
def webhook():
    if TELEGRAM_WEBHOOK_SECRET and request.headers.get("X-Telegram-Bot-Api-Secret-Token","")!=TELEGRAM_WEBHOOK_SECRET:return "Forbidden",403
    try:
        update=request.get_json(silent=True)
        if update:handle_update(update)
        return "OK",200
    except Exception:logger.exception("Webhook error");return "ERROR",500

def setup_webhook():
    if not TELEGRAM_TOKEN or not RENDER_EXTERNAL_URL:logger.error("Missing TELEGRAM_BOT_TOKEN or RENDER_EXTERNAL_URL");return
    try:
        p={"url":f"{RENDER_EXTERNAL_URL}/webhook","allowed_updates":["message","callback_query"]}
        if TELEGRAM_WEBHOOK_SECRET:p["secret_token"]=TELEGRAM_WEBHOOK_SECRET
        res=requests.post(f"{TELEGRAM_API}/setWebhook",json=p,timeout=20);res.raise_for_status();logger.info("Webhook configured: %s",res.json().get("description","OK"))
    except Exception:logger.exception("Webhook setup failed")

def startup():
    logger.info("Starting US Stocks Scanner V10...")
    if not TELEGRAM_TOKEN:raise RuntimeError("TELEGRAM_BOT_TOKEN is missing")
    if not RENDER_EXTERNAL_URL:raise RuntimeError("RENDER_EXTERNAL_URL is missing")
    try:
        count=initialize_database();logger.info("Neon startup verification successful. Recommendations: %s",count)
    except Exception:logger.exception("Neon initialization failed; startup aborted");raise
    setup_webhook();start_scheduler();logger.info("US Stocks Scanner V10 startup completed")

startup()
