# Intraday Intelligence — IEX 30-symbol exploratory replay

**Run:** [GitHub Actions #49399408078](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49399408078)  
**Window:** 2026-09-15 13:30 UTC through 2026-12-14 20:59 UTC  
**Coverage:** 30 / 30 configured symbols returned usable 1-minute bars  
**Feed:** Alpaca IEX (partial-market feed; not consolidated SIP)  
**Mode:** READ_ONLY research; GET-only market-data requests; no orders

## Assumptions

- Starting equity: $100,000
- Risk per trade: 0.5%
- Maximum concurrent positions: 3
- Daily loss guard: 1.5%
- Stop: 1.5 × 5-minute ATR
- Target: 2R
- Slippage: 5 bps per side
- Commission: $0 per share (not included; results are optimistic on costs)
- If stop and target touch in the same minute, stop is assumed first.
- Entry at the next available 1-minute bar open after signal close.
- Two policies: close positions at session end; or hold until target/stop.

## Portfolio results

| Metric | Close at session end | Hold overnight |
|---|---:|---:|
| Trades | 400 | 397 |
| Wins / losses | 119 / 281 | 110 / 287 |
| Win rate | 29.75% | 27.71% |
| Win-rate 95% Wilson CI | 25.48%–34.41% | 23.53%–32.31% |
| Profit factor | 0.664 | 0.688 |
| Expectancy / trade | -$61.17 | -$59.86 |
| Net P&L | -$24,469.25 | -$23,766.19 |
| Net return | -24.47% | -23.77% |
| Maximum drawdown | -26.98% | -24.95% |

## Close-at-session-end breakdown

| Setup | Trades | Wins | Win rate | Profit factor | Expectancy | Net P&L |
|---|---:|---:|---:|---:|---:|---:|
| ORB | 175 | 54 | 30.86% | 0.765 | -$39.48 | -$6,909.85 |
| VWAP_PULLBACK | 225 | 65 | 28.89% | 0.595 | -$78.04 | -$17,559.40 |

| Signal label | Trades | Wins | Win rate | Profit factor | Expectancy | Net P&L |
|---|---:|---:|---:|---:|---:|---:|
| STRONG BUY | 193 | 57 | 29.53% | 0.682 | -$56.74 | -$10,951.02 |
| BUY | 207 | 62 | 29.95% | 0.647 | -$65.31 | -$13,518.23 |

## Interpretation

1. The current modeled strategy is negative across both session policies in this exploratory 3-month sample.
2. STRONG BUY did not outperform BUY; score strength is not validated as a predictor in this sample.
3. ORB was less weak than VWAP_PULLBACK, but both had profit factor below 1 and negative expectancy. Do not infer an ORB edge from this sample alone.
4. These are strategy-model results, not a tick-by-tick replay of every archived production recommendation. The current simulation uses the coded ORB/VWAP rule model and IEX data.
5. IEX is a partial-market feed; zero commission understates costs. Results must not be presented as expected live performance.

## Next validation gates

- Replay exact archived recommendation timestamps, entries, stops, targets, and expiry windows against timestamped bars.
- Include commissions, regulatory fees where applicable, and sensitivity tests for slippage.
- Obtain SIP/consolidated data where licensed and entitled.
- Use chronological development / validation / untouched out-of-sample periods.
- Report symbol, session-time, trend, setup, and score subgroup results with sample counts and confidence intervals.
- No production threshold, risk, or strategy changes until the out-of-sample results support them.

**Safety:** No live orders were submitted. No production code, risk settings, targets, or stops were changed by this audit.
