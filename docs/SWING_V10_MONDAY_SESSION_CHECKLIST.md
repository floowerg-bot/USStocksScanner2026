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


## Operational audit — 2026-12-15 (read-only; supersedes earlier production snapshot)

### Current production deployment and live scheduler
- Render service `us-stocks-scanner` remains on the **Free** plan, Oregon, branch `swing-production`; no service/configuration changes were made.
- Current live deploy: `dep-dcg3s10n74is73ag2m40`, commit `1c08e057527944beba0196222892d6d52f0a911e`, completed 2026-12-14 19:07:05 UTC.
- Render logs on 2026-12-14 contain 78 `Swing intraday lifecycle monitor` invocations from 14:30:30 to 20:55:21 UTC, approximately every five minutes. The first invocation reported `failed=2`; the remaining 77 reported `failed=0`. The monitor polls completed **1-minute** Yahoo bars; it is not a 5-minute-bar monitor.
- `GET /status` returned HTTP 200 at 21:00:29, 21:05:11, 21:10:16, and 21:15:17 UTC. No Render app warning/error records were returned for the 14:30–21:00 UTC market window or after 21:05 UTC.
- **Critical production finding:** the two active Neon recommendations (ADP, IBM) were created on Dec 10/11, but both still had `record_data.last_intraday_bar_at = NULL` at the Dec 14 close. Their `updated_at` timestamps were refreshed by the after-close daily updater, not by intraday-bar persistence. The live monitor's normal-bar path was therefore not persisting its watermark.
- Root cause: `evaluate_intraday_bars(record, ...)` mutates `record` in place. The caller compared the returned record's watermark with the same already-mutated input object, so the comparison was always equal and `save_recommendation` was skipped when no target/stop event occurred.
- Isolated fix opened as draft PR [#106](https://github.com/floowerg-bot/USStocksScanner2026/pull/106), branch `swing-intraday-watermark-fix-v1`, based directly on current production commit `1c08e057...`. It snapshots the old watermark before evaluation and adds helper/integration regression tests. All five CI workflows passed on current PR #106 head `594ebbdd02479e1eb96ee7237abef24f1d45939a`: Production Checks (82 tests including the integration regression), intraday monitor tests (7 tests), schedule, recommendations, and security. **No merge or deployment.**

### Production Telegram and delivery behavior observed in code
- Production `telegram_request` uses a 25-second request timeout, not the closeout target of 10 seconds.
- Production lifecycle alerts are sent before the updated recommendation is saved to Neon. A process failure after Telegram acceptance but before the Neon save can cause a duplicate after restart.
- `send_once` sets one recommendation-level boolean if **any** recipient accepted the message; it does not persist a message ID or independent state per recipient. A failed recipient can therefore be omitted after another recipient succeeds.
- The isolated outbox design in PR #94 addresses these architectural gaps, but is not deployed.
- Production Watchlist state is stored in Neon `bot_state`; add/read paths exist. No watchlist-delete operation was found in the production `bot.py`/menu path. The existing state-cache reload tests are simulated tests, not a real Render restart.
- Render logs show `POST /webhook` HTTP 200 on Dec 10 and Dec 11. This confirms HTTP responses only; it does not prove a particular update was processed and persisted across a real process restart.

### End-of-day report reconciliation — 2026-12-14
- Render logged `V10 recommendation updates completed: 2 updated, 0 failed` at 21:15:26 UTC, followed by `Swing Analytics daily Telegram report sent to 1/1 chats; chunks=2` at 21:15:33 UTC.
- Production Neon `recommendations` snapshot: 21 total, 2 ACTIVE, 1 TARGET_HIT, 7 STOP_HIT, 11 EXPIRED, 0 AMBIGUOUS; zero recommendations were created on Dec 14.
- Neon `bot_state` contains the Dec 14 report delivery marker for one chat and reference `SW-20261214-4E2128`. Latest recommendation update was 21:15:26 UTC; no recommendation rows changed after that timestamp. The report function builds its totals/details from `load_recommendations()` (Neon) before sending.
- This is sufficient evidence that the Dec 14 report was generated from the same Neon snapshot and its delivery marker was persisted. It does not provide a retained copy of the full Telegram message body.

### Nine-row operational closeout register

| # | Check | Status | Verified evidence / remaining gap |
|---|---|---|---|
| 1 | Render scheduler + completed-bar reference | **فشل** | Five-minute scheduler cadence is visible (78 invocations), and code filters incomplete 1-minute bars. However, both active production records had a NULL `last_intraday_bar_at`; the normal-bar watermark was not persisted. PR #106 contains the isolated fix, not yet merged/deployed. |
| 2 | TARGET/STOP detection; condition time vs detection time | **يحتاج دليلاً** | Evaluator and TARGET/STOP/AMBIGUOUS logic exist in code; PR #94 has pure unit coverage. No real production target/stop event was observed in the Dec 14 monitor logs, so live condition/detection timestamp behavior remains unverified. |
| 3 | Detection latency, DB-first persistence, Telegram ≤10s | **فشل** | Production uses a 25s Telegram timeout and sends before saving the recommendation. No production outbox event proves the required DB-first/≤10s path. |
| 4 | Neon recommendation log vs Telegram, no missing/duplicates | **فشل** | Production records no per-recipient Telegram message IDs or independent delivery states; one boolean is set if any recipient succeeds. Exact reconciliation cannot be established. |
| 5 | Watchlist add/read/delete + persistence after restart | **فشل** | Add/read and Neon `bot_state` persistence exist; no delete operation was found. No real Render restart test has been performed. |
| 6 | Webhook receive/update/response + persistence after restart | **يحتاج دليلاً** | HTTP 200 POST logs exist for Dec 10/11 and valid-secret handler tests exist. No real post-restart update/persistence evidence is available. |
| 7 | Prevent duplicate alerts after restart | **فشل** | Production sends before persisting the alert flag; a crash between acceptance and save can resend. PR #94's durable outbox is not deployed. |
| 8 | Recover events during downtime without loss/duplicates | **يحتاج دليلاً** | Production stores a last-bar field in the recommendation, but it was NULL for both active records. No controlled downtime/recovery drill has been performed; recovery is not proven. |
| 9 | End-of-day report reconciliation with Neon | **اجتاز** | Dec 14 report logged as sent 1/1; Neon delivery marker/reference persisted; report code reads Neon; current counts and timestamps reconcile to the snapshot used at send time. |

**Current register: 1 اجتاز, 5 فشل, 3 يحتاج دليلاً. Swing is not closed.** Do not relabel missing live evidence as passed.

### Current PR / CI / data isolation state
- PR #94 remains open and draft: [Isolated Swing V10 five-minute monitoring and alert outbox](https://github.com/floowerg-bot/USStocksScanner2026/pull/94).
- Current PR #94 branch contains the price-basis correction and its regression assertion. No GitHub Actions runs were returned for the latest branch head at audit time; see PR #94 for the exact current commit. Do not treat historical CI passes as verification of the latest head.
- PR #94 is diverged from current production; merge base is `b46a5bf8facc99766d7195f3bb34ea53a36fbc3a`, while production is now `1c08e057527944beba0196222892d6d52f0a911e`. Reconcile/rebase against current production before any merge review; use PR metadata for the live ahead/behind count.
- Price-basis correction: recommendation creation uses adjusted Yahoo prices (`auto_adjust=True`); PR #94 now also requests `auto_adjust=True` for its 5-minute candles and asserts that argument in a regression test. This correction is in the PR branch and awaits CI on its latest head.
- PR #94's regular-session filter currently handles weekdays and 09:30–16:00 but does not yet use an NYSE early-close calendar. Review this before enabling it.
- Read-only audit of isolated Neon branch `br-falling-queen-argxwouu` confirmed the three closeout tables, unique event/recipient/watermark indexes, state/event CHECK constraints, and zero rows. No writes were made.
- Production Neon was queried read-only for report reconciliation only. No Intraday database, tables, logs, reports, or service were queried or changed.
- No test Telegram messages, paid Render resources, production feature-flag changes, merges, or production deployments were performed.


## Recheck — 2026-12-15 00:37 Asia/Riyadh

### PR #94 and CI
- PR #94 remains **open / draft / not mergeable**. Current head: \`4f9f5beeb2e4b9b1552184ed7549f9526dde4b53\`; base: \`swing-production\`.
- Compared with current production \`1c08e057527944beba0196222892d6d52f0a911e\`, the PR is **52 commits ahead and 4 behind**, with merge base \`b46a5bf8facc99766d7195f3bb34ea53a36fbc3a\`. Reconcile the branch before any merge review.
- No Actions runs and no combined commit statuses were returned for current head \`4f9f5be...\`. The latest historical closeout run [49166037775](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/49166037775) passed **16 tests** on older head \`8c08e730...\`; the historical recommendations, schedule, and security workflows also passed on that older head. These passes do not verify the current head.
- A separate production-watermark fix remains in draft [PR #106](https://github.com/floowerg-bot/USStocksScanner2026/pull/106). Its five workflows passed on head \`594ebbdd...\`, including **82 production tests** and **7 lifecycle tests**. It is not merged or deployed.

### New isolated-branch review fixes (CI pending)
- Commits \`83c6ba905dc4a4d4954b90412798441d4d3f4255\`, \`ca6d3a37432e76dc745d157c7670f841abef1296\`, and \`4f9f5beeb2e4b9b1552184ed7549f9526dde4b53\`:
  - Gate the isolated closeout worker to five-minute scheduler boundaries instead of running on every scheduler-loop pass.
  - Correct the replay cutoff so exactly the last processed completed bar is replayed, rather than the last two bars.
  - Add unit coverage for five-minute boundaries, naive timestamps, and the one-bar replay window.
- **These new changes have no verified CI run yet.** Do not mark them passed.
- Price basis: the current PR branch uses \`auto_adjust=True\` and its regression test asserts that value, matching the adjusted Yahoo price basis used by recommendation creation. The intermediate raw-price experiment in commit \`0141510318d206c0ce975760c56ee06b6a45eeed\` was followed by later branch commits; it is **not** the current behavior.

### Fresh Render production evidence
- Render control plane confirms \`us-stocks-scanner\` is on the **Free** plan in Oregon, branch \`swing-production\`, and \`not_suspended\`. Latest live deploy is \`dep-dcg3s10n74is73ag2m40\`, commit \`1c08e057...\`, completed at 2026-12-14 19:07:05 UTC.
- Dec 14 logs contain **78** existing production monitor invocations from 14:30:30.536 to 20:55:21.163 UTC. The first reported \`active=2 updated=0 failed=2\`; the remaining 77 reported \`active=2 updated=0 failed=0\`. This is the existing production monitor over completed **1-minute** bars, not PR #94's 5-minute outbox monitor.
- Four \`GET /status\` requests returned HTTP 200 at 21:00:29, 21:05:11, 21:10:16, and 21:15:17 UTC. Six historical \`POST /webhook\` requests returned HTTP 200 on Dec 10–11. These are endpoint-response records only; they do not prove post-restart state persistence or that a specific webhook update was processed.
- No Render restart/failure/suspend/resume event was returned for Dec 14. No controlled production restart or downtime drill was performed. The production source does not contain \`SWING_CLOSEOUT_ENABLED\` or the PR #94 outbox import; no production flag/configuration was changed.

### Fresh read-only Neon reconciliation
- Production Swing \`recommendations\`: **21 total** — 2 ACTIVE, 11 EXPIRED, 7 STOP_HIT, 1 TARGET_HIT, 0 AMBIGUOUS. No recommendation was created on Dec 14 (New York date).
- The two active records are **ADP** and **IBM**; both still have \`record_data.last_intraday_bar_at = NULL\`. Latest recommendation update was 2026-12-14 21:15:26.591 UTC. This confirms the production watermark persistence defect remains in the deployed code.
- \`watch_schedule.json\` contains the Dec 14 report-delivery marker for one recipient and reference \`SW-20261214-4E2128\`. This matches the 21:15:33 UTC report log and the 21:15:26.591 UTC latest recommendation update.
- Isolated Neon branch \`br-falling-queen-argxwouu\` still has the three Swing closeout tables and expected constraints/indexes; all three tables contain **zero rows**. The audit was read-only.

### Nine-row register
No status was upgraded: **1 اجتاز, 5 فشل, 3 يحتاج دليلاً**. In particular, live target/stop timing, actual Telegram message-ID reconciliation, a real process restart, and controlled downtime recovery remain unproven. The Dec 14 report reconciliation remains the sole operational item marked اجتاز.

### Safety and separation
No Telegram test message, paid resource, production flag change, merge, or production deployment was made. The read-only Neon checks used Swing's \`recommendations\`, \`bot_state\`, and isolated Swing closeout tables only; no Intraday table data, service, logs, reports, or statistics were queried or changed.
