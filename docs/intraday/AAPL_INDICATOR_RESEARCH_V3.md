# AAPL SIP Indicator Research — V3 Results (2026-12-06)

## Status

- **Execution:** DONE-VERIFIED.
- **GitHub Actions:** run [47569319965](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47569319965) — success.
- **Unit tests:** compile and all 3 V3 unit tests passed before the data query.
- **Data access:** read-only PostgreSQL transaction; no data writes.
- **Decision:** no production signal approved.

## Data validation

| Check | Result |
|---|---:|
| Symbol / feed / timeframe | AAPL / SIP / 1Min |
| Rows | 49,350 |
| Sessions | 127 |
| First bar | 2026-06-05 09:30 ET |
| Last bar | 2026-12-04 15:59 ET |
| Unique timestamps | 49,350 |
| Invalid OHLCV rows | 0 |

The source is the previously validated RTH archive `research.odr_market_bars_rth`. This is the same historical window already observed in V1/V2, not a fresh holdout.

## Method

- Indicators: KAMA, McGinley Dynamic, intraday-adapted Connors RSI, Choppiness Index, Bollinger bandwidth expansion, Relative Volume, session VWAP deviation, candle close-location signed-volume proxy, and fixed combinations.
- Signal is evaluated after the signal bar closes; hypothetical entry is the next bar open.
- Exit is the close 5, 15, or 30 minutes from the signal timestamp. Events crossing the RTH session boundary are excluded.
- Per-signal cooldown equals the holding horizon to reduce overlapping events.
- Reported metrics: trades, active sessions, mean/median gross bps, win rate, profit factor, and mean after illustrative 4/10 bps round-trip deductions.
- KAMA / McGinley / rolling trend and volatility state carry across RTH sessions; VWAP and candle signed-volume proxy reset per session.
- Connors RSI is explicitly an intraday adaptation. Its current return rank compares against the previous 100 valid RTH returns; current observation and overnight gap are excluded.
- The 3 unit tests verify indicator outputs, prefix invariance (no future data dependency), and session VWAP reset.
- This is an event study, not a portfolio simulation. No actual spread, queue, market impact, shared capital, or intrabar execution path is modeled.

## Results — all tested signals

Mean returns in basis points (bps). The after-cost columns subtract the assumed round-trip cost from the gross mean.

| Signal | Horizon | Trades | Active days | Gross mean | Win % | PF | After 4 bps | After 10 bps |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| KAMA | 5m | 5,362 | 127 | +0.1327 | 49.37 | 1.027 | -3.8673 | -9.8673 |
| Bollinger bandwidth expansion | 5m | 3,716 | 127 | +0.0612 | 50.62 | 1.011 | -3.9388 | -9.9388 |
| McGinley Dynamic | 5m | 5,475 | 127 | +0.0472 | 49.15 | 1.009 | -3.9528 | -9.9528 |
| Connors RSI rebound | 5m | 3,081 | 127 | -0.0315 | 50.50 | 0.994 | -4.0315 | -10.0315 |
| Choppiness + EMA20 trend | 5m | 942 | 126 | -0.0608 | 50.32 | 0.991 | -4.0608 | -10.0608 |
| KAMA + Choppiness + RVOL | 5m | 547 | 124 | -0.4740 | 49.91 | 0.938 | -4.4740 | -10.4740 |
| RVOL + VWAP location | 5m | 1,798 | 122 | -0.6860 | 47.27 | 0.876 | -4.6860 | -10.6860 |
| Signed-volume proxy confirmation | 5m | 1,168 | 121 | -0.7286 | 47.35 | 0.871 | -4.7286 | -10.7286 |
| Choppiness + EMA20 trend | 15m | 517 | 125 | +1.2623 | 53.19 | 1.122 | -2.7377 | -8.7377 |
| McGinley Dynamic | 15m | 2,220 | 127 | +0.2598 | 49.64 | 1.030 | -3.7402 | -9.7402 |
| KAMA | 15m | 2,253 | 127 | +0.2584 | 50.24 | 1.030 | -3.7416 | -9.7416 |
| Connors RSI rebound | 15m | 1,830 | 127 | +0.1639 | 50.87 | 1.019 | -3.8361 | -9.8361 |
| Bollinger bandwidth expansion | 15m | 1,726 | 127 | +0.1365 | 50.81 | 1.014 | -3.8635 | -9.8635 |
| KAMA + Choppiness + RVOL | 15m | 383 | 123 | -0.2630 | 48.56 | 0.978 | -4.2630 | -10.2630 |
| RVOL + VWAP location | 15m | 974 | 122 | -0.4351 | 49.18 | 0.955 | -4.4351 | -10.4351 |
| Signed-volume proxy confirmation | 15m | 728 | 121 | -1.0708 | 49.31 | 0.890 | -5.0708 | -11.0708 |
| Choppiness + EMA20 trend | 30m | 436 | 124 | **+2.2730** | 51.15 | 1.165 | **-1.7270** | -7.7270 |
| KAMA + Choppiness + RVOL | 30m | 335 | 122 | +2.0444 | 53.13 | 1.146 | -1.9556 | -7.9556 |
| McGinley Dynamic | 30m | 1,262 | 127 | +0.6492 | 49.37 | 1.053 | -3.3508 | -9.3508 |
| KAMA | 30m | 1,275 | 127 | +0.5884 | 50.20 | 1.047 | -3.4116 | -9.4116 |
| Bollinger bandwidth expansion | 30m | 1,132 | 127 | +0.1425 | 49.20 | 1.010 | -3.8575 | -9.8575 |
| Connors RSI rebound | 30m | 1,135 | 127 | +0.0506 | 48.37 | 1.004 | -3.9494 | -9.9494 |
| Signed-volume proxy confirmation | 30m | 515 | 121 | -0.2471 | 49.13 | 0.982 | -4.2471 | -10.2471 |
| RVOL + VWAP location | 30m | 648 | 122 | -0.7647 | 48.61 | 0.948 | -4.7647 | -10.7647 |

