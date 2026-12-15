# Intraday exact production recommendation replay

**Run:** [GitHub Actions #49401267093](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49401267093)  
**Artifact:** `intraday-exact-recommendation-replay` (retained through 2027-01-13)  
**Snapshot:** 68 production recommendations from Neon, exported 2026-12-14  
**Bars:** Alpaca IEX 1-minute OHLC; 68/68 recommendation symbols/windows returned bars  
**Mode:** READ_ONLY, GET-only market data. No order/account endpoints.

## Replay method

- Use each recommendation's recorded `entry_price`, `target_price`, and `stop_loss`.
- Start from the minute containing `signal_at`; stop at recorded resolution/update time for terminal records and at replay time for ACTIVE records.
- For a gap through stop/target, use the minute open as the raw exit.
- If both target and stop touch in one minute, stop-first. No same-minute double-touch occurred.
- Cost sensitivity: 5 bps slippage per side and $0.005/share commission per side. This is an explicit scenario assumption, not a Sahm/Alpaca fee quote; regulatory fees are excluded.
- Entry is the recorded recommendation level, not an independently verified fill.
- The $0.005/share/side commission is only a sensitivity input, not Sahm's published fee schedule. Sahm's U.S. schedule lists $0.015/share with a $1.99 minimum per trade for stocks priced above $5, plus settlement and regulatory charges. The exact minimum-fee calculation was not applied because the archived recommendations do not contain verified order share quantities; see [Sahm U.S. stock fees schedule](https://www.sahmcapital.com/support/detail/us-stock-fees-schedule).
- Returns are per-share/equal-weight recommendation returns, not portfolio-sized returns.

## Results

| Metric | Result |
|---|---:|
| Recommendations | 68 |
| Market data coverage | 68/68 |
| Missing data | 0 |
| Target/stop outcomes (including 3 DB-ACTIVE rows resolved by replay) | 59 |
| Targets | 17 |
| Stops | 42 |
| Win rate | 28.81% |
| 95% Wilson CI | 18.84%–41.38% |
| Equal-weight profit factor | 0.4398 |
| Average net winner | +0.71271% |
| Average net loser | -0.65593% |
| Net expectancy per resolved recommendation | -0.26158% |
| Expired, marked-to-market (not wins) | 9 |
| Average expired mark-to-market net return | +0.12041% |

## Signal / score slices

| Group | Resolved | Targets | Win rate | Equal-weight PF | Net expectancy |
|---|---:|---:|---:|---:|---:|
| BUY | 28 | 7 | 25.00% | 0.3534 | -0.26748% |
| STRONG BUY | 31 | 10 | 32.26% | 0.5025 | -0.25624% |
| Score 70–79 | 18 | 4 | 22.22% | 0.3007 | -0.30883% |
| Score 80–89 | 16 | 5 | 31.25% | 0.5306 | -0.17054% |
| Score 90–100 | 25 | 8 | 32.00% | 0.4817 | -0.28582% |

STRONG BUY had a higher observed win rate than BUY in this small snapshot, but both groups had negative expectancy and PF below 1. Higher score bands also remain negative. This does not validate the current score thresholds.

## Operational finding: stale ACTIVE recommendation states

The price replay found exit events for three records that remained `ACTIVE` in Neon:
- #24 INTU BUY — target gap/touch after signal.
- #25 SBUX STRONG BUY — stop hit.
- #26 SBUX BUY — stop gap.

The stored `updated_at` values were still at their original signal-time updates. This is a recommendation lifecycle/finalization discrepancy that requires a code-path and scheduler audit. Do not mutate the production rows based only on this audit artifact.

## PEP #83

PEP remained `EXPIRED`, not `TARGET_HIT`. Its highest recorded price was $139.05, below the $139.0909 target. At the recorded expiry cutoff, the replay marked it at $138.81; estimated net mark-to-market was +0.19239% under the stated cost scenario. It must not be counted as a target win.

## Limitations and next gates

- IEX is a partial-market feed; it is not consolidated SIP.
- Archived `signal_context` is empty for these records, so this validates price outcomes against recorded levels, not the indicator/decision logic that created each recommendation.
- Recorded entry is not a confirmed fill; no actual trade was placed.
- The equal-weight PF is not portfolio PF; position sizes and concurrency are not reconstructed.
- Commission is a sensitivity assumption and regulatory fees are omitted.
- Next: audit the recommendation finalizer/scheduler for stale ACTIVE records, reconcile event timestamps with stored DB status, and obtain point-in-time signal snapshots before changing any strategy thresholds.

**No production settings, strategy rules, risk controls, or database rows were changed.**
