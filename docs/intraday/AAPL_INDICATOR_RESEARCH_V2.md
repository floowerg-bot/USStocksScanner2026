# AAPL SIP Indicator Research — V2 (2026-12-05)

## Status

- Parent research task: IN-024 — IN-PROGRESS.
- Phase 2: additional indicator families and a non-overlapping event-study sensitivity — executed.
- Scope: AAPL only, SIP 1-minute regular-session OHLCV.
- Source: `research.odr_market_bars_rth` in the Swing Neon research schema, read-only.
- V1 remains unchanged and records Phase 1. This V2 is a cumulative continuation, not a replacement for V1.

## Data and split

The validated source contains 49,350 bars across 127 sessions, from 2026-06-05 09:30 ET through 2026-12-04 15:59 ET. The same chronological split was retained to avoid changing the holdout after seeing Phase 1:
- TRAIN: 88 sessions, through 2026-10-09.
- VALIDATION: 19 sessions, through 2026-11-05.
- TEST: 20 sessions, 2026-11-06 through 2026-12-04.

No source rows were written or changed.

## Phase 2 indicator definitions

All conditions are evaluated only after the signal bar closes. Entry is the next 1-minute bar open; exit is the close at the selected forward horizon. Events crossing the session boundary are excluded.

| Family | Fixed condition used |
|---|---|
| ADX / directional movement | Wilder ADX(14) > 20 and +DI > -DI |
| Supertrend | Bullish Supertrend, ATR(10) × 3 |
| Stochastic | %K(14) > %D(3), with %K < 80 |
| CCI | CCI(20) > 100 |
| OBV | OBV above EMA(20) of OBV; OBV resets at session boundary |
| MFI | MFI(14) between 50 and 80 |
| Bollinger | Close above upper band, SMA(20) ± 2 standard deviations |
| Keltner | Close above EMA(20) + 1.5 × ATR(14) |
| Opening range | Close above the high of the first 30 minutes, evaluated from 10:00 ET onward |
| VWAP deviation | Close 0%–0.5% above session VWAP |
| Higher-low structure | Two confirmed pivot lows (3 bars left / 3 bars right), latest pivot higher than prior pivot, and close above latest pivot; pivot is only available after its three right-side bars close |
| Fixed combinations | ADX directional trend + Supertrend; Supertrend + OBV; opening-range breakout + RVOL >= 1.2 |

These are exploratory fixed definitions, not tuned or approved production rules. The Supertrend implementation resets its bands/direction at each session boundary while using the continuous ATR series. The study uses OHLCV only; it cannot identify hidden liquidity, order-book absorption, queue position, or true displayed depth.

## Overlapping event-study results — 30-minute horizon

Mean gross return in bps. All tested conditions are shown below.

| Signal | TRAIN | VALIDATION | TEST | TEST trades | TEST PF | TEST after 4 bps |
|---|---:|---:|---:|---:|---:|---:|
| ADX > 20, +DI > -DI | +2.75 | -1.79 | -5.24 | 1,873 | 0.65 | -9.24 |
| Supertrend bullish | +1.91 | -2.01 | -6.72 | 3,253 | 0.52 | -10.72 |
| Stochastic K > D, K < 80 | +0.57 | -2.17 | -0.54 | 2,416 | 0.95 | -4.54 |
| CCI > 100 | +3.11 | -0.63 | -3.55 | 1,333 | 0.71 | -7.55 |
| OBV > EMA20 | +2.86 | -1.12 | -2.86 | 3,600 | 0.76 | -6.86 |
| MFI 50–80 | +2.53 | -1.42 | -3.31 | 3,150 | 0.72 | -7.31 |
| Bollinger upper breakout | +0.92 | +1.05 | -3.55 | 381 | 0.71 | -7.55 |
| Keltner upper breakout | +3.51 | +2.78 | -5.13 | 751 | 0.63 | -9.13 |
| 30m opening-range breakout | +0.95 | -2.68 | -6.29 | 876 | 0.45 | -10.29 |
| VWAP deviation 0–0.5% | +2.73 | -2.91 | -3.48 | 2,558 | 0.70 | -7.48 |
| Confirmed higher-low | +1.28 | -2.98 | -2.29 | 2,583 | 0.79 | -6.29 |
| ADX trend + Supertrend | +2.83 | -1.28 | -9.23 | 1,585 | 0.44 | -13.23 |
| Supertrend + OBV | +3.11 | +0.42 | -7.23 | 2,282 | 0.49 | -11.23 |
| ORB + RVOL >= 1.2 | +0.51 | -1.82 | -1.86 | 192 | 0.78 | -5.86 |

