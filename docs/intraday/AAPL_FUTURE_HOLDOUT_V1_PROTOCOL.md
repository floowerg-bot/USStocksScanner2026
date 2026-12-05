# AAPL Future Holdout V1 — preregistration

**Status:** PREREGISTERED — execution blocked until genuinely new, complete post-cutoff market sessions exist.  
**Parent task:** IN-024 (AAPL research validation).  
**Branch:** `research/aapl-holdout-v1-main`.  
**Frozen reference:** AAPL Indicator Audit V5, TA-Lib Python/C 0.8.4.  
**Historical discovery cutoff:** 2026-12-04 20:59:00 UTC (last bar in the validated V5 RTH archive).  
**Safety:** Research-only. No Intraday production database, ODR engine, Render service, production configuration, or order endpoint may be accessed or changed.

## 1. Purpose and anti-leakage boundary

This protocol is committed before examining any post-cutoff outcomes. All V1–V5 observations from 2026-06-05 through 2026-12-04 are discovery/development data and are permanently excluded from the holdout score. The 5-minute bars are derived from 1-minute bars and are not independent observations.

The holdout begins with the first complete XNYS regular session strictly after 2026-12-04. Do not backfill, relabel, or reuse any pre-cutoff row as holdout. Do not inspect holdout performance while changing the signal, indicator conventions, threshold, horizon, entry, exit, or cost model. If a rule must change, version a new protocol and reserve a later untouched period.

## 2. Frozen primary hypothesis

Only one primary candidate is tested in the holdout:

- Instrument: AAPL common stock.
- Data: consolidated SIP, 1-minute RTH OHLCV; 5-minute bars derived within each XNYS session from complete groups of five 1-minute bars.
- Indicator reference: exact V5 implementation and pinned TA-Lib 0.8.4 conventions.
- Signal: V5 `sig_bb_break_adx` on the 5-minute timeframe, defined as:
  - Bollinger %B > 1.0;
  - Bollinger width > its trailing 50-bar median (minimum 30 valid observations);
  - ADX(14) > 20.
- Signal time: after the 5-minute signal bar has fully closed.
- Entry: next 5-minute bar open, but executable cost accounting must use the contemporaneous best ask/available quote evidence, not the OHLC open as a fill.
- Planned holding horizon: 30 minutes (six 5-minute bars); exit at the first executable quote at/after the scheduled horizon. If no valid quote exists, mark the trade unexecutable/missing and do not silently substitute a close.
- One open AAPL position at a time; no overlapping trades. Re-entry cooldown is six 5-minute bars from the signal.
- Long-only. No short entries, discretionary exits, stop/target substitutions, or parameter optimization in this test.

The signal formula, parameters, warm-up rules, session boundaries, and horizon are frozen. No alternate signal or horizon may replace the primary result after holdout outcomes are visible.

## 3. Data-quality and coverage gates

A holdout run must fail closed unless all of the following are satisfied:

1. Every included session is a completed XNYS regular session, including early-close rules.
2. Every expected RTH minute is present exactly once; no duplicate timestamps, missing minutes, invalid OHLCV, or partial 5-minute groups.
3. Data feed is explicitly SIP. IEX rows are rejected.
4. All source timestamps are UTC-aware and ordered; session grouping uses America/New_York / XNYS calendar.
5. No session on or before the discovery cutoff is included.
6. Quote records used for cost estimation are time-aligned to each entry/exit, non-crossed, and no more than five seconds stale; they identify the consolidated best bid/ask. Missing quote coverage is reported and cannot be treated as zero spread.
7. The holdout data snapshot and its first/last timestamps, session count, source feed, row counts, and checksum are recorded before performance is calculated.

Input CSV schema is enforced by the evaluator: bars require `ts,open,high,low,close,volume,symbol,feed,timeframe`; the session manifest requires `session_date,expected_minutes,calendar,calendar_version` with calendar `XNYS`; quotes require `ts,bid,ask,symbol,feed,quote_type` with AAPL/SIP/NBBO; fees JSON requires `commission_per_share_usd,other_fee_per_share_usd,sell_notional_fee_rate,source,effective_date`. The evaluator records SHA-256 checksums for all four input files.\n\nOHLCV-only data can test signal timing and gross event returns, but cannot establish measured spread, queue position, market impact, or actual fills. If valid historical NBBO quote evidence is unavailable, the measured-cost and realistic-fill gates remain BLOCKED and the study cannot pass.

## 4. Statistical plan and multiple-testing correction

The historical V5 discovery compared 60 signal/timeframe/horizon combinations. Its selected-best estimate is therefore selection-biased and its existing bootstrap interval is not multiplicity-adjusted.

Before any new performance claim:

