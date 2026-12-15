-- Intraday Intelligence recommendation-quality audit (READ ONLY)
-- Run only against the Intraday production branch/database.
-- Never combine these results with Swing or ODR.

-- 1) Outcome distribution and return quality. EXPIRED is reported separately.
SELECT status, COUNT(*) AS recommendations,
       ROUND(AVG(realized_return_pct)::numeric,4) AS avg_return_pct,
       ROUND(SUM(realized_return_pct)::numeric,4) AS sum_return_pct
FROM intraday_recommendations
GROUP BY status ORDER BY status;

-- 2) Signal and score-band performance, only decisive target/stop outcomes.
WITH base AS (
  SELECT *, CASE WHEN score >= 90 THEN '90-100'
                 WHEN score >= 80 THEN '80-89'
                 WHEN score >= 70 THEN '70-79'
                 ELSE '<70' END AS score_band
  FROM intraday_recommendations
  WHERE status IN ('TARGET_HIT','STOP_HIT')
)
SELECT 'SIGNAL' AS dimension, signal AS bucket, COUNT(*) AS n,
       COUNT(*) FILTER (WHERE status='TARGET_HIT') AS targets,
       COUNT(*) FILTER (WHERE status='STOP_HIT') AS stops,
       ROUND(100.0*COUNT(*) FILTER (WHERE status='TARGET_HIT')/NULLIF(COUNT(*),0),1) AS win_pct,
       ROUND(AVG(realized_return_pct)::numeric,4) AS avg_return_pct
FROM base GROUP BY signal
UNION ALL
SELECT 'SCORE', score_band, COUNT(*),
       COUNT(*) FILTER (WHERE status='TARGET_HIT'),
       COUNT(*) FILTER (WHERE status='STOP_HIT'),
       ROUND(100.0*COUNT(*) FILTER (WHERE status='TARGET_HIT')/NULLIF(COUNT(*),0),1),
       ROUND(AVG(realized_return_pct)::numeric,4)
FROM base GROUP BY score_band
ORDER BY dimension,bucket;

-- 3) Feature splits from the point-in-time signal context.
WITH base AS (
 SELECT status, realized_return_pct,
        signal_context->>'breakout' AS breakout,
        signal_context->>'trend_aligned' AS trend_aligned,
        signal_context->>'candle_confirmation' AS candle_confirmation,
        signal_context->>'near_resistance' AS near_resistance,
        signal_context->>'target_method' AS target_method,
        signal_context->'trade_levels'->>'target_method' AS nested_target_method,
        CASE WHEN NULLIF(signal_context->>'volume_ratio','') IS NULL THEN NULL
             ELSE (signal_context->>'volume_ratio')::numeric END AS volume_ratio
 FROM intraday_recommendations
 WHERE status IN ('TARGET_HIT','STOP_HIT')
)
SELECT 'breakout' AS feature, COALESCE(breakout,'missing') AS value, COUNT(*) n,
       COUNT(*) FILTER (WHERE status='TARGET_HIT') targets,
       ROUND(100.0*COUNT(*) FILTER (WHERE status='TARGET_HIT')/COUNT(*),1) win_pct,
       ROUND(AVG(realized_return_pct)::numeric,4) avg_return_pct
FROM base GROUP BY 1,2
UNION ALL
SELECT 'trend_aligned',COALESCE(trend_aligned,'missing'),COUNT(*),
       COUNT(*) FILTER (WHERE status='TARGET_HIT'),
       ROUND(100.0*COUNT(*) FILTER (WHERE status='TARGET_HIT')/COUNT(*),1),
       ROUND(AVG(realized_return_pct)::numeric,4)
FROM base GROUP BY 1,2
UNION ALL
SELECT 'candle_confirmation',COALESCE(candle_confirmation,'missing'),COUNT(*),
       COUNT(*) FILTER (WHERE status='TARGET_HIT'),
       ROUND(100.0*COUNT(*) FILTER (WHERE status='TARGET_HIT')/COUNT(*),1),
       ROUND(AVG(realized_return_pct)::numeric,4)
