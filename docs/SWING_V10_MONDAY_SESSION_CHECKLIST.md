# Swing V10 — Monday live-session verification

**Scope:** Swing V10 only. Production remains READ_ONLY. No ODR work and no production deployment as part of this checklist.

## Before the opening bell
- Confirm the isolated branch and test database are separate from `swing-production` and production Neon.
- Apply `migrations/001_swing_alert_outbox.sql` and `migrations/002_swing_alert_deliveries.sql` only to the isolated test branch.
- Keep `SWING_CLOSEOUT_ENABLED=false` by default; enable it only on an isolated test service whose `DATABASE_URL` points to the isolated Neon branch. Never enable it on the production service during this verification.
- Run the automated tests and record the workflow run URL and commit SHA.
- Record the NYSE session date and use UTC timestamps in evidence; display New York time alongside them.
- Confirm the 5-minute bars are timestamped by bar-open time and accepted only after bar-close time.
- Confirm only Neon recommendations with `status=ACTIVE` are scanned.
- Confirm `swing_closeout_scan_state` records the last completed bar per recommendation and that the one-bar overlap replay does not create duplicate events.
- Confirm a TARGET/STOP/AMBIGUOUS event and the recommendation's terminal status are committed atomically; this prevents the legacy daily updater from sending a second closeout alert.

## During the session
For every active recommendation, record:
1. Symbol and recommendation ID.
2. Five-minute bar open timestamp and expected close timestamp.
3. Provider receipt timestamp.
4. First poll timestamp that observes the completed bar.
5. Condition timestamp (bar close) and detection timestamp.
6. Neon event key and outbox state transitions.
7. Telegram API acceptance timestamp and returned message ID, if accepted.

**Timing gates**
- Detection: within 5 minutes 30 seconds after the completed bar close, measured from the bar-close timestamp.
- Persist event: in the same processing operation as the durable outbox insert, before attempting Telegram.
- Telegram API acceptance: within 10 seconds after the outbox event is durably claimed for send.
- A missing provider bar or provider outage is recorded as a data gap, not silently counted as a successful poll.

## Restart / recovery drill (test environment first)
- Create a controlled TARGET or STOP event and verify one outbox row.
- Stop the test worker before send; restart and verify PENDING is processed once.
- Stop the test worker after claim (SENDING) but before the Telegram result is known; restart and verify the row becomes UNKNOWN and is not automatically resent.
- Simulate a confirmed Telegram acceptance, persist SENT and message ID, restart, and verify no second send.
- Verify Watchlist entries persist across restart and add/read/delete still work.
- Verify webhook health and a real test update/response before and after restart. Do not use production users as test targets.

## End of session
- Compare event counts by TARGET/STOP/AMBIGUOUS and state between Neon and Telegram.
- Match each Telegram message ID to exactly one recipient row in `swing_alert_deliveries` and its parent outbox event.
- Verify recipient delivery states are independent; any ambiguous send is `UNKNOWN` and is never retried automatically.
- Explain every PENDING, UNKNOWN, FAILED, missing, or duplicate row.
- Reconcile recommendation status and daily report totals against the same Neon snapshot.
- Attach evidence links/IDs and UTC + America/New_York timestamps to the nine-row Swing closeout register.

## Exit criteria
No item is marked **اجتاز** without a concrete evidence ID/link. All nine closeout tests must pass, including the live-session and restart checks, before Swing V10 is declared closed. Do not merge or deploy this isolated work until reviewed and explicitly approved.

## Latest isolated CI evidence — 2026-12-14
Current isolated branch head: `3ef64d1d722b2e3f8a44e34a1b983df867431310`; production base remains `b46a5bf8facc99766d7195f3bb34ea53a36fbc3a`.
- [Swing isolated closeout tests — run 49165467807](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49165467807): **success**, 14 unit tests. New tests cover confirmed Telegram acceptance being recorded once, ambiguous Telegram results becoming UNKNOWN without automatic retry, and in-flight SENDING deliveries being quarantined as UNKNOWN after restart.
- [Swing Scan Schedule Tests — run 49165467863](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49165467863): **success**.
- [Swing recommendations tests — run 49165467897](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49165467897): **success**.
- [Swing Security Maintenance Checks — run 49165467799](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49165467799): **success**.
- The closeout monitor requests raw intraday OHLC with `auto_adjust=False`, matching raw recommendation entry/target/stop levels.
- **Remaining coverage limitation:** the new delivery/restart tests use a fake in-memory database. They validate dispatcher state transitions and at-most-once behavior in unit tests, but do not replace a real Neon transaction test, provider-bar replay test, actual Telegram delivery reconciliation, or a real process restart. Live latency and downtime recovery still require isolated operational evidence.
- No test Telegram message was sent. No production flag was enabled, no production deploy or merge was performed, and no paid resource was created.

