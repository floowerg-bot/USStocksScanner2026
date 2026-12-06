# Daily Task Board — 2026-12-06

**Current source of truth:** [Master Task Register V35](MASTER_TASK_REGISTER_V35.md)  
**Projects:** Intraday / ODR and Swing are tracked separately.  
**Purpose:** Current actionable queue and blockers; this is not an automated scheduler.

## Priority queue

| Priority | ID | Project | Today's next action | Status | Completion condition / blocker |
|---|---|---|---|---|---|
| P1 | IN-024 | Intraday / ODR Research | Prepare and collect genuinely new AAPL holdout observations after the frozen discovery cutoff | IN-PROGRESS | 60 completed new XNYS sessions + SIP NBBO + documented fees + shared-capital portfolio simulation |
| P2 | IN-019 | Intraday / ODR | Keep protected production gate in place | BLOCKED / PROTECTED | Explicit user approval required before lifting |
| P2 | IN-020 | Intraday / ODR | Hold unified 30-symbol SIP backtest | BLOCKED BY IN-019 | No run or production/Neon mutation while protected |
| P3 | IN-022 | Intraday / ODR | Review missing `intraday_sessions` dependency in offline Neon round-trip workflow | BLOCKED / DESIGN REVIEW | No schema migration has been performed; inspect expected schema/environment before writes |
| P3 | SW-019 | Swing | Capture one actual scheduled Telegram delivery and its persisted completion marker | IN-PROGRESS | Scheduler startup alone does not count; require both delivery and persisted marker |
| P3 | IN-030 | Intraday | Verify Daily P/L in the first open-session Telegram report and confirm Neon persistence | PENDING | Requires an actual open US session, visible report value, and read-only Neon confirmation |
| P3 | IN-031 | Intraday | Perform a small historical Alpaca SIP request for read-only validation | PENDING | Requires an actual successful SIP response and returned rows; linked to parent task IN-005 |
| P3 | IN-032 | Intraday | Verify the deployed Analyze Stock menu and single-ticker input in Telegram | DONE-IMPLEMENTED | PR #27 merged; CI and ODR regression passed; Render deploy is LIVE. Telegram end-to-end confirmation remains pending; test `/ONCO` now and a full technical card during an open US session |
| P4 | SW-026 / SW-027 | Swing | Recheck Render only if needed for operational verification | DONE-VERIFIED / RECHECK AS NEEDED | Last verified 2026-12-05; recheck before claiming current live status |

## Verified completed

| ID | Item | Evidence |
|---|---|---|
| IN-029 | AAPL V5 60-family Holm correction | PR #21 merged; run 47576707110 SUCCESS; 15/15 tests; 48,535 event rows; 6,136 active-session clusters; 0/60 FWER rejections |
| IN-029 post-merge | Re-run after merge to main | Run 47577011592 SUCCESS; all workflow steps completed |
| IN-028 | AAPL future-holdout evaluator and frozen protocol | Run 47575884417 SUCCESS; 23/23 tests |
| IN-027 | AAPL V5 indicator parity audit | Run 47574203158 SUCCESS; 10/10 tests |

## Guardrails

- No production deployment/restart, database mutation, broker connection, or order execution without explicit approval.
- No AAPL discovery candidate is production-approved.
- Keep Swing reporting on Telegram only; no email.
- Do not close IN-024 until the independent holdout and execution evidence are complete.
- Do not close SW-019 until a real scheduled Telegram delivery and persisted completion marker are observed.

## Update history

- 2026-12-06 — Refreshed against Master Task Register V35; retained IN-030 and IN-031 as pending read-only operational checks. V32–V34 remain historical archives.


- 2026-12-06 — Added IN-032 for the Intraday Analyze Stock menu placeholder and unrecognized slash-prefixed ticker input. Resolution is restricted to an isolated Intraday path; if handler registration changes pose a stability risk, leave them unchanged and document the blocker. Swing and both bots' permissions/data remain untouched. Documentation only; no code or production changes.

- 2026-12-06 — IN-032 implementation merged and deployed to Intraday. CI and ODR regression passed; Render deploy is LIVE. Status is DONE-IMPLEMENTED; actual Telegram end-to-end confirmation remains pending.

- 2026-12-06 — IN-032 verification refresh: push CI run `47693561681` SUCCESS (247 tests); ODR regression `47693561783` SUCCESS (20 tests); Render deploy `dep-dcarng3bc2fs73espfs0` LIVE; startup confirmed Telegram webhook registration; Render log shows `/health` HTTP 200. Manual Telegram message check remains pending.
