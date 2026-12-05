# AAPL Indicator Research V4 — Expanded indicator families

**Status:** DONE-VERIFIED — exploratory only; no production approval.  
**Run:** [GitHub Actions 47570158667](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47570158667)  
**Artifact:** [aapl-indicator-research-v4.zip](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47570158667/artifacts/15953478770)

## Scope and data validation

- AAPL SIP 1-minute RTH source: 49,350 bars, 127 sessions, 49,350 unique timestamps, zero invalid OHLCV rows.
- Window: 2026-06-05 09:30 ET through 2026-12-04 15:59 ET.
- Derived 5-minute bars: 9,870; no partial 5-minute groups dropped.
- 60 signal/timeframe/horizon combinations: 10 fixed signals × 3 horizons × 2 timeframes.
- Research branch runner: `research/aapl_indicator_research_v4.py`; unit tests: `research/test_aapl_indicator_research_v4.py`.

## New indicator families

ADX/+DI/-DI, Aroon(25), Chaikin Money Flow(20), MFI(14), prior-channel Donchian(20), Keltner(EMA20 ± 1.5 ATR14), Bollinger %B/bandwidth, NATR(14), same-minute-of-session relative volume using the prior 20 sessions, 30-minute Opening Range Breakout, VWAP reclaim/slope, and a fixed multi-factor regime stack.

## Method

- 1-minute signals tested at 5/15/30-minute horizons.
- Derived 5-minute signals tested at 15/30/60-minute horizons.
- Signal known after bar close; hypothetical entry next bar open; exit at the horizon close; cross-session events excluded.
- One event per signal at a time per session; cooldown equals holding horizon.
- Fixed periods/thresholds; no parameter optimization.
- 95% interval: 2,000-replication percentile bootstrap over active-session mean returns, seed 42.
- Illustrative round-trip cost deductions: 4/8/12 bps. These are sensitivity assumptions, not measured spreads, commissions, slippage, or actual fills.

## Strongest observations

| Timeframe / signal | Horizon | Trades | Active days | Gross mean | Win rate | Profit factor | After 4 bps | After 8 bps | After 12 bps | 95% gross CI |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5m BB %B breakout + ADX | 30m | 105 | 82 | +8.0768 bps | 57.14% | 1.582 | +4.0768 | +0.0768 | -3.9232 | [-3.6832, +15.2322] |
| 5m BB %B breakout + ADX | 60m | 94 | 79 | +5.6325 bps | 46.81% | 1.262 | +1.6325 | -2.3675 | -6.3675 | [-9.7206, +17.4112] |
| 5m BB %B breakout + ADX | 15m | 136 | 82 | +5.1774 bps | 51.47% | 1.450 | +1.1774 | -2.8226 | -6.8226 | [-6.8739, +6.4140] |
| 1m regime stack | 30m | 451 | 111 | +3.3567 bps | 49.22% | 1.275 | -0.6433 | -4.6433 | -8.6433 | [-4.2723, +3.9679] |
| 1m VWAP reclaim + CMF | 30m | 111 | 77 | +2.5217 bps | 52.25% | 1.206 | -1.4783 | -5.4783 | -9.4783 | [-4.1829, +11.8546] |

Across all 60 combinations:
- 3 combinations had positive mean after the illustrative 4 bps deduction.
- Only 1 remained barely positive after 8 bps (+0.0768 bps).
- None remained positive after 12 bps.
- The 95% gross bootstrap intervals for the leading candidates include zero. After deducting costs, their intervals also include zero.
- V3's best signal (Choppiness + EMA20 at 30m) remained negative after the 4 bps sensitivity deduction; V4's leading candidate is a different 5-minute BB expansion/breakout + ADX condition.

## Decision

**No production signal is approved.** The 5-minute Bollinger %B breakout + ADX condition is retained as the sole candidate for a future confirmatory study, not as a live recommendation. Its gross average is promising in this sample, but the confidence interval is wide, the result is sensitive to costs, and it is the best result selected from 60 comparisons.

Next validation must:
1. Freeze this candidate and its exact parameters before collecting/using future observations.
2. Use newly accumulated, untouched AAPL sessions.
3. Model actual bid/ask spread, commissions, slippage, order type, partial fills, and market impact.
4. Run a single shared-capital portfolio simulation with entry/exit rules and intrabar ambiguity.
5. Apply a multiple-testing / selection-bias adjustment before interpreting the selected candidate.

## Limitations

- V1–V4 share the same historical period; this is not an untouched holdout.
- The 5-minute series is derived from the same 1-minute archive and is not independent evidence.
- Event-study cooldowns are not a portfolio backtest.
- OHLCV does not reveal true bid/ask delta, order-book depth, queue position, hidden liquidity, or absorption.
- The ADX/DI calculation is a Wilder-style implementation; this run's tests check no-lookahead and output integrity, not an independent TA-Lib numerical parity audit.
- Bootstrap intervals are not corrected for selection among 60 tested combinations.

## External research and data references

- Gaona, Rangel-Madariaga & Uribe (2026), *Intraday trading strategy selection under transaction costs with machine learning*: https://doi.org/10.3389/fams.2026.1888767
- TA-Lib indicator catalogue (ADX, Aroon, ATR, CMF, MFI, volume and volatility families): https://ta-lib.github.io/funcs.html
- Alpaca Market Data API coverage/feed documentation: https://docs.alpaca.markets/us/docs/about-market-data-api
- Alpaca market data FAQ / bar aggregation: https://docs.alpaca.markets/us/docs/market-data-faq
- Aparicio & López de Prado (2018), *How hard is it to pick the right model? MCS and backtest overfitting*: https://doi.org/10.3233/AF-180231
- Bailey et al. (2017), *The probability of backtest overfitting*: https://doi.org/10.21314/JCF.2016.322
- Rink (2023), *The predictive ability of technical trading rules*: https://doi.org/10.1007/s11408-023-00433-2
