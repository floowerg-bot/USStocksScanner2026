# AAPL Indicator Audit & Corrected Research V5

**Status:** DONE-VERIFIED  
**Date:** 2026-12-06  
**Scope:** AAPL only; validated SIP 1-minute RTH archive in the separate Swing Neon research schema.  
**Execution:** GitHub Actions run [47574203158](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47574203158) — SUCCESS.  
**Artifact:** [V5 report and comparison CSVs](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47574203158/artifacts/15955432155).  
**Protocol:** [AAPL_INDICATOR_AUDIT_V5_PROTOCOL.md](AAPL_INDICATOR_AUDIT_V5_PROTOCOL.md).

> Research-only. V4 outputs are preserved unchanged. V5 recalculates using TA-Lib 0.8.4 and explicit session-aware formulas. No production signal approval.

## 1. Data and execution validation

- Source: AAPL / SIP / 1Min / RTH, queried with PostgreSQL `default_transaction_read_only=on`.
- 49,350 source bars across 127 sessions.
- 9,870 derived 5-minute bars; no partial groups dropped.
- 49,350 unique timestamps; zero invalid OHLCV rows.
- Period: 2026-06-05 13:30 UTC through 2026-12-04 20:59 UTC.
- Reference package: TA-Lib Python 0.8.4 / C 0.8.4.
- Compile passed; all 10 unit tests passed; read-only data query and artifact upload passed.

## 2. Formula corrections and conventions

V5 uses TA-Lib's reference implementation and warm-up behavior for EMA20/50, ATR14, NATR14, +DI/-DI, ADX14, Aroon25, CMF20, MFI14, Bollinger Bands, Donchian and Keltner.

- EMA20/50 now use TA-Lib's initial seed/warm-up instead of pandas EWM seeded from the first close.
- ATR/DI/ADX use TA-Lib directional-movement and Wilder initialization/lookback.
- Aroon output order, lookback and tie handling follow TA-Lib.
- MFI zero-flow and warm-up behavior follow TA-Lib, avoiding manual divide-by-zero behavior.
- Keltner is explicitly standardized as EMA of typical price(20) ± 1.5 × ATR(14). This is a convention choice; it differs from close-centred Keltner variants.
- Donchian uses a complete prior 20-bar channel; breakout compares close[t] with upper[t-1], preventing the current bar from defining its own threshold.
- VWAP resets each RTH session and was checked against TA-Lib VWAP.
- Same-slot RVOL uses the median of the previous 20 sessions at the same RTH minute slot, excluding the current session.
- ORB becomes eligible only after the first 30 RTH bars have completed.

## 3. Direct V4-to-V5 comparison

Both implementations were run on the exact same AAPL 1m and derived 5m data.

| Comparison | Result |
|---|---:|
| Indicator/timeframe series compared | 42 |
| Series with values changed beyond 1e-7 | 22 |
| Individual indicator values changed beyond 1e-7 | 83,720 |
| Warm-up/validity-mask differences | 43 |
| Signal/timeframe/horizon combinations compared | 60 |
| Combinations with changed trade count | 19 |
| Combinations with changed gross mean | 22 |
| Largest absolute gross-mean change | 0.546 bps |

Material changes were concentrated in EMA/ATR/DI/ADX seeding, Aroon lookback/tie behavior, MFI edge handling, and the Keltner centre convention. CMF, Donchian, VWAP, VWAP slope, same-slot RVOL, and ORB matched within the 1e-7 tolerance. Bollinger differences were below that tolerance and treated as floating-point noise.

Detailed outputs are retained in the V5 artifact:
- `aapl_v4_v5_indicator_comparison.csv`
- `aapl_v4_v5_signal_comparison.csv`
- `aapl_v5_results.csv`

## 4. Recalculated V5 results

Across 60 fixed combinations:
- 3 had positive mean after illustrative 4 bps.
- 1 had positive mean after 8 bps (+0.0768 bps).
- None had positive mean after 12 bps.

Best observed candidate remained **5m Bollinger %B breakout + ADX, 30-minute horizon**:

| Metric | Result |
|---|---:|
| Trades / active days | 105 / 82 |
| Mean gross | +8.0768 bps |
| Median gross | +5.7904 bps |
| Win rate | 57.14% |
| Profit factor | 1.582 |
| After 4 bps | +4.0768 bps |
| After 8 bps | +0.0768 bps |
| After 12 bps | -3.9232 bps |
| 95% daily-cluster bootstrap interval (gross) | [-3.6832, +15.2322] bps |

The confidence interval includes zero. The selected-best result is also exposed to selection bias because 60 combinations were compared without multiple-testing correction.

Same signal at other horizons:
- 15m: 136 trades / 82 days; +5.1774 bps gross; +1.1774 after 4 bps; negative after 8/12 bps; 95% CI [-6.8739, +6.4140].
- 60m: 94 trades / 79 days; +5.6325 bps gross; +1.6325 after 4 bps; negative after 8/12 bps; 95% CI [-9.7206, +17.4112].

## 5. Decision and remaining work

**No signal is approved for Intraday/ODR production.** Formula audit IN-027 is DONE-VERIFIED. Overall AAPL research IN-024 remains IN-PROGRESS pending:
1. A future untouched holdout after freezing formulas and thresholds.
2. Multiple-testing adjustment for the candidate-selection process.
3. Measured spread, commissions, slippage and realistic fills.
4. Shared-capital portfolio simulation, including competing signals and intrabar ambiguity.

V1–V5 reuse the same 2026-06-05 to 2026-12-04 history; 5m bars are derived from 1m and are not independent. OHLCV cannot establish order-book depth, bid/ask delta, queue position, hidden liquidity or absorption. The event study is not a portfolio backtest.

No Intraday production database, ODR engine, Render service, trading rules, or live-order configuration was changed.
