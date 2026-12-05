# AAPL Indicator Audit V5 — protocol

**Status:** DONE-VERIFIED — GitHub Actions run 47574203158 succeeded; 10 unit tests passed; read-only AAPL archive analysis completed; artifact 15955432155 inspected.  
**Branch:** `research/aapl-indicator-audit-v5`  
**Scope:** AAPL SIP 1-minute regular-session research archive only.  
**Safety:** Database connection is forced read-only; no Intraday production database, ODR engine, Render service, or live-trading configuration is accessed or changed.

## Objective

Audit formula implementation, warm-up/seed behavior, edge cases, session resets, and look-ahead boundaries independently from signal profitability and transaction costs. V4 outputs remain preserved as historical results; V5 recalculates indicators and event-study outputs with corrected reference conventions.

## Reference implementation

- Python package: `TA-Lib==0.8.4`, pinned in the isolated workflow.
- The package release and Python wheels are documented at https://pypi.org/project/TA-Lib/0.8.4/.
- TA-Lib 0.8.1 introduced additional CMF, DONCHIAN, KC, RVOL and VWAP functions; see https://github.com/TA-Lib/ta-lib/blob/main/CHANGELOG.md.
- Function references: https://ta-lib.org/funcs.html.
- TA-Lib is a reference implementation, not a claim that every charting platform uses identical conventions. Any convention-sensitive output is named explicitly below.

## Indicator conventions

| Indicator | V5 implementation / convention |
|---|---|
| EMA20/EMA50 | TA-Lib EMA; reference warm-up and SMA seed |
| ATR14 / NATR14 | TA-Lib Wilder-style ATR and normalized ATR |
| +DI/-DI / ADX14 | TA-Lib directional movement and ADX, period 14 |
| Aroon25 | TA-Lib AROON; output order explicitly mapped (Down, Up); native tie/lookback rules |
| CMF20 | TA-Lib CMF; zero-range and zero-volume behavior follows reference |
| MFI14 | TA-Lib MFI; reference warm-up and zero-flow behavior |
| Donchian20 | TA-Lib channel includes current bar; breakout compares close[t] with upper[t-1] |
| Keltner | TA-Lib KC: EMA of typical price(20) ± 1.5 × ATR(14) |
| Bollinger | TA-Lib BBANDS: SMA20 ± 2 standard deviations; %B and width computed from bands |
| VWAP | Typical-price × volume cumulative ratio, reset independently per RTH session; checked against TA-Lib VWAP |
| Same-slot RVOL | Median volume of the preceding 20 sessions at the same RTH minute slot; current session excluded. This is a seasonality-adjusted custom metric, not generic rolling-bar RVOL |
| ORB30 | High of first 30 complete RTH bars; breakout eligible only from the following bar |

## Tests

1. Direct numerical equality against TA-Lib for EMA, ATR, NATR, +DI, -DI, ADX, Aroon, CMF, and MFI.
2. BBANDS and Keltner parameter/output parity.
3. Independent hand calculation for CMF, including a zero-range bar.
4. VWAP comparison against TA-Lib and explicit per-session reset.
5. Same-slot RVOL baseline excludes current session and is not affected by current bar volume.
6. Donchian breakout threshold is shifted one bar to prevent self-inclusion.
7. ORB is not eligible before the first 30 bars have completed.
8. Zero-volume/flat-price inputs do not produce infinite MFI/CMF/NATR values.
9. Prefix invariance for all tested causal indicators.
10. 5-minute OHLCV aggregation and session boundaries.
11. Run the preserved V4 formulas over the exact same 1m and derived 5m rows, then emit per-indicator deltas (absolute tolerance 1e-7) and per-signal trade/performance deltas. V4 source and results remain unchanged.

## Evaluation

- Fixed signal families retained for comparability, with 1m horizons 5/15/30m and derived 5m horizons 15/30/60m.
- Signal after bar close; entry next bar open; exit at horizon close; cross-session events excluded.
- Per-signal cooldown equals the holding horizon. This is an event study, not a shared-capital portfolio simulation.
- 2,000 active-session bootstrap replications, seed 42; illustrative 4/8/12 bps deductions are unchanged and are not actual fill costs.
- Results are recalculated because corrected formula seeding/lookbacks can change signal timing and counts.

## Exit criteria

The audit is complete only after GitHub Actions succeeds, every test passes, the read-only dataset query completes, and the report/CSV artifact is inspected. A failed or unavailable reference function must be reported as a blocker, not silently skipped.

No signal is approved for production by this audit. A future signal decision still requires an untouched future holdout, multiple-testing adjustment, measured spread/fees/slippage, and shared-capital execution simulation.


## Addendum — V5 discovery multiple-testing audit

- Export exact selected trade rows for all 60 fixed combinations, including signal/entry/exit timestamps, entry/exit prices, session date, and gross basis-point return.
- Export active-session cluster means separately; the inferential unit is the trading session, not each overlapping event.
- Compute one-sided p-values for H1: mean active-session gross return > 0 using a centered nonparametric session-cluster bootstrap (20,000 resamples).
- Apply Holm-Bonferroni across the complete fixed family of 60 combinations at family-wise alpha 0.05. Missing candidates fail closed.
- Outputs: aapl_v5_trade_returns.csv, aapl_v5_daily_returns.csv, and aapl_v5_multiple_testing.csv. Existing summary and comparison CSV schemas remain unchanged.
- This is a discovery-data correction only; it is not an untouched holdout and cannot authorize production use.
