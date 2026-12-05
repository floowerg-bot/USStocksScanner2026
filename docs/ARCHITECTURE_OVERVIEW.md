# Engineering Architecture Documentation
**Version:** 1.0  
**Updated:** 2026-12-05  
**Repository:** floowerg-bot/USStocksScanner2026

## Purpose
These documents describe the implementation boundaries, module responsibilities, data flow, integration contracts, known risks, and safe change procedures for each trading bot/module. They are engineering references, not authorization to change strategy or production settings.

## Project documents
- [Intraday Intelligence — Engineering Architecture](intraday/INTRADAY_ENGINEERING_ARCHITECTURE.md)
- [ODR — Engineering Architecture and Verification Boundary](intraday/ODR_ENGINEERING_ARCHITECTURE.md)
- [Swing Scanner — Engineering Architecture](swing/SWING_ENGINEERING_ARCHITECTURE.md)

## Source-of-truth policy
1. Runtime source code on the active production branch is authoritative for implementation.
2. Tests on that branch are authoritative for tested behavior.
3. Render and Neon are authoritative for live deployment and persisted runtime state.
4. These architecture documents explain the verified snapshot and must be updated when source interfaces or data flow change.
5. A missing source file in this repository is explicitly marked **not verified / not present on inspected ref**. Do not reconstruct it from memory and treat that reconstruction as production code.

## Mandatory review before a code change
- Read the operating manual, master register, the relevant project register, and the relevant architecture document.
- Verify active branch, latest commit, file existence, and any running long job.
- Trace callers and callees before changing a function or schema.
- Identify external APIs, environment variables, database tables, scheduler jobs, and Telegram routes affected.
- Add regression tests for both normal and failure paths.
- Run the relevant tests and record exact commands/results.
- Inspect the diff for unrelated changes and secrets.
- Do not deploy while a protected historical job is active unless its state and deployment impact are explicitly checked.
- After deployment, verify service health, logs, and persisted results—not only process startup.

## Separation and safety invariants
- Intraday, ODR, and Swing remain separate strategy/reporting domains.
- Intraday is BUY / STRONG BUY only; no short entries. No live order submission.
- Intraday exits follow the approved target/stop rules; no discretionary exit logic is introduced by a technical fix.
- ODR diagnostics do not silently alter Intraday production signals.
- Swing recommendations and storage remain separate from Intraday.
- Secrets are referenced by environment-variable name only; never write their values here.
- Documentation changes do not imply a source-code change, test pass, or deployment.