## Follow-up review — 2026-12-14 (latest code changes; CI pending)
- Current isolated branch head: `29561f2db595ee38d0183c25b22d20af8b249b55`.
- Fixed two scanner edge cases:
  - A missing/empty Yahoo response is now counted as `data_gaps`; the scanner does not create a scan transaction or advance the watermark for that recommendation.
  - A five-minute candle that opened before the recommendation's `created_at` is skipped. This avoids falsely treating a pre-entry high/low inside the same candle as a post-entry target/stop touch.
- Added a unit test for provider-empty response reporting. The latest 14-test CI pass predates these two changes; the latest head has **no verified CI run yet**, so these changes remain unverified by CI.
- Read-only Neon inspection of isolated branch `br-falling-queen-argxwouu` confirmed the three Swing closeout tables exist and currently contain zero rows; recommendations table contains 21 rows, of which 2 are ACTIVE. No rows were inserted or modified during this inspection.
- The Neon branch is a separate test branch; only Swing closeout tables and the recommendations table were inspected. No Intraday tables were queried or changed.
- Production remains unchanged on `swing-production`, deploy `dep-dce1bdgu01pc73bqo6m0`, commit `b46a5bf8facc99766d7195f3bb34ea53a36fbc3a`. The production `bot.py` does not contain the closeout feature flag or scheduler call.
- No test Telegram messages, no paid resources, no production flag changes, no merge, and no deployment.

## Latest follow-up — 2026-12-14
- Current isolated branch head: `3176bcc0af7bfc47b6bd6cee99b2676e39db58a0`.
- Scanner now reports empty provider responses as `data_gaps` and leaves the watermark unchanged.
- Scanner now rejects five-minute bars whose open time precedes the recommendation's creation time; the boundary rule is factored into a separately testable helper.
- Added tests for empty-provider gap reporting and pre-recommendation candle rejection. Expected closeout unit count is now 16, but **no CI run has yet been returned for this latest head**. The latest verified pass remains the 14-test run above, on the earlier head.
- The read-only Neon audit remains: closeout outbox, delivery, and watermark tables exist and each has zero rows on the isolated branch. No data was written in the audit.
- The latest branch still requires CI verification before the new safeguards are considered passed.

## Verified follow-up — 2026-12-14 (latest isolated head)
- Latest isolated branch head: `8c08e730ab5b854b92bf1e8024041bc1a3d011da`.
- **All four GitHub Actions workflows passed on this latest head**:
  - [Swing isolated closeout tests — run 49166037775](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49166037775): success; log confirms **16 tests** ran and passed, including empty-provider data-gap reporting and the pre-recommendation candle boundary.
  - [Swing recommendations tests — run 49166037722](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49166037722): success.
  - [Swing Scan Schedule Tests — run 49166037751](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49166037751): success.
  - [Swing Security Maintenance Checks — run 49166037754](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49166037754): success.
- Read-only Neon schema audit on isolated branch `br-falling-queen-argxwouu` confirmed:
  - The outbox, recipient delivery, and scan-watermark tables exist with the expected timestamp, state, and payload columns.
  - State CHECK constraints restrict delivery/outbox values to PENDING/SENDING/SENT/UNKNOWN/FAILED; event types are TARGET/STOP/AMBIGUOUS.
  - Unique indexes enforce one terminal event per recommendation, one delivery per event/recipient, and one watermark per recommendation.
  - The three Swing closeout tables still contain zero rows; this audit performed no writes.
- **Important limit:** passing 16 unit tests plus a read-only schema audit is not a real Neon transaction/replay test, not a Render process restart, and not proof of actual Telegram delivery or market-session latency.
- Production remains unchanged. PR #94 remains open and draft; no merge/deploy, no test Telegram message, and no paid resource.
