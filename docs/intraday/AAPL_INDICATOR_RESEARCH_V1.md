# AAPL SIP Indicator Research — V1 (2026-12-05)

## Status

- Research task: IN-024.
- Phase: Phase 1 exploratory event study — executed; task remains IN-PROGRESS.
- Scope: AAPL only, Alpaca SIP, 1-minute regular-session candles.
- Read-only source: `research.odr_market_bars_rth` in the Swing Neon research schema.
- No source rows, production tables, strategy thresholds, Render services, or trading settings were changed.

## Data gate

Before calculating indicators, the source table was read back and checked:

| Check | Observed |
|---|---:|
| Rows | 49,350 |
| Symbol / feed / timeframe | AAPL / SIP / 1Min |
| Distinct sessions | 127 |
| First ET bar | 2026-06-05 09:30 |
| Last ET bar | 2026-12-04 15:59 |
| Zero-volume bars | 0 |

The previously validated archive has 126 normal 390-minute sessions and one 210-minute early-close session. The research used the validated RTH table, not the older uncorrected ingestion table.

## Predefined research protocol

- Chronological split by session, without shuffling: first 88 sessions TRAIN (through 2026-10-09), next 19 VALIDATION (through 2026-11-05), final 20 TEST (from 2026-11-06 through 2026-12-04).
- Fixed forward horizons: 5, 15, and 30 minutes.
- Signal is evaluated after the signal candle closes; hypothetical entry is the next candle open; exit is the close at the selected horizon. Trades crossing the session boundary are excluded.
- This is an overlapping event study, not a portfolio backtest: repeated signals can overlap and the observations are not independent.
- Reported gross returns are price-only. Cost sensitivity subtracts 4 bps and 10 bps round-trip (illustrative assumptions, not verified broker fee/slippage schedules).
- No parameter optimization was performed on VALIDATION or TEST. No thresholds are selected or promoted from these results.

## Indicator definitions evaluated

- EMA trend: EMA(9) > EMA(20) > EMA(50).
- RSI regime: Wilder RSI(14) between 50 and 65 inclusive.
- MACD bullish: EMA(12)-EMA(26) above its EMA(9) signal line.
- VWAP: cumulative typical-price × volume divided by cumulative volume, reset each session; condition is close above VWAP.
- Relative volume: current minute volume divided by the mean of the preceding 20 one-minute bars, reset each session; current bar is excluded from the baseline.
- Fixed combinations: EMA trend + RSI; EMA trend + MACD + VWAP; EMA trend + RSI + relative volume.

ATR(14), Supertrend, ADX, stochastic, CCI, OBV, MFI, Bollinger/Keltner, opening-range breakout, support/resistance, VWAP deviation, and higher-low/IFVG structures were not tested in this phase and remain queued.

## Key results

All values are mean gross return in basis points (bps), using next-bar-open entry. Negative values indicate adverse average forward movement.

### Unfiltered baseline

| Horizon | TRAIN | VALIDATION | TEST |
|---:|---:|---:|---:|
| 5 min | +0.21 | -0.41 | -0.22 |
| 15 min | +0.78 | -0.87 | -0.48 |
| 30 min | +1.59 | -1.80 | -1.33 |

### Selected fixed signals — 30-minute horizon

| Signal | TRAIN mean | VALIDATION mean | TEST mean | TEST win rate | TEST PF | TEST mean after 4 bps |
|---|---:|---:|---:|---:|---:|---:|
| EMA9 > EMA20 > EMA50 | +2.30 | -1.66 | -3.00 | 44.0% | 0.76 | -7.00 |
| RSI 50–65 | +1.65 | -3.78 | -3.13 | 44.1% | 0.74 | -7.13 |
| MACD bullish | +2.85 | -1.37 | -2.34 | 47.1% | 0.79 | -6.34 |
| Close above VWAP | +2.03 | -3.14 | -3.13 | 44.4% | 0.74 | -7.13 |
| Relative volume >= 1.2 | +0.68 | -2.49 | +0.99 | 49.7% | 1.11 | -3.01 |
| EMA trend + RSI | +1.64 | -4.27 | -2.13 | 44.4% | 0.82 | -6.13 |
| EMA trend + MACD + VWAP | +4.38 | -2.14 | -2.90 | 43.9% | 0.76 | -6.90 |
| EMA trend + RSI + relative volume | +0.22 | -1.46 | -1.54 | 44.8% | 0.86 | -5.54 |

Relative volume alone was also checked at 5 and 15 minutes: TEST gross mean was +0.08 bps and +0.12 bps respectively, with TEST profit factors 1.02 at both horizons. After the illustrative 4 bps round-trip deduction, means were -3.92 and -3.88 bps.

The strongest-looking TRAIN combination (EMA trend + MACD + VWAP at 30 minutes) reversed in both later periods: +4.38 bps TRAIN, -2.14 bps VALIDATION, and -2.90 bps TEST. This is a clear warning against selecting indicators from the training period alone.

## Interpretation

1. None of the tested fixed signals produced positive TEST mean after even the illustrative 4 bps round-trip cost.
2. Most signals were negative in both VALIDATION and TEST despite positive TRAIN means. This indicates instability / regime sensitivity, not a robust edge.
3. Relative volume alone was the least weak of the tested 30-minute conditions in TEST (+0.99 bps gross), but its mean falls to -3.01 bps after the illustrative 4 bps cost; it is not an approved entry rule.
4. Because this is an overlapping event study, the sample counts and conventional win-rate/PF summaries must not be interpreted as independent trade outcomes or as a deployable strategy backtest.
5. AAPL is one symbol and the observed period is only six months. No conclusion about the broader ODR universe or future profitability is justified.

## Known limitations / next research phase

- Cost and slippage assumptions are sensitivity deductions, not measured fills. Future work must model bid/ask spread, entry/exit slippage, fees, and execution delay.
- Add non-overlapping event selection and session/day-clustered uncertainty estimates before interpreting statistical significance.
- Evaluate the remaining indicator families (ATR, ADX, Supertrend, momentum oscillators, volume-flow indicators, volatility bands, opening range, VWAP deviation, price structure) using predeclared hypotheses and the same chronological holdout discipline.
- Only after the feature-level study is frozen should a separate strategy simulation test explicit entry/exit rules, risk, no-lookahead behavior, and walk-forward robustness.
- Do not tune repeatedly against the final TEST period. If the protocol is changed after seeing TEST results, a new untouched holdout period is required.

## Safety boundary

This research did not query or modify Intraday Production, did not inspect or change the protected ODR job, did not start the 30-symbol SIP test, did not deploy/restart Render, and did not submit orders. The research dataset remains separate from the protected ODR paired-backtest records.
