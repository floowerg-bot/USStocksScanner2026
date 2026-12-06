# Master Task Register — Intraday Intelligence & US Stocks Scanner (Swing)

- **Register version:** 35.0
- **Supersedes:** V34. V1–V34 retained as historical archives; do not overwrite/delete
- **Updated:** 2026-12-06 (V35 records the Intraday Analyze Stock implementation, CI evidence, and successful Render deployment; Telegram end-to-end confirmation remains pending)
- **Created:** 2026-12-06
- **Policy:** Append-only task history. Never delete rows. Update status and append dated notes; preserve prior decisions and evidence.
- **Status vocabulary:** DONE-VERIFIED = executed and evidence observed; DONE-IMPLEMENTED = code/config change made but runtime verification incomplete; IN-PROGRESS = active work; PENDING = planned; BLOCKED = dependency or access issue; DEFERRED = intentionally postponed; NOT-STARTED = not begun; NEEDS-RECHECK = previously known fact whose state may have changed.
- **Security:** Never store bot tokens, webhook secrets, database URLs, API keys, or other secret values. Record only presence/separation/verification state.
- **Separation rule:** Intraday and Swing are independent systems: separate Telegram bots, Render services, GitHub production branches, Neon projects/databases, webhook routes, task histories, and reports.
- **Safety rule:** During the ODR historical test, do not restart, deploy, suspend, alter environment, change production code/database, or add load to Intraday. Intraday maintenance is offline-only until ODR is complete and explicitly released.
- **Execution rule:** No automatic live orders. Intraday remains READ_ONLY; no order submission. Swing trading execution remains disabled unless separately designed and explicitly approved. Never claim a test/deploy succeeded without evidence.

## 1. Project directory and verified reference facts

### 1A. Intraday Intelligence

| Field | Current recorded value | Evidence/status |
|---|---|---|
| Render service | `intraday-engine` | Known service |
| Render service ID | `srv-dc81tce8bjmc73d7ap7g` | Recorded |
| URL | `https://intraday-engine.onrender.com` | Recorded |
| Production branch | `intraday-production` | Verified previously |
| Start command | `gunicorn intraday_app:app` | Recorded |
| Telegram bot numeric ID | `9082243455` | Independently checked; do not request token |
| Webhook route | `/telegram/webhook` | Recorded |
| Neon project | `Intraday-Production` | Verified previously |
| Neon project ID | `cool-river-23469215` | Recorded |
| Neon branch | `production` | Recorded |
| Neon branch ID | `br-summer-queen-aroap7fw` | Recorded |
| Execution mode | `READ_ONLY`; no automatic orders | Confirmed product constraint |
| Schedule | Every 5 minutes (previously reported) | Previously observed; recheck only if schedule work/change arises |
| ODR job ID | `1757480ed14e41278dcaabf2c36d0b0f` | Latest known job reference; current status requires fresh retrieval |
| ODR universe | 29 tickers listed in task notes; AAPL is the 30th follow-up | Recorded plan |

**ODR 29-symbol list:** `MSFT,NVDA,AMZN,GOOGL,META,AVGO,TSLA,COST,NFLX,AMD,ADBE,PEP,CSCO,QCOM,INTC,AMGN,TXN,INTU,HON,AMAT,BKNG,SBUX,GILD,ISRG,MU,LRCX,ADI,PANW,VRTX`; then test `AAPL` to reach 30.

**ODR current known state (as of 2026-12-05):** historical six-month test was running through the symbol list; earlier progress reached 13/29 and later logs showed INTC data pages with health 200. Completion, 30-symbol coverage, and final paired comparison report were NOT confirmed. Do not assume the job is still running; retrieve current job state/report when asked. No production restart/deploy or Neon query is allowed during the protected test.

**ODR data-source decision:** Alpaca Basic supports historical SIP data older than the latest 15 minutes; recent SIP data inside 15 minutes requires Algo Trader Plus. For six-month history, use `feed=sip` and an end timestamp at least 15 minutes in the past; validate with a small read-only request before a full run. Earlier backtest script defaulted to IEX, which is partial-market data and not consolidated US-market volume. Record actual feed in every report.

**Intraday strategy constraints:** long-only BUY/STRONG BUY entries; no short entries. Exit only at predefined profit target or stop-loss. No discretionary SELL signal as a separate strategy. No live orders or automatic execution. ODR is a separate scanner/module and must not be mixed with BUY/STRONG BUY engine or report metrics.

### 1B. US Stocks Scanner — Swing

| Field | Current recorded value | Evidence/status |
|---|---|---|
| Render service | `us-stocks-scanner` | Known service |
| Render service ID | `srv-dc3ue4uq1p3s73ccjhs0` | Recorded |
| URL | `https://us-stocks-scanner-221v.onrender.com` | Recorded |
| Production branch | `swing-production` | Verified previously |
| Start command | `gunicorn bot:app` | Recorded |
| GitHub repo | `floowerg-bot/USStocksScanner2026` | Recorded |
| Telegram bot numeric ID | `9095111596` | Independently checked; do not request token |
| Webhook route | `/webhook` | Recorded |
| Neon project | `us-stocks-scanner` | Verified previously |
| Neon project ID | `dry-brook-26864763` | Recorded |
| Mode | Swing; live trading disabled | Confirmed |
| PR #5 | merged into `swing-production`; merge commit short SHA `2b16b22` | Merge confirmed |
| Webhook secret key | `TELEGRAM_WEBHOOK_SECRET` | Key added/rotated; value must never be shown |
| Latest deployment | `dep-dca5o3463mjs73a92omg` | LIVE; commit `262a3ce688d18fa6b6c0472e15511169595472cc`; startup and HTTP 200 observed 2026-12-05 18:47:48 UTC |

**Swing service data previously observed:** Neon connection successful; 17 recommendations and 16 positions were synchronized/read; 14 ACTIVE and IBM TARGET_HIT were shown in an earlier history read. This is historical evidence, not a claim about current counts.

**Swing strategy facts:** Nasdaq-100 + Dow Jones universe; AAOIFI screening; BUY and SELL alerts were requested for the general swing scanner, but live trade execution is disabled. Recommendation validity defaults to 6 trading days; may extend up to 10 trading days only after positive strategy-condition checks; no automatic extension without checking. Virtual targets previously displayed +10% target and -5% stop. History should show BUY vs STRONG BUY, days remaining, current price vs target, and target-hit marker.

## 2. Master task ledger — append-only

| ID | Project | Task | Status | Evidence / last known result | Next action / dependency |
|---|---|---|---|---|---|
| SYS-001 | Shared | Keep Intraday and Swing fully separate | DONE-VERIFIED | Separate bot identities, Render services, production branches, Neon projects and webhook routes were independently inspected | Preserve separation; recheck only on configuration changes |
| SYS-002 | Shared | Confirm Telegram bot identities differ | DONE-VERIFIED | Numeric IDs `9082243455` (Intraday) and `9095111596` (Swing) checked; token values withheld | Do not repeat verification absent a change |
| SYS-003 | Shared | Confirm webhook secrets differ and map to correct bot | IN-PROGRESS | Earlier check was partial; secret values intentionally inaccessible/not recorded | Verify presence/configuration metadata without exposing values; do not ask user for secrets |
| SYS-004 | Shared | Confirm Render services map to correct GitHub production branches | DONE-VERIFIED | Intraday -> `intraday-production`; Swing -> `swing-production` | Recheck only after service/branch changes |
| SYS-005 | Shared | Confirm each Render `DATABASE_URL` points to its own Neon project | IN-PROGRESS | Neon projects independently identified; exact secret-value mapping not proven by metadata | Seek safe runtime-side identity proof without printing connection strings |
| SYS-006 | Shared | Maintain independent project logs, reports, and references | PENDING | Separation requirement established | Use project prefix on all reports/job IDs; never merge data |
| IN-001 | Intraday | Keep service and ODR protected during historical test | IN-PROGRESS | Explicit no-restart/no-deploy/no-config-change/no-DB-write restriction | Maintain until ODR report complete and user releases protection |
| IN-002 | Intraday | Retrieve latest ODR job status and progress | NEEDS-RECHECK | Last known job `1757480ed14e41278dcaabf2c36d0b0f`; status stale/unknown | Retrieve job report/status when next working on ODR; no assumptions |
| IN-003 | Intraday | Complete six-month ODR paired historical test | IN-PROGRESS | Earlier progress 13/29; later INTC data retrieval; no final report confirmed | Continue from persisted job state if still active; otherwise diagnose before any restart and respect protected-run rule |
| IN-004 | Intraday | Cover 29 listed symbols plus AAPL (30 total) | IN-PROGRESS | 29-symbol list recorded; AAPL is follow-up | Confirm per-symbol success/failure in final report |
| IN-005 | Intraday | Validate Alpaca Basic historical SIP access | PENDING | Official plan rule recorded: SIP older than 15 minutes available on Basic | Small read-only SIP request ending >15 minutes in past; log feed and timestamps |
| IN-006 | Intraday | Use consolidated SIP feed for ODR six-month test where applicable | PENDING | IEX known to be partial-market; SIP is preferred for consolidated history | Only after safe source validation; do not alter protected active job |
| IN-007 | Intraday | Produce final ODR paired comparison report | PENDING | No verified final report | Include data coverage, feed, sample size, metrics, failures, and limitations |
| IN-008 | Intraday | Keep ODR logically independent from core BUY/STRONG BUY engine | DONE-IMPLEMENTED | User explicitly requested separate ODR module and reporting | Review boundaries offline after ODR completes |
| IN-009 | Intraday | Preserve long-only entry policy | DONE-VERIFIED | User confirmed BUY-only; exits only at target or stop | No short-entry or discretionary SELL strategy additions |
| IN-010 | Intraday | Preserve READ_ONLY / no automatic order submission | DONE-VERIFIED | Bot identity and mode confirmed | Any future execution requires separate explicit approval and safeguards |
| IN-011 | Intraday | Improve Telegram performance report image readability | PENDING | User reported report image unclear; planned `intraday_app.py` layout-only improvement | Redesign mobile typography/cards; preserve data, strategy, engine, and schedule; wait until ODR safety window allows code/deploy work |
| IN-012 | Intraday | Verify BUY/STRONG BUY recommendation lifecycle and storage tests | DONE-IMPLEMENTED | Neon test file in Library covers insert, duplicate prevention, WAIT rejection, retrieval, and cleanup; execution result not confirmed here | Run only in safe isolated test scope after ODR protection lifted; never modify normal account rows |
| IN-013 | Intraday | Validate alerts for entry and target/stop exits | PENDING | Previously listed as remaining performance/alert verification | Test with controlled/read-only fixtures; no live orders |
| IN-014 | Intraday | Review menu callbacks and wire remaining Telegram actions | PENDING | Menu has 11 options and was visible; earlier note says some functions still needed wiring | Audit each menu action and record implemented/tested separately |
| IN-015 | Intraday | Create offline-only `intraday-maintenance/maintenance.py` | NOT-STARTED | Design agreed; no file delivered | CHECK/DIAGNOSE/REPAIR dry-run/REPORT; no Render/Neon/Alpaca/network calls while ODR runs |
| IN-016 | Intraday | Review Intraday code/dependencies/tests offline | PENDING | Some files previously received; last known full file review incomplete | Work one file at a time; send complete reviewed file and wait for user test before next file |
| SW-001 | Swing | Merge webhook security PR #5 | DONE-VERIFIED | PR #5 merged; merge commit `2b16b22` | No further merge action needed |
| SW-002 | Swing | Enforce required Telegram webhook secret in application | DONE-IMPLEMENTED | Missing secret -> 503; wrong secret -> 403; valid secret proceeds; setup refuses missing secret | Confirm deployed merged commit and runtime webhook registration |
| SW-003 | Swing | Add tests for missing/wrong/valid secret and setup refusal | DONE-VERIFIED | GitHub Actions CI passed before merge | Re-run only if code changes |
| SW-004 | Swing | Add security maintenance GitHub workflow | DONE-VERIFIED | `.github/workflows/swing-security-maintenance-checks.yml` included in PR and CI passed | Maintain workflow |
| SW-005 | Swing | Rotate `TELEGRAM_WEBHOOK_SECRET` on Render | DONE-IMPLEMENTED | Secret rotated to strong random value; key present; never reveal value | Confirm deployed service has picked up new environment version |
| SW-006 | Swing | Verify latest merged deployment reaches Live | DONE-VERIFIED | PR #8 deployment `dep-dca25bm7bikc739btiog` for commit `60f7cc2c` reached `live` at 14:43:27 UTC; Render reported service live and GET / returned 200. | Recheck only after a future deploy or service incident. |
| SW-007 | Swing | Verify Gunicorn startup, webhook registration, Neon connection after latest deployment | DONE-VERIFIED | PR #8 startup logs at 14:43 UTC show Gunicorn listening on port 10000, Neon initialized, 17 recommendations and 16 positions synchronized, webhook already configured, and scheduler started. | Recheck only after future deploys. |
| SW-008 | Swing | Test unauthenticated webhook rejection over HTTP | BLOCKED | Earlier container request failed DNS resolution before reaching Render (curl status 000) | Retry when network/DNS works; expected 403 for wrong/missing header; do not claim tested until response observed |
| SW-009 | Swing | Validate valid-secret webhook acceptance | DONE-VERIFIED | GitHub unit test verifies valid secret returns 200 and calls `handle_update`; direct network test not performed | Treat CI as code-level proof; direct runtime proof remains optional and cannot expose secret |
| SW-010 | Swing | Verify Neon connection and data synchronization on latest deployment | DONE-VERIFIED | PR #8 startup verification successful: 17 recommendations, 16 positions; Render health GET / returned HTTP 200. | Recheck after future database changes/deploys. |
| SW-011 | Swing | Confirm service `DATABASE_URL` mapping to Swing Neon | IN-PROGRESS | Project mapping identified; secret value not readable | Safe runtime identity proof only |
| SW-012 | Swing | Review recommendations lifecycle and expiry logic | DONE-VERIFIED | Audited the actual production path in `bot.py`; `recommendations.py` is not imported by production. Strict extension conditions and expiry guard were added to `bot.py` in PR #6; production-path tests passed. | Keep the production-path tests; do not edit the unused duplicate module as a substitute. |
| SW-013 | Swing | Enforce 6-day default validity and conditional extension up to 10 days | DONE-VERIFIED | PR #6 merged as `489f0b0`; CI run `47531367249` passed all 41 tests; Render deployment `dep-dca22g29lscs73a3rllg` reached Live. Extension now requires price > EMA20 > EMA50, RSI 50–68, bullish MACD, volume >= 80% of prior 20-session average, and rejects expired/already-extended records. | No automatic extension; keep manual request and condition checks. |
| SW-014 | Swing | Improve recommendation history table | DONE-IMPLEMENTED | PR #7 merged as `4ef672d`; CI run `47531623539` passed all 41 tests. Telegram output now formats the latest 15 recommendations in one compact table with BUY/STRONG BUY, status icon, current/target price, and remaining/total sessions. Runtime display is pending the latest Render deploy verification. | Verify PR #7 deploy is Live, then test the Telegram history screen. |
| SW-015 | Swing | Preserve AAOIFI filtering and labels | DONE-IMPLEMENTED | AAOIFI screening and eligibility cache are part of scanner design | Verify only eligible candidates enter recommendation records during next controlled scan |
| SW-016 | Swing | Verify market universe and scan diagnostics | DONE-IMPLEMENTED | Nasdaq-100 + Dow Jones universe; prior report 123 unique symbols; Strong BUY 0, Medium 25; entry-ready 0 | Diagnose scan quality without relaxing strategy thresholds without approval |
| SW-017 | Swing | Review individual ticker analysis feature | DONE-IMPLEMENTED | Feature accepts arbitrary US ticker and returns technical/AAOIFI details; examples AAPL/NVDA tested in prior discussion | Keep separate from market scan recommendations; regression test after changes |
| SW-018 | Swing | Verify bilingual Telegram main menu | DONE-IMPLEMENTED | Arabic/English menu and requested buttons were specified and previously present | Verify only if UI changes |
| SW-019 | Swing | Verify watchlist persistence and scheduled scan | IN-PROGRESS | Neon still shows 0 chat lists and 0 tickers; alert-state entries 0; last scheduled run 2026-12-04. PR #8 persistence-safe add path is merged, CI passed 46 tests, and Render deployment `dep-dca25bm7bikc739btiog` is Live with startup verified. | End-to-end verify a real user-added symbol survives reload and next scheduled scan; do not invent/restore missing symbols. |
| SW-020 | Swing | Create `swing-maintenance/maintenance.py` | NOT-STARTED | Planned | CHECK/DIAGNOSE/REPAIR dry-run/REPORT; no automatic repairs/deploys |
| SW-021 | Swing | Review code/dependencies/tests after security merge | IN-PROGRESS | Security CI covers py_compile and selected unittest files | Review remaining modules and deployment dependency health |
| SW-022 | Swing | Evaluate paper-trading broker integration | DEFERRED | Algomatex demo account `V7 Swing Test` connected; user wants explicit Telegram approval before any execution; Sahm API not confirmed | Keep disabled; assess API/order controls only when explicitly resumed |
| SYS-007 | Shared | Build durable long-running job queue and progress store | NOT-STARTED | Requirement established for scans, group analysis, ticker analysis, watchlist, bulk AAOIFI, reports | Design separately for each bot; persist status/progress/per-symbol outcomes/errors |
| SYS-008 | Shared | Prevent duplicate jobs and control concurrency | NOT-STARTED | Requirement established | Per-project locks, deduplication keys, queue limits, bounded workers |
| SYS-009 | Shared | Send one Telegram completion notification for long jobs | NOT-STARTED | User preference: Telegram only; concise task name/status/reference | Do not flood chat; no email for Swing reports |
| SYS-010 | Shared | Create copyable job/report reference codes | NOT-STARTED | Desired format like `GPT-ODR-<job_ref>` | Reference must resolve to a durable stored report via a real retrieval mechanism |
| SYS-011 | Shared | Enable ChatGPT retrieval of job reports by reference | NOT-STARTED | User expects to paste reference into ChatGPT | Requires durable connector/DB/API lookup; a reference string alone cannot transfer report contents |
| SYS-012 | Shared | Persist job progress, symbol results, and errors | NOT-STARTED | Requirement established | Include timestamps, status transitions, and resumability; separate project stores |
| SYS-013 | Shared | Add concise progress notifications per completed file/phase | DONE-VERIFIED | User explicitly prefers short updates after each file/phase | Continue this workflow |
| SYS-014 | Shared | One-file-at-a-time code review and handoff | DONE-VERIFIED | User workflow: deliver one complete reviewed file, pause for user update/test/confirmation before next file | Continue; never send multiple files in one batch unless user changes instruction |
| SYS-015 | Shared | Maintain append-only task history | DONE-IMPLEMENTED | Register v1.0 created; v2.0 is a separate successor copy; prior task table and project notes preserved | Every new request gets a new ID; update statuses without deleting history |
| SYS-016 | Shared | Retrieve register before answering task/status recall requests | IN-PROGRESS | v1.0 Library artifact retrieved successfully; overwrite attempts produced user-visible errors; v2.0 is being created as a separate Library file to avoid overwriting | Retrieve the newest successfully saved V2 file before status recall; if Library write fails, keep dated updates in chat and retry as a new version |
| SYS-017 | Shared | Build project-specific maintenance reports | NOT-STARTED | Planned for both projects | Separate reports, references, and status summaries |

## 3. Confirmed decisions and don't-repeat list

1. Two Telegram bot identities are distinct: Intraday `9082243455`; Swing `9095111596`. Do not ask user to reconfirm unless bot identity/config changes.
2. Render services and production branches are distinct: Intraday `intraday-engine` / `intraday-production`; Swing `us-stocks-scanner` / `swing-production`.
3. Neon projects are distinct: Intraday `Intraday-Production` (`cool-river-23469215`); Swing `us-stocks-scanner` (`dry-brook-26864763`). Exact Render secret-to-DB URL mapping is still not proven.
4. Intraday webhook route `/telegram/webhook`; Swing route `/webhook`.
5. Intraday is READ_ONLY and long-only; no automatic orders. Entry BUY/STRONG BUY only; exit only target/stop.
6. ODR is separate from core Intraday engine. During ODR test, no production changes/restarts/deploys/DB queries or added service load.
7. Swing PR #5 merged; code-level webhook secret tests passed. Runtime deployment of merge commit still requires confirmation.
8. Direct Swing webhook HTTP test previously failed before network reachability due DNS; do not call it a failed application test or a successful HTTP test.
9. Swing recommendation validity: 6 trading days by default, extendable to 10 only after positive condition checks; never auto-extend without checking.
10. User wants Telegram-only completion messages, concise, no email delivery for Swing reports; reference code must resolve to durable report data.
11. User wants progress updates as each file/phase is completed and one-file-at-a-time review/handoff.
12. Never ask for or display tokens, webhook secrets, API keys, or database URLs.

## 4. Operating workflow for future requests

