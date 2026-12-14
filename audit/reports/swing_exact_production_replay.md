# Swing exact production recommendation replay

**Run:** [GitHub Actions #49401984747](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49401984747)  
**Snapshot:** 21 production recommendations from Neon, exported 2026-12-14  
**Bars:** Alpaca IEX daily OHLC; 21/21 symbols returned bars  
**Mode:** READ_ONLY; market-data GET only; no order endpoints.

## Replay method

- Use each record's stored entry, target, stop, entry session, validity and result date.
- Exclude the entry session, matching the production recommendation updater.
- Replay subsequent daily bars through the recorded result date (or latest available date for ACTIVE rows).
- The production code marks a session AMBIGUOUS if both target and stop are touched in the same daily candle; the replay preserves that rule.
- Cost sensitivity: 5 bps slippage per side and $0.005/share commission per side. This is a simplified sensitivity, not a Sahm fee quote; regulatory fees are excluded.
- Recorded entry is not independently verified as an executable fill.
- The $0.005/share/side commission is only a sensitivity input, not Sahm's published fee schedule. Sahm's U.S. schedule lists $0.015/share with a $1.99 minimum per trade for stocks priced above $5, plus settlement and regulatory charges. The exact minimum-fee calculation was not applied because the archived recommendations do not contain verified order share quantities; see [Sahm U.S. stock fees schedule](https://www.sahmcapital.com/support/detail/us-stock-fees-schedule).

## Results

| Metric | Result |
|---|---:|
| Recommendations | 21 |
| Market data coverage | 21/21 |
| Missing data | 0 |
| Target/stop outcomes | 8 |
| Targets | 1 |
| Stops | 7 |
| Win rate | 12.50% |
| 95% Wilson CI | 2.24%–47.09% |
| Equal-weight profit factor | 0.2768 |
| Net expectancy per resolved recommendation | -3.22886% |
| Ambiguous same-day outcomes | 0 |
| Expired, marked-to-market (not wins) | 11 |
| Average expired net mark-to-market | +0.13308% |
| Active unresolved | 2 |
| DB status matched replay | 21/21 |

## Score slices

| Score | Resolved | Targets | Stops | Win rate | Equal-weight PF | Net expectancy |
|---|---:|---:|---:|---:|---:|---:|
| 70–79 | 1 | 0 | 1 | 0% | 0.0000 | -5.10107% |
| 80–89 | 4 | 0 | 4 | 0% | 0.0000 | -5.10042% |
| 90–100 | 3 | 1 | 2 | 33.33% | 0.9679 | -0.10937% |

All 21 stored recommendations were STRONG BUY. Only eight reached a target or stop during their recorded lifecycle. This is a very small sample; the results are a warning, not a statistically stable estimate.

## Active recommendations

- ADP: still ACTIVE at the snapshot cutoff; stored current price about $308.40 versus entry $321.89 (about -4.18% before costs). No target/stop hit in available bars.
- IBM: still ACTIVE at the snapshot cutoff; stored current price about $270.75 versus entry $275.365 (about -1.68% before costs). Its saved analysis snapshot has `price_action.confirmed=false` and `breakout=false`.

The IBM recommendation was created before the price-action-gate deployment, so it is not evidence that the deployed gate failed. ADP's historical analysis snapshot is missing, so its confirmation state cannot be reconstructed.

## Sharia and model-data limitation

All 21 records carry `sharia=HALAL`, but the point-in-time AAOIFI/Mizan screen inputs and their timestamped evidence were not archived in this dataset. This replay does not independently revalidate Sharia compliance. Some historical analysis snapshots are also incomplete; therefore this is price-outcome replay, not a reconstruction of the original signal decision.

## Conclusion

The replay matches all 21 stored lifecycle statuses and confirms the recorded outcomes against daily IEX OHLC under the production same-day ambiguity rule. The observed target/stop performance is weak (1 target versus 7 stops), but the sample is too small to optimize thresholds. Keep the price-action gate and current risk rules unchanged until a larger point-in-time, out-of-sample replay is available.

**No production settings, strategy rules, risk controls, or Neon rows were changed.**
