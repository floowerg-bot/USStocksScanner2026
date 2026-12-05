# ODR — Engineering Architecture and Verification Boundary
**Version:** 1.1  
**Updated:** 2026-12-05  
**Parent project:** Intraday Intelligence  
**Purpose:** Opening Dip Reversal diagnostic scanner and historical-analysis module.

## 1. Purpose and isolation
ODR detects a post-open decline that forms a low and begins an upward reversal. Its documented inputs include 1-minute/5-minute price action, VWAP, momentum, volume, and higher-low structure. ODR remains a separate diagnostic module. Its backtest results must not be merged into core Intraday BUY/STRONG BUY performance or change production signals automatically.

## 2. Source-verification status
The project register names `intraday_odr.py` as the engine and `intraday_app.py` as the task/orchestration integration. However, `intraday_odr.py` and `test_intraday_odr.py` were **not found at those paths on the repository default ref inspected on 2026-12-05**. Therefore this document deliberately does not claim a verified function-level call graph or exact implementation details for that module.

Before changing ODR code:
1. Inspect branches and identify the branch actually containing the ODR implementation.
2. Fetch the exact source and tests from that branch.
3. Compare the branch with the production deployment commit.
4. Replace the provisional architecture section below with a source-derived function map.
5. Do not create a replacement `intraday_odr.py` from this document or memory.

## 3. Verified design contracts from the project register
- ODR is a distinct scanner/diagnostic path within the broader Intraday project.
- It is not a short-selling strategy and must not be merged into the core BUY signal engine.
- Historical comparisons must label their market-data feed. IEX and SIP results are not comparable as if they were the same feed.
- The six-month historical test is intended to compare nine exit variants:
  `baseline`, `target_1r`, `target_1_25r`, `target_1_5r`, `stop_1_25x`, `stop_1_5x`, `time_exit_15m`, `time_exit_30m`, `time_exit_45m`.
- When stop and target are both touched within the same candle, the recorded simulation rule gives priority to the stop.
- SIP historical requests apply a 16-minute end-time safety offset according to the merged PR #14 record; IEX behavior is intended to remain unchanged.

These are documented project decisions/history, not independently re-executed code verification in this pass.

## 4. Known orchestration and persistence boundary
The ODR register records that the task integration in `intraday_app.py` receives per-symbol completion events and attempts to save results to `intraday_odr_backtest_symbols`. A prior code audit identified a dangerous failure mode: a persistence exception was logged but did not necessarily fail the parent task. A task could therefore appear complete while a per-symbol result was missing.

Required integrity rule:
- A symbol is not complete until its result row is confirmed persisted.
- The overall job is not fully complete until every requested symbol has a terminal status and the expected result payload is present.
- Persistence failures must be reflected in task status/result summary, not only logs.
- Validate the nine expected variant keys in each successful symbol result.

## 5. Historical job gates
For the AAPL SIP validation job recorded as `ea1934ca0654435d9ebca1f2c1901de5`, the last recorded checkpoint was running and had no persisted AAPL result row yet. That checkpoint is historical and must not be treated as current state.

Do not start the 30-symbol SIP test solely because the old checkpoint exists. First query the current task registry and symbol-results table. Proceed only after confirming:
1. AAPL task reached a terminal successful state;
2. AAPL row exists in `intraday_odr_backtest_symbols`;
3. coverage is complete and the result payload is present;
4. all nine exit-variant keys exist;
5. no active protected job will be disrupted.

## 6. Expected architecture map — provisional, not source-verified
```mermaid
flowchart TD
  TG[Telegram command] --> APP[intraday_app.py task entry]
  APP --> TASK[Neon task registry]
  APP --> WORKER[ODR historical worker]
  WORKER --> DATA[Alpaca historical bars]
  WORKER --> SIM[ODR per-symbol simulation]
  SIM --> VAR[9 exit-variant summaries]
  WORKER --> SAVE[intraday_odr_backtest_symbols]
  SAVE --> VERIFY[Persistence verification]
  WORKER --> SUMMARY[Job summary]
  VERIFY --> SUMMARY
  SUMMARY --> TGOUT[Telegram completion notice]
```

The diagram represents the documented workflow and required integrity checkpoints. It is not a verified function-level dependency graph until the actual ODR source branch is inspected.

## 7. Required regression suite before closing the persistence issue
- Simulate per-symbol save success and assert the row/payload is persisted.
- Simulate database exception during per-symbol save and assert the job cannot be reported as fully successful.
- Simulate a missing row after a nominal symbol-complete callback and assert a persistence error is surfaced.
- Verify partial-coverage symbols are explicitly marked and cannot masquerade as full coverage.
- Verify the nine exit-variant keys and summary aggregation.
- Verify stop-wins tie handling for a candle touching both stop and target.
- Verify SIP cutoff offset and unchanged IEX end-time behavior.

No tests were executed as part of this documentation-only task.

## 8. Do-not-change list without separate approval
- ODR entry criteria and signal thresholds.
- The nine exit-variant definitions.
- Baseline tie-breaking rule.
- Production feed default.
- The rule that ODR results remain separate from core Intraday results.
- Historical job records and existing results.



## 10. SIP research candle archive — AAPL validation

A separate research-only archive has been created for historical indicator research. It is not the protected Intraday production database and is not the ODR paired-backtest result table.

- GitHub research branch: `research/aapl-sip-candle-store`.
- Workflow: `.github/workflows/aapl-sip-candle-store.yml`.
- Data source: Alpaca SIP, 1-minute bars, raw adjustment.
- Research storage: the `research` schema in the Swing Neon project's `production` branch. This schema is used only for the research archive; no Intraday production tables or rows were read or modified.
- Source/ingestion archive: `research.odr_market_bars` and `research.odr_dataset_runs`. Earlier ingestion rows remain preserved and may include records outside the official early-close boundary.
- Authoritative validated regular-session dataset: `research.odr_market_bars_rth`; run metadata: `research.odr_dataset_runs_rth`.
- Validation uses the XNYS exchange calendar, including early closes. It starts at midnight America/New_York, excludes incomplete current sessions, filters each bar to `open <= timestamp < close`, and fails the workflow if any session's observed minute count differs from the calendar's expected minutes.
- Verified workflow run: `47562736294`, commit `13ffe43f5a1d8d7769a8c084ddf56014fe8a61c2`.
- Verified AAPL dataset: 49,350 SIP 1-minute RTH bars across 127/127 completed sessions from 2026-06-05 through 2026-12-04 (182 calendar days). Of these, 126 sessions have 390 bars and the 2026-11-27 early-close session has 210 bars.
- Independent Neon read-back confirmed 49,350 rows and 49,350 distinct timestamps, zero intraday gaps over one minute, zero invalid OHLCV rows, and metadata `coverage_complete=true`.
- No rows were deleted from the earlier archive. The validated RTH table is the source of truth for subsequent indicator research.
- This confirms data coverage and persistence only. It does not validate ODR signal quality, strategy profitability, or the protected 30-symbol backtest, and it does not release any existing Intraday safety gate.

## 9. Version history
- 1.0 — 2026-12-05: Created an explicit verification boundary because ODR source/test files were not found on the inspected default ref; captured known workflow and persistence safeguards without inventing source implementation.
- 1.1 — 2026-12-05: Added the separate AAPL SIP research archive, XNYS early-close-aware validation, verified 49,350-bar/127-session dataset, and explicit separation from Intraday production/backtest results.
