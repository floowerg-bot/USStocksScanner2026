#!/usr/bin/env python3
"""Isolated Alpaca SIP historical 5m/15m regular-session archive.

GET-only Alpaca market-data/calendar access. Writes exclusively to the
ARCHIVE_DATABASE_URL Neon branch; never imports or touches the production
Intraday engine. SIP tables are separate from the existing IEX archive.
"""
from __future__ import annotations
import argparse, csv, json, os, sys, time
from collections import Counter, defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import psycopg, requests
from psycopg.types.json import Jsonb

NY=ZoneInfo("America/New_York")
UTC=timezone.utc
SYMBOLS=["AAPL","MSFT","NVDA","AMZN","GOOGL","META","AVGO","TSLA","COST","NFLX",
"AMD","ADBE","PEP","CSCO","QCOM","INTC","AMGN","TXN","INTU","HON","AMAT",
"BKNG","SBUX","GILD","ISRG","MU","LRCX","ADI","PANW","VRTX"]
FRAMES={"5Min":5,"15Min":15}
FEED="sip"
DATA_URL=os.getenv("ALPACA_DATA_URL","https://data.alpaca.markets").rstrip("/")
TRADING_URL=os.getenv("ALPACA_TRADING_URL","https://paper-api.alpaca.markets").rstrip("/")

def env_check(confirmed):
    if not confirmed: raise RuntimeError("Missing --confirm-isolated-archive")
    if os.getenv("ARCHIVE_ENV")!="intraday-candle-archive-test":
        raise RuntimeError("ARCHIVE_ENV mismatch")
    dsn=os.getenv("ARCHIVE_DATABASE_URL","").strip()
    key=os.getenv("ALPACA_API_KEY","").strip()
    secret=os.getenv("ALPACA_SECRET_KEY","").strip()
    if not all((dsn,key,secret)): raise RuntimeError("Missing archive DSN or Alpaca credentials")
    low=dsn.lower()
    if "production" in low or "intraday-engine" in low:
        raise RuntimeError("Production-looking database URL rejected")
    return dsn,{"APCA-API-KEY-ID":key,"APCA-API-SECRET-KEY":secret}

def utc_iso(dt):
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00","Z")

def request_json(session,url,params=None):
    for attempt in range(8):
        r=session.get(url,params=params,timeout=(15,90))
        if r.status_code==429 or r.status_code>=500:
            if attempt==7: r.raise_for_status()
            retry=r.headers.get("Retry-After")
            time.sleep(float(retry) if retry else min(2**attempt,45))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Alpaca retries exhausted")

def calendar_sessions(session,start,end):
    data=request_json(session,f"{TRADING_URL}/v2/calendar",{"start":start.isoformat(),"end":end.isoformat()})
    if not isinstance(data,list) or not data: raise RuntimeError("No calendar sessions returned")
    out=[]
    for row in data:
        day=date.fromisoformat(row["date"])
        op=datetime.combine(day,dtime.fromisoformat(row["open"]),NY).astimezone(UTC)
        cl=datetime.combine(day,dtime.fromisoformat(row["close"]),NY).astimezone(UTC)
        out.append({"date":day,"open":op,"close":cl})
    return out

def fetch_bars(session,symbol,frame,start,end):
    url=f"{DATA_URL}/v2/stocks/{symbol}/bars"
    params={"timeframe":frame,"start":utc_iso(start),"end":utc_iso(end),
            "limit":10000,"adjustment":"raw","feed":"sip","sort":"asc"}
    result=[]; tokens=set()
    while True:
        payload=request_json(session,url,params)
        bars=payload.get("bars") if isinstance(payload,dict) else None
        if not isinstance(bars,list): raise RuntimeError(f"Unexpected bars response {symbol}/{frame}")
        result.extend(bars)
        token=payload.get("next_page_token")
        if not token: break
        if token in tokens: raise RuntimeError(f"Repeated pagination token {symbol}/{frame}")
        tokens.add(token); params["page_token"]=token
    return result

