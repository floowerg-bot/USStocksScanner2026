# AAPL Indicator Research V3 — Protocol and Source Notes

**Status:** implementation committed; GitHub Actions execution and artifact verification pending.  
**Scope:** AAPL only, SIP 1-minute regular-session OHLCV, research branch only.  
**Data source:** `research.odr_market_bars_rth`; PostgreSQL connection forced to transaction read-only.

## Research additions

| Indicator | Implementation | Research question |
|---|---|---|
| KAMA | Efficiency ratio over 10 bars; fast/slow constants 2/30 | Does adaptive smoothing improve trend-state selection versus EMA? |
| McGinley Dynamic | Recursive dynamic average, N=10 | Does asymmetric adaptive tracking add useful information? |
| Connors RSI (intraday adaptation) | RSI(3), RSI(2) of close streak, percentile rank of current 1-bar RTH return versus previous 100 valid RTH returns | Do short-term exhaustion/reversal conditions add value? |
| Choppiness Index | 14-bar log ratio of true-range sum to high-low range | Can a trend-regime filter reduce poor entries in sideways conditions? |
| Bollinger bandwidth expansion | 20-bar SMA, 2σ; compare bandwidth with its value 3 bars earlier and a trailing median | Does volatility expansion help distinguish actionable movement? |
| Relative Volume | Current volume / prior 20-bar mean, with denominator shifted to exclude current bar | Does abnormal activity add information? |
| Session VWAP deviation | Cumulative typical-price × volume / cumulative volume, reset each RTH session | Does location relative to session VWAP improve selection? |
| Candle signed-volume proxy | Close-location value × volume, cumulatively summed per session | Exploratory candle-pressure proxy only; not true CVD or order flow |

## Event-study protocol

- Signals are evaluated only after the signal candle closes.
- Hypothetical entry is the next 1-minute candle open.
- Hypothetical exit is the close at 5, 15, or 30 minutes from the signal timestamp.
- Events crossing an RTH session boundary are excluded.
- Each signal has a cooldown equal to the tested holding horizon to avoid overlapping positions for that signal.
- Report trade count, active sessions, mean/median gross return, win rate, profit factor, and mean after illustrative 4 bps and 10 bps round-trip deductions.
- This is an event study, not a portfolio simulation. It does not model shared capital, order queue, intrabar stop/target path, market impact, or actual fills.
- No optimization is performed against the historical TEST segment already observed in V1/V2.

## Implementation and data safeguards

- Trend and volatility states are continuous across RTH sessions; VWAP and signed-volume proxy reset each session.
- Overnight gap is excluded from Connors streak and return-percentile inputs.
- Connors RSI on 1-minute bars is an explicitly labelled adaptation of the common daily-bar construction. Its parameters are not claimed to be canonical for intraday use.
- The return percentile compares the current return against the preceding 100 valid RTH returns, excluding the current observation itself.
- Workflow sets `default_transaction_read_only=on`; no Neon write statements are present.
- Unit tests cover expected outputs, prefix invariance (no future-data dependence), and session VWAP reset.
- MAMA/FAMA is deferred until its Hilbert-transform/dominant-cycle implementation is independently validated. TAMA is deferred until its exact published definition and reference implementation are pinned; neither is approximated by an improvised formula.
- No true CVD, bid/ask delta, order-book depth, hidden liquidity, or absorption can be inferred from this OHLCV table.

## Sources

1. Alpaca historical stock bars API — SIP feed, pagination, timeframe, and bar fields: https://docs.alpaca.markets/us/reference/stockbars
2. Alpaca stock minute-bar construction and trade-condition filtering: https://alpaca.markets/learn/stock-minute-bars
3. Alpaca real-time stock stream — SIP/IEX feed and trade/quote/bar channels: https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data
4. TA-Lib KAMA and adaptive moving average implementation references: https://ta-lib.org/functions/kama.html
5. TA-Lib McGinley Dynamic formula and recursive behavior: https://ta-lib.org/functions/mcgd.html
6. TA-Lib Connors RSI formula and prior-return percentile rank: https://ta-lib.org/functions/crsi.html
7. Connors RSI independent formula explanation: https://www.jeroenbouma.com/projects/financetoolkit/docs/technicals/connorsrsi
8. TA-Lib Choppiness Index formula and true-range convention: https://ta-lib.org/functions/chop.html
9. TA-Lib MAMA/FAMA Hilbert-transform methodology (used to defer implementation pending independent validation): https://ta-lib.org/functions/mama.html
10. Academic discussion of KAMA's efficiency ratio and adaptive smoothing: https://discovery.ucl.ac.uk/id/eprint/10192012/2/Thesis_Piotr_Pomorski_Final.pdf

## Decision policy

No indicator or combination is approved for production by this protocol. A positive observed result is not sufficient: a confirmatory test requires a newly accumulated, untouched future holdout after the protocol is frozen, plus realistic execution-cost and portfolio-level simulation. The existing AAPL history was already observed in V1/V2 and is not a fresh holdout.
