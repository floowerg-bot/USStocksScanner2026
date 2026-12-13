# Swing V10 — Monday live-session verification

**Scope:** Swing V10 only. Production remains READ_ONLY. No ODR work and no production deployment as part of this checklist.

## Before the opening bell
- Confirm the isolated branch and test database are separate from `swing-production` and production Neon.
- Apply `migrations/001_swing_alert_outbox.sql` and `migrations/002_swing_alert_deliveries.sql` only to the isolated test branch.\n- Keep `SWING_CLOSEOUT_ENABLED=false` by default; enable it only on an isolated test service whose `DATABASE_URL` points to the isolated Neon branch. Never enable it on the production service during this verification.
- Run the automated tests and record the workflow run URL and commit SHA.
- Record the NYSE session date and use UTC timestamps in evidence; display New York time alongside them.
- Confirm the 5-minute bars are timestamped by bar-open time and accepted only after bar-close time.\n- Confirm only Neon recommendations with `status=ACTIVE` are scanned.\n- Confirm `swing_closeout_scan_state` records the last completed bar per recommendation and that the one-bar overlap replay does not create duplicate events.\n- Confirm a TARGET/STOP/AMBIGUOUS event and the recommendation's terminal status are committed atomically; this prevents the legacy daily updater from sending a second closeout alert.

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
- Match each Telegram message ID to exactly one recipient row in `swing_alert_deliveries` and its parent outbox event.\n- Verify recipient delivery states are independent; any ambiguous send is `UNKNOWN` and is never retried automatically.
- Explain every PENDING, UNKNOWN, FAILED, missing, or duplicate row.
- Reconcile recommendation status and daily report totals against the same Neon snapshot.
- Attach evidence links/IDs and UTC + America/New_York timestamps to the nine-row Swing closeout register.

## Exit criteria
No item is marked **اجتاز** without a concrete evidence ID/link. All nine closeout tests must pass, including the live-session and restart checks, before Swing V10 is declared closed. Do not merge or deploy this isolated work until reviewed and explicitly approved.