FROM base GROUP BY 1,2
UNION ALL
SELECT 'volume_ratio',CASE WHEN volume_ratio IS NULL THEN 'missing'
                           WHEN volume_ratio < 1 THEN '<1'
                           WHEN volume_ratio < 2 THEN '1-2'
                           ELSE '>=2' END,COUNT(*),
       COUNT(*) FILTER (WHERE status='TARGET_HIT'),
       ROUND(100.0*COUNT(*) FILTER (WHERE status='TARGET_HIT')/COUNT(*),1),
       ROUND(AVG(realized_return_pct)::numeric,4)
FROM base GROUP BY 1,2
ORDER BY feature,value;

-- 4) Delivery completeness. Missing delivery rows are an audit gap, not proof of no alert.
SELECT COUNT(*) AS recommendations,
       COUNT(*) FILTER (WHERE d.recommendation_id IS NOT NULL) AS with_delivery_row,
       COUNT(*) FILTER (WHERE d.delivery_status='SENT') AS sent,
       COUNT(*) FILTER (WHERE d.recommendation_id IS NULL) AS missing_delivery_row
FROM intraday_recommendations r
LEFT JOIN intraday_recommendation_deliveries d ON d.recommendation_id=r.id;

-- 5) ODR is a separate strategy. Inspect immutable confirmation snapshot and alert leakage.
WITH odr AS (
  SELECT status, alert_sent_at, signal_metrics,
         COALESCE((signal_metrics->>'higher_low')::boolean,false) AS higher_low,
         COALESCE((signal_metrics->>'vwap_reclaimed')::boolean,false) AS vwap_reclaimed,
         COALESCE((signal_metrics->>'breakout')::boolean,false) AS breakout,
         COALESCE((signal_metrics->>'momentum_up')::boolean,false) AS momentum_up,
         NULLIF(signal_metrics->>'entry_price','')::numeric AS entry_price,
         NULLIF(signal_metrics->>'target_price','')::numeric AS target_price,
         NULLIF(signal_metrics->>'stop_loss','')::numeric AS stop_loss,
         NULLIF(signal_metrics->>'risk_reward','')::numeric AS risk_reward
  FROM intraday_odr_observations
)
SELECT status, COUNT(*) AS observations,
       COUNT(*) FILTER (WHERE alert_sent_at IS NOT NULL) AS alert_marked,
       COUNT(*) FILTER (WHERE alert_sent_at IS NOT NULL AND signal_metrics IS NULL) AS alert_marked_without_immutable_snapshot,
       COUNT(*) FILTER (WHERE alert_sent_at IS NOT NULL AND signal_metrics IS NOT NULL
         AND status='CONFIRMED' AND higher_low AND vwap_reclaimed AND breakout AND momentum_up
         AND entry_price>0 AND stop_loss>0 AND target_price>entry_price
         AND stop_loss<entry_price AND risk_reward>=2.0) AS alerted_with_snapshot_passing_buy_gate,
       COUNT(*) FILTER (WHERE alert_sent_at IS NOT NULL AND signal_metrics IS NOT NULL
         AND NOT (status='CONFIRMED' AND higher_low AND vwap_reclaimed AND breakout AND momentum_up
         AND entry_price>0 AND stop_loss>0 AND target_price>entry_price
         AND stop_loss<entry_price AND risk_reward>=2.0)) AS alerted_with_snapshot_failing_buy_gate,
       COUNT(*) FILTER (WHERE signal_metrics IS NULL) AS missing_signal_snapshot
FROM odr
GROUP BY status ORDER BY status;

-- 6) PEP case audit. EXPIRED must not be counted as TARGET_HIT.
SELECT id,symbol,signal,signal_at,entry_price,target_price,stop_loss,
       highest_price,lowest_price,last_price,status,exit_price,realized_return_pct,
       target_hit_at,stop_hit_at,updated_at
FROM intraday_recommendations
WHERE symbol='PEP' AND session_date >= DATE '2026-12-14'
ORDER BY signal_at;
