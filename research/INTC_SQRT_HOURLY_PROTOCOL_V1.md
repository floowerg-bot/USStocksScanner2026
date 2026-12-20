# INTC Square-Root Daily Open / 1H Confirmation — Research Protocol v1

Status: research-only; not approved for production.
Repository: floowerg-bot/USStocksScanner2026
Branch: research/intc-sqrt-hourly-long-v1
Symbol: INTC only
Lookback: six calendar months ending at workflow execution time
Direction: LONG / BUY ONLY. Short trades are prohibited.

## Frozen user-approved rules
1. Let P0 be the regular-session daily open (the first 1-minute bar open at 09:30 America/New_York).
2. Determine the number of digits in the integer part of P0:
   - 2 digits: divisor 4
   - 3 digits: divisor 3
   - 4 or more digits: divisor 4
   (Prices below 10 are outside the supplied specification and must be flagged, not guessed.)
3. Delta = round(sqrt(P0) / divisor, 2), using conventional decimal half-up rounding.
4. Release level = P0 + Delta.
5. First target = P0 + 2 * Delta. Further reference levels may be recorded, but are not used to exit this measurement.
6. Construct 1-hour candles from regular-session 1-minute bars, anchored at 09:30 New York time. A confirmation candle qualifies only if its completed Open and Close are both strictly greater than the release level.
7. After the confirmation candle is complete, activate at most one long entry per trading day when a later 1-minute bar first trades above the confirmation candle High. Use the first observable executable price: if that minute opens above the trigger, use its Open; otherwise use the trigger level plus the minimum tick. Never backdate the entry.
8. Measure whether the first target is reached after activation and before the regular-session close.
9. Measure maximum adverse excursion (MAE) from entry before first-target attainment. Record whether price touched P0, P0-Delta, or P0-2Delta before target.
10. Do not apply a stop loss or declare a price level an invalidation. This is a measurement-only study.

## Intrabar ordering
With 1-minute OHLC, if a minute's High reaches the target while its Low also reaches one or more adverse levels, the order inside that minute is unknown. Mark that observation as intrabar_order_ambiguous. Do not claim the adverse level occurred before target based on that minute. MAE-before-target uses completed minutes strictly before the target-touch minute; also report target-minute low separately.

## One-entry-per-day
Use the earliest qualifying confirmation candle and the first subsequent trigger only. After one entry is recorded, ignore further signals for that session.

## Required local CSV archive
Save raw 1m data and derived 5m, 15m, 1h, 4h, and 1d bars under a versioned INTC data directory. Store UTC timestamps and include source/feed, adjustment mode, retrieval time, requested interval, and row count in metadata. Derived bars must be built from the same 1m source and must not use incomplete buckets. Required OHLCV columns are ordered Close, Open, High, Low, Trades Count (if provided), Volume. If Trades Count is absent, preserve an explicit blank/NA column and document source unavailability; never synthesize it.

## Required reports
- Daily summary: date, P0, Delta, release, confirmation timestamp/OHLC, trigger, entry, target, target hit, MAE before target, touches of P0/P0-Delta/P0-2Delta, ambiguity flag, outcome.
- Aggregate report: number of sessions, qualifying confirmations, activated entries, target hits, hit rate among activated entries, and hit-day rate among sessions with entries. No-entry days are shown separately, not treated as wins or losses.
- Data-quality report: missing minutes, duplicate timestamps, malformed OHLC, session coverage, incomplete buckets, and feed limitations.
- Keep signal and daily report CSVs in the artifact. Include a README and an append-only errors_log.csv.

## Safeguards
- Alpaca IEX is a partial-market feed; do not describe its volume as consolidated market volume.
- No account endpoints, order endpoints, or order mutations.
- No production code, deployment, notification, or database changes.
- Any rule ambiguity must be documented and surfaced before interpreting performance.
- No claims of profitability from target-hit rate alone; this study does not include a stop or realized R-multiple.