1. Before work, retrieve the latest Library version of this register.
2. Identify the relevant project (Intraday, Swing, or Shared) and existing related task IDs.
3. Add a new task row; do not delete or renumber prior tasks. If the request changes an existing task, append a dated note and update its current status while preserving the prior status/evidence in history.
4. Reuse previously verified facts. Do not repeat checks unless a dependency changed, a new deployment/configuration occurred, evidence became stale, or an anomaly appeared.
5. Before acting, check project safety restrictions and dependencies. No Intraday production action during protected ODR run.
6. Execute only authorized actions. Separate implementation, CI test, runtime test, and deployment verification statuses.
7. After each file/phase, send a concise update with task ID, file/phase, result, and next step. For code delivery, one file at a time and wait for user test confirmation.
8. When asked for “جدول المهام”, retrieve and present the latest register, not a reconstructed summary.
9. Keep a dated change log below; never erase prior entries.

## 5. Additional operating rules — V2

- **Daily dashboard:** When the user asks for the daily task table or an update, render the concise dashboard directly in the conversation with separate Intraday, Swing, and Shared sections. This is a refreshed snapshot based on evidence retrieved during that request; it is not an always-on background monitor.
- **Persistent register fallback:** Never rely on overwriting the existing Library file. Save each approved register revision as a new uniquely named file (V2, V3, etc.) and retain earlier versions as archives. If Library saving fails, preserve the complete dated update in the conversation and report clearly that the Library copy was not saved; do not claim persistence.
- **Task history:** Keep all prior task IDs and evidence. Add new tasks with new IDs; append dated status/evidence notes rather than erasing earlier history.
- **No silent background work:** Do not claim that checks, monitoring, or updates continued between conversations.

## 6. Change log

- **2026-12-05 — v1.0:** Initial consolidated register created from available prior project decisions, verified facts, current known deployment state, ODR history, and outstanding task list. No production service, database, bot, or strategy was modified while creating this register.
- **2026-12-05 — v2.0:** Created a separate successor copy rather than overwriting v1.0 after repeated Library overwrite errors. Added the daily in-chat dashboard process and persistent-register fallback. Updated the Swing security/deployment evidence: PR #5 merge `2b16b22` confirmed; security CI tests passed; `TELEGRAM_WEBHOOK_SECRET` rotated; Render deployment `dep-dca1hn59el5s73ftqmi0` had not yet been confirmed Live in the latest recorded state; direct HTTP webhook test remains blocked by DNS resolution. ODR protected-run restrictions and all existing project/task history retained. No Intraday production action performed.


## 7. New tasks added in V2 — append-only

| ID | Project | Task | Status | Evidence / last known result | Next action / dependency |
|---|---|---|---|---|---|
| SYS-018 | Shared | Present concise daily project dashboard directly in ChatGPT conversation | DONE-IMPLEMENTED | User approved the in-chat dashboard format on 2026-12-05; separate Intraday, Swing, and Shared sections | Refresh from current evidence whenever user asks; never imply automatic background refresh |
| SYS-019 | Shared | Maintain versioned Master Register backups without overwriting prior versions | DONE-VERIFIED | V2 saved as a separate Library artifact `/Master_Task_Register_Intraday_Swing_V2.md`; verified by listing and reading; original V1 retained | Future revisions use new files V3, V4, etc.; never overwrite prior versions |

### V2 status clarification — 2026-12-05

- **Swing security code:** PR #5 merged (`2b16b22`); GitHub security workflow and relevant webhook tests passed.
- **Swing secret:** `TELEGRAM_WEBHOOK_SECRET` rotated on Render; never store or display its value.
- **Swing deployment:** deployment `dep-dca1kgfpdutc73fvr2g` for commit `2b16b22e` is confirmed `live` by Render.
- **Swing runtime:** post-merge logs confirm Gunicorn startup, Neon initialization, webhook already set, scheduler started, 17 recommendations and 16 positions synchronized. A later process termination log at 14:22 UTC was observed without subsequent app logs in the queried window; current continuous availability should be rechecked if a service issue is reported.
- **Swing direct HTTP webhook test:** blocked by DNS resolution in the prior attempt; no successful HTTP response was observed.
- **Intraday ODR:** job `1757480ed14e41278dcaabf2c36d0b0f` status must be freshly retrieved when work resumes; do not assume it is still running. Production protection remains in force.


## 8. Progress and maturity dashboard — 2026-12-05

**Progress calculation:** task-weighted implementation score. DONE-VERIFIED=1.00; DONE-IMPLEMENTED=0.75; IN-PROGRESS=0.40; NEEDS-RECHECK=0.25; PENDING/NOT-STARTED/BLOCKED=0.00. DEFERRED tasks are excluded from the active denominator. Percent = earned points / active task count. This is an engineering-work completion estimate, not trading performance.

**Maturity index:** separate qualitative engineering-readiness estimate based on strategy definition, feature implementation, deployment/runtime evidence, testing/reliability, and operational automation. It does not measure profitability, prediction accuracy, or live trading results.

| Project | Active task basis | Task progress | Engineering maturity | Current interpretation |
|---|---:|---:|---:|---|
| Intraday Intelligence | 16 tasks | 31% | 35% | Core long-only/READ_ONLY constraints and separate ODR module exist; protected six-month ODR test and final validation remain unresolved. |
| US Stocks Scanner — Swing | 21 active tasks (1 deferred excluded) | 62% | 60% | Feature-rich V10 is deployed Live; post-merge startup, webhook configuration, Neon initialization and data sync are verified; recommendation lifecycle, watchlist persistence, direct HTTP webhook test and operational automation remain. |

These percentages are baseline estimates as of 2026-12-05 and should be recalculated when task statuses change. Keep task progress and maturity separate.

## 9. New tasks added in V3 — append-only

| ID | Project | Task | Status | Evidence / last known result | Next action / dependency |
|---|---|---|---|---|---|
| SYS-020 | Shared | Include task-progress percentage and engineering-maturity index in every daily dashboard | DONE-IMPLEMENTED | User requested separate progress and maturity percentages for both bots on 2026-12-05; calculation rules and baseline added in V3 | Recalculate from the latest register whenever task statuses change; clearly label estimates and never equate maturity with profitability |

### V3 change log — 2026-12-05

- Created V3 as a new Library file; V1 and V2 retained.
- Confirmed Swing deployment `dep-dca1kgfpdutc73fvr2g` is Live on merge commit `2b16b22e`.
- Verified post-merge startup logs: Gunicorn running, Neon startup verification successful, webhook already set, scheduler started, 17 recommendations and 16 positions synchronized.
- Updated SW-006, SW-007, and SW-010 to DONE-VERIFIED based on those deployment/log results.
- Updated SYS-019 to DONE-VERIFIED after confirming V2 exists as a separate Library artifact.
- Added SYS-020 and the separate task-progress/maturity dashboard methodology.
- Intraday ODR status was not refreshed; its protected-run restrictions remain unchanged.


## 10. Current evidence refresh — 2026-12-05 17:27 AST (V4)

This section is the latest dated status overlay. It supplements the full original task ledger above; no prior task or evidence has been deleted. Where this section updates a status, use the newer dated evidence while retaining the historical row.

### 10A. Intraday Intelligence — read-only refresh

- Render service metadata confirms the Intraday service remains configured on `intraday-production`; no service, environment, code, or Neon changes were made.
- ODR job `1757480ed14e41278dcaabf2c36d0b0f`: latest retrieved application logs show symbol 20/29 (`AMAT`) completed with `coverage_ok=True` and 38 trades at 14:23:39 UTC. Symbol 21/29 (`BKNG`) started at 14:23:41 UTC; all five history pages were received, totaling 47,609 bars, by 14:23:44 UTC. A symbol-complete event for BKNG was not present in the retrieved logs.
- Latest observed health request at 14:25:08 UTC returned HTTP 200. No later ODR progress event was present in the queried interval through 14:27:30 UTC. This does not prove the job is stopped or completed.
- Updated status overlay: IN-002 = IN-PROGRESS (read-only status refresh obtained; durable job state/final report still unknown); IN-003 = IN-PROGRESS; IN-004 = IN-PROGRESS (20/29 confirmed complete, BKNG data fetched but symbol completion not yet confirmed; AAPL not yet evidenced).
- Safety remains strict: no restart, deploy, environment change, production code change, Neon query/write, or added load while ODR is protected. Continue only with low-impact evidence retrieval when requested.

### 10B. Swing — deployment verification refresh

- Render deployment history confirms deployment `dep-dca1kgfpdutc73fvr2g0` for commit `2b16b22e7f97f8f00424c7c0f4bd0ecc5e6d0071` is `live`.
- Post-deploy logs from 14:07 UTC confirm `US Stocks Scanner V10 startup completed`, Gunicorn listening on port 10000, and Render reported `Your service is live`. Prior post-merge logs also confirmed Neon startup verification, webhook already configured, scheduler started, and synchronization of 17 recommendations and 16 positions.
- A process termination sequence was observed at 14:22:07–14:22:10 UTC. The service metadata reports `not_suspended`, but no subsequent app startup log was present in the queried time window. Therefore: deployment status = LIVE; continuous process availability after 14:22 UTC = NOT RECONFIRMED. Do not describe this as a deployment failure without further evidence.
- Updated status overlay: SW-006 = DONE-VERIFIED (latest deployment history); SW-007 = DONE-VERIFIED for startup evidence at 14:07 UTC, with later process continuity marked NEEDS-RECHECK; SW-010 = DONE-VERIFIED for Neon initialization and sync at startup; SW-008 remains BLOCKED because no successful direct HTTP webhook response has been observed; SW-019 remains NEEDS-RECHECK.
- No new deploy, restart, environment update, or webhook mutation was performed.

### 10C. Shared status overlay

- SYS-018 (daily dashboard in chat) = DONE-IMPLEMENTED.
- SYS-019 (versioned backups) = DONE-VERIFIED; V1–V3 remain retained, and this V4 is a separate new artifact.
- SYS-020 (progress and maturity percentages in dashboard) = DONE-IMPLEMENTED.
- No persistent job queue, concurrency lock, Telegram completion notification, or report-reference retrieval mechanism has been implemented yet (SYS-007 through SYS-012 remain NOT-STARTED unless a prior row explicitly states otherwise).

### 10D. Daily execution order

1. **Swing:** next inspect recommendation lifecycle/expiry logic and tests offline, one file at a time; then verify watchlist persistence and scheduled scan only when the service is confirmed stable.
2. **Intraday:** preserve the protected ODR run; wait for a later progress/final-result record. Do not start AAPL or relaunch the job until the current job state is known and the protected-run restriction is cleared.
3. **Shared:** design the durable job/progress and report-reference architecture separately for each bot; do not connect either bot to the other's database or bot identity.
4. **Webhook:** direct unauthenticated HTTP test remains outstanding; retry only when a safe network path is available. CI proof for valid-secret behavior is not a substitute for a direct HTTP test.

### 10E. Percentage methodology and current baseline

Task-progress percentages retain the V3 weighted formula and are estimates of recorded work, not trade performance. Maturity remains a separate qualitative engineering-readiness score. Because the latest evidence changes only a limited number of task states and no new implementation was completed in this refresh, retain the current baseline pending a full status audit: Intraday progress 31% / maturity 35%; Swing progress 62% / maturity 60%. Label these as baseline estimates, not independently recalculated exact measures.

### V4 change log — 2026-12-05

- Created V4 as a new separate Library artifact; no prior register version was overwritten.
- Refreshed ODR progress using Render logs only: 20/29 symbols confirmed complete; BKNG history pages fetched, symbol completion not confirmed; latest health request 200.
- Confirmed Swing deployment `dep-dca1kgfpdutc73fvr2g0` is Live on merge commit `2b16b22e`; startup logs confirm Gunicorn and successful startup. Process termination at 14:22 UTC means current continuous availability still needs recheck.
- No production changes were made to either bot. No Neon queries or writes were made.

## 11. Execution refresh — 2026-12-05 (V5)

This is a dated update overlay. Earlier records and historical evidence are retained. No Intraday production action or database access was performed.

### 11A. Swing — recommendation lifecycle fix (PR #6)

- Reviewed `recommendations.py`, `test_recommendations.py`, and the actual production entry points in `bot.py`.
- Important architecture finding: production `bot.py` owns the active recommendation create/update/extend/history functions and does not import `recommendations.py`. Do not treat changes to the standalone module as production fixes.
- Found the production extension rule was weaker than the approved rule: it allowed RSI 45–70 and did not check MACD or volume.
- Updated `bot.py` on isolated branch `swing-maintenance-recommendation-lifecycle`:
  - Price > EMA20 > EMA50.
  - RSI 50–68 inclusive.
  - MACD above signal.
  - Latest completed daily volume >= 80% of the prior 20-session average.
  - Reject extension after current validity expires or if already extended / at maximum.
- Added deterministic production-path tests for valid extension, RSI rejection, expired recommendation, weak volume, and bearish MACD.
- PR #6 merged: `https://github.com/floowerg-bot/USStocksScanner2026/pull/6`; merge commit `489f0b0d46163c65b87e2cf70b4ddcd7120b79f6`.
- GitHub Actions run `47531367249`: compile succeeded and all 41 tests passed.
- Render deployment `dep-dca22g29lscs73a3rllg` reached `live` at 14:36:54 UTC. Startup logs confirmed Neon initialized (17 recommendations), 16 active positions synchronized, webhook already configured, scheduler started, Gunicorn listening, and Render health request returned 200.
- No production database writes or environment changes were made for this code fix.

### 11B. Swing — Telegram recommendation history table (PR #7)

- Updated `bot.py` so the recommendation-history command sends one compact table for the latest 15 records instead of separate messages.
- Columns show symbol, BUY/STRONG BUY, status/icon, current price versus target, and remaining/total validity sessions. Closed records show zero remaining; target-hit rows use the target icon.
- Updated production-path history tests.
- PR #7 merged: `https://github.com/floowerg-bot/USStocksScanner2026/pull/7`; merge commit `4ef672dd3068ca715ce4c12aa9188a2212b60fc7`.
- GitHub Actions run `47531623539`: compile succeeded and all 41 tests passed.
- Render deployment `dep-dca23pjtqb8s73fiode0`: build succeeded, but latest deployment status at register creation was still `update_in_progress`; no post-startup logs or Live confirmation had yet been observed.
- Therefore the code is merged and CI-verified, but Telegram runtime display remains pending deployment verification.

### 11C. Swing — read-only Neon watchlist audit

- Confirmed the Swing Neon project is `us-stocks-scanner` (`dry-brook-26864763`), default branch `production` (`br-misty-lab-ardtc26l`).
- Read-only query results:
  - `watchlist.json`: 0 saved chat lists and 0 tickers.
  - `watch_alert_state.json`: 0 entries.
  - `watch_schedule.json`: `last_run_date = 2026-12-04`.
  - `recommendations`: 16 ACTIVE and 1 TARGET_HIT.
- Render log on Dec 4 records `Bot state migrated to Neon: watchlist.json`; this proves a migration event but does not prove any ticker entries existed at migration time.
- No write, update, delete, or repair query was run. Missing watchlist entries were not invented or restored.
- Next: verify the add-to-watchlist callback reports persistence failures correctly, then verify a user-added symbol survives reload. Scheduled scan is due only after the configured 16:15 New York time on an eligible market day.

### 11D. Intraday ODR — protected status unchanged

- Last permitted log-only snapshot remains 20/29 symbols confirmed complete; BKNG data pages were fetched but a symbol-complete event was not observed; AAPL remains unverified.
- Latest previously observed `/health` returned HTTP 200 at 14:25:08 UTC.
- No Intraday production, Neon, environment, deployment, or restart actions were taken in this execution.
- Continue to protect the running ODR job. Do not resume the test, relaunch, or modify the service without a fresh job-state check and release of the protection restriction.

### 11E. Shared maintenance CI

- Extended the Swing maintenance workflow push trigger to include isolated `swing-maintenance-*` branches so maintenance PR branches run the same compile and unittest checks.
- This change was included in PR #6 and is merged to `swing-production`.

### 11F. Updated progress and maturity

Task-progress formula remains unchanged from V3/V4: DONE-VERIFIED=1.00; DONE-IMPLEMENTED=0.75; IN-PROGRESS=0.40; NEEDS-RECHECK=0.25; PENDING/NOT-STARTED/BLOCKED=0.00; DEFERRED excluded. The Swing score is recalculated from 21 active tasks using the current status overlay.

| Project | Active task basis | Task progress | Engineering maturity | Interpretation |
|---|---:|---:|---:|---|
| Intraday Intelligence | 16 tasks | 31% | 35% | No status change; protected ODR remains incomplete. |
| US Stocks Scanner — Swing | 21 active tasks | 73% | 66% | Lifecycle extension rules implemented, CI verified and deployed; history-table code merged and CI verified, awaiting latest deployment confirmation; watchlist is currently empty in Neon and requires persistence-path verification. |

Maturity remains a qualitative engineering-readiness estimate, not profitability or trade accuracy.

### V5 change log — 2026-12-05

- Created V5 as a separate Library artifact; V1–V4 remain historical archives.
- Updated SW-012 and SW-013 to DONE-VERIFIED based on production-path review, 41 passing CI tests, and Live Render deployment for PR #6.
- Updated SW-014 to DONE-IMPLEMENTED based on PR #7 merge and 41 passing CI tests; deployment/runtime verification remains pending.
- Updated SW-006, SW-007, and SW-010 to reflect that PR #7 deployment is not yet confirmed Live.
- Updated SW-019 with read-only Neon evidence showing an empty watchlist and last scheduled run date 2026-12-04.
- Recalculated Swing task progress to 73% and maturity estimate to 66%; Intraday remains 31% / 35%.
- No Intraday production/Neon changes and no Swing Neon writes were made.

## 12. Execution refresh — 2026-12-05 (V6)

This is the newest status overlay; all V1–V5 files remain preserved. No Intraday production or Neon operations were performed.

### 12A. Swing — watchlist persistence fix (PR #8)

- Found that `add_to_watchlist()` returned success and Telegram answered "Added" even when `save_json()` failed to commit state to Neon.
- Fixed in `bot.py` on isolated branch `swing-maintenance-watchlist-persistence`:
  - `save_json()` now returns an explicit success/failure result.
  - Process cache is updated only after the Neon transaction commits.
  - Failed writes return `False`; watchlist addition rolls back the in-memory entry.
  - Telegram distinguishes successful addition, duplicate symbol, and persistence failure.
- Added production-path tests for successful persistence confirmation, failed-write rollback, duplicate prevention, and callback error messaging; also tests that cache does not update on a Neon write failure.
- PR #8 merged: `https://github.com/floowerg-bot/USStocksScanner2026/pull/8`; merge commit `60f7cc2c8f2ccbc95a1828138f920520d02f8432`.
- GitHub Actions run `47531922597`: compile succeeded and all 46 tests passed.
- Render deployment `dep-dca25bm7bikc739btiog`: build succeeded at 14:42:15 UTC, but deploy remains `update_in_progress` in the latest query; no startup logs for the new deployment have appeared. Do not claim PR #8 is live until Render confirms it.
- The existing old instance still showed low CPU activity during the query window; metrics did not provide an instance-count series. No restart or manual redeploy was triggered.

### 12B. Latest verified Swing deployment before PR #8

- PR #7 deployment `dep-dca23pjtqb8s73fiode0` is confirmed `live`.
- Startup logs at 14:39 UTC show: Neon initialized with 17 recommendations; 16 active recommendations/positions synchronized; webhook already configured; scheduler started; Gunicorn listening; Render health check returned HTTP 200.
- The compact recommendation history table code is therefore deployed. The Telegram UI has not yet been manually observed in the user's chat; CI verifies the formatting path.
- PR #6 lifecycle extension fix remains deployed Live and covered by the same production-path test suite.

### 12C. Watchlist data and scheduled run

- Current persisted watchlist remains empty: 0 chat lists, 0 tickers. No missing user symbols were reconstructed or written.
- Last scheduled run recorded in `watch_schedule.json` is 2026-12-04.
- 2026-12-05 is Saturday; next normal NYSE trading day is Monday 2026-12-07. The scheduled scan is expected only after the configured 16:15 New York time on an eligible market day.
- End-to-end persistence (a real user adding a ticker, followed by reload/read-back) remains unverified and requires an actual Telegram add action after PR #8 is confirmed Live.

### 12D. Current task statuses and percentages

