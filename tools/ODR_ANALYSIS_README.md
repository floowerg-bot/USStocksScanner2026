# Offline ODR Analysis

This tool analyzes exported ODR six-month backtest results. It is intentionally offline:
- It does not import the live ODR engine.
- It does not connect to Render, Neon, Alpaca, or Telegram.
- It does not change strategy rules or submit orders.
- It is stored on the isolated `odr-analysis-tools` branch, not the Render service branch.

## Input

The script accepts either:
1. The aggregate JSON returned by `run_odr_six_month_backtest` (top-level `trades` or `per_symbol`).
2. A JSON export of per-symbol database rows, shaped as:
   ```json
   {
     "records": [
       {
         "symbol": "AAPL",
         "status": "completed",
         "coverage": {},
         "result": {
           "trades": []
         }
       }
     ]
   }
   ```

The `result` field may be an object or a JSON-encoded string.

## Read-only Neon export for the current job

Run this SELECT-only query in the appropriate Neon SQL editor after the job has completed. It returns a single JSON value with a top-level `records` array. Do not run schema changes or write queries for this analysis.

```sql
SELECT COALESCE(json_agg(to_jsonb(r) ORDER BY r.symbol), '[]'::json) AS records
FROM (
  SELECT job_id, symbol, status, coverage, result, updated_at
  FROM intraday_odr_backtest_symbols
  WHERE job_id = '1757480ed14e41278dcaabf2c36d0b0f'
) AS r;
```

Save the returned JSON value as `odr-result.json`.

## Run

From the repository root:

```bash
python tools/odr_analysis.py odr-result.json --out odr-analysis
```

For a paired baseline-versus-filtered comparison:

```bash
python tools/odr_analysis.py baseline.json --compare rsi-filtered.json --out odr-comparison
```

Run the unit tests locally:

```bash
python -m unittest discover -s tests -p 'test_odr_analysis.py'
```

## Outputs

- `odr_report.md`: overall, per-symbol, New York entry-window, and score-bucket summaries.
- `trades.csv`: normalized trade rows.
- `by_symbol.csv`
- `by_entry_window.csv`
- `by_score_bucket.csv`
- `analysis.json`: machine-readable metrics.

## Metric definitions

- Win rate: target hits divided by resolved target/stop trades. Expired trades are excluded.
- Profit Factor: sum of positive net returns divided by the absolute sum of negative net returns, using resolved trades only.
- Expectancy: mean net return of resolved trades.
- Average all-trade return: mean net return including expired trades where a return is present.
- Entry windows: based on entry timestamp converted to America/New_York.
- Paired retention: matches trades by (symbol, session_date). Both runs must use the same historical dates, data feed, costs, and entry/exit assumptions for this comparison to be meaningful.

The paired comparison reports baseline winners retained and baseline stop-loss trades excluded. It is descriptive and does not itself prove causality or statistical significance.