No tested condition had a positive TEST mean after the illustrative 4 bps round-trip deduction. The positive-looking TRAIN / VALIDATION readings for several breakout and trend conditions reversed in TEST.

## Non-overlapping 30-minute event sensitivity

To reduce the repeated-signal overlap, each condition was separately tested with a 30-minute cooldown: after accepting an event, no further event for that condition was accepted until the 30-minute forward holding window ended. This is still a simplified event study, not a portfolio simulation with shared capital or competing signals.

A 4,000-replication deterministic bootstrap (seed 42) resampled active-session mean returns to form exploratory 95% intervals. These intervals are descriptive and do not correct for testing many indicators.

| Signal | TEST trades | Active TEST days | TEST mean bps | 95% daily-cluster bootstrap interval | After 4 bps |
|---|---:|---:|---:|---:|---:|
| ADX > 20, +DI > -DI | 124 | 20 | -1.19 | [-7.50, +2.54] | -5.19 |
| Supertrend bullish | 148 | 20 | -4.31 | [-11.99, +0.20] | -8.31 |
| Stochastic K > D, K < 80 | 221 | 20 | +0.22 | [-3.12, +4.12] | -3.78 |
| CCI > 100 | 146 | 20 | -0.36 | [-5.74, +4.56] | -4.36 |
| OBV > EMA20 | 197 | 20 | -1.19 | [-5.59, +2.81] | -5.19 |
| MFI 50–80 | 199 | 20 | -0.28 | [-3.95, +3.48] | -4.28 |
| Bollinger upper breakout | 104 | 20 | -0.50 | [-8.00, +7.04] | -4.50 |
| Keltner upper breakout | 102 | 20 | -1.54 | [-8.25, +7.00] | -5.54 |
| 30m opening-range breakout | 36 | 6 | -0.05 | [-6.05, +2.55] | -4.05 |
| VWAP deviation 0–0.5% | 131 | 19 | -0.86 | [-13.68, +1.36] | -4.86 |
| Confirmed higher-low | 164 | 20 | -2.15 | [-6.73, +2.53] | -6.15 |
| ADX trend + Supertrend | 97 | 20 | -4.96 | [-14.68, -0.98] | -8.96 |
| Supertrend + OBV | 138 | 20 | -3.38 | [-10.15, +0.90] | -7.38 |
| ORB + RVOL >= 1.2 | 34 | 6 | -2.60 | [-9.43, +1.16] | -6.60 |

Stochastic was the only condition with a slightly positive non-overlapping TEST mean (+0.22 bps), but its confidence interval spans materially negative and positive outcomes, and the mean after the illustrative 4 bps cost is -3.78 bps. It is not an edge and is not approved for use.

## Interpretation and decision

1. Phase 2 does not identify a robust, cost-resilient AAPL entry signal.
2. The non-overlapping test weakens the appearance of any small positive result; all TEST means after the 4 bps cost are negative.
3. The ADX + Supertrend combination has a negative daily-cluster bootstrap interval in this sample, but this single-sample observation is not a universal claim and should not be turned into a short signal or production filter.
4. Do not select thresholds from the TEST segment. The holdout has now been observed in both Phase 1 and Phase 2; further strategy tuning against it would create selection bias. A genuinely new untouched period or a new symbol-level external holdout is required for confirmatory work.
5. No candidate is promoted to ODR production. No trading rule, risk parameter, target, or stop is changed.

## Still outstanding

- Audit indicator implementation against independent reference calculations / unit tests, particularly Supertrend and session boundary behavior.
- Add robust event-level handling for gaps, spread, slippage, fees, and execution delay using actual quote/trade data if available.
- Test 5-minute aggregation derived from the validated 1-minute SIP candles, with explicit timestamp alignment and no-lookahead.
- Obtain order-book / quote depth data before attempting absorption or hidden-liquidity claims; OHLCV alone is insufficient.
- Use a new untouched holdout for any confirmatory strategy design, and model non-overlapping trades, shared capital, stop/target intrabar ambiguity, and portfolio-level drawdown.
- Extend to other symbols only after the research protocol is frozen; do not treat AAPL as representative of the whole universe.

## Safety boundary

Read-only research only. No Intraday Production tables or services were queried or modified; no protected ODR job was inspected or changed; no 30-symbol SIP test was started; no Render deployment/restart occurred; no trading orders were submitted.