def create_tables(conn):
    sql=[
    """CREATE TABLE IF NOT EXISTS research_archive.sip_archive_runs(
      run_id BIGSERIAL PRIMARY KEY, started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      finished_at TIMESTAMPTZ, feed TEXT NOT NULL CHECK(feed='sip'),
      start_date DATE NOT NULL,end_date DATE NOT NULL,symbols TEXT[] NOT NULL,
      timeframes TEXT[] NOT NULL,status TEXT NOT NULL DEFAULT 'running',
      bars_inserted BIGINT NOT NULL DEFAULT 0,missing_slots BIGINT NOT NULL DEFAULT 0,
      duplicate_bars BIGINT NOT NULL DEFAULT 0,invalid_bars BIGINT NOT NULL DEFAULT 0,error TEXT)""",
    """CREATE TABLE IF NOT EXISTS research_archive.alpaca_sip_bars(
      feed TEXT NOT NULL CHECK(feed='sip'),symbol TEXT NOT NULL,
      timeframe TEXT NOT NULL CHECK(timeframe IN ('5Min','15Min')),
      bar_timestamp TIMESTAMPTZ NOT NULL,open NUMERIC(18,6) NOT NULL,
      high NUMERIC(18,6) NOT NULL,low NUMERIC(18,6) NOT NULL,
      close NUMERIC(18,6) NOT NULL,volume BIGINT NOT NULL,
      trade_count BIGINT,vwap NUMERIC(18,8),raw_payload JSONB NOT NULL,
      archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY(feed,symbol,timeframe,bar_timestamp))""",
    "CREATE INDEX IF NOT EXISTS ix_sip_bars_time ON research_archive.alpaca_sip_bars(timeframe,bar_timestamp)",
    "CREATE INDEX IF NOT EXISTS ix_sip_bars_symbol_time ON research_archive.alpaca_sip_bars(symbol,timeframe,bar_timestamp)",
    """CREATE TABLE IF NOT EXISTS research_archive.alpaca_sip_gaps(
      feed TEXT NOT NULL CHECK(feed='sip'),symbol TEXT NOT NULL,
      timeframe TEXT NOT NULL CHECK(timeframe IN ('5Min','15Min')),
      session_date DATE NOT NULL,expected_slots INTEGER NOT NULL,
      observed_slots INTEGER NOT NULL,missing_slots INTEGER NOT NULL,
      duplicate_bars INTEGER NOT NULL DEFAULT 0,invalid_bars INTEGER NOT NULL DEFAULT 0,
      missing_timestamps JSONB NOT NULL,checked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY(feed,symbol,timeframe,session_date))"""
    ]
    for q in sql: conn.execute(q)
    conn.commit()

def parse_bar(bar):
    ts=datetime.fromisoformat(bar["t"].replace("Z","+00:00")).astimezone(UTC)
    o,h,l,c=(float(bar[k]) for k in ("o","h","l","c"))
    v=int(bar.get("v",0))
    if min(o,h,l,c)<=0 or h<max(o,l,c) or l>min(o,c) or v<0:
        raise ValueError("Invalid OHLCV")
    return ts,o,h,l,c,v,(int(bar["n"]) if bar.get("n") is not None else None),(
        float(bar["vw"]) if bar.get("vw") is not None else None)