- Recompute the 60 discovery candidates from the frozen V5 outputs and apply Holm-Bonferroni family-wise error correction at alpha = 0.05 to the family of 60 one-sided tests against zero gross expectancy. Report all raw and adjusted p-values; no candidate is declared significant if its adjusted p-value exceeds 0.05.
- Treat this correction as a discovery-stage audit only. It does not convert discovery history into holdout data.
- The untouched holdout has exactly one pre-registered primary candidate. Use a one-sided 5% test of net expectancy > 0, alongside a 95% session-cluster bootstrap confidence interval. Report the two-sided interval as well.
- Bootstrap by trading session, not by individual overlapping bars. Preserve within-session dependence.
- Report trade count, active sessions, mean/median net bps, win rate, profit factor, worst trade, worst session, max drawdown, and confidence intervals.
- Do not run or report unregistered secondary candidates as confirmatory. Any exploratory analysis must be clearly labelled and requires a new future holdout for confirmation.

## 5. Measured execution-cost model

Cost must be measured from time-aligned SIP quote/trade evidence, not selected from a convenient fixed bps assumption.

For each executed simulated trade, retain:
- signal close timestamp and next-bar entry decision timestamp;
- best bid, best ask, midpoint, quote timestamp and quote age at entry and exit;
- simulated buy at ask and sell at bid (or a stricter observed execution price if a validated fill model is available);
- commissions and applicable regulatory/exchange fees as separately itemized, with source and effective date;
- additional slippage/market-impact estimate only when supported by observed quote/trade data and a predeclared method;
- missing/stale/crossed quote flags and excluded-trade reason.

Net return is calculated after spread, fees, and any supported slippage/impact. Never double-count spread or slippage. If a cost component cannot be measured or reliably sourced, mark it unavailable and the final net-performance gate INCONCLUSIVE, not passed. The V5 illustrative 4/8/12 bps deductions are sensitivity analysis only and are not measured costs.

## 6. Shared-capital portfolio simulation

The holdout report must include an event-level result and a cash-accounting portfolio simulation. Portfolio simulation rules are fixed before outcomes are examined:

- Starting capital: USD 100,000 as a normalized research benchmark, not the user's account size or a trading recommendation.
- Long-only cash account; no leverage, shorting, margin, or automatic order execution.
- Maximum one open AAPL position; no overlapping exposure.
- Whole-share sizing: buy the maximum whole shares affordable from available cash after estimated entry fees; no fractional shares.
- No pyramiding, averaging down, or reinvestment while a position is open.
- Entry and exit use the measured executable-price model above. Fees are debited from cash/equity.
- A signal is skipped if a position is already open, the quote is invalid, the market is outside the defined session, or the order cannot be funded.
- Mark equity using the latest available valid bid while holding; report realized and unrealized equity separately.
- Enforce the fixed 30-minute horizon; if no valid exit quote exists, mark the run as a data/execution failure rather than inventing an exit.
- Report portfolio return, ending equity, max drawdown, exposure time, skipped signals, executed trades, and a full trade ledger.

This is a conservative single-symbol capital simulation. It is not evidence of multi-symbol portfolio diversification or actual broker fills.

## 7. Minimum sample and decision criteria

The holdout is **INCONCLUSIVE** until it contains at least:
- 60 completed, executable trades;
- 40 distinct active trading sessions; and
- 60 fully covered post-cutoff XNYS sessions.

The candidate can be labelled **PASS — RESEARCH ONLY** only if all data/quote/cost gates pass, the holdout's one-sided net-expectancy test rejects zero at 5%, the 95% session-cluster interval for net expectancy is entirely above zero, and the cash-accounting simulation remains net profitable after all measured costs. Otherwise label FAIL or INCONCLUSIVE with the exact failed gate.

Passing this protocol does not approve production deployment, change ODR thresholds, or authorize trading. Any production consideration requires a separate user decision and independent operational review.

## 8. Reproducibility and audit trail

Store the frozen code commit, protocol version, dependency lock, source snapshot checksum, quote coverage, run ID, report, per-trade ledger, and all exclusion reasons. Re-running the same snapshot and code must produce identical signal timestamps and results within documented floating-point tolerance.

Never overwrite V1–V5 reports. Publish this holdout as a new versioned report only after the minimum sample and gates are satisfied.

## 9. Current blocker

As of protocol creation on 2026-12-06, the V5 archive ends at 2026-12-04 20:59 UTC. No post-cutoff completed-session holdout has been validated in this task. Therefore no holdout performance result, measured transaction cost, or portfolio-simulation outcome is claimed. The next phase is to implement and test the isolated evaluator and data-quality gates; actual confirmation must wait for enough genuinely new market sessions and valid quote data.
