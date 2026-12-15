-- Isolated Intraday IEX candle archive.
-- Apply ONLY to Neon branch intraday-candle-archive-test.
CREATE SCHEMA IF NOT EXISTS research_archive;

CREATE TABLE IF NOT EXISTS research_archive.archive_runs (
    run_id BIGSERIAL PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    feed TEXT NOT NULL CHECK (feed = 'iex'),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    symbols TEXT[] NOT NULL,
    timeframes TEXT[] NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    bars_inserted BIGINT NOT NULL DEFAULT 0,
    gap_slots BIGINT NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE IF NOT EXISTS research_archive.alpaca_iex_bars (
    feed TEXT NOT NULL CHECK (feed = 'iex'),
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL CHECK (timeframe IN ('5Min','15Min')),
    bar_timestamp TIMESTAMPTZ NOT NULL,
    open NUMERIC(18,6) NOT NULL,
    high NUMERIC(18,6) NOT NULL,
    low NUMERIC(18,6) NOT NULL,
    close NUMERIC(18,6) NOT NULL,
    volume BIGINT NOT NULL,
    trade_count BIGINT,
    vwap NUMERIC(18,8),
    raw_payload JSONB NOT NULL,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (feed, symbol, timeframe, bar_timestamp)
);

CREATE INDEX IF NOT EXISTS ix_iex_bars_time
  ON research_archive.alpaca_iex_bars (timeframe, bar_timestamp);
CREATE INDEX IF NOT EXISTS ix_iex_bars_symbol_time
  ON research_archive.alpaca_iex_bars (symbol, timeframe, bar_timestamp);

CREATE TABLE IF NOT EXISTS research_archive.alpaca_iex_gaps (
    feed TEXT NOT NULL CHECK (feed = 'iex'),
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL CHECK (timeframe IN ('5Min','15Min')),
    session_date DATE NOT NULL,
    expected_slots INTEGER NOT NULL,
    observed_slots INTEGER NOT NULL,
    missing_slots INTEGER NOT NULL,
    missing_timestamps JSONB NOT NULL,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (feed, symbol, timeframe, session_date)
);
