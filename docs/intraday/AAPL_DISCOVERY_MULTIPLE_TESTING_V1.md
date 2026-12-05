# AAPL Discovery Multiple-Testing Audit V1

**Date:** 2026-12-06  
**Source:** AAPL SIP RTH archive, 2026-06-05 through 2026-12-04  
**CI:** [47576707110](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47576707110)  
**Artifact:** 15956980274

## Purpose

Correct the V5 discovery comparison for selection across the complete fixed family of 60 signal/timeframe/horizon combinations. This is not an untouched future holdout.

## Method

- The runner now preserves every selected event-study trade with signal, entry, and exit timestamps, prices, session date, and gross bps.
- Active-session means are preserved separately; each session contributes one cluster-level observation per candidate.
- For each candidate, a one-sided p-value tests H1: mean active-session gross return > 0 using a centered session-cluster bootstrap with 20,000 resamples.
- Holm-Bonferroni adjusts all 60 p-values at family-wise alpha 0.05. The family must be complete; missing combinations fail closed.
- Existing V5 summary and V4/V5 comparison CSV schemas remain unchanged.

## Data and verification

| Measure | Result |
|---|---:|
| SIP RTH sessions | 127 |
| Fixed candidate combinations | 60 |
| Selected event-level trade rows | 48,535 |
| Active-session candidate observations | 6,136 |
| Unit tests | 15 passed |
| Holm-significant candidates | 0 / 60 |

## Main finding

- Smallest raw one-sided p-value: **0.129644**.
- Smallest Holm-adjusted p-value: **1.000000**.
- No candidate rejects the null at FWER 5%.
- The previously strongest gross event-study candidate remains 5m BB %B breakout + ADX / 30-minute horizon: 105 trades over 82 active sessions, mean per-trade gross +8.0768 bps, and mean active-session return +5.5439 bps. Its one-sided p-value is 0.129644 and its Holm-adjusted p-value is 1.0.

## Interpretation

The earlier top candidate does not survive family-wise correction. The evidence is insufficient to distinguish any of the 60 discovery candidates from a positive-mean null at the chosen 5% family-wise level. This is not proof that future returns are zero; it means the discovery data do not justify selecting a candidate with statistical confidence after accounting for the 60-way search.

The test uses equally weighted active-session means, not a capital-weighted portfolio. Signals overlap in the same historical period. Holm correction addresses multiplicity only if the individual bootstrap p-values are valid; it does not create independent data or an out-of-sample holdout. Illustrative 4/8/12 bps deductions remain not measured execution costs.

## Decision

- No candidate is approved for Intraday/ODR production.
- IN-029 is DONE-VERIFIED.
- IN-024 remains IN-PROGRESS pending at least 60 genuinely new completed XNYS sessions, consolidated SIP NBBO quote evidence, a documented fee schedule, and shared-capital portfolio simulation.
- No production engine, database, Render service, broker, or order endpoint was changed or used.

## Artifact contents

- `aapl_v5_trade_returns.csv`
- `aapl_v5_daily_returns.csv`
- `aapl_v5_multiple_testing.csv`
- Existing V5 result and V4/V5 comparison CSVs
- Updated V5 research report
