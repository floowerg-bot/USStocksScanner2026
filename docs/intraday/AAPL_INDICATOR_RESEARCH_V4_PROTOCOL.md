# AAPL Indicator Research V4 — protocol and source notes

**Status:** DONE-VERIFIED — GitHub Actions run 47570158667 completed successfully; 4 unit tests passed; artifact 15953478770 verified. Results are summarized in [AAPL_INDICATOR_RESEARCH_V4.md](AAPL_INDICATOR_RESEARCH_V4.md).  
**Scope:** AAPL only; source is the existing SIP 1-minute RTH archive in Swing Neon research schema.  
**Safety:** database transaction forced read-only; no Intraday production, ODR engine, Render service, or trading configuration changes.

## Why V4
V1–V3 tested common momentum, adaptive averages, VWAP, volatility expansion and several combinations. V3's best gross event-study result was still negative after even the illustrative 4 bps round-trip cost. V4 therefore expands independent feature families and improves intraday volume normalization rather than simply adding more moving averages.

## Added families and fixed rules
- ADX(14), +DI/-DI: Wilder-smoothed directional strength and direction.
- Aroon(25): recency of rolling highs/lows.
- Chaikin Money Flow(20): close-location money flow normalized by volume.
- Money Flow Index(14): typical-price positive/negative money-flow ratio.
- Donchian(20): close above prior 20-bar high, with channel shifted to exclude current bar.
- Keltner: EMA(20) plus 1.5 × ATR(14).
- Bollinger %B and bandwidth: 20-bar SMA ± 2 standard deviations.
- NATR(14): ATR normalized by price.
- Seasonality-adjusted relative volume: current volume divided by the median volume for the same minute-of-session over the preceding 20 sessions; current session excluded.
- Opening Range Breakout: close above first 30 RTH minutes' high, eligible only after the opening range completes.
- VWAP reclaim: close crosses above session VWAP with positive 5-bar VWAP slope.
- Regime stack: ADX/DI trend + positive CMF + elevated same-slot relative volume + price above VWAP.

## Test design
- Run on 1-minute source bars at 5/15/30-minute horizons.
- Aggregate the same 1-minute bars into 5-minute bars and test 15/30/60-minute horizons. The 5-minute sample is derived, not independent.
- Signal known after candle close; hypothetical entry next bar open; exit at horizon close; reject session-crossing events.
- Per-signal per-session cooldown equals holding horizon; not a shared-capital portfolio simulation.
- Report trade count, active sessions, mean/median, win rate, profit factor, and 95% percentile bootstrap interval over active-session mean returns (2,000 replications, seed 42).
- Deduct illustrative round-trip costs of 4/8/12 bps. These are sensitivity assumptions, not measured fees/spreads/slippage.
- Thresholds and periods fixed before execution; no parameter optimization on the historical window.

## Sources consulted
1. Frontiers, “Intraday trading strategy selection under transaction costs with machine learning,” published 1 October 2026. It evaluates multiple intraday horizons and emphasizes walk-forward validation, realistic costs, benchmarks, and execution robustness: https://doi.org/10.3389/fams.2026.1888767
2. TA-Lib indicator catalogue for ADX, Aroon, ATR, CMF, MFI, OBV, volatility and cycle families: https://ta-lib.github.io/funcs.html
3. TA-Lib function reference: https://ta-lib.github.io/function.html
4. Alpaca Market Data API plan and feed documentation; Basic has IEX real-time, while SIP access for historical timestamps older than 15 minutes is documented: https://docs.alpaca.markets/us/docs/about-market-data-api
5. Alpaca minute-bar aggregation and trade-condition rules: https://docs.alpaca.markets/us/docs/market-data-faq
6. Alpaca real-time trades, quotes and bars stream schema: https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data

## Known limitations
- The AAPL date range was already observed in V1–V3. V4 is exploratory, not a fresh holdout.
- OHLCV cannot identify true bid/ask delta, order-book depth, queue position, hidden liquidity or absorption.
- Event-study cooldowns do not model shared capital, competing signals, order queue, partial fills, market impact or intrabar stop/target ambiguity.
- A candidate is not production-approved by a positive gross mean. It needs positive net expectancy after measured execution costs and confirmation on future untouched sessions.
