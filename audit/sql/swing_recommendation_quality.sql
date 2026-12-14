-- Swing — US Stocks Scanner recommendation-quality audit (READ ONLY)
-- Run only against Swing production database. Do not mix with Intraday.

-- 1) Terminal-state distribution.
SELECT status, COUNT(*) AS recommendations
FROM recommendations GROUP BY status ORDER BY status;

-- 2) Decisive outcomes vs expiries. Expiry open P&L is not a realized win.
WITH x AS (
 SELECT symbol,status,
        NULLIF(record_data->>'profit_loss_pct','')::numeric AS open_or_recorded_pnl_pct,
        NULLIF(record_data->>'score','')::numeric AS score,
        record_data->>'signal' AS signal,
        record_data->>'sharia' AS sharia,
        record_data->'analysis_snapshot'->>'price_action' AS price_action_json,
        record_data->'analysis_snapshot'->'price_action'->>'confirmed' AS price_action_confirmed,
        record_data->'analysis_snapshot'->'price_action'->>'breakout' AS breakout,
        record_data->'analysis_snapshot'->>'volume_ratio' AS volume_ratio,
        created_at,updated_at
 FROM recommendations
)
SELECT status,COUNT(*) AS n,
       ROUND(AVG(open_or_recorded_pnl_pct)::numeric,3) AS avg_recorded_pnl_pct
FROM x GROUP BY status ORDER BY status;

-- 3) Decisive win rate only. Expired and active excluded.
WITH x AS (
 SELECT status,
        NULLIF(record_data->>'profit_loss_pct','')::numeric AS pnl
 FROM recommendations
 WHERE status IN ('TARGET_HIT','STOP_HIT')
)
SELECT COUNT(*) AS decisive_n,
       COUNT(*) FILTER (WHERE status='TARGET_HIT') AS targets,
       COUNT(*) FILTER (WHERE status='STOP_HIT') AS stops,
       ROUND(100.0*COUNT(*) FILTER (WHERE status='TARGET_HIT')/NULLIF(COUNT(*),0),1) AS target_rate_pct,
       ROUND(AVG(pnl)::numeric,3) AS avg_recorded_pnl_pct
FROM x;

-- 4) Entry confirmation audit. Distinguish historical records from post-gate records.
SELECT COALESCE(record_data->'analysis_snapshot'->'price_action'->>'confirmed','missing') AS confirmed,
       COALESCE(record_data->'analysis_snapshot'->'price_action'->>'breakout','missing') AS breakout,
       status,COUNT(*) AS n,
       ROUND(AVG(NULLIF(record_data->>'profit_loss_pct','')::numeric)::numeric,3) AS avg_recorded_pnl_pct
FROM recommendations
GROUP BY 1,2,status
ORDER BY 1,2,status;

-- 5) Current active positions and warning state.
SELECT symbol,status,
       record_data->>'entry_price' AS entry_price,
       record_data->>'current_price' AS current_price,
       record_data->>'target_price' AS target_price,
       record_data->>'stop_price' AS stop_price,
       record_data->>'profit_loss_pct' AS open_pnl_pct,
       record_data->>'sell_alert_reason' AS sell_warning_reason,
       record_data->>'last_checked_session' AS last_checked_session,
       record_data->>'days_remaining' AS days_remaining
FROM recommendations
WHERE status='ACTIVE'
ORDER BY symbol;