def run(args):
    dsn,headers=env_check(args.confirm_isolated_archive)
    start=date.fromisoformat(args.start); end=date.fromisoformat(args.end)
    if end<start: raise ValueError("End date precedes start date")
    symbols=[x.strip().upper() for x in (args.symbols.split(",") if args.symbols else SYMBOLS)]
    if not symbols or len(symbols)>30 or len(set(symbols))!=len(symbols):
        raise ValueError("Provide 1-30 unique symbols")
    session=requests.Session(); session.headers.update(headers)
    cal=calendar_sessions(session,start,end)
    range_start=datetime.combine(start,dtime.min,NY).astimezone(UTC)
    range_end=datetime.combine(end+timedelta(days=1),dtime.min,NY).astimezone(UTC)
    sessions_by_day={x["date"]:x for x in cal}
    summaries=[]; inserted=missing_total=duplicate_total=invalid_total=0
    with psycopg.connect(dsn) as conn:
        create_tables(conn)
        with conn.cursor() as cur:
            cur.execute("""INSERT INTO research_archive.sip_archive_runs
              (feed,start_date,end_date,symbols,timeframes,status)
              VALUES('sip',%s,%s,%s,%s,'running') RETURNING run_id""",
              (start,end,symbols,list(FRAMES)))
            run_id=cur.fetchone()[0]
        conn.commit()
        try:
            for symbol in symbols:
                for frame,mins in FRAMES.items():
                    raw=fetch_bars(session,symbol,frame,range_start,range_end)
                    parsed=[]; seen=Counter(); bad=0; outside=0
                    for bar in raw:
                        try: row=parse_bar(bar)
                        except Exception: bad+=1; continue
                        ts=row[0]; nyday=ts.astimezone(NY).date(); sess=sessions_by_day.get(nyday)
                        if not sess or not (sess["open"]<=ts<sess["close"]):
                            outside+=1; continue
                        seen[ts]+=1
                        parsed.append((ts,*row[1:],Jsonb(bar)))
                    dup=sum(n-1 for n in seen.values() if n>1)
                    # Deterministic de-duplication: retain the last returned print for timestamp.
                    by_ts={}
                    for row in parsed: by_ts[row[0]]=row
                    parsed=list(by_ts.values())
                    with conn.cursor() as cur:
                        cur.executemany("""INSERT INTO research_archive.alpaca_sip_bars
                          (feed,symbol,timeframe,bar_timestamp,open,high,low,close,volume,trade_count,vwap,raw_payload)
                          VALUES('sip',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                          ON CONFLICT(feed,symbol,timeframe,bar_timestamp) DO UPDATE SET
                          open=EXCLUDED.open,high=EXCLUDED.high,low=EXCLUDED.low,
                          close=EXCLUDED.close,volume=EXCLUDED.volume,
                          trade_count=EXCLUDED.trade_count,vwap=EXCLUDED.vwap,
                          raw_payload=EXCLUDED.raw_payload,archived_at=now()""",
                          [(symbol,frame,*row) for row in parsed])
                    conn.commit(); inserted+=len(parsed)
                    sym_missing=0
                    with conn.cursor() as cur:
                        for day,sess in sessions_by_day.items():
                            expected=[]; cursor=sess["open"]
                            while cursor<sess["close"]:
                                expected.append(cursor); cursor+=timedelta(minutes=mins)
                            actual={x[0] for x in parsed if x[0].astimezone(NY).date()==day}
                            missing=[x for x in expected if x not in actual]
                            sym_missing+=len(missing)
                            cur.execute("""INSERT INTO research_archive.alpaca_sip_gaps
                              (feed,symbol,timeframe,session_date,expected_slots,observed_slots,
                               missing_slots,duplicate_bars,invalid_bars,missing_timestamps)
                              VALUES('sip',%s,%s,%s,%s,%s,%s,%s,%s,%s)
                              ON CONFLICT(feed,symbol,timeframe,session_date) DO UPDATE SET
                              expected_slots=EXCLUDED.expected_slots,observed_slots=EXCLUDED.observed_slots,
                              missing_slots=EXCLUDED.missing_slots,duplicate_bars=EXCLUDED.duplicate_bars,
                              invalid_bars=EXCLUDED.invalid_bars,missing_timestamps=EXCLUDED.missing_timestamps,
                              checked_at=now()""",
                              (symbol,frame,day,len(expected),len(actual),len(missing),
                               sum(1 for ts,n in seen.items() if n>1 and ts.astimezone(NY).date()==day),
                               bad,Jsonb([utc_iso(x) for x in missing])))
                    conn.commit()
                    missing_total+=sym_missing; duplicate_total+=dup; invalid_total+=bad
                    expected_total=sum(int((s["close"]-s["open"]).total_seconds()//60//mins) for s in cal)
                    observed=len(parsed)
                    summaries.append({"symbol":symbol,"timeframe":frame,"sessions":len(cal),
                      "expected_slots":expected_total,"observed_slots":observed,
                      "missing_slots":sym_missing,"coverage_pct":round(100*observed/expected_total,4) if expected_total else 0,
                      "duplicate_bars":dup,"invalid_bars":bad,"outside_regular_session_filtered":outside})
                    print(f"{symbol} {frame}: observed={observed}/{expected_total} gaps={sym_missing} dup={dup} invalid={bad}",flush=True)
            with conn.cursor() as cur:
                cur.execute("""UPDATE research_archive.sip_archive_runs SET finished_at=now(),
                  status='completed',bars_inserted=%s,missing_slots=%s,duplicate_bars=%s,invalid_bars=%s
                  WHERE run_id=%s""",(inserted,missing_total,duplicate_total,invalid_total,run_id))
            conn.commit()
        except Exception as exc:
            with conn.cursor() as cur:
                cur.execute("""UPDATE research_archive.sip_archive_runs SET finished_at=now(),
                  status='failed',bars_inserted=%s,missing_slots=%s,duplicate_bars=%s,
                  invalid_bars=%s,error=%s WHERE run_id=%s""",
                  (inserted,missing_total,duplicate_total,invalid_total,str(exc)[:2000],run_id))
            conn.commit(); raise
    Path("artifacts").mkdir(exist_ok=True)
    with open("artifacts/sip_archive_summary.csv","w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(summaries[0].keys())); w.writeheader(); w.writerows(summaries)
    report={"run_id":run_id,"feed":"sip","start":start.isoformat(),"end_inclusive":end.isoformat(),
      "symbols":len(symbols),"timeframes":list(FRAMES),"sessions":len(cal),
      "bars_inserted":inserted,"missing_slots":missing_total,"duplicate_bars":duplicate_total,
      "invalid_bars":invalid_total,"summary_csv":"artifacts/sip_archive_summary.csv"}
    Path("artifacts/sip_archive_result.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
    return 0

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--start",required=True); p.add_argument("--end",required=True)
    p.add_argument("--symbols"); p.add_argument("--confirm-isolated-archive",action="store_true")
    a=p.parse_args()
    try: raise SystemExit(run(a))
    except Exception as e:
        print(f"ERROR: {e}",file=sys.stderr); raise SystemExit(1)