## Interpretation

1. The best raw mean was Choppiness + EMA20 trend at 30m: +2.2730 bps gross. It remained -1.7270 bps after the illustrative 4 bps cost and -7.7270 bps after 10 bps.
2. KAMA + Choppiness + RVOL at 30m was +2.0444 bps gross, but -1.9556 bps after 4 bps and -7.9556 bps after 10 bps.
3. At 15m, Choppiness + EMA20 trend was +1.2623 bps gross, but -2.7377 bps after 4 bps.
4. No tested signal or combination had a positive mean after the 4 bps sensitivity deduction; all after-10-bps means were negative.
5. Small gross positive readings are not proof of an edge. These signals were tested on the same already-observed 2026-06-05 to 2026-12-04 sample, and many signals were compared. Selection bias and backtest overfitting remain material risks.
6. The OHLCV signed-volume proxy is not true CVD, bid/ask delta, order-book depth, hidden liquidity, or absorption.

## Decision and next research steps

- **No V3 indicator is approved for ODR production.**
- Keep the core Intraday engine, ODR logic, target/stop rules, and production services unchanged.
- Freeze this V3 protocol. Collect new future AAPL sessions, then run a confirmatory holdout that was not observed in V1/V2/V3.
- Before a confirmatory strategy simulation, add measured quote-based spread/slippage where available, portfolio-level position competition, and intrabar exit-path handling.
- Validate MAMA/FAMA only with an independently checked Hilbert-transform implementation. Do not improvise TAMA without a pinned published formula and reference implementation.
- Extend to the remaining 29 symbols only after the separate archive work is authorized and the data quality checks are retained.

## External references

- Alpaca historical stock bars and SIP feed: https://docs.alpaca.markets/us/reference/stockbars
- Alpaca minute-bar construction and trade-condition filtering: https://alpaca.markets/learn/stock-minute-bars
- Kaufman Adaptive Moving Average methodology: https://discovery.ucl.ac.uk/id/eprint/10192012/2/Thesis_Piotr_Pomorski_Final.pdf
- McGinley Dynamic formula: https://ta-lib.org/functions/mcgd.html
- Connors RSI formula: https://ta-lib.org/functions/crsi.html
- Choppiness Index formula: https://ta-lib.org/functions/chop.html
- MAMA/FAMA Hilbert-transform methodology: https://ta-lib.org/functions/mama.html
- Probability of backtest overfitting (Bailey et al.): https://doi.org/10.21314/jcf.2016.322
- Intraday technical trading and transaction-cost sensitivity: https://doi.org/10.1016/j.frl.2016.04.014
- Intraday liquidity forecasts and transaction costs: https://doi.org/10.1002/for.3164

## Reproducibility

- Research runner: `research/aapl_indicator_research_v3.py`
- Unit tests: `research/test_aapl_indicator_research_v3.py`
- Workflow: `.github/workflows/aapl-indicator-research-v3.yml`
- Successful run: `47569319965`
- Artifact ID: `15953184276` (Markdown report + CSV; retained until 2027-01-04)
- Research runner commit: `8d268128b48c402127c8750ec6ad5eb01cc0c79b`