- SW-012 = DONE-VERIFIED; SW-013 = DONE-VERIFIED; SW-014 = DONE-IMPLEMENTED (deployed in PR #7; actual Telegram display not yet observed).
- SW-006 = IN-PROGRESS; SW-007 and SW-010 = NEEDS-RECHECK because PR #8 has not yet reached confirmed Live/startup.
- SW-019 = IN-PROGRESS; watchlist empty state is verified, and the persistence error-handling fix is merged/CI-verified but not yet deployed.
- Task progress is recalculated from the current 21 active Swing tasks using the V3/V4 weights: 13.35 / 21 = 63.6%, displayed as 64%. Maturity remains 66% pending confirmation of PR #8 deployment and end-to-end watchlist persistence.
- Intraday remains unchanged at 31% progress / 35% maturity. ODR remains protected; do not restart, deploy, query its Neon database, or alter its environment.

### V6 change log — 2026-12-05

- Created V6 as a new separate Library artifact; V1–V5 retained.
- Recorded PR #8 merge and its 46 passing CI tests.
- Updated SW-006, SW-007, SW-010, and SW-019 to distinguish code merge, build success, Live deployment, and runtime verification.
- Confirmed PR #7 Live deployment startup logs and retained the Telegram UI manual-observation limitation.
- Corrected the current Swing progress baseline to 64% while PR #8 deployment remains unconfirmed; maturity stays 66%.
- No production database writes, no user watchlist reconstruction, and no Intraday production/Neon actions.

## 13. Execution refresh — 2026-12-05 (V7)

### 13A. PR #8 deployment verification — DONE

- Render deployment `dep-dca25bm7bikc739btiog` for merge commit `60f7cc2c8f2ccbc95a1828138f920520d02f8432` is confirmed `live`.
- Render event `deploy_ended` reports `succeeded` at 14:43:27 UTC.
- New instance startup logs confirm:
  - `US Stocks Scanner V10` startup completed.
  - Neon initialized with 17 recommendations.
  - 16 active recommendations and 16 positions synchronized.
  - Webhook already configured.
  - Scheduler started.
  - Gunicorn listening on `0.0.0.0:10000`.
  - Render health probe `GET /` returned HTTP 200.
- PR #8 CI run `47531922597` passed all 46 tests; compile step succeeded.
- The watchlist persistence safety fix is now deployed. It does not repopulate the empty list; no user data was fabricated or written.

### 13B. Current Swing task status

- SW-006 = DONE-VERIFIED.
- SW-007 = DONE-VERIFIED.
- SW-010 = DONE-VERIFIED.
- SW-012 = DONE-VERIFIED.
- SW-013 = DONE-VERIFIED.
- SW-014 = DONE-IMPLEMENTED (history table deployed; the actual Telegram message in the user's chat has not yet been visually confirmed).
- SW-019 = IN-PROGRESS (persistence-safe code deployed; end-to-end user add/read-back and next scheduled scan remain outstanding).
- SW-008 direct unauthenticated HTTP webhook test remains BLOCKED by the earlier DNS/network issue; no successful direct HTTP result has been observed.
- SW-021 remains IN-PROGRESS for broader module audit.

### 13C. Updated progress and maturity

Using the existing 21 active Swing tasks and unchanged V3/V4 weighting, with SW-006/007/010 now DONE-VERIFIED and SW-019 IN-PROGRESS: 15.45 / 21 = 73.57%, displayed as **74% task progress**. Engineering maturity estimate updated from 66% to **67%** after PR #8 deployment/startup verification. These remain engineering estimates, not trading performance.

| Project | Active task basis | Task progress | Engineering maturity | Interpretation |
|---|---:|---:|---:|---|
| Intraday Intelligence | 16 tasks | 31% | 35% | Protected ODR run remains incomplete; no production/Neon operations performed. |
| US Stocks Scanner — Swing | 21 active tasks | 74% | 67% | Three maintenance PRs merged, CI passed, latest deployment Live, startup/Neon/webhook/scheduler verified; real Telegram UI and watchlist end-to-end persistence remain. |

### V7 change log — 2026-12-05

- Created V7 as a new separate Library artifact; V1–V6 retained.
- Verified PR #8 deployment Live and post-deploy startup logs.
- Updated SW-006, SW-007, and SW-010 to DONE-VERIFIED.
- Kept SW-019 IN-PROGRESS because the persisted watchlist is still empty and a real add/reload test has not occurred.
- Recalculated Swing task progress to 74% and engineering maturity to 67%.
- Intraday remains 31% / 35%; protected ODR was not queried or modified.


## 14. Version metadata correction — V8

- V8 corrects the register header/version metadata to 8.0 and explicitly identifies V7 as its immediate predecessor.
- All V1–V7 task content, dated overlays, decisions, and evidence are retained in this full copy.
- Current status remains: Swing PR #8 deployment Live and startup verified; 46 CI tests passed; watchlist currently empty pending real user add/read-back verification; Intraday ODR remains protected.
- Current dashboard: Intraday 31% progress / 35% maturity; Swing 74% progress / 67% maturity.

## 15. Execution refresh — 2026-12-05 (V9)

This is the newest dated status overlay. V1–V8 remain preserved as historical archives. All checks in this section were read-only or isolated GitHub branch/CI work. No production deployment, database write, webhook mutation, or Intraday operation was performed.

### 15A. Swing — offline maintenance utility (PR #9)

- Created isolated branch `swing-maintenance-offline-v1` from `swing-production`.
- Added `swing-maintenance/maintenance.py` with CHECK, DIAGNOSE, REPAIR, and REPORT modes.
- Safety properties: standard-library-only; does not import the production bot; no network, Telegram, Render, broker, or database access; secret values are never emitted; REPAIR is advisory/dry-run only; REPORT writes only a local JSON report when explicitly requested.
- Added six unit tests in `swing-maintenance/test_swing_maintenance.py`.
- Updated `.github/workflows/swing-maintenance-checks.yml` so isolated `swing-maintenance-*` branches trigger maintenance CI; added compilation and test steps for the new utility.
- PR #9 opened: https://github.com/floowerg-bot/USStocksScanner2026/pull/9
- PR #9 head commit: `1b9b5895eedc6f730f886e6b6ab84a07db72b722`; PR remains OPEN and unmerged.
- GitHub Actions maintenance run `47533068986`: SUCCESS. Production/security maintenance run `47533068960`: SUCCESS.
- Maintenance workflow compiled production and maintenance modules; existing Swing tests passed 46/46 and new maintenance tests passed 6/6.
- No Render deployment was triggered. Keep PR #9 unmerged until its diff is reviewed; merging to `swing-production` may trigger Render auto-deploy even though the PR adds tooling rather than changing runtime behavior.
- Status: SW-020 = DONE-IMPLEMENTED (tool and tests are implemented and CI-verified; not merged/deployed).

### 15B. Shared Render configuration — read-only metadata audit

- Read Render service metadata for Intraday `srv-dc81tce8bjmc73d7ap7g` and Swing `srv-dc3ue4uq1p3s73ccjhs0`.
- Confirmed branch mapping: Intraday -> `intraday-production`; Swing -> `swing-production`.
- Confirmed service start commands: Intraday `gunicorn intraday_app:app`; Swing `gunicorn bot:app`.
- Both services are configured on the free plan, are not suspended, and use the expected independent Render service IDs.
- Read environment-variable key names only (values are not exposed): both services contain `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_BOT_TOKEN`, and `DATABASE_URL`. Intraday also lists its Intraday-specific keys; Swing lists `TELEGRAM_OWNER_ID` and its Alpaca keys.
- This verifies key presence in service-level metadata, not that the secret values differ. It also does not prove which Neon database each hidden `DATABASE_URL` value targets. Do not claim either secret-value separation or database URL mapping is fully verified.
- SYS-003 remains IN-PROGRESS: key names are present on both services; secret values remain inaccessible and must not be requested or displayed.
- SYS-005 remains IN-PROGRESS: exact hidden database URL mapping is unproven; seek a safe identity proof that does not expose the URL or query either production database during the ODR protection window.
- Added SYS-021: audit Render service metadata and environment-key presence without exposing values — DONE-VERIFIED for the metadata inspection only.

### 15C. Register retrieval and reporting

- Retrieved and read V8 from the Library before this update. SYS-016 is now DONE-VERIFIED for this retrieval cycle.
- Created this V9 as a separate successor copy. V1–V8 remain untouched.
- SYS-017 remains IN-PROGRESS: Swing offline maintenance utility is implemented; independent daily maintenance reports for both bots and reference-code retrieval are still outstanding.

### 15D. Outstanding user/runtime dependencies

- SW-019 remains IN-PROGRESS: the production-safe Watchlist persistence fix is deployed, but the Neon Watchlist was empty at the last read-only audit. A real user-added ticker must be added through Telegram before a read-only reload/read-back check can prove persistence. Do not fabricate or insert a ticker.
- SW-014 remains DONE-IMPLEMENTED: the compact history table code is deployed and CI-verified, but the actual Telegram screen has not been visually confirmed by the user.
- SW-008 remains BLOCKED: direct HTTP webhook rejection test has not produced a successful network response; previous attempt failed before reaching Render due DNS resolution.
- SW-021 remains IN-PROGRESS: broader code/dependency audit continues beyond the maintenance utility and existing CI coverage.
- SYS-007 through SYS-012 remain outstanding: durable job queue, duplicate/concurrency control, Telegram completion notifications, copyable report references, retrieval by reference, and persisted per-symbol progress/errors. These must be designed and implemented independently for each bot; no shared database or bot identity.
- Intraday ODR remains protected. No status refresh, restart, deploy, environment change, production code change, Neon query/write, or added load was performed in this V9 work.

### 15E. Updated dashboard

The prior Swing task score was 15.45 / 21 = 73.57% (74%). SW-020 moved from NOT-STARTED (0.00) to DONE-IMPLEMENTED (0.75), producing 16.20 / 21 = 77.14%, displayed as 77%. The maturity index is a qualitative estimate and is updated modestly from 67% to 68% for the addition of an offline maintenance utility and successful CI coverage. It is not a measure of profitability or trading accuracy.

| Project | Active task basis | Task progress | Engineering maturity | Current interpretation |
|---|---:|---:|---:|---|
| Intraday Intelligence | 16 tasks | 31% | 35% | ODR historical test remains protected and incomplete; no production/Neon actions were taken. |
| US Stocks Scanner — Swing | 21 active tasks | 77% | 68% | PRs #6–#8 remain deployed and verified; PR #9 maintenance utility and 6 tests pass CI but are not merged; Telegram UI and real Watchlist persistence still need user/runtime confirmation. |

### V9 change log — 2026-12-05

- Created V9 as a separate Library artifact; V1–V8 retained.
- Implemented Swing offline maintenance utility and six tests on isolated branch; PR #9 remains open/unmerged.
- Confirmed maintenance CI success (46 existing Swing tests + 6 new tests) and security maintenance CI success.
- Read Render service configuration and environment key names only; no secret values accessed or changed.
- Confirmed production branch/start-command mappings for both services; left secret-value separation and exact database URL mapping unverified.
- Updated SW-020 to DONE-IMPLEMENTED, SYS-016 to DONE-VERIFIED for V8 retrieval, and added SYS-021 for read-only Render metadata audit.
- Recalculated Swing progress to 77% and maturity estimate to 68%; Intraday remains 31% / 35%.
- No Render deploy, database operation, webhook mutation, or Intraday production operation was performed.

## 16. Execution refresh — 2026-12-05 (V10)

This is the newest dated status overlay. V1–V9 remain preserved. Work in this refresh was limited to isolated GitHub branches, CI, and read-only PR/Render metadata. No production deployment, production database access, webhook mutation, Telegram message delivery, or Intraday service operation was performed.

### 16A. Durable job queue — Swing (PR #10)

- Branch: `swing-durable-jobs-v1`, based on `swing-production`.
- PR: https://github.com/floowerg-bot/USStocksScanner2026/pull/10 — OPEN, unmerged, mergeable.
- Added `durable_jobs.py`, `migrations/001_swing_durable_jobs.sql`, `test_durable_jobs.py`, `test_durable_jobs_postgres.py`, and `docs/swing-durable-jobs.md`.
- Queue capabilities: Postgres-backed persistent jobs, idempotency keys, priority, worker lease tokens and heartbeats, `FOR UPDATE SKIP LOCKED` claims, bounded retries, expired-lease recovery, result persistence, progress/event history, and status retrieval by `SWG-XXXXXXXXXX` reference.
- Added a separate Telegram notification outbox with deduplicated completion records, bounded retry/recovery, and a sender function. Telegram delivery is at-least-once; a crash after Telegram accepts a message but before the outbox is marked sent can cause a duplicate.
- Secret-like field names are rejected from persisted payload/result objects; tokens are passed to the sender at runtime and are not stored in the queue schema.
- PostgreSQL integration CI uses a disposable PostgreSQL 16 service, executes the explicit SQL migration, checks idempotent schema initialization, duplicate enqueue, parallel claims, lease recovery, retry, progress, completion, reference lookup, and outbox delivery state.
- Final Swing queue CI run `47534676041`: SUCCESS, including unit tests, PostgreSQL integration tests, and Python compilation.
- No Neon database was accessed. The migration was executed only against the temporary GitHub Actions PostgreSQL service.
- No production app import/startup hook, worker process, Telegram command, or Render service was changed. The queue is implemented but not yet activated in production.

### 16B. Durable job queue — Intraday (PR #11)

- Branch: `intraday-durable-jobs-v1`, based on `intraday-production`.
- PR: https://github.com/floowerg-bot/USStocksScanner2026/pull/11 — OPEN, unmerged, mergeable.
- Added `intraday_durable_jobs.py`, `migrations/001_intraday_durable_jobs.sql`, `test_intraday_durable_jobs.py`, `test_intraday_durable_jobs_postgres.py`, and `docs/intraday-durable-jobs.md`.
- Functionality matches the Swing queue but uses separate Intraday table names and `INT-XXXXXXXXXX` references. It has no shared tables, shared database, or shared bot credentials with Swing.
- Final Intraday queue CI run `47534680433`: SUCCESS, including unit tests, disposable PostgreSQL 16 migration/integration tests, and Python compilation.
- Intraday ODR unit-test workflow run `47534686988`: SUCCESS on the isolated branch. This is a code test only; it is not the protected six-month ODR paired backtest and does not establish backtest completion.
- No production app/startup code changed, no Render operation occurred, and no Neon database was accessed. Keep this PR isolated until the protected ODR test is complete and separately approved for integration.

### 16C. Intraday offline maintenance utility (PR #12)

- Branch: `intraday-maintenance-offline-v1`, based on `intraday-production`.
- PR: https://github.com/floowerg-bot/USStocksScanner2026/pull/12 — OPEN, unmerged, mergeable.
- Added `intraday-maintenance/maintenance.py`, seven unit tests, and `.github/workflows/intraday-maintenance-checks.yml`.
- Supports CHECK, DIAGNOSE, advisory/dry-run REPAIR, and local REPORT modes. It checks required Intraday/ODR files, Python syntax, dependency declarations, ODR entry-point presence, and environment-key presence without exposing values.
- CI run `47534543343`: SUCCESS; compile and unit-test steps passed.
- The tool does not import the production app, call the network, access Neon, execute ODR, or change files except an explicitly requested local report output.

### 16D. Shared task status refresh

The following tasks moved from NOT-STARTED to DONE-IMPLEMENTED at the isolated-code/CI level. They are not DONE-VERIFIED in production because migrations, worker services, Telegram commands, and production integration have not been activated:

- SYS-007 — Durable queue primitives implemented separately for Swing and Intraday.
- SYS-008 — Idempotency, row-lock claiming, lease ownership, bounded retries, and expired-lease recovery implemented and PostgreSQL-tested.
- SYS-009 — Transactional Telegram notification outbox and sender functions implemented; no live Telegram delivery performed.
- SYS-010 — Separate copyable reference-code formats implemented (`SWG-…` and `INT-…`).
- SYS-011 — Backend lookup by reference implemented; Telegram `/job` or equivalent chat interface remains pending.
- SYS-012 — Durable progress/event and error/result records implemented; actual production job handlers remain pending.

SYS-017 remains IN-PROGRESS: offline maintenance/report tools now exist for both projects, but scheduled independent daily reports and their production Telegram delivery are not active.
SYS-003 remains IN-PROGRESS: Render key names were confirmed, but actual secret-value separation is not proven and secret values must not be requested or exposed.
SYS-005 remains IN-PROGRESS: exact hidden `DATABASE_URL` project mapping is not proven. Do not query either production Neon database during the ODR protection window.
SYS-021 remains DONE-VERIFIED for the read-only Render metadata/key-name audit only.

### 16E. Outstanding runtime/user-dependent tasks

- SW-019 Watchlist: remains IN-PROGRESS. A real ticker must be added by the user through Telegram, followed by a read-only persistence/reload check. Do not fabricate or insert a ticker.
- SW-014 history table: code remains DONE-IMPLEMENTED; the actual Telegram message has not been visually confirmed by the user.
- SW-008 direct webhook HTTP test: remains BLOCKED because the previous direct request failed at DNS resolution before reaching Render.
- SYS-009/010/011/012 production activation: requires applying each project's own migration, adding a worker and authorized Telegram enqueue/status handlers, then verifying delivery and reference lookup. No migration has been applied to Neon.
- SYS-017 scheduled daily maintenance reports: requires a separate schedule/worker and a Telegram delivery decision; current utilities only generate local reports on explicit invocation.
- SYS-003/SYS-005 require safe project identity verification without revealing credentials.
- Intraday ODR paired six-month test remains protected and incomplete. No live health refresh, restart, deploy, environment change, production code edit, Neon query/write, or additional load was performed.

### 16F. Dashboard

No task-progress or engineering-maturity percentage was increased because the new PRs remain unmerged and no production activation occurred. Keep the previous evidence-based estimates:

| Project | Task progress | Engineering maturity | Status interpretation |
|---|---:|---:|---|
| Intraday Intelligence | 31% | 35% | Offline queue and maintenance code are implemented and CI-tested in isolated branches; ODR production/backtest remains protected and incomplete. |
| US Stocks Scanner — Swing | 77% | 68% | Offline maintenance and durable queue code are implemented and CI-tested in isolated branches; Telegram UI and Watchlist end-to-end confirmation remain outstanding. |

### V10 change log — 2026-12-05

- Created V10 as a separate Library artifact; V1–V9 remain untouched.
- Added isolated durable queue PRs #10 (Swing) and #11 (Intraday), including separate SQL migrations, references, progress history, retry/lease recovery, notification outboxes, documentation, and PostgreSQL 16 integration tests.
- Fixed a test connection-factory binding issue and an ambiguous progress-history SQL column discovered by disposable Postgres integration tests; reran CI successfully.
- Added Intraday offline maintenance PR #12 with seven tests; CI passed.
- Marked SYS-007 through SYS-012 DONE-IMPLEMENTED at isolated-code level only; production activation remains pending.
- Kept SYS-017 IN-PROGRESS because scheduled daily report delivery is not active.
- Left PRs #9–#12 open and unmerged; no Render deployment or Neon migration was performed.
- Kept progress/maturity estimates unchanged: Intraday 31% / 35%; Swing 77% / 68%.

## 17. Execution refresh — 2026-12-05 (V11)

This is the newest dated status overlay. V1–V10 remain preserved. This refresh completes isolated implementation and full CI validation of the Telegram job-reference lookup path. It does not activate the queue in production.

### 17A. Owner-only Telegram reference lookup — Swing and Intraday

- Added safe reference validation to each queue module. A lookup is accepted only for the configured owner and the correct project prefix/format; malformed or cross-project references are rejected.
- Swing branch `swing-durable-jobs-v1` adds owner-only `/job SWG-XXXXXXXXXX` handling in `bot.py`.
- Intraday branch `intraday-durable-jobs-v1` adds owner-only `/job INT-XXXXXXXXXX` handling in `intraday_app.py`.
- Both commands display a compact status/progress/attempts/summary view. They do not expose raw job payloads or raw error details. If the queue migration is not installed, the command reports that the queue is not yet active rather than leaking database errors.
- Added tests for owner rejection, invalid reference rejection, valid reference normalization, safe status formatting, and graceful handling of an inactive queue.
- Intraday command tests import only `intraday_durable_jobs`; they do not import the live `intraday_app.py` or trigger any database initialization. The application code is syntax-checked in CI.
- The Telegram command implementation exists only in the isolated PR branches. No production branch merge, migration, live Telegram lookup, or Render deployment has occurred.

### 17B. Final full regression CI — Swing (PR #10)

- Latest branch head: `f167ad8691c7d490d55b0f29cf2d92e3ed998c8d`.
- PR #10 remains OPEN, unmerged, and mergeable: https://github.com/floowerg-bot/USStocksScanner2026/pull/10
- Full Swing CI run `47535889923`: SUCCESS. **69 tests passed** across existing production regression tests, durable queue unit tests, disposable PostgreSQL migration/integration tests, and owner-only Telegram lookup tests. Python compilation passed.
- Duplicate push/PR workflow run `47535882169`: SUCCESS.
- No production DB was accessed; PostgreSQL migration/integration tests ran only against the disposable GitHub Actions PostgreSQL 16 service.

### 17C. Final full regression CI — Intraday (PR #11)

- Latest branch head: `bc270d09e403ec9c6b2c82c7be1061baa99334b4`.
- PR #11 remains OPEN, unmerged, and mergeable: https://github.com/floowerg-bot/USStocksScanner2026/pull/11
- Full Intraday CI run `47535711022`: SUCCESS. **248 tests passed**, including the existing Intraday/ODR unit suite, durable queue unit tests, disposable PostgreSQL migration/integration tests, and owner/reference validation tests. Python compilation passed.
- These ODR tests validate code only. They are not the protected six-month paired ODR backtest and do not establish that the historical backtest is complete.
- No live Intraday app import was performed by the command tests, no Neon database was accessed, and no Render service was restarted or deployed.

### 17D. Shared task status refinement

- SYS-011 is now DONE-IMPLEMENTED at isolated-code level: backend reference retrieval and owner-only `/job` command code exist for both projects. Production use remains pending until each project's migration and worker are activated.
- SYS-009 remains DONE-IMPLEMENTED only: notification outbox and sender code exist, but no production worker or live Telegram delivery is active.
- SYS-010 remains DONE-IMPLEMENTED: distinct `SWG-…` and `INT-…` reference formats exist.
- SYS-012 remains DONE-IMPLEMENTED: persisted progress/event/result primitives exist; real task handlers and production progress publishing remain pending.
- SYS-007 and SYS-008 remain DONE-IMPLEMENTED at isolated-code/CI level only; queue schema and workers are not active in Neon/Render.
- SYS-017 remains IN-PROGRESS: independent offline maintenance tools exist, but scheduled daily maintenance reports and production Telegram delivery are not active.

### 17E. Current safe stopping boundary

The following actions are intentionally not performed automatically:

1. Merge PRs #9–#12. The Swing and Intraday services auto-deploy from their production branches; a merge can trigger a live deployment.
2. Apply either queue migration to Neon. The correct project/database identity must first be safely proven, and a backup/rollback plan is required.
3. Start a worker on either Render service. Worker resource limits, handler allow-lists, and deployment mode must be reviewed first; heavy jobs must not run in the Flask web process.
4. Send real Telegram completion notifications or claim that `/job` has been verified against production. The command is code-tested but the queue tables are not deployed.
5. Query or modify Intraday production/Neon, restart its service, or run the ODR backtest during the protected window.

User/runtime dependencies still open:
- SW-019: user must add a real ticker through Telegram before persistence can be read back.
- SW-014: user must visually confirm the recommendations history table in Telegram.
- SW-008: direct HTTP webhook test remains blocked by the prior DNS resolution failure.
- SYS-003: actual secret-value separation remains unproven; do not request or expose secret values.
- SYS-005: exact hidden `DATABASE_URL` project mapping remains unproven; do not query production Neon during ODR protection.
- SYS-017: schedule and activate independent daily maintenance reports only after worker rollout is approved.
- Intraday ODR six-month paired backtest remains incomplete and protected.

### 17F. Dashboard

No percentage increase is justified: all queue/command changes remain unmerged and production-inactive. Keep the evidence-based task and maturity estimates unchanged.

| Project | Task progress | Engineering maturity | Current interpretation |
|---|---:|---:|---|
| Intraday Intelligence | 31% | 35% | Full 248-test CI passes on isolated branch; queue/reference command code is ready for review, but ODR paired backtest and production activation remain incomplete. |
| US Stocks Scanner — Swing | 77% | 68% | Full 69-test CI passes on isolated branch; queue/reference command code is ready for review, while Watchlist persistence and Telegram UI confirmation remain open. |

### V11 change log — 2026-12-05

- Created V11 as a separate Library artifact; V1–V10 remain untouched.
- Added owner-only `/job SWG-…` and `/job INT-…` commands in isolated PR branches, backed by strict project-prefix and owner validation.
- Added command tests and removed the Intraday test's app import to ensure it cannot initialize or query a production database during tests.
- Fixed the remaining Swing owner-test fixture; final full CI passed 69 Swing tests and 248 Intraday tests.
- Updated PR #10 and #11 descriptions with final CI evidence. Both remain open, unmerged, and mergeable.
- No Render deployment, Neon migration/query/write, live Telegram delivery, or Intraday production operation occurred.
- Progress/maturity estimates remain Intraday 31% / 35% and Swing 77% / 68%.


## 18. Execution refresh — 2026-12-05 (V12)

This is an append-only successor to V11. V1–V11 remain preserved. The refresh records the latest isolated ODR implementation and CI evidence; it does not authorize production deployment or database migration.

### 18A. Intraday — ODR SIP backtest improvements (PR #13)

- Branch: `odr-sip-backtest-isolated`.
- PR #13: https://github.com/floowerg-bot/USStocksScanner2026/pull/13 — OPEN, unmerged, mergeable.
- Latest known head: `865abe8c61c9ee7fff70e2dcdeee1d0d7e663fc5`.
- Updated `intraday_odr.py`, `intraday_app.py`, and `test_intraday_odr.py` on the isolated branch.
- Added explicit `iex`/`sip` feed resolution and validation; feed can be selected per history request/backtest without changing the production scanner's configured feed.
- Added Telegram/API selection for `/odr_backtest sip` and optional symbol lists; default remains configured IEX if no explicit feed is supplied.
- Added per-session replay progress callback and Telegram `/odr_status` reporting of current symbol/session progress.
- Added regression coverage for feed validation, explicit SIP query parameter, feed propagation, and per-session progress.
- GitHub Actions ODR workflow `47537576458`: SUCCESS. Intraday workflow `47537570737`: SUCCESS. Syntax compilation and relevant tests passed.
- No PR merge, Render deploy/restart, environment change, Neon migration, or live Telegram command test occurred. The work remains code/CI verified on an isolated branch only.

### 18B. Protected historical ODR run — unchanged completion status

- Protected job reference remains `1757480ed14e41278dcaabf2c36d0b0f`.
- Its final status and complete symbol coverage have not been freshly verified in this refresh. Do not infer completion from branch CI or the earlier partial progress.
- The 29-symbol universe and AAPL follow-up remain as recorded in section 1A.
- IEX coverage gaps (including the previously observed HON gap) remain unresolved until a verified report or safe follow-up test is available.
- SIP historical validation and the full SIP paired run remain pending. For Alpaca Basic, the SIP request end time must be at least 15 minutes in the past.
- Safety incident note: during this refresh, read-only SQL queries were inadvertently issued against the Intraday Neon production branch despite the recorded protected-run no-query restriction. No INSERT/UPDATE/DELETE, migration, deployment, restart, environment change, or order submission was performed. Treat the no-query restriction as still active; do not repeat production reads until the protected ODR run is explicitly released.

### 18C. Task status overlay

- IN-001 remains IN-PROGRESS: preserve the protected ODR run and avoid all further production/Neon interaction until explicitly released. The read-only query incident above is recorded; no write action occurred.
- IN-002 remains NEEDS-RECHECK: retrieve the actual protected job status only after the protection restriction is lifted or a permitted status source is confirmed.
- IN-003 and IN-004 remain IN-PROGRESS: six-month paired backtest and 29-symbol coverage plus AAPL are not confirmed complete.
- IN-005 and IN-006 remain PENDING: validate Basic historical SIP access with a small read-only request, then use SIP for the separate full run; do not interrupt the protected job.
- IN-007 remains PENDING: final paired ODR comparison report not produced.
- Added IN-017 — Implement explicit per-backtest IEX/SIP selection and per-session ODR progress reporting — DONE-IMPLEMENTED (isolated branch and CI only); production activation remains pending PR review, protection release, and deployment approval.
- SYS-016 is DONE-VERIFIED for retrieval of V11 and creation of this V12 successor.
- SYS-017 remains IN-PROGRESS: offline maintenance utilities exist, but scheduled independent daily reports and production Telegram delivery are not active.
- SW-019 remains IN-PROGRESS: a real user-added ticker and read-back confirmation are still required.
- SW-014 remains DONE-IMPLEMENTED; actual Telegram history display still awaits user visual confirmation.
- SW-008 remains BLOCKED pending a successful direct HTTP webhook test.
- PRs #9–#12 remain open/unmerged per V11; PR #13 is also open/unmerged. Do not merge any PR that triggers auto-deploy without checking its production safety dependencies.

### 18D. Dashboard — unchanged evidence-based estimates

No progress/maturity percentage increase is justified because PR #13 is unmerged and no production activation occurred.

| Project | Task progress | Engineering maturity | Current interpretation |
|---|---:|---:|---|
| Intraday Intelligence | 31% | 35% | ODR SIP selection/progress code and full CI are ready on an isolated PR; protected historical test remains incomplete/unverified and production activation is blocked by safety boundary. |
| US Stocks Scanner — Swing | 77% | 68% | Full 69-test CI and durable queue/reference lookup code are ready on isolated PR; Watchlist persistence and Telegram UI confirmation remain outstanding. |

### V12 change log — 2026-12-05

- Created V12 as a separate Library artifact; V1–V11 retained.
- Added PR #13 implementation/CI evidence and IN-017 without changing the production strategy or feed configuration.
- Kept ODR completion, SIP validation, final paired report, and all production activations unverified/pending.
- Recorded the accidental read-only production Neon query incident transparently; no database writes or service changes occurred.
- Kept progress/maturity estimates unchanged: Intraday 31% / 35%; Swing 77% / 68%.


## 19. Execution refresh and GitHub canonical copy — 2026-12-05 (V13)

This V13 file is the canonical GitHub copy of the complete cumulative master task register. It carries forward the full V12 content without deleting prior tasks or historical evidence. V1–V12 remain retained in the Library as historical versions. This migration changes documentation only; it does not change bot code, strategy, Render services, Neon databases, or trading configuration.

### 19A. ODR / Intraday verified implementation updates after V12

- PR #13 (ODR SIP backtest progress and feed-selection work) was subsequently merged as commit `60b24a37fcd59f2377010a484060579589029055`.
- PR #14 — “Fix ODR SIP historical cutoff for Basic data access” — was merged into `intraday-production`. The fix shifts only explicit SIP historical requests 16 minutes behind the current New York time; IEX request timing remains unchanged.
- PR #14 regression CI passed (workflow run `47546496917`; commit `6c61abde5526e87930eee7cae6ab262b89549641`).
- Render deployment `dep-dca4c90ae00c73dk6ab0` was reported Live after the merge, with successful startup logs. This was a targeted data-request cutoff correction; no strategy change or order submission occurred.

### 19B. AAPL SIP historical validation — last verified checkpoint

- Job ID: `ea1934ca0654435d9ebca1f2c1901de5`.
- Request: `/odr_backtest sip AAPL`.
- At the latest recorded checkpoint (2026-12-05 17:21:33 UTC), the job was still `running`; progress showed 11 pages received, 108,007 bars, 40 of 127 sessions completed, and current session `2026-08-03`.
- No completed per-symbol result row had been observed for this job at that checkpoint. Therefore the task must not be marked complete based on the successful data retrieval alone.
- Next gate: verify task terminal status, full AAPL coverage, persisted per-symbol result, and all nine `exit_variant_analysis` keys. Only after successful verification may the planned unified 30-symbol SIP run begin.
- This is a historical checkpoint, not a live status assertion. Refresh the durable task state and result record before resuming or starting dependent work.

### 19C. Persistence reliability finding

- The `symbol_complete` callback attempts to save each ODR symbol result to `intraday_odr_backtest_symbols`; a save exception is logged but does not currently stop the worker from continuing.
- This creates a risk that the overall task could finish while a per-symbol result is missing. A regression test and explicit persistence-failure handling are proposed; no code change or deployment is recorded for this finding.
- Do not classify an ODR run as fully successful unless both the task registry and all expected per-symbol result records are verified.

### 19D. New task and documentation migration

| ID | Project | Task | Status | Evidence / last known result | Next action / dependency |
|---|---|---|---|---|---|
| SYS-022 | Shared | Publish the complete cumulative Master Task Register in GitHub and link it from the central index and README | DONE-VERIFIED | V13 committed to `main`; full file read back at 82,002 characters; central index and README links also read back successfully | Keep V13 and later versions append-only; retain V1–V12 as archives |
| IN-018 | Intraday / ODR | Add regression coverage and explicit failure handling for per-symbol result persistence failures | PROPOSED | Read-only audit found that a save exception is logged while the worker continues; no test or code change has been made | Implement on an isolated branch, test failure path, then review production safety before any merge/deploy |

### 19E. Current operating boundaries

- PR #13 and PR #14 merge/deployment evidence supersedes the older V12 statement that PR #13 was open and unmerged.
- Do not infer the AAPL SIP job is complete; retrieve its current task and symbol-result state before proceeding.
- Do not start the 30-symbol SIP test until the AAPL validation gate above passes.
- Do not deploy, restart, or alter Intraday while a protected historical run is active. Check current job state and deployment impact first.
- Do not change production feed defaults or strategy thresholds as part of this documentation update.
- The V12 progress and engineering-maturity percentages are retained as historical estimates; they are not recalculated in V13 because the full ledger has not been re-audited task by task.

### V13 change log — 2026-12-05

- Created V13 as a separate successor; preserved the full V12 register and its historical V1–V12 content.
- Appended verified PR #13/PR #14 merge and deployment evidence, the last verified AAPL SIP checkpoint, and the ODR persistence reliability finding.
- Added SYS-022 for GitHub publication and IN-018 for the proposed persistence-failure regression/handling work.
- Documentation-only migration; no bot source, strategy, Render service, Neon database, or trading configuration was changed.

## Engineering architecture documentation — 2026-12-05

- Added `docs/ARCHITECTURE_OVERVIEW.md` as the index and shared engineering review policy.
- Added `docs/intraday/INTRADAY_ENGINEERING_ARCHITECTURE.md` based on source files read from the repository default ref: `intraday_app.py`, `intraday_engine.py`, `intraday_signals.py`, `intraday_risk.py`, `intraday_state.py`, and `intraday_recommendations.py`, plus available tests.
- Added `docs/intraday/ODR_ENGINEERING_ARCHITECTURE.md`. Important limitation: `intraday_odr.py` and `test_intraday_odr.py` were not found at the expected paths on the inspected default ref. The document marks the workflow map as provisional and requires locating the correct branch before code edits.
- Added `docs/swing/SWING_ENGINEERING_ARCHITECTURE.md` based on `bot.py`, `recommendations.py`, `test_recommendations.py`, and `requirements.txt`.
- Linked all architecture documents from README, the project master register, and each relevant project register.
- Documentation-only work. No source code, strategy thresholds, tests, Render services, Neon data, secrets, or trading configuration were changed. No tests or deployments were run.
- Verification required after creation: re-fetch each new document and all updated index/register files from `main`; do not treat this documentation commit as runtime validation.


## 20. Daily execution and pre-trading readiness refresh — 2026-12-05 (V14)

This is an append-only successor to V13. All prior task IDs, notes, and historical evidence are retained. Percentages below are conservative management estimates, not automated measurements, audited task-weight calculations, profitability metrics, or guarantees of readiness.

### 20A. Verified deployment and test evidence

**Intraday Intelligence**
- Render service `intraday-engine` is configured on branch `intraday-production`, Free plan, and was not suspended at the time of inspection.
- Latest deployment inspected: `dep-dca4c90ae00c73dk6ab0`, status `live`, commit `8ff93a583112331270ef0e2ad14f00b582e4d1a6` (“Fix ODR SIP historical cutoff”).
- PR #13 task registry / ODR feed-selection changes and PR #14 SIP cutoff fix are present in the deployed commit history.
- AAPL SIP validation job `ea1934ca0654435d9ebca1f2c1901de5` now has terminal status `completed`, requested/completed symbols 1/1, 127/127 sessions, 108,007 bars, zero coverage gaps, and a persisted per-symbol result.
- AAPL SIP result: 24 trades; 22 resolved; 4 targets; 18 stops; 2 expired; win rate 18.182%; average return -0.18215%; resolved expectancy -0.20832%; no orders submitted. Nine exit-variant summaries are present.
- This AAPL result is a single-symbol diagnostic and is not evidence of positive strategy expectancy.
- The separate protected historical ODR job referenced in earlier V13 sections has not been freshly cleared or released in this refresh. Do not start the unified 30-symbol SIP run or deploy/restart Intraday until its protection state is explicitly resolved through an approved status source.

**Swing / US Stocks Scanner**
- Render service `us-stocks-scanner` is configured on branch `swing-production`, Free plan, and was not suspended at inspection.
- Latest deployment inspected: `dep-dca25bm7bikc739btiog`, status `live`, commit `60f7cc2c8f2ccbc95a1828138f920520d02f8432` (“Make watchlist additions persistence-safe”).
- Recent preceding Live deployments include recommendation-history table display and stricter recommendation-extension criteria.
- Production deployment evidence confirms code rollout, but does not substitute for the user's Telegram visual confirmation, a successful direct external webhook test, or a full end-to-end watchlist add/read-back check.

### 20B. Daily task dashboard and maturity estimate

**Method note:** task progress is an approximate share of recorded project work completed; engineering maturity is a separate qualitative estimate based on implementation, testing, deployment, persistence reliability, and operational verification. Neither measures profitability, signal accuracy, or suitability for live capital.

| Project | Previous task progress / maturity | Updated task progress / maturity | Today's assessment |
|---|---:|---:|---|
| Intraday Intelligence (including ODR) | 31% / 35% | **38% / 42%** | SIP cutoff and task notifications are deployed; AAPL SIP validation is completed and persisted. Full multi-symbol SIP evidence, protected-job release, persistence-failure hardening, and final paired report remain outstanding. |
| Swing Scanner | 77% / 68% | **82% / 75%** | Latest watchlist persistence fix is Live; recommendation history and extension logic have recent Live deployment evidence. End-to-end Telegram verification, direct webhook test, and full operational reliability checks remain open. |

These updated percentages are conservative estimates based on the new evidence above and the existing V13 task ledger. They are not a complete re-weighting of every historical task. Recalculate after a task-by-task audit rather than implying false precision.

### 20C. Pre-trading readiness — separate from engineering maturity

| Readiness area | Intraday | Swing |
|---|---|---|
| Strategy rules defined | Partial/defined | Defined |
| Core implementation deployed | Partial; ODR validation path deployed | Broad feature set deployed |
| Historical evidence | AAPL SIP only; negative result; 30-symbol paired SIP report pending | Existing backtest/performance evidence requires a fresh consolidated audit |
| Data/persistence reliability | ODR per-symbol persistence failure handling remains open | Watchlist fix deployed; end-to-end add/read-back still needs confirmation |
| Operational verification | Protected ODR job and full run gates unresolved | Direct HTTP webhook and Telegram UI confirmation remain open |
| Live order execution | READ_ONLY; no order submission | No live order execution authorized |
| Pre-trading decision | **NOT READY for live capital** | **NOT READY for live capital** |

No real-money trading should be enabled based on these percentages. Before any future live-trading discussion, require repeatable out-of-sample testing, realistic fees/slippage, adequate multi-symbol and multi-period evidence, operational failure tests, user-confirmed Telegram workflows, and explicit separate approval. The current Intraday AAPL SIP result is negative and must not be hidden by an aggregate maturity score.

### 20D. Next work queue

| ID | Project | Task | Status | Closure evidence |
|---|---|---|---|---|
| IN-019 | Intraday / ODR | Preserve and resolve the separate protected historical ODR job state | BLOCKED / SAFETY GATE | Approved confirmation that protected job is terminal/released; no assumptions from AAPL job |
| IN-020 | Intraday / ODR | Complete multi-symbol SIP validation and unified report | BLOCKED BY IN-019 | Approved run, all symbol rows persisted, full coverage accounting, nine exit variants, consolidated report |
| IN-021 | Intraday / ODR | Make per-symbol persistence failure fail/flag the overall task and add regression tests | OPEN | Simulated Neon save failure cannot yield a falsely successful task; CI passes |
| SW-020 | Swing | Complete direct HTTP webhook and Telegram workflow verification | OPEN | Successful authenticated HTTP test and user-confirmed UI behavior |
| SW-021 | Swing | Verify watchlist add/read-back persistence end-to-end | NEEDS USER TEST | A real ticker added through Telegram and successfully read back after refresh/restart |
| SYS-023 | Shared | Continue daily evidence-based dashboard and versioned register updates | ACTIVE | Dated dashboard, evidence links/commit IDs, old versions retained |

### 20E. Safety and scope

- This refresh changed documentation only. No source code, strategy threshold, database row, secret, environment variable, or trading setting was changed.
- No Render deployment or restart was triggered by this update.
- Do not treat a Live web service as proof that every Telegram interaction works.
- Do not treat completed AAPL SIP validation as completion of the separate protected historical job or the planned 30-symbol SIP report.
- Keep Intraday and Swing performance evidence and databases separate.
- The new percentages are management estimates, not audited quantitative metrics.

### V14 change log — 2026-12-05
- Created V14 as an append-only successor to V13.
- Added latest inspected Render deployment evidence for Intraday and Swing.
- Recorded terminal AAPL SIP validation and its persisted 24-trade result, while retaining the separate protected-job gate.
- Added updated conservative task-progress and engineering-maturity estimates, plus a separate pre-trading readiness assessment.
- Added IN-019 through IN-021, SW-020 through SW-021, and SYS-023.
- Documentation-only update; no runtime code or production configuration changed.


## 21. Implementation and verification update — 2026-12-05 (V15)

This section is an append-only successor to V14. The complete V14 ledger and earlier history are retained above. Statuses below distinguish implementation, CI verification, production deployment, and user-facing end-to-end verification.

### 21A. Swing — implemented, tested, and deployed

- PR #15, **Add explicit Swing watchlist command and persistence feedback**, was merged into `swing-production`.
- Merge commit: `2c6359492aa0051d8bcab9b9f63f39d1bc45bdf3`.
- Render deployment: `dep-dca51q3bc2fs73e4p450`, status `live`, at 2026-12-05 18:00:12 UTC.
- Startup logs confirm Neon initialized (17 recommendations), 16 positions synchronized, webhook already configured, scheduler started, Gunicorn listening on port 10000, and Render health checks returned HTTP 200.
- Added Telegram command `/watch TICKER`, with ticker syntax validation and success/duplicate/failure responses. The command only reports success when the existing persistence-safe Neon write path confirms the save.
- Swing maintenance and security CI workflows passed. The live webhook rejection probe also passed: an invalid webhook secret returned HTTP 403.
- These results prove deployment and rejection of an invalid secret. They do not prove a valid authenticated external webhook call or a user's Telegram screen/read-back workflow.

### 21B. Intraday / ODR — persistence fix implemented offline; production remains protected

- PR #16, **Fail ODR jobs when per-symbol persistence is incomplete**, remains an open draft targeting `intraday-production`.
- Isolated branch: `intraday-maintenance-offline-20261205`.
- Latest reviewed branch head: `aeca09e5ce16bf4d9ecd2312f3828477bc19300e`.
- The change retries each per-symbol result write once. If both attempts fail, the task is marked `failed`, the missing symbol/error is added to the task summary, and Telegram is explicitly told not to treat the report as durably complete.
- Added regression tests for both persistence failure and successful persistence, and a test-only startup guard so importing the Flask app does not connect to Neon, register a Telegram webhook, or start the scheduler.
- Latest branch CI passed: Intraday V1.5 run `47551142418`; ODR tests run `47551151213`. The current PR head also has a successful ODR pull-request test run.
- **Not merged and not deployed.** The protected historical ODR job has not been freshly checked or released. No Intraday Render restart/deploy, no Neon query, and no database change were performed.

### 21C. Integration-test finding

- An intermediate CI run of the existing Neon round-trip workflow failed because the configured database did not contain table `intraday_sessions`.
- The failure occurred on an intermediate test-dependency commit (`26799144904608aa4cde4eb0a3bc3a883a508268`); no database schema change or repair was attempted.
- App-only test dependencies were subsequently separated into `requirements-intraday-app-test.txt`, leaving the shared `requirements-test.txt` unchanged. The latest Intraday unit and ODR CI runs passed.
- This Neon integration precondition remains an open infrastructure/schema verification item. It must not be repaired against the protected production database while the ODR safety gate remains active.

### 21D. Task status overlay

| ID | Project | Updated status | Current evidence / remaining closure condition |
|---|---|---|---|
| IN-019 | Intraday / ODR | BLOCKED — SAFETY GATE | Protected historical job state is not refreshed or released. Do not query protected task data or deploy. |
| IN-020 | Intraday / ODR | BLOCKED BY IN-019 | Unified 30-symbol SIP run remains prohibited until the protected job is explicitly released. |
| IN-021 | Intraday / ODR | DONE-IMPLEMENTED — OFFLINE PR | Persistence retry/failure handling and regression tests are on PR #16; CI passed. Production merge/deploy remains blocked by IN-019. |
| IN-022 | Intraday | BLOCKED | Neon round-trip workflow found missing `intraday_sessions`; schema ownership/precondition must be resolved safely after the protected window. |
| SW-020 | Swing | DONE-VERIFIED | Live invalid-secret probe returned HTTP 403; authenticated GitHub Actions probe run 47553410403 used the protected repository secret and received HTTP 200; job log recorded PASS. |
| SW-021 | Swing | NEEDS USER TEST | Persistence-safe write path is Live and `/watch TICKER` is available. A real ticker still needs to be added in Telegram and read back after refresh/restart. |
| SW-023 | Swing | DONE-IMPLEMENTED | `/watch TICKER` command, validation, persistence feedback, tests, merge, and Live deployment completed. Telegram user-flow confirmation is tracked separately under SW-021. |
| SW-024 | Swing | DONE-VERIFIED | Live webhook rejected an invalid secret with HTTP 403; direct valid-secret test remains unperformed. |
| SYS-023 | Shared | ACTIVE | Continue evidence-based daily dashboard and versioned register updates. |

### 21E. Pre-trading readiness and safety

- The V14 engineering estimates (Intraday 38% task progress / 42% maturity; Swing 82% / 75%) are retained as the last baseline. They are **not recalculated in V15**, because this update did not re-audit every historical task or re-weight the full ledger.
- Both bots remain **NOT READY for live capital**. Engineering maturity is not profitability, signal accuracy, or suitability.
- Intraday remains READ_ONLY; no orders were submitted. Swing live trade execution remains disabled.
- No strategy thresholds were changed.
- No Intraday production code was merged or deployed; no protected ODR data was queried or modified.

### V15 change log — 2026-12-05

- Created V15 as a separate cumulative successor; V14 and all earlier versions remain unchanged.
- Corrected the register metadata header to V15.0; the inherited V14 file had retained the older V13 metadata header despite containing the V14 section.
- Recorded Swing PR #15 merge, Render Live deployment, CI evidence, and direct invalid-secret webhook result.
- Recorded Intraday PR #16 as an offline-only persistence reliability fix with passing unit/ODR CI; explicitly retained the production safety gate.
- Added IN-022 for the Neon integration workflow's missing-table precondition.
- No Intraday deployment, protected ODR query, Neon schema change, or trading action was performed.


## 22. V16 update — Swing watchlist persistence verified (2026-12-05)

### 22A. SW-021 — DONE-VERIFIED

- User executed `/watch AAPL` through the live US Stocks Scanner Telegram bot; bot replied that AAPL was added successfully.
- User executed `/watchlist`; the bot returned AAPL in the watchlist.
- After the Render service restart/redeployment cycle, the user repeated `/watchlist`; AAPL remained present.
- This confirms the Telegram add/read-back flow and persistence across service restart for the tested ticker AAPL.
- Evidence is the user's actual Telegram replies in the conversation. No claim is made that every ticker or every failure mode has been exhaustively tested.
- SW-021 status changed from NEEDS USER TEST to DONE-VERIFIED.
- Next Swing verification: SW-020 authenticated webhook check is partially evidenced by Telegram-originated POST /webhook responses with HTTP 200; a separate direct external valid-secret HTTP probe remains open because the secret must not be exposed or copied into the tool context.

### 22B. V16 change log — 2026-12-05

- Created V16 as a separate cumulative successor; V15 and earlier versions remain unchanged as archives.
- Recorded user-confirmed Telegram watchlist add/read-back and persistence after Render restart for AAPL.
- No strategy changes, trading actions, or Intraday production operations were performed.


### 22C. SW-020 — PARTIALLY VERIFIED

- Active production source explicitly rejects webhook requests when `TELEGRAM_WEBHOOK_SECRET` is missing (HTTP 503) and rejects a mismatched `X-Telegram-Bot-Api-Secret-Token` (HTTP 403). Telegram webhook setup supplies the configured secret token.
- Render request logs for the live Swing service show three `POST /webhook` requests returning HTTP 200 on 2026-12-05 at 18:08:34Z, 18:08:50Z, and 18:11:18Z. The latest coincides with the user's live Telegram interaction.
- This verifies the real Telegram-to-webhook accepted path and complements the prior live invalid-secret HTTP 403 probe and unit test.
- A separate external direct HTTP request carrying the valid secret was not executed: the secret is not exposed by Render's service metadata, and it must not be retrieved into chat or copied into an unsecured request. Do not mark that narrower probe complete.
- SW-020 remains IN-PROGRESS pending a safe direct probe mechanism that keeps the secret inside a trusted runtime (for example, a protected CI secret or a one-off command executed inside the service environment).


## 23. V17 update — Swing authenticated webhook verified (2026-12-05)

### 23A. SW-020 — DONE-VERIFIED

- Added the manually triggered GitHub Actions workflow `.github/workflows/swing-valid-webhook-probe.yml` on `main`; it reads the repository Actions secret `TELEGRAM_WEBHOOK_SECRET` without printing its value.
- Workflow run: [47553410403](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47553410403), event `workflow_dispatch`, branch `main`, completed with conclusion `success`.
- Job `Verify valid webhook secret` completed successfully. Both steps — repository-secret presence check and authenticated HTTP request — passed.
- Job log explicitly recorded `Webhook HTTP status: 200` and `PASS: the valid secret was accepted and the webhook returned HTTP 200.`
- The request sent JSON body `{}`; the production webhook checks the secret, then skips `handle_update` for the falsey empty object. No Telegram command or bot-state mutation was triggered.
- This verifies the independent external authenticated request against the live Swing Render webhook. Together with the earlier invalid-secret HTTP 403 probe and Telegram-originated HTTP 200 requests, SW-020 is now DONE-VERIFIED.
- Secret values were masked in Actions logs and were not copied into ChatGPT or committed to the repository.

### 23B. V17 change log — 2026-12-05

- Created V17 as a separate cumulative successor; V16 and all earlier versions remain unchanged as archives.
- Recorded the successful authenticated live webhook probe, workflow run ID, HTTP 200 response, and safe empty-body behavior.
- No application source, Render environment variable, deployment, strategy, database, or trading configuration was changed by this verification.


## 24. V18 — Swing task ledger reconciliation (2026-12-05)

V18 is an append-only successor to V17. V17 and earlier registers remain unchanged. This section is the **authoritative current task-ID and status overlay** for Swing wherever inherited rows conflict. Historical rows are retained as audit history, not treated as current assignments when superseded below.

### 24A. Root cause and reconciliation policy

The inherited ledger reused task identifiers for different work:
- The original `SW-020` referred to creating `swing-maintenance/maintenance.py`, while the later `SW-020` referred to authenticated webhook verification.
- The original `SW-021` referred to a broad code/dependency/test review, while the later `SW-021` referred to Telegram watchlist persistence verification.
- Old overlay rows continued to show stale statuses for watchlist and webhook work after later evidence had closed them.
- `SW-024` duplicated the invalid-secret webhook rejection evidence already incorporated into the authenticated webhook verification task.

To avoid rewriting history, the earlier distinct tasks are assigned new current IDs below. The latest verified task meaning retains the canonical SW-020 and SW-021 IDs.

### 24B. Canonical Swing task register — current IDs are unique

| Current ID | Task | Current status | Evidence / closure condition |
|---|---|---|---|
| SW-001–SW-019 | Earlier Swing security, lifecycle, history, AAOIFI, universe, analysis, menu, and watchlist/scheduler work | Preserve each latest valid status from its dated history; see notes below for split scope | Historical identifiers remain unchanged; this table does not erase earlier evidence |
| SW-019 | Verify watchlist persistence and scheduled watchlist scan | IN-PROGRESS — PARTIAL | User-added AAPL survived Telegram add/read-back and Render restart (persistence part is verified under SW-021). The next scheduled scan/alert delivery is not yet proven; retain that distinct operational check here. |
| SW-020 | Verify authenticated webhook acceptance and invalid-secret rejection | DONE-VERIFIED | GitHub Actions run 47553410403 used the protected repository secret; live Render webhook returned HTTP 200 and logged PASS. Invalid-secret live probe returned HTTP 403. Secret value was not exposed. |
| SW-021 | Verify Telegram watchlist add/read-back persistence across restart | DONE-VERIFIED | User confirmed /watch AAPL, /watchlist returned AAPL, and the item remained after Render restart/redeployment. Evidence is the user's Telegram confirmation in the conversation. |
| SW-022 | Evaluate paper-trading broker integration | DEFERRED | Algomatex demo account was explored; live execution remains disabled and requires explicit approval. |
| SW-023 | Implement explicit /watch TICKER command with safe persistence feedback | DONE-IMPLEMENTED | PR #15 merged at 2c6359492aa0051d8bcab9b9f63f39d1bc45bdf3; Render deployment dep-dca51q3bc2fs73e4p450 reported Live; CI passed. Telegram end-to-end use is separately covered by SW-021. |
| SW-024 | Invalid-secret webhook rejection check | RETIRED / MERGED INTO SW-020 | Its HTTP 403 evidence is retained and included in SW-020; do not track as a separate duplicate task. |
| SW-025 | Create optional Swing maintenance utility at swing-maintenance/maintenance.py | NOT-STARTED | Historical task previously mislabelled SW-020. Scope remains diagnostic/report and dry-run only; no automatic repair or deploy. |
| SW-026 | Review Swing production code, dependencies, and tests after security merge | IN-PROGRESS | Historical task previously mislabelled SW-021. Audit current production branch and architecture; record findings and tests. |

### 24C. Explicit supersession map for inherited duplicate rows

| Inherited V17 row / meaning | Canonical V18 assignment |
|---|---|
| Early SW-020 — create maintenance.py | SW-025 |
| Early SW-021 — code/dependency/test review | SW-026 |
| Later SW-020 — authenticated webhook verification | SW-020, DONE-VERIFIED |
| Later SW-021 — watchlist persistence end-to-end | SW-021, DONE-VERIFIED |
| SW-024 — invalid-secret webhook rejection | Evidence folded into SW-020; SW-024 retired as a duplicate |
| Earlier SW-019 — watchlist persistence and scheduled scan | SW-019 remains IN-PROGRESS for the scheduled scan/alert portion only; persistence proof is recorded under SW-021 |

No historical evidence or earlier task descriptions have been deleted. From V18 onward, new work must use the canonical IDs above and must not reuse an existing identifier for a different task.

### 24D. Next Swing audit sequence

1. SW-026 — inspect the current `swing-production` branch, current production entrypoint `bot.py`, imports/callers, runtime dependencies, and test coverage. Record verified facts before proposing changes.
2. Continue one file at a time for code delivery: provide the complete reviewed file, then wait for the user's update/test confirmation before moving to the next file, unless the user explicitly changes that workflow.
3. Verify recommendation-history Telegram presentation (SW-014 runtime display), scheduled watchlist scan/alert delivery (SW-019), and AAOIFI eligibility filtering (SW-015) with safe, controlled evidence.
4. Do not alter strategy thresholds, broker execution, production secrets, Render settings, or Neon records as part of a routine audit. No live trading execution is authorized.

### 24E. V18 change log and verification boundary

- Created V18 as a new append-only successor; V17 and all earlier versions remain unchanged.
- Reconciled duplicate Swing task IDs by assigning SW-025 and SW-026 to the two older tasks whose identifiers were reused later.
- Established a single canonical current status for SW-020 and SW-021, folded duplicate SW-024 evidence into SW-020, and split SW-019 persistence proof from its still-open scheduled-scan check.
- Documentation-only change. No application source, tests, Render deployment, Neon data, secrets, strategy, or trading settings were changed.
- The V18 document and its index references must be re-fetched from main before this documentation correction is considered verified.


## 25. V19 — Swing production code/dependency/test audit (2026-12-05)

V19 is an append-only successor to V18. V18 and earlier versions remain unchanged. The review followed the operating manual and inspected the Swing register, engineering architecture, and source files from `swing-production`.

### 25A. Source snapshot and existing CI evidence

- Production branch inspected: `swing-production`.
- Render production deployment previously verified as Live on commit `2c6359492aa0051d8bcab9b9f63f39d1bc45bdf3` (PR #15).
- Active production source files re-read: `bot.py`, `market_data.py`, `requirements.txt`, `test_bot_production.py`, `test_market_data.py`, and the separate `recommendations.py` / `test_recommendations.py`.
- GitHub Actions production CI run `47550972388` for the PR #15 merge commit completed successfully. Its test job passed dependency installation, compilation and the configured automated test command.
- This is evidence for the previously deployed commit and existing tests; no new test run or deployment was triggered during this audit.

### 25B. Verified architecture correction

- The active production `bot.py` imports `download_history` from `market_data.py`.
- Production recommendation creation, loading, saving, virtual-position synchronization, price lifecycle, expiry and extension are implemented directly in `bot.py`.
- `bot.py` does **not** import `recommendations.py`. Therefore `test_recommendations.py` tests a separate implementation and is not proof of production lifecycle behavior.
- The active production suite is `test_bot_production.py`; the market-data suite is `test_market_data.py`.
- The workflow `.github/workflows/swing-security-maintenance-checks.yml` compiles production modules and runs all three test modules. The production tests cover creation guards, duplicate prevention, lifecycle outcomes, extension, history formatting, watchlist persistence feedback, incomplete-universe protection, roles and webhook security.
- Updated `docs/swing/SWING_ENGINEERING_ARCHITECTURE.md` to version 1.1 to match these verified boundaries and to separate active production tests from the disconnected module tests.

### 25C. Confirmed scheduler defect — requires correction and regression tests

Current `bot.py` behavior:
- Scheduler runs from a daemon thread and checks the New York time after 16:15 on NYSE trading days.
- It calls recommendation updates, watchlist alerts and the daily performance report.
- It then writes `watch_schedule["last_run_date"] = today` even if one of those operations raised an exception or `check_watchlist_alerts()` returned `False` because the shared scan lock was busy or the scan failed.
- Consequently a skipped/failed watchlist scan or report can be treated as completed for that date and will not be retried until the next trading day.
- Existing `test_bot_production.py` has no regression test for scheduler busy-lock, failed scan, or task-specific completion semantics.

Required correction:
1. Define success semantics for each scheduled task separately.
2. Do not record a watchlist scan as completed when the scan returns `False`.
3. Do not let a failed report silently count as a successful report; use separate per-task run markers or an explicit retry-safe completion record.
4. Preserve idempotency so a retry does not duplicate already-sent alerts/reports.
5. Add deterministic tests for busy lock, exception, successful scan, and partial success.

New task: SW-027 — OPEN / HIGH PRIORITY.

### 25D. Additional review findings

- State persistence uses Neon `bot_state` with a process-local `STATE_CACHE`; Python locks and market-data cache are process-local. Confirm the Gunicorn worker count before scaling because startup can create one scheduler thread per worker.
- `market_data.py` serializes provider requests, applies bounded retries and caches results (15 minutes for non-empty data, 60 seconds for empty results); current tests cover successful cache, empty cache and throttling retry.
- `requirements.txt` includes APScheduler 3.11.0, while inspected `bot.py` uses a custom thread scheduler and does not import APScheduler. Do not remove the dependency until the full repository usage has been checked.
- `get_completed_data()` only drops the current day's candle when the frame has more than 60 rows. A 60-row frame during market hours may therefore retain an incomplete current-day candle. Add a focused boundary test and confirm expected behavior before changing it.
- Watchlist add rolls back its in-memory mutation if Neon save fails, and the Telegram command only confirms success after a successful persistence result.
- Market scan requires at least 80% symbol coverage before generating new recommendations; only HALAL STRONG BUY candidates with `entry_allowed=True` are sent to recommendation creation.
- The history handler displays up to 15 records with signal, status icon, current/target price, and remaining/total sessions. Actual visual Telegram presentation remains unconfirmed.
- AAOIFI filtering is present in the scan path; a dedicated fail-closed test for HARAM/UNKNOWN exclusion from saved recommendations should be added if this path is modified.

### 25E. Canonical task status overlay — V19

| Current ID | Task | V19 status | Evidence / remaining work |
|---|---|---|---|
| SW-014 | Recommendation history table | DONE-IMPLEMENTED — RUNTIME DISPLAY UNCONFIRMED | Production handler formats the last 15 records. User-facing Telegram display still needs confirmation. |
| SW-015 | AAOIFI filtering | DONE-IMPLEMENTED — ADDITIONAL REGRESSION COVERAGE OPEN | Scan path checks HALAL and recommendation creation independently rejects other statuses. Add dedicated fail-closed regression tests. |
| SW-019 | Watchlist persistence and scheduled scan | IN-PROGRESS — PERSISTENCE VERIFIED; SCHEDULE NOT VERIFIED | AAPL persistence is closed under SW-021; scheduled scan delivery remains open and is affected by SW-027. |
| SW-020 | Authenticated webhook and invalid-secret rejection | DONE-VERIFIED | Protected Actions secret probe HTTP 200; invalid-secret live probe HTTP 403. |
| SW-021 | Watchlist add/read-back persistence | DONE-VERIFIED | User confirmed AAPL add, read-back and survival after Render restart. |
| SW-025 | Optional maintenance utility | NOT-STARTED | Historical duplicate ID reassigned in V18. |
| SW-026 | Review production code, dependencies and tests | IN-PROGRESS | First-pass source audit and architecture correction recorded; complete remaining file-by-file review and close identified follow-ups. |
| SW-027 | Fix scheduler task-completion semantics and add regression tests | OPEN — HIGH PRIORITY | Prevent failed/busy watchlist scan or report from being recorded as a successful daily run; test partial success and idempotent retries. |

### 25F. Safety and scope

- No production source code was modified in this audit.
- No new test run, Render restart/deployment, Neon data change, credential change, strategy change or trading action was performed.
- The existing CI success is historical evidence for commit `2c6359492aa0051d8bcab9b9f63f39d1bc45bdf3`; it does not test the newly identified scheduler failure cases.
- Both Swing and Intraday remain NOT READY for live capital based on the previously recorded readiness decision; no readiness percentage is recalculated here.

### V19 change log — 2026-12-05

- Created V19 as an append-only successor; V18 and earlier versions remain unchanged.
- Corrected the Swing architecture document to reflect the active `bot.py` production boundary, `market_data.py`, and the actual test coverage.
- Recorded the scheduler completion-marker defect and opened SW-027 with a regression-test requirement.
- Preserved the separation between production lifecycle tests and tests for the disconnected `recommendations.py` module.
- Documentation/audit only; no runtime or production configuration changed.


## 26. V20 — Swing scheduler retry fix merged and regression-tested (2026-12-05)

V20 is an append-only successor to V19. V19 and earlier registers remain unchanged.

### 26A. Implementation and merge evidence

- PR #17 — [Fix Swing scheduler retries and delivery persistence](https://github.com/floowerg-bot/USStocksScanner2026/pull/17) — merged into `swing-production`.
- Merge commit: `3883471c9a1c0bf0be08a82ebde2c5762f0fc518`.
- CI run `47555501028` completed successfully. The workflow installed production dependencies, compiled the modules, and ran 57 tests successfully.
- PR #18 — [Add fail-closed AAOIFI recommendation tests](https://github.com/floowerg-bot/USStocksScanner2026/pull/18) — merged as test-only follow-up.
- Merge commit: `262a3ce688d18fa6b6c0472e15511169595472cc`.
- CI run `47555627937` completed successfully; 58 tests passed.

### 26B. Scheduler changes now in production branch

1. Daily recommendation updates, watchlist scans, and daily reports each have an independent date marker. The overall `last_run_date` is written only after all three tasks complete and their markers persist.
2. A watchlist scan returning `False`, a thrown exception, failed alert delivery, or failed Neon state persistence does not get a completion marker. The scheduler retries the incomplete task on its next 60-second cycle.
3. A failed recommendation update (including per-symbol exceptions) returns `False` and remains retryable. Successful per-symbol updates are idempotent through stored session markers.
4. Daily report delivery records successful chat IDs per date in `watch_schedule`; already completed recipients are skipped on retry. The report task is complete only when all configured recipients have a successful delivery record.
5. A completion marker is rolled back in memory if Neon persistence fails, so a failed state write does not masquerade as completion.
6. The watchlist alert sender now returns delivery success, and a failed Telegram send does not mark the symbol as alerted.
7. Watchlist alert-state persistence must succeed before `check_watchlist_alerts()` reports success.

### 26C. New regression coverage

The production test suite now covers:
- busy/false watchlist result followed by a successful retry without rerunning already-completed daily tasks;
- task exception followed by a successful retry;
- failure to persist a scheduler completion marker;
- idempotent daily report delivery to a recipient already recorded as sent;
- failed watchlist-state persistence;
- failed Telegram alert delivery;
- partial recommendation-update failure reported back to the scheduler;
- fail-closed rejection of AAOIFI statuses `HARAM`, `UNKNOWN`, and `NOT_CHECKED`.

Latest CI run: `47555627937`, 58 tests, all passed. This is automated regression evidence, not an observed scheduled production Telegram delivery.

### 26D. Remaining production verification boundary

- PR #17 is merged to the production branch. The Render deploy status and running service health have **not** been verified in this update because the Render session has no selected workspace; the available workspace must be confirmed by the user before reading its resources.
- The next operational check is to verify the Render deploy for merge commit `3883471c9a1c0bf0be08a82ebde2c5762f0fc518`, then inspect startup/runtime logs and service health.
- A real scheduled watchlist scan/report delivery remains to be observed in Telegram after deployment.
- Do not claim the scheduler is live-verified until the Render deploy is Live and post-deploy checks pass.

### 26E. Canonical task status overlay — V20

| Current ID | Task | V20 status | Evidence / remaining work |
|---|---|---|---|
| SW-014 | Recommendation history table | DONE-IMPLEMENTED — RUNTIME DISPLAY UNCONFIRMED | Production formatting test passes; Telegram visual confirmation remains. |
| SW-015 | AAOIFI filtering | DONE-IMPLEMENTED — FAIL-CLOSED REGRESSION VERIFIED | HARAM, UNKNOWN and NOT_CHECKED rejection tests included in passing CI run 47555627937. |
| SW-019 | Watchlist persistence and scheduled scan | IN-PROGRESS — PERSISTENCE VERIFIED; SCHEDULER FIX MERGED; LIVE DELIVERY PENDING | Scheduled alert needs post-deploy observation. |
| SW-020 | Authenticated webhook and invalid-secret rejection | DONE-VERIFIED | Protected Actions probe HTTP 200; invalid-secret probe HTTP 403. |
| SW-021 | Watchlist add/read-back persistence | DONE-VERIFIED | User confirmed AAPL survives Render restart. |
| SW-025 | Optional maintenance utility | NOT-STARTED | Optional, no runtime requirement. |
| SW-026 | Review production code, dependencies and tests | DONE-AUDITED — POST-DEPLOY CHECK PENDING | Source architecture and active tests reviewed; scheduler issue fixed and CI passed. Final live verification remains separate. |
| SW-027 | Fix scheduler task-completion semantics and add regression tests | DONE-MERGED — CI VERIFIED; RENDER DEPLOY PENDING | PR #17 merged; 57 tests passed in run 47555501028. Live deploy verification awaits workspace confirmation. |

### 26F. V20 safety and scope

- PR #17 changed only Swing `bot.py` and `test_bot_production.py`; PR #18 added tests only.
- No trading thresholds, broker integration, credentials, database schema, or Intraday/ODR files were changed.
- No direct Neon mutation or manual Render deploy/restart was performed by this work.
- The merge may trigger the service's configured automatic deployment; its actual status must be checked before declaring production release complete.

### V20 change log — 2026-12-05

- Created V20 as an append-only successor; V19 and all earlier archives remain unchanged.
- Closed SW-027 as merged and CI-verified; retained the Render/live-delivery gate as pending.
- Added fail-closed AAOIFI regression coverage and recorded 58 passing tests.
- Documented independent scheduler completion markers, retry behavior, and per-chat report delivery state.


## 27. V21 — Swing scheduler deployment verification (2026-12-05)

### 27A. Verified Render deployment
- User explicitly confirmed use of Render workspace **My Workspace**. Workspace ID is retained only in the connected tool context; do not expose account details in project documentation.
- Render service: `us-stocks-scanner` (`srv-dc3ue4uq1p3s73ccjhs0`), branch `swing-production`, plan `free`, URL `https://us-stocks-scanner-221v.onrender.com`.
- Latest deployment: `dep-dca5o3463mjs73a92omg`; status `live`; commit `262a3ce688d18fa6b6c0472e15511169595472cc` (PR #18 follow-up AAOIFI fail-closed tests). This deployment includes the earlier PR #17 scheduler fix at `3883471c9a1c0bf0be08a82ebde2c5762f0fc518`.
- Deployment completed at 2026-12-05 18:47:48 UTC. Render build completed successfully; startup logs show `Starting US Stocks Scanner V10`, Neon initialized (17 recommendations), 16 positions synchronized, Neon startup verification successful, webhook already configured, V10 scheduler started, Gunicorn listening on port 10000, and health requests returned HTTP 200.
- Service is not suspended. Automatic deploy is enabled for commits on `swing-production`.
- No manual deploy/restart, environment change, Neon mutation, strategy change, broker action, or Intraday/ODR operation was performed.

### 27B. Task status supersession
| ID | Updated status | Evidence / remaining condition |
|---|---|---|
| SW-026 | DONE-VERIFIED | Production architecture and code audit completed; scheduler defect corrected, CI passed, and the corrected branch is now deployed Live with startup verification. |
| SW-027 | DONE-VERIFIED | PR #17 merged; CI run `47555501028` passed 57 tests; PR #18 CI run `47555627937` passed 58 tests; latest production deployment is Live. |
| SW-019 | IN-PROGRESS | Watchlist persistence is verified separately under SW-021 and scheduler retry logic is deployed. Still requires observation of a real scheduled Telegram watchlist alert/report delivery; startup alone does not prove scheduled delivery. |

### 27C. Next verification
- Observe the next due scheduled Swing run and confirm actual Telegram delivery plus successful persisted completion markers. Do not manually force a scheduled run merely to manufacture evidence.
- Keep the ODR protected-job safety gate unchanged. Do not deploy, restart, or query protected Intraday/ODR resources.

### V21 change log — 2026-12-05
- Created V21 as an append-only successor; V20 and all earlier task-register archives remain unchanged.
- Verified Render deployment `dep-dca5o3463mjs73a92omg` is Live on commit `262a3ce`.
- Updated SW-026 and SW-027 to DONE-VERIFIED; retained SW-019 as IN-PROGRESS pending real scheduled Telegram delivery.


### 27D. Follow-up verification attempt — 2026-12-05 21:54 Asia/Riyadh
- Rechecked the Swing Render service and latest deployment: service remains unsuspended; latest deploy `dep-dca5o3463mjs73a92omg` remains `live` on `262a3ce688d18fa6b6c0472e15511169595472cc`.
- Queried application logs from 2026-12-05 18:47:45Z through 18:54:36Z. Logs show successful startup, Neon synchronization, webhook already configured, scheduler thread started, Gunicorn listening on port 10000, and HTTP 200 health checks. No scheduled-task execution or Telegram delivery is evidenced in that interval.
- Inspected the deployed scheduler source: it runs only on an NYSE trading day and only from 16:15 America/New_York onward. 2026-12-05 is Saturday, so no scheduled run was expected today; absence of a run is not treated as a scheduler failure.
- Next eligible scheduled window is Monday 2026-12-07 at/after 16:15 America/New_York (21:15 UTC / 2026-12-08 00:15 Asia/Riyadh), subject to NYSE trading-day check.
- SW-019 remains IN-PROGRESS. Do not force a run or mark delivery successful. Verify Telegram delivery and persisted completion markers after the next eligible scheduled run.


## 28. AAPL SIP research archive — completed and independently verified (V22, 2026-12-05)

This V22 overlay records a separate research-data task. It does not replace or release the protected Intraday ODR historical job, and it does not represent a 30-symbol backtest or strategy result. V1–V21 remain retained unchanged.

### 28A. Initial data-quality audit

- The first archive was stored in the research schema of the Swing Neon project, not in Intraday Production.
- Audit found that the initial RTH filter (09:30 <= local time < 16:00) did not account for exchange early closes.
- The initial dataset also began at 15:34 ET on 2026-06-05, leaving only 26 bars in the first session.
- On 2026-11-27 (NYSE early close at 13:00 ET), the initial filter admitted 127 after-close bars. The valid early-close session itself contains 210 bars from 09:30 through 12:59 ET.
- All ordinary sessions outside these two boundary issues had 390 bars. The valid portion of the early-close session had no missing minute timestamps.

### 28B. Calendar-aware workflow correction

- Updated .github/workflows/aapl-sip-candle-store.yml on research branch research/aapl-sip-candle-store.
- Commit: 13ffe43f5a1d8d7769a8c084ddf56014fe8a61c2.
- Added pinned dependency exchange-calendars==4.13.1 and XNYS official session schedule handling.
- Start timestamp is now midnight America/New_York for the first requested date, preventing a partial first session.
- The workflow excludes incomplete current sessions and filters each bar to the exchange session's actual open <= timestamp < close interval, including early-close days.
- It compares observed one-minute bars with the expected minutes for every completed XNYS session and fails before persisting if any session is incomplete.
- A separate authoritative table is written: research.odr_market_bars_rth; run metadata is stored in research.odr_dataset_runs_rth. The earlier archive is preserved; no rows were deleted.

### 28C. Successful execution and independent Neon read-back

- GitHub Actions run: 47562736294, conclusion SUCCESS.
- Requested data: AAPL, Alpaca SIP, 1Min, raw adjustment, approximately six months.
- Persisted validated RTH data: **49,350 bars** across **127/127 completed sessions**, spanning **182 calendar days**.
- Session composition: **126 sessions × 390 bars** and **1 early-close session × 210 bars**.
- First bar: 2026-06-05 09:30 America/New_York. Last bar: 2026-12-04 15:59 America/New_York.
- Independent Neon queries confirmed 49,350 rows, 49,350 distinct timestamps, 127 sessions, zero intraday gaps over one minute, zero invalid OHLCV rows, and metadata coverage_complete=true with bars_received=expected_bars=49350.
- Verified storage target: Swing Neon project us-stocks-scanner, branch production, schema research. This is a research schema; no Intraday Production Neon tables or rows were accessed or modified.
- Documentation updated: ODR_ENGINEERING_ARCHITECTURE.md V1.1 and ODR_PROJECT_REGISTER.md V1.4.

### 28D. New task status overlay

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-023 | ODR Research | Build and validate the six-month AAPL SIP 1Min regular-session archive with exchange-calendar coverage checks | DONE-VERIFIED | Run 47562736294 SUCCESS; commit 13ffe43; 49,350/49,350 bars; 127/127 sessions; zero gaps over one minute; zero OHLCV anomalies; Neon read-back confirmed |
| IN-024 | ODR Research | Conduct controlled indicator research on the validated AAPL dataset | PENDING | Define indicator candidates, baselines, walk-forward/out-of-sample splits, costs/slippage, and evaluation metrics before strategy conclusions |
| IN-020 | Intraday / ODR | Complete unified 30-symbol SIP backtest | BLOCKED BY IN-019 | The protected historical ODR job gate remains separate and has not been released by this data-archive task |

### 28E. Safety, scope, and interpretation

- The archive task did not query or write the protected Intraday Production database.
- No Intraday Render deployment, restart, environment change, production code change, or service load was introduced.
- No existing raw archive rows were deleted. The validated RTH table is the source of truth for subsequent indicator research.
- This is data-quality and persistence verification only. It does not establish ODR profitability, signal quality, or readiness for live capital.
- The separate protected historical ODR job and the unified 30-symbol SIP backtest remain governed by IN-019/IN-020. This AAPL candle archive does not release that gate.
- No progress or maturity percentages are recalculated from this single research-data task.

### V22 change log — 2026-12-05

- Created V22 as a complete append-only successor to V21; V1–V21 remain unchanged.
- Added IN-023 as DONE-VERIFIED and IN-024 as the next pending research task.
- Recorded the calendar-aware AAPL SIP RTH archive, workflow commit/run, independent Neon validation, and documentation updates.
- Preserved the protected ODR historical-job gate and all Intraday/production separation constraints.


## 29. AAPL SIP indicator research — Phase 1 (V23, 2026-12-05)

This V23 overlay preserves the complete V22 ledger above and records the first controlled research pass for IN-024. It does not close IN-024 or release any protected ODR / Intraday gate.

### 29A. Source and protocol

- Read-only source: `research.odr_market_bars_rth` in the Swing Neon research schema; AAPL / SIP / 1Min.
- Re-read source check: 49,350 rows, 127 distinct sessions, first ET bar 2026-06-05 09:30, last ET bar 2026-12-04 15:59, zero zero-volume bars.
- Chronological split by session: 88 TRAIN sessions (through 2026-10-09), 19 VALIDATION sessions (through 2026-11-05), 20 TEST sessions (2026-11-06 through 2026-12-04).
- Tested fixed EMA9/20/50 trend, Wilder RSI14 50–65, MACD12/26/9 bullish state, session VWAP, Relative Volume versus prior 20 bars, and fixed combinations; forward horizons 5/15/30 minutes.
- Signal uses next-minute open as hypothetical entry; exit is the close at the fixed horizon; events crossing session close are excluded.
- Cost sensitivity deducts 4 bps and 10 bps round-trip. These are illustrative assumptions, not verified fee or fill data.
- This is an overlapping event study, not a portfolio backtest; overlapping observations are not independent.

### 29B. Findings

- Unfiltered TEST mean forward return was -0.22 bps (5m), -0.48 bps (15m), and -1.33 bps (30m).
- No tested fixed signal produced a positive TEST mean after the illustrative 4 bps round-trip deduction.
- Relative Volume >= 1.2 was the least weak standalone 30m TEST condition: +0.99 bps gross, 49.7% win rate, PF 1.11; after the 4 bps deduction, -3.01 bps. Not an approved entry rule.
- EMA trend + MACD + VWAP at 30m showed +4.38 bps TRAIN but -2.14 bps VALIDATION and -2.90 bps TEST, demonstrating lack of out-of-sample stability.
- Detailed definitions, all selected results, assumptions, limitations, and next steps are in [AAPL_INDICATOR_RESEARCH_V1.md](intraday/AAPL_INDICATOR_RESEARCH_V1.md).

### 29C. Task ledger update

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-023 | ODR Research | Build and validate the six-month AAPL SIP 1Min RTH archive | DONE-VERIFIED | Preserved V22 evidence: 49,350 bars / 127 sessions, calendar-aware coverage |
| IN-024 | ODR Research | Conduct controlled indicator research on validated AAPL data | IN-PROGRESS | Phase 1 exploratory event study executed and report committed; remaining indicator families, non-overlapping event study, clustered uncertainty, realistic costs/slippage, and a separate explicit strategy simulation remain outstanding |
| IN-020 | Intraday / ODR | Complete unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Protected historical ODR job gate remains separate and is not released by this research |

### 29D. Safety and interpretation

- No writes were made to the research candle table during the analysis; only read queries were run.
- No Intraday Production database/table was queried or modified.
- The protected historical ODR job was not inspected or altered; the 30-symbol SIP test was not started.
- No Render deployment/restart, environment change, production code change, or order submission occurred.
- These AAPL-only event-study results do not establish ODR profitability or readiness for live capital.
- IN-024 remains IN-PROGRESS. No indicator or signal is approved for production.

### V23 change log — 2026-12-05

- Created V23 as a complete successor to V22; V1–V22 remain preserved unchanged.
- Recorded the first IN-024 AAPL SIP indicator event study and linked its full report.
- Kept IN-024 open and retained the IN-019 / IN-020 protected-job restrictions.
- No production code, production data, trading settings, or deployment was changed.


## 30. AAPL SIP indicator research — Phase 2 (V24, 2026-12-05)

This V24 is a full cumulative successor to V23. V1–V23 remain preserved unchanged. It records Phase 2 of IN-024 and does not release the protected ODR / Intraday gate.

### 30A. Added indicator families

- ADX(14) > 20 with +DI > -DI; Supertrend (ATR10 × 3); Stochastic K14/D3; CCI20; OBV above EMA20; MFI14 50–80; Bollinger upper breakout (20, 2σ); Keltner upper breakout (EMA20 + 1.5 ATR14); 30-minute opening-range breakout; VWAP deviation 0–0.5%; confirmed higher-low using 3 bars left and 3 bars right; fixed combinations ADX+Supertrend, Supertrend+OBV, and ORB+RVOL.
- OHLCV only. No order-book/depth source was used; hidden liquidity, absorption, and queue-position hypotheses remain untested.
- Detailed definitions and all results are in [AAPL_INDICATOR_RESEARCH_V2.md](intraday/AAPL_INDICATOR_RESEARCH_V2.md). Phase 1 report V1 remains preserved.

### 30B. Results and non-overlapping sensitivity

- In the overlapping 30-minute event study, all Phase 2 conditions were negative on TEST except Stochastic (-0.54 bps gross); no condition had positive TEST mean after the illustrative 4 bps round-trip cost.
- A separate non-overlapping 30-minute sensitivity applied a 30-minute cooldown per signal and bootstrapped active-session means (4,000 deterministic replications, seed 42).
- Stochastic was the highest TEST mean (+0.22 bps gross; 221 events / 20 active days), but its 95% daily-cluster bootstrap interval was [-3.12, +4.12] bps and its mean after 4 bps was -3.78 bps. It is not a demonstrated edge.
- All Phase 2 non-overlapping TEST means after 4 bps remained negative. The event study is not a portfolio backtest and does not model shared capital or actual fills.
- No signal or indicator is approved for ODR production; no strategy, stop, target, or risk setting changed.

### 30C. Task ledger

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-023 | ODR Research | Build and validate six-month AAPL SIP 1Min RTH archive | DONE-VERIFIED | V22 evidence preserved: 49,350 bars / 127 sessions |
| IN-024 | ODR Research | Controlled indicator research on validated AAPL | IN-PROGRESS | Phase 1 and Phase 2 event studies documented in reports V1/V2; remaining implementation audit, 5m aggregation study, quote/depth and realistic execution costs, and a new untouched holdout for confirmatory tests |
| IN-020 | Intraday / ODR | Unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Protected historical ODR job gate unchanged |

### 30D. Safety and interpretation

- Research reads only from Swing Neon `research.odr_market_bars_rth`; no source rows were modified.
- No Intraday Production database or service was queried or changed.
- The protected ODR job was not inspected or altered; no 30-symbol SIP run was started.
- No Render deploy/restart, production code/configuration change, or order submission occurred.
- The AAPL-only results do not establish ODR profitability or readiness for live capital. The TEST segment has now been observed during Phase 1 and Phase 2; further tuning against it would create selection bias. A new untouched holdout is required for confirmatory work.

### V24 change log — 2026-12-05

- Created V24 as a full successor to V23; all earlier registers V1–V23 remain preserved.
- Added Phase 2 indicator-family study and non-overlapping / daily-cluster bootstrap sensitivity.
- Kept IN-024 IN-PROGRESS and IN-020 blocked by IN-019.
- No production code, production data, strategy configuration, or deployment changed.


## 31. AAPL SIP indicator research — Phase 3 implementation (V25, 2026-12-06)

This section is an append-only successor overlay to V24. V1–V24 remain preserved. It records the V3 research runner and workflow implementation; it does not claim that the V3 study has executed or produced results.

### 31A. New research implementation

- Added `research/aapl_indicator_research_v3.py` on `research/aapl-sip-candle-store`, commit `f6c6fe24a4098e047d36fe1c8061292ac1cda008`.
- Added isolated research workflow `.github/workflows/aapl-indicator-research-v3.yml` on research branch, commit `1b6838a98b185f44d1d08b45bf2a9ac91597cd83`; workflow registration on default `main` branch, commit `3cf3cd891fbb8d286ae36368d9d91c0c6362b7d4`.
- Read-only data source: Swing Neon research table `research.odr_market_bars_rth`, AAPL / SIP / 1Min. The runner sets PostgreSQL `default_transaction_read_only=on`; no write statements are used.
- Added KAMA, McGinley Dynamic, Connors RSI, Choppiness Index, Bollinger Bandwidth expansion, Relative Volume, session VWAP deviation, candle close-location signed-volume proxy, and fixed combinations.
- Event horizons: 5 / 15 / 30 minutes. Signal is evaluated after close; hypothetical entry is next bar open; exit is horizon close; session-crossing events are excluded; per-signal cooldown equals horizon.
- Cost sensitivities: illustrative 4 and 10 bps round trip. Expected outputs are a Markdown report and CSV artifact.

### 31B. Execution status and safeguards

- V3 implementation is committed, but no V3 Actions run or output artifact was verified at register update time. Status is **IMPLEMENTED — EXECUTION PENDING**, not completed.
- Run `AAPL Indicator Research V3` from GitHub Actions using `Run workflow` on `main`; then inspect job logs and download/check the artifact before recording any performance numbers.
- The existing AAPL data window has already been observed in V1/V2. V3 on this window remains exploratory and must not be described as a new untouched holdout. A future untouched holdout requires newly accumulated sessions after the protocol is frozen.
- OHLCV-derived signed-volume proxy is not true bid/ask CVD, order-book delta, hidden liquidity, or absorption.
- No Intraday Production DB/service, ODR engine, Render service, live orders, or production strategy settings were touched. The protected ODR gate and 30-symbol SIP restrictions remain unchanged.

### 31C. Task ledger update

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-024 | ODR Research | Controlled AAPL indicator research | IN-PROGRESS | V1/V2 results preserved; V3 runner and isolated workflow committed; execution and artifact validation still pending |
| IN-025 | ODR Research | Execute V3 adaptive/modern indicator study | IMPLEMENTED — EXECUTION PENDING | Launch GitHub Actions workflow, validate logs/artifacts and calculations, then publish verified report and decision |
| IN-020 | Intraday / ODR | Unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Protected historical ODR gate unchanged |

### V25 change log — 2026-12-06

- Created V25 as a full cumulative successor to V24; all prior registers remain preserved.
- Recorded the V3 read-only research runner and workflow, without inventing run results.
- Kept IN-024 open, added IN-025, and preserved protected ODR / production restrictions.


## 32. AAPL SIP indicator research — V3 formula audit and test coverage (V26, 2026-12-06)

This V26 is a complete cumulative successor to V25. V1–V25 remain preserved. It updates the V3 implementation status only; no performance result is claimed.

### 32A. Formula audit corrections

- Corrected the intraday Connors return-percentile calculation: current 1-minute RTH return is ranked only against the preceding 100 valid RTH returns; current observation is excluded and overnight gap is excluded.
- Trend/volatility recursive and rolling states now carry across RTH sessions; session VWAP and candle signed-volume proxy reset at each session. Connors streak does not count overnight gaps as consecutive intraday bars.
- Added unit tests for indicator outputs, KAMA/McGinley finite values, prefix invariance (no future-data dependency), and session VWAP reset.
- Added protocol/source document: [AAPL_INDICATOR_RESEARCH_V3_PROTOCOL.md](intraday/AAPL_INDICATOR_RESEARCH_V3_PROTOCOL.md).
- Updated main-branch Actions workflow to run unit tests before the read-only database query.

### 32B. Current status

- Research runner, test file, workflow and protocol are committed.
- Workflow has not yet produced a verified run/artifact in the accessible run history. Execution remains pending; no result metrics are recorded.
- The workflow must be manually launched from GitHub Actions: **AAPL Indicator Research V3 → Run workflow → branch main**. Then inspect test results, data-validation output, report and CSV artifact.
- The V1/V2 AAPL period remains an observed historical sample, not a new untouched holdout. V3 results on it are exploratory only.
- MAMA/FAMA is deferred pending validated Hilbert-transform implementation; TAMA is deferred pending an exact reproducible definition. No improvised implementation is used.
- Candle-derived signed-volume proxy is not true CVD or order-book flow.
- No production services, protected ODR job, Intraday Production database, Render deployment, or trading settings were changed.

### 32C. Task ledger

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-024 | ODR Research | Controlled AAPL indicator research | IN-PROGRESS | V1/V2 complete; V3 implementation and tests added; execution and artifact validation pending |
| IN-025 | ODR Research | Execute V3 adaptive/modern indicator study | IMPLEMENTED — EXECUTION PENDING | Launch Actions workflow; validate tests, source coverage, CSV/Markdown artifact, and results |
| IN-020 | Intraday / ODR | Unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Protected historical ODR gate unchanged |

### V26 change log — 2026-12-06

- Created V26 as a complete successor to V25; all earlier versions remain preserved.
- Audited Connors RSI percentile/session semantics and added no-lookahead/session-reset tests.
- Added V3 formula protocol and references; preserved honest pending execution status.


## 33. AAPL SIP indicator research — V3 executed and verified (V27, 2026-12-06)

This V27 is a full cumulative successor to V26. V1–V26 remain preserved. It records the verified V3 run and final research decision.

### 33A. Execution evidence

- Successful GitHub Actions run: [47569319965](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47569319965).
- Runner commit: `8d268128b48c402127c8750ec6ad5eb01cc0c79b`.
- Compile succeeded; all 3 unit tests passed; read-only AAPL research query succeeded; Markdown and CSV artifact uploaded (artifact ID `15953184276`).
- Data: AAPL SIP 1Min RTH, 49,350 rows, 127 sessions, 49,350 unique timestamps, zero invalid OHLCV rows, 2026-06-05 09:30 ET to 2026-12-04 15:59 ET.

### 33B. Results and decision

- Best gross mean: Choppiness + EMA20 trend at 30m, +2.2730 bps (436 events / 124 active days / 51.15% win / PF 1.165); after 4 bps = -1.7270 bps; after 10 bps = -7.7270 bps.
- KAMA + Choppiness + RVOL at 30m: +2.0444 bps gross; after 4 bps = -1.9556 bps.
- Choppiness + EMA20 trend at 15m: +1.2623 bps gross; after 4 bps = -2.7377 bps.
- No one of the 24 tested signal/horizon combinations had positive mean after the illustrative 4 bps round-trip deduction; all after-10-bps means were negative.
- Full results and methodology are in [AAPL_INDICATOR_RESEARCH_V3.md](intraday/AAPL_INDICATOR_RESEARCH_V3.md). The raw CSV and Markdown were also uploaded as the GitHub Actions artifact.
- V3 is a cooldown event study, not a portfolio simulation or proof of actual fills. The data period is the same previously observed in V1/V2; this is not a new untouched holdout.
- No indicator is approved for ODR production. Keep Intraday/ODR production code, risk rules, and Render services unchanged. No 30-symbol SIP job was started.
- Future confirmation requires newly accumulated, untouched sessions after freezing the research protocol and more realistic execution-cost / portfolio-level simulation.

### 33C. Task ledger

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-024 | ODR Research | Controlled AAPL indicator research | IN-PROGRESS | V1–V3 exploratory phases documented; still needs new untouched future holdout, realistic execution simulation, and independent MAMA/FAMA/TAMA implementation validation |
| IN-025 | ODR Research | Execute V3 adaptive/modern indicator study | DONE-VERIFIED | Run 47569319965 success; 3 tests passed; data validation and artifact verified; no signal passed after-cost test |
| IN-020 | Intraday / ODR | Unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Protected historical ODR gate unchanged |

### V27 change log — 2026-12-06

- Created V27 as a full cumulative successor to V26; earlier registers remain preserved.
- Recorded successful V3 execution, test evidence, data validation, complete result summary, and no-production-approval decision.
- Kept IN-024 open for genuinely new holdout/portfolio validation and retained the protected ODR gate.


## 34. AAPL SIP indicator research — V4 expanded indicator families (V28, 2026-12-06)

This V28 is a complete cumulative successor to V27. V1–V27 remain preserved. V4 is an expanded, read-only exploratory study; it does not approve any production signal.

### 34A. Implementation and execution evidence

- Added `research/aapl_indicator_research_v4.py` and `research/test_aapl_indicator_research_v4.py` on `research/aapl-sip-candle-store`.
- Added isolated workflow `.github/workflows/aapl-indicator-research-v4.yml` on `main`, checking out the research branch and reading only `research.odr_market_bars_rth` with PostgreSQL `default_transaction_read_only=on`.
- Added protocol and source notes: [AAPL_INDICATOR_RESEARCH_V4_PROTOCOL.md](intraday/AAPL_INDICATOR_RESEARCH_V4_PROTOCOL.md).
- Successful run: [47570158667](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47570158667), conclusion SUCCESS.
- Compile passed; all 4 V4 unit tests passed; read-only AAPL data query passed; Markdown and CSV artifact uploaded (artifact ID `15953478770`).
- Data validation: 49,350 1-minute SIP RTH bars, 127 sessions, 9,870 derived 5-minute bars, 49,350 unique timestamps, zero invalid OHLCV rows, and zero partial 5-minute groups dropped.

### 34B. New indicator families and study design

- Added ADX/+DI/-DI, Aroon(25), Chaikin Money Flow(20), MFI(14), prior-channel Donchian(20), Keltner(EMA20 ± 1.5 ATR14), Bollinger %B/bandwidth, NATR(14), same-minute-of-session relative volume based on the prior 20 sessions, 30-minute ORB, VWAP reclaim/slope, and a fixed regime stack.
- 1-minute bars tested at 5/15/30-minute horizons; derived 5-minute bars tested at 15/30/60-minute horizons.
- 60 fixed signal/timeframe/horizon combinations; no parameter optimization.
- Bootstrap: 2,000 resamples of active-session mean returns, seed 42. Illustrative costs: 4/8/12 bps round trip.

- Full report: [AAPL_INDICATOR_RESEARCH_V4.md](intraday/AAPL_INDICATOR_RESEARCH_V4.md); protocol: [AAPL_INDICATOR_RESEARCH_V4_PROTOCOL.md](intraday/AAPL_INDICATOR_RESEARCH_V4_PROTOCOL.md); artifact: [V4 Markdown + CSV](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47570158667/artifacts/15953478770).\n\n### 34C. Results and decision

- Best observed candidate: 5-minute Bollinger %B breakout + ADX at 30-minute horizon: 105 events / 82 active days; gross mean +8.0768 bps; win rate 57.14%; PF 1.582; after 4 bps +4.0768; after 8 bps +0.0768; after 12 bps -3.9232.
- Its 95% gross daily-cluster bootstrap interval was [-3.6832, +15.2322] bps and therefore includes zero. The after-cost intervals also include zero.
- Same condition at 15m: +5.1774 bps gross, +1.1774 after 4 bps, negative after 8/12 bps. At 60m: +5.6325 gross, +1.6325 after 4 bps, negative after 8/12 bps.
- Across all 60 combinations, 3 were positive after 4 bps, 1 barely positive after 8 bps (+0.0768), and none positive after 12 bps.
- **Decision: no signal is approved for Intraday/ODR production.** Freeze the 5m BB %B breakout + ADX candidate for a future confirmatory study only. Its confidence interval is wide and the selected-best result is exposed to multiple-testing/selection bias.
- V1–V4 all use the already observed 2026-06-05 through 2026-12-04 period. The derived 5m bars are not independent evidence. No future untouched holdout was tested.
- The V4 bootstrap interval is not corrected for selecting among 60 combinations. The ADX/DI calculation is Wilder-style but was not independently parity-checked against TA-Lib in this run.
- OHLCV does not reveal true order-book depth, bid/ask delta, queue position, hidden liquidity, or absorption. The study remains an event study, not a shared-capital portfolio simulation with real fills.

### 34D. Task ledger

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-024 | ODR Research | Controlled AAPL indicator research | IN-PROGRESS | V1–V4 exploratory phases complete; still requires future untouched holdout, independent indicator parity audit, multiple-testing adjustment, and realistic portfolio execution simulation |
| IN-025 | ODR Research | Execute V3 adaptive/modern indicator study | DONE-VERIFIED | Run 47569761929 success; 3 tests passed; latest artifact 15953368678 also verified |
| IN-026 | ODR Research | Execute V4 expanded indicator study | DONE-VERIFIED | Run 47570158667 success; 4 tests passed; 60 combinations; artifact 15953478770; no production signal approved |
| IN-020 | Intraday / ODR | Unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Protected historical ODR gate unchanged |

### 34E. V3 evidence correction / additional run

- V27 correctly recorded the earlier successful run 47569319965 and artifact 15953184276.
- A subsequent manual V3 run 47569761929 also completed successfully; it used the same audited runner, passed all 3 tests, and uploaded artifact 15953368678. Both runs are valid evidence; the later run is the latest manual verification.

### V28 change log — 2026-12-06

- Created V28 as a complete successor to V27; earlier versions remain preserved.
- Added V4 indicator families, 1m/derived-5m comparison, daily-cluster bootstrap, verified run/artifact and the no-production-approval decision.
- Added IN-026 DONE-VERIFIED while keeping IN-024 open for a genuinely new holdout and execution validation.


## 35. AAPL SIP indicator formula audit V5 (V29, 2026-12-06)

V29 is the complete cumulative successor to V28. V1–V28 remain preserved. V5 validates indicator formulas and warm-up/edge-case behavior; it does not approve a production signal.

### 35A. Implementation and verification evidence

- Created isolated research branch `research/aapl-indicator-audit-v5`.
- Added corrected research runner `research/aapl_indicator_audit_v5.py` and 10 focused tests `research/test_aapl_indicator_audit_v5.py`.
- Added isolated workflow `.github/workflows/aapl-indicator-audit-v5.yml`; TA-Lib Python 0.8.4 is pinned. Workflow reads only `research.odr_market_bars_rth` and forces PostgreSQL `default_transaction_read_only=on`.
- Successful final run: [47574203158](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47574203158), conclusion SUCCESS. Compile passed, all 10 unit tests passed, read-only query and artifact upload passed.
- Final artifact: [V5 report and comparison CSVs](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47574203158/artifacts/15955432155).
- Data verified: 49,350 AAPL SIP 1m RTH bars, 127 sessions, 9,870 derived 5m bars, 49,350 unique timestamps, zero invalid OHLCV rows, zero partial 5m groups dropped.
- PR #19, which adds the pull-request CI trigger for this research-only workflow, merged successfully as `b5447616689756d31a9c0afabe9a8bdf1d0bc9fa`.

### 35B. Formula audit and corrections

- EMA20/50 now use TA-Lib 0.8.4 initialization and warm-up instead of pandas EWM seeded from the first close.
- ATR/NATR and +DI/-DI/ADX now use TA-Lib directional-movement and Wilder initialization/lookback.
- Aroon output order, lookback and tie handling follow TA-Lib.
- MFI warm-up and zero-flow behavior follow TA-Lib; no manual divide-by-zero handling.
- Keltner convention is explicitly modern typical-price EMA(20) ± 1.5 × ATR(14); this differs from the prior close-centred convention and is recorded as a convention change.
- Donchian breakout uses the prior complete 20-bar channel, excluding the current bar from its own threshold.
- VWAP is session-reset and checked against TA-Lib. Same-slot RVOL excludes the current session. ORB becomes eligible only after 30 completed RTH bars.
- CMF, Donchian, VWAP/VWAP slope, same-slot RVOL and ORB matched V4 within absolute tolerance 1e-7; Bollinger differences were below that tolerance.

### 35C. Direct V4-to-V5 comparison

- 42 indicator/timeframe series compared; 22 series had values changed beyond 1e-7.
- 83,720 individual indicator values changed beyond 1e-7; 43 warm-up/validity-mask differences were observed.
- Of 60 signal/timeframe/horizon combinations, 19 changed trade count and 22 changed gross mean; maximum absolute gross-mean difference was 0.546 bps.
- V4 source and historical V4 report remain unchanged. V5 outputs are separately reported.

### 35D. V5 performance and decision

- Across 60 combinations, 3 had positive mean after illustrative 4 bps, 1 was barely positive after 8 bps (+0.0768 bps), and none was positive after 12 bps.
- Best observed candidate remained 5m Bollinger %B breakout + ADX at 30m: 105 trades / 82 active days; +8.0768 bps gross; median +5.7904 bps; win 57.14%; PF 1.582; after 4/8/12 bps: +4.0768 / +0.0768 / -3.9232 bps; 95% gross bootstrap CI [-3.6832, +15.2322], which includes zero.
- **No signal is approved for Intraday/ODR production.** The historical range is the same 2026-06-05 to 2026-12-04 period used in V1–V4; 5m is derived from 1m; bootstrap is not corrected for selecting among 60 combinations; this is not a shared-capital portfolio simulation.
- No production Intraday database, ODR engine, Render service, trading rule, or live-order configuration was changed.

### 35E. Task ledger

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-024 | ODR Research | Controlled AAPL indicator research | IN-PROGRESS | V1–V5 formula/research phases recorded; still requires future untouched holdout, multiple-testing adjustment, measured execution costs, and shared-capital portfolio simulation |
| IN-027 | ODR Research | Independent formula parity audit and correction of AAPL V4 indicator calculations | DONE-VERIFIED | Run 47574203158 SUCCESS; 10 tests passed; TA-Lib 0.8.4 parity, edge cases, read-only data validation, V4/V5 comparison, and artifact 15955432155 verified |
| IN-020 | Intraday / ODR | Unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Protected historical ODR gate unchanged |

### V29 change log — 2026-12-06

- Created V29 as a complete successor to V28; V1–V28 remain preserved.
- Added IN-027 DONE-VERIFIED with TA-Lib 0.8.4 formula parity, edge-case tests, and quantified V4-to-V5 differences.
- Added V5 recalculated results and no-production-approval decision.
- Kept IN-024 IN-PROGRESS for future holdout and portfolio/execution validation.


## 36. AAPL future holdout V1 — preregistration and offline evaluator (V30, 2026-12-06)

V30 is the complete cumulative successor to V29. V1–V29 remain preserved. This phase prepares a locked, isolated confirmation protocol; it does not claim that future holdout results exist.

### 36A. Preregistered protocol

- Protocol: [AAPL_FUTURE_HOLDOUT_V1_PROTOCOL.md](intraday/AAPL_FUTURE_HOLDOUT_V1_PROTOCOL.md).
- Isolated branch: `research/aapl-holdout-v1-main`, based on the verified V5 research implementation.
- Discovery cutoff is frozen at 2026-12-04 20:59 UTC, the last timestamp in the validated V5 archive. Every V1–V5 row is excluded from holdout scoring.
- Exactly one primary candidate is frozen: AAPL 5m V5 `sig_bb_break_adx`, 30-minute horizon, signal after bar close, next-bar entry, long-only, one open position, six-bar cooldown.
- Minimum confirmation sample: 60 completed executable trades, 40 active sessions, and 60 fully covered post-cutoff XNYS sessions.
- Quote age is capped at five seconds. Entry is simulated at ask and exit at bid; fee inputs require a documented source/effective date. Missing/stale/crossed quotes cannot be treated as zero cost.
- Portfolio baseline is a normalized USD 100,000 cash account, whole-share sizing, no leverage, one open AAPL position, fees debited, and intratrade mark-to-market drawdown.
- Holm-Bonferroni utility is implemented and unit-tested. Applying it to the complete 60-candidate discovery family still requires candidate-level return samples/p-values; the V5 summary CSV alone does not provide those samples.

### 36B. Implementation and CI evidence

- Added `research/aapl_holdout_v1.py`: offline-only CSV evaluator; no database, broker, Telegram, Render, or network calls.
- Added `research/test_aapl_holdout_v1.py`: 12 tests covering post-cutoff enforcement, SIP-only feed, complete session manifest, quote freshness, fee provenance, whole-share accounting, intratrade drawdown, and Holm correction.
- Added `.github/workflows/aapl-future-holdout-v1.yml`: isolated compile/test workflow; no secrets or production access.
- Latest verified workflow run: [47575884417](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47575884417) — SUCCESS; compile passed and all 13 holdout tests and 10 V5 reference tests passed.
- The evaluator writes source-input SHA-256 checksums, candidate table, trade ledger, and summary JSON for reproducibility.

### 36C. Explicit blockers and safety boundary

- The validated V5 archive ends on 2026-12-04. No post-cutoff holdout dataset with 60 completed sessions has been validated in this phase; therefore no holdout performance result is claimed.
- A separate complete XNYS session manifest, consolidated SIP quote records, and dated fee schedule are required inputs. If historical NBBO quotes are unavailable, measured execution-cost validation remains BLOCKED.
- The 60-candidate Holm correction has not yet been run because candidate-level daily returns/p-values are not present in the V5 summary artifact.
- No Intraday production database, ODR engine, Render service, live trading, or order configuration was accessed or changed.

### 36D. Task ledger

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-024 | ODR Research | Controlled AAPL indicator research | IN-PROGRESS | V1–V5 discovery and V1 holdout harness are prepared; still requires a fresh 60-session holdout, SIP quote/fee evidence, full 60-candidate Holm analysis, and completed measured-cost portfolio result |
| IN-028 | ODR Research | Preregister and implement isolated AAPL future-holdout evaluator | DONE-VERIFIED | Run 47575884417 SUCCESS; compile passed; 13 holdout tests and 10 V5 regression tests passed; protocol and evaluator committed on research/aapl-holdout-v1-main |
| IN-027 | ODR Research | Independent formula parity audit and correction of AAPL V4 indicator calculations | DONE-VERIFIED | Run 47574203158 SUCCESS; 10 tests passed; TA-Lib 0.8.4 parity and artifact 15955432155 verified |
| IN-020 | Intraday / ODR | Unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Protected historical ODR gate unchanged |

### V30 change log — 2026-12-06

- Created V30 as a complete successor to V29; V1–V29 remain preserved.
- Added IN-028 DONE-VERIFIED for the preregistered AAPL holdout protocol and isolated evaluator.
- Recorded 12 passing offline CI tests and the exact run ID.
- Kept IN-024 IN-PROGRESS because future data, quotes, measured fees, and the full discovery multiple-testing analysis are not yet available.
- No Intraday production/Neon/Render or trading configuration changes were made.


## 37. AAPL V5 discovery-family multiple-testing correction (V31, 2026-12-06)

V31 is the complete cumulative successor to V30. V1–V30 remain preserved as historical records.

### 37A. Implementation

- PR #21 merged: [candidate-return export and 60-test Holm correction](https://github.com/floowerg-bot/USStocksScanner2026/pull/21).
- V5 runner now exports event-level returns and timestamps for all candidates, active-session cluster means, and Holm-adjusted one-sided p-values.
- Bootstrap test: centered session-cluster bootstrap, 20,000 resamples per candidate, H1 = mean active-session gross return > 0.
- Holm-Bonferroni applied to the complete preregistered family of 60 signal/timeframe/horizon combinations, family-wise alpha 0.05.
- Existing V5 summary and V4/V5 comparison CSV schemas remain unchanged.

### 37B. Verified data and results

- CI run: [47576707110](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47576707110) — SUCCESS; compile, 15 unit tests, read-only archive audit, 60-family output validation, and artifact upload all passed.
- Artifact ID: 15956980274.
- Discovery period: 2026-06-05 through 2026-12-04; 127 AAPL SIP RTH sessions.
- Complete family: 60 combinations.
- Event-level sample: 48,535 selected trade rows.
- Session-cluster sample: 6,136 active-session candidate means.
- Smallest unadjusted one-sided p-value: 0.129644 (5m BB %B breakout + ADX, 30-minute horizon).
- Smallest Holm-adjusted p-value: 1.000000; rejected candidates at FWER 0.05: zero.
- The previously strongest gross event-study candidate remains 5m BB %B breakout + ADX / 30m: 105 trades, 82 active sessions, mean per-trade gross +8.0768 bps, mean active-session return +5.5439 bps, one-sided p=0.129644, Holm p=1.0. It does not pass family-wise significance.
- Illustrative 4/8/12 bps deductions remain not measured execution costs. This remains discovery analysis, not portfolio simulation.

### 37C. Interpretation and limitations

- No one of the 60 discovery candidates provides statistically significant positive mean active-session gross returns after Holm correction at 5%.
- This weakens the evidence for selecting the prior top candidate; it is not proof that all future strategy performance is zero.
- The 60 combinations share the same historical period and overlapping signals; Holm handles family-wise multiplicity under valid individual p-values, but does not create independent data or an untouched holdout.
- The inference is conditional on active sessions and equal-weights active-session means; it is not a capital-weighted portfolio return.
- IN-024 remains IN-PROGRESS. It still requires a genuinely new future holdout, consolidated SIP NBBO quotes, documented fee schedule, and realistic shared-capital execution simulation.
- No production ODR/Intraday engine, production database, Render service, broker, or order endpoint was changed or used.

### 37D. Task ledger

| ID | Project | Task | Status | Evidence / remaining condition |
|---|---|---|---|---|
| IN-024 | ODR Research | Controlled AAPL indicator research | IN-PROGRESS | Discovery 60-family Holm correction complete; future untouched holdout, SIP NBBO/fees, and shared-capital simulation remain |
| IN-029 | ODR Research | Export discovery candidate returns and apply Holm correction to all 60 V5 combinations | DONE-VERIFIED | Run 47576707110 SUCCESS; 15 tests passed; 48,535 event rows; 6,136 daily clusters; 0/60 FWER rejections |
| IN-028 | ODR Research | Preregister and implement isolated AAPL future-holdout evaluator | DONE-VERIFIED | Run 47575884417 SUCCESS; 13 holdout tests + 10 V5 reference tests passed |
| IN-027 | ODR Research | Independent formula parity audit and correction of AAPL V4 indicator calculations | DONE-VERIFIED | Run 47574203158 SUCCESS; 10 tests passed; TA-Lib 0.8.4 parity and artifact 15955432155 verified |
| IN-020 | Intraday / ODR | Unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Protected historical ODR gate unchanged |

### V31 change log — 2026-12-06

- Added IN-029 DONE-VERIFIED for discovery sample export and full 60-family Holm correction.
- Recorded exact CI run/artifact, sample counts, and 0/60 significance result.
- Clarified that the previously strongest candidate does not survive family-wise correction.
- Kept IN-024 IN-PROGRESS for future independent holdout and measured execution validation.
- No production changes.


## 38. Daily task board — 2026-12-06 (V32)

This is the current working queue, not a claim that every item is scheduled to run automatically. Completed tasks remain in the historical ledger; this board focuses on the next actionable work and explicit blockers. Intraday/ODR and Swing remain separate.

### 38A. Priority queue

| Priority | ID | Project | Task / next action | Status | Gate / evidence required |
|---|---|---|---|---|---|
| P1 | IN-024 | Intraday / ODR Research | Continue AAPL future holdout preparation; collect only genuinely post-cutoff data, then validate SIP NBBO and fee inputs before running the frozen evaluator | IN-PROGRESS | Needs 60 completed new XNYS sessions, valid SIP NBBO quote archive, documented fee schedule, then shared-capital execution simulation. Discovery V1–V5 data must remain excluded |
| P2 | IN-019 | Intraday / ODR | Maintain protected ODR production gate; no production or database action until the gate is explicitly lifted | BLOCKED / PROTECTED | Requires explicit user approval to lift the protected gate |
| P2 | IN-020 | Intraday / ODR | Unified 30-symbol SIP backtest | BLOCKED BY IN-019 | Do not run or mutate production/Neon while IN-019 remains protected |
| P3 | IN-022 | Intraday / ODR | Resolve the offline research/Neon round-trip workflow issue involving missing `intraday_sessions` table | BLOCKED / NEEDS DESIGN REVIEW | Prior workflow failed on missing table; no database migration was performed. Review intended schema and environment before any DB write |
| P3 | SW-019 | Swing | Verify one real scheduled Telegram delivery (watchlist alert or daily report) and its persisted completion marker | IN-PROGRESS | Scheduler startup alone is insufficient. Needs observed Telegram delivery and matching persisted success marker |
| P4 | SW-026 / SW-027 | Swing | Recheck deployed service only if operational verification is requested or needed for SW-019 | DONE-VERIFIED / RECHECK AS NEEDED | Last recorded deployment was live on 2026-12-05; status is historical and must be rechecked before operational claims |

### 38B. Completed and reverified today

| ID | Work | Status | Evidence |
|---|---|---|---|
| IN-029 | Export AAPL V5 event and active-session returns; apply Holm correction to all 60 fixed discovery candidates | DONE-VERIFIED | PR #21 merged; CI run 47576707110 SUCCESS; 15 tests passed; 48,535 event rows; 6,136 session clusters; 0/60 FWER rejections |
| IN-028 | Isolated AAPL future-holdout evaluator and protocol | DONE-VERIFIED | CI run 47575884417 SUCCESS; 23 tests passed |
| IN-027 | AAPL V5 indicator parity audit | DONE-VERIFIED | CI run 47574203158 SUCCESS; 10 tests passed |
| IN-029 post-merge | Re-run V5 audit on merged main | DONE-VERIFIED | CI run 47577011592 SUCCESS; all 10 workflow steps completed successfully |

### 38C. Daily operating rules

1. Keep Intraday/ODR and Swing reports, data, and task states separate.
2. No production deployment, restart, database mutation, broker connection, or order execution without explicit authorization and prerequisite checks.
3. Do not promote any AAPL discovery candidate to production; none passed Holm family-wise correction.
4. Do not call the future holdout complete until all frozen sample, quote, fee, and portfolio-simulation requirements are met.
5. For Swing, Telegram is the reporting channel; email delivery remains disabled by preference.
6. Do not mark SW-019 complete until an actual scheduled Telegram message and its persisted completion marker are both observed.

### V32 change log — 2026-12-06

- Created a current daily priority board across Intraday/ODR and Swing while preserving project separation.
- Recorded IN-024, IN-019, IN-020, IN-022, and SW-019 as the active queue/blockers.
- Reverified merged-main V5 workflow run 47577011592 SUCCESS.
- Preserved IN-029, IN-028, and IN-027 as DONE-VERIFIED.
- No production, database, Render, broker, or order changes.


---

## 39. Master register carry-forward policy and next operational checks (V33, 2026-12-06)

V33 is the complete cumulative successor to V32. V1–V32 remain preserved as historical archives. This revision does not replace the full ledger with a short task board.

### 39A. Mandatory carry-forward policy

1. Every new master-register version must be a complete successor: retain the entire prior register content and append the new dated revision. Never rebuild the register from only the current priority queue.
2. Carry every non-terminal task into the next version with its stable ID, project, status, evidence, next action, blocker, priority, and dependencies. Do not silently omit, reset, or downgrade unfinished tasks.
3. Carry completed tasks and their evidence in the cumulative history. They may be summarized in the current dashboard, but must not be deleted from the master ledger or prior archives.
4. Keep status changes evidence-based. A task remains open until its stated completion condition is verified; a new version is not evidence of completion.
5. Preserve stable task IDs. Never reuse an ID, even if a conversation summary used an ID already assigned in the canonical register. Allocate the next unused ID and record any mapping explicitly.
6. Treat the daily task board as a prioritized view, not the full source of truth. Reconcile it against the cumulative master ledger and the individual project registers at every revision.
7. Keep Intraday, ODR, Swing, and any future COMEX project histories separate. Shared policy may be recorded centrally, but project-specific evidence and status remain in their own sections/registers.
8. Keep previous version files immutable. Update the central index, README, and relevant project register so they all point to the same current version.

### 39B. ID reconciliation for the latest operational checks

The conversation used the labels IN-008 and IN-009 for two newly discussed checks. Those IDs are already assigned to different historical Intraday tasks in the canonical V32 ledger. To prevent duplicate IDs and preserve history, the new checks are registered as **IN-030** and **IN-031**. The original IN-008 and IN-009 rows remain unchanged.

| ID | Project | Task | Status | Evidence / current state | Completion condition / next action |
|---|---|---|---|---|---|
| IN-030 | Intraday | Verify Daily P/L visibility in the first open-session Telegram report and verify the corresponding Neon persistence | PENDING | PR #26 code change merged; CI reported 240 successful tests. The report has not yet been verified during an open market session. | On the next open US trading session, inspect the Telegram report, confirm Daily P/L is visible and correctly labelled, then perform a read-only verification that the matching result was persisted in Neon. Estimated/unverified P/L must remain unavailable to risk authorization. |
| IN-031 | Intraday | Execute a small historical Alpaca SIP request for read-only validation and record the actual response | PENDING | Existing parent task IN-005 covers Alpaca Basic historical SIP access; the code-level feed/cutoff tests do not replace a real API response. | Make one small read-only historical request using SIP with the end time safely beyond the Basic 15-minute restriction; record request window, selected feed, HTTP/result status, returned row count and timestamp range. No order endpoint or trading action. |

### 39C. Safety and separation

- IN-030 and IN-031 are read-only verification tasks. They do not authorize order placement, broker execution, strategy changes, production database writes, or unrelated deployments.
- Do not close IN-030 based only on code tests or a successful service startup; require an actual open-session Telegram report and read-only Neon evidence.
- Do not close IN-031 based only on unit tests or documentation; require an actual successful Alpaca SIP response and returned historical data.
- Existing ODR protection gates and the separate Swing task queue remain unchanged.

### V33 change log — 2026-12-06

- Created V33 as a complete successor by retaining the full V32 content and appending this revision; V32 is not overwritten.
- Made unfinished-task carry-forward mandatory and explicit, including stable IDs, status, evidence, blockers, dependencies, and next actions.
- Clarified that completed tasks remain in cumulative history and that the daily board is not a substitute for the full ledger.
- Reconciled the conversation's proposed IN-008/IN-009 labels to IN-030/IN-031 because IN-008 and IN-009 already identify different tasks in the canonical V32 ledger.
- Added the two pending, read-only operational checks; no trading orders or production database writes were performed by this documentation update.


---

## 40. Intraday Analyze Stock Telegram input and menu isolation (V34, 2026-12-06)

### 40A. Newly registered task

| ID | Project | Task | Status | Evidence / current state | Completion condition / next action |
|---|---|---|---|---|---|
| IN-032 | Intraday Intelligence | Diagnose and safely repair the Telegram Analyze Stock entry path: menu placeholder and unrecognized slash-prefixed ticker input | DONE-IMPLEMENTED | PR #27 merged into `intraday-production` as `047a139927ee33e773f45d040815305937b05904`. Added an Intraday-only ticker parser and routed one-symbol requests through the existing `scan_watchlist` / `analyze_stock` pipeline. GitHub Actions: Intraday V1.5 run `47693488633` SUCCESS; ODR regression run `47693488842` SUCCESS. Render deploy `dep-dcarng3bc2fs73espfs0` reached LIVE; build succeeded. No Swing, ODR source, permissions, Neon schema/data, secrets, or order-submission code changed. | Perform actual Telegram verification of the Analyze Stock menu prompt and `/ONCO` (or plain `ONCO`) response. Outside regular market hours, the engine correctly returns its market-closed / unavailable status; verify a full fresh-data technical card during an open session. Do not mark DONE-VERIFIED until this is observed. |

### 40B. Mandatory isolation and safety conditions

- This is an Intraday-only task. Do not edit Swing code, configuration, users, roles, permissions, tokens, webhook routes, databases, or analysis engine.
- Do not copy Swing's ticker-analysis implementation or its output rules into Intraday. Intraday must use its own analysis logic and remain long-only.
- Do not broaden or reorder shared command dispatch merely to make the ticker input work. First inspect handler precedence and callback ownership; prefer a narrowly scoped route.
- If a safe isolated route cannot be demonstrated, leave command registration and existing handlers unchanged and record the blocker.
- No permission changes, production deployment/restart, database mutation, broker connection, or order execution are authorized by this documentation task.
- A code-level test is not proof of Telegram runtime behavior; keep the task open until the actual button and ticker input are checked.

### V34 change log — 2026-12-06

- Created V34 as a complete cumulative successor to V33; all V1–V33 history and task evidence are retained unchanged.
- Added IN-032 for the observed Intraday Analyze Stock placeholder and unrecognized slash-prefixed ticker input.
- Recorded the isolated Intraday-only repair approach and the requirement to leave command registration unchanged if the repair risks other handlers or bot stability.
- Reaffirmed that Swing and Intraday users, roles, permissions, data, tokens, routes, and engines must not be mixed.
- This change is documentation only; no bot code, permissions, production configuration, database, or deployment was changed.


## 41. Intraday Analyze Stock implementation and deployment evidence (V35, 2026-12-06)

### 41A. Implementation result

- The defect was confirmed in `intraday_app.py`: the Analyze Stock menu action returned a fixed connection placeholder, and unrecognized slash-prefixed ticker text fell through to the generic unknown-request response.
- PR #27: https://github.com/floowerg-bot/USStocksScanner2026/pull/27 — merged into `intraday-production`.
- Merge commit: `047a139927ee33e773f45d040815305937b05904`.
- Changed files: `intraday_app.py`, new `intraday_ticker_input.py`, new `test_intraday_ticker_input.py`, and `.github/workflows/intraday-tests.yml`.
- The menu now asks for a ticker. Single-symbol input supports plain `ONCO`, slash form `/ONCO`, dollar prefix `$ONCO`, and Telegram bot suffix `/ONCO@BotName`.
- A recognized ticker is routed through the existing Intraday `scan_watchlist(symbols=[ticker])` path and existing analysis engine. The response uses the existing stock-card formatter and explicitly states READ_ONLY / no orders.
- Known bot commands are excluded from ticker parsing. Configured-chat restrictions remain unchanged. No new Telegram command registration or global handler reordering was introduced.

### 41B. Verification and limits

| Check | Result | Evidence |
|---|---|---|
| Ticker parser tests | PASS | `test_intraday_ticker_input.py` included in CI run `47693488633` |
| Intraday syntax and configured unit-test suite | PASS | Intraday V1.5 run `47693488633`, conclusion SUCCESS |
| ODR regression workflow | PASS | ODR workflow run `47693488842`, conclusion SUCCESS; ODR source was not changed |
| Render build | PASS | Build log: “Build successful” for deploy `dep-dcarng3bc2fs73espfs0` |
| Render deployment | LIVE | Deploy `dep-dcarng3bc2fs73espfs0`, commit `047a139927ee33e773f45d040815305937b05904`, status LIVE |
| Telegram end-to-end | PENDING | Requires an actual message through the user's Intraday Telegram chat; not inferred from CI or Render deployment |

- The existing Intraday engine requires a regular market session and fresh intraday data. Outside market hours, a market-closed or data-unavailable response is expected; the bot must not fabricate technical values or entry signals.
- No orders are submitted; BUY-only strategy, existing risk gates, and READ_ONLY mode remain unchanged.
- IN-032 remains DONE-IMPLEMENTED, not DONE-VERIFIED, until Telegram end-to-end behavior is observed. A full fresh-data card additionally requires an open US market session.

### V35 change log — 2026-12-06

- Created V35 as a complete cumulative successor to V34; all previous task history and evidence are retained.
- Recorded the merged implementation, CI outcomes, and successful Render deployment for IN-032.
- Updated IN-032 to DONE-IMPLEMENTED while retaining the actual Telegram runtime check as an explicit outstanding completion condition.
- No Swing, permissions, Neon schema/data, credentials, ODR source, or trading execution behavior was changed.


### IN-032 execution verification addendum — 2026-12-06

- Latest push-triggered Intraday V1.5 workflow run `47693561681` completed SUCCESS; full configured suite: **247 tests passed** (`Ran 247 tests`, `OK`), including the 7 focused ticker parser tests.
- Latest push-triggered ODR regression run `47693561783` completed SUCCESS; **20 ODR tests passed**. No ODR source files were changed by the ticker-analysis repair.
- Render service `intraday-engine` (`srv-dc81tce8bjmc73d7ap7g`) deployment `dep-dcarng3bc2fs73espfs0` is LIVE on commit `047a139927ee33e773f45d040815305937b05904`. Startup logs confirm state stores initialized, Telegram webhook registered, and Gunicorn listening on port 10000. Render log records `GET /health` → HTTP 200 at `2026-12-06T19:50:12Z`.
- These are deployment and automated-test confirmations, not a simulated Telegram message. IN-032 remains DONE-IMPLEMENTED; manual Telegram message confirmation remains the final runtime acceptance check, and a full technical card requires an open US session.
