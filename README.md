# USStocksScanner2026

## Project documentation

- [Project Operating Manual](docs/PROJECT_OPERATING_MANUAL.md) — shared working rules, testing, deployment, and handoff.
- [Project Master Register](docs/PROJECT_MASTER_REGISTER.md) — central index of projects, tasks, and decisions.
- [Current Master Task Register V35](docs/MASTER_TASK_REGISTER_V35.md) — cumulative project ledger with the complete AAPL V5 60-family Holm correction.
- [Master Task Register V32 Archive](docs/MASTER_TASK_REGISTER_V32.md) — preserved previous cumulative register.
- [Master Task Register V30 Archive](docs/MASTER_TASK_REGISTER_V30.md) — preserved cumulative ledger with the AAPL future-holdout protocol.
- [AAPL Indicator Audit V5 Results](docs/intraday/AAPL_INDICATOR_AUDIT_V5.md) — TA-Lib 0.8.4 parity audit, 10 verified tests, V4/V5 formula and signal comparison.
- [AAPL Indicator Audit V5 Protocol](docs/intraday/AAPL_INDICATOR_AUDIT_V5_PROTOCOL.md) — reference formulas, edge cases, and read-only safeguards.
- [AAPL Indicator Audit V5 Workflow](.github/workflows/aapl-indicator-audit-v5.yml) — isolated read-only GitHub Actions audit.
- [AAPL Indicator Audit V5 Runner](https://github.com/floowerg-bot/USStocksScanner2026/blob/research/aapl-indicator-audit-v5/research/aapl_indicator_audit_v5.py) — corrected research runner using TA-Lib 0.8.4.
- [AAPL Indicator Audit V5 Tests](https://github.com/floowerg-bot/USStocksScanner2026/blob/research/aapl-indicator-audit-v5/research/test_aapl_indicator_audit_v5.py) — reference parity, edge cases, no-lookahead, and session reset tests.
- [AAPL Indicator Research V4 Results](docs/intraday/AAPL_INDICATOR_RESEARCH_V4.md) — expanded 1m/5m indicator research, 60 comparisons, bootstrap intervals, and decision.
- [AAPL Indicator Research V4 Protocol](docs/intraday/AAPL_INDICATOR_RESEARCH_V4_PROTOCOL.md) — fixed indicators, method, and references.
- [AAPL Indicator Research V4 Workflow](.github/workflows/aapl-indicator-research-v4.yml) — isolated read-only GitHub Actions workflow.
- [AAPL Indicator Research V4 Runner](research/aapl_indicator_research_v4.py) — expanded read-only research runner.
- [V4 Indicator Unit Tests](research/test_aapl_indicator_research_v4.py) — no-lookahead, same-slot volume, and 5m aggregation checks.
- [Master Task Register V27 Archive](docs/MASTER_TASK_REGISTER_V27.md) — preserved implementation/test status before V3 result verification.
- [Master Task Register V25 Archive](docs/MASTER_TASK_REGISTER_V25.md) — preserved V3 implementation status before formula audit.
- [Master Task Register V24 Archive](docs/MASTER_TASK_REGISTER_V24.md) — preserved Phase 1/2 research and earlier project state.
- [AAPL Indicator Research V3 Runner](research/aapl_indicator_research_v3.py) — read-only adaptive/modern indicator event-study runner.
- [AAPL Indicator Research V3 Workflow](.github/workflows/aapl-indicator-research-v3.yml) — isolated GitHub Actions workflow.
- [AAPL Indicator Research V3 Protocol](docs/intraday/AAPL_INDICATOR_RESEARCH_V3_PROTOCOL.md) — indicator definitions, safeguards, and external references.
- [AAPL Indicator Research V3 Results](docs/intraday/AAPL_INDICATOR_RESEARCH_V3.md) — verified 24 signal/horizon combinations, costs, and decision.
- [V3 Indicator Unit Tests](research/test_aapl_indicator_research_v3.py) — calculation, no-lookahead, and session VWAP checks.
- [Master Task Register V23 Archive](docs/MASTER_TASK_REGISTER_V23.md) — previous cumulative register, preserved unchanged.
- [AAPL Indicator Research V1](docs/intraday/AAPL_INDICATOR_RESEARCH_V1.md) — Phase 1 exploratory event-study results.
- [AAPL Indicator Research V2](docs/intraday/AAPL_INDICATOR_RESEARCH_V2.md) — Phase 2 indicator families, non-overlapping study, and daily-cluster bootstrap.
- [Master Task Register V21 Archive](docs/MASTER_TASK_REGISTER_V21.md) — previous cumulative register, preserved unchanged.
- [Master Task Register V20 Archive](docs/MASTER_TASK_REGISTER_V20.md) — previous cumulative register, preserved unchanged.
- [Master Task Register V19 Archive](docs/MASTER_TASK_REGISTER_V19.md) — previous cumulative register, preserved unchanged.
- [Master Task Register V18 Archive](docs/MASTER_TASK_REGISTER_V18.md) — historical cumulative register, preserved unchanged.
- [Master Task Register V17 Archive](docs/MASTER_TASK_REGISTER_V17.md) — historical cumulative register, preserved unchanged.
- [Master Task Register V16 Archive](docs/MASTER_TASK_REGISTER_V16.md) — historical cumulative register.
- [Master Task Register V14 Archive](docs/MASTER_TASK_REGISTER_V14.md) — historical cumulative task ledger and evidence.
- [Master Task Register V13 Archive](docs/MASTER_TASK_REGISTER_V13.md) — earlier cumulative task ledger.
- [Intraday Intelligence Register](docs/intraday/INTRADAY_PROJECT_REGISTER.md)
- [ODR Register](docs/intraday/ODR_PROJECT_REGISTER.md)
- [Swing Scanner Register](docs/swing/SWING_PROJECT_REGISTER.md)
- [Engineering Architecture Overview](docs/ARCHITECTURE_OVERVIEW.md)
- [Intraday Engineering Architecture](docs/intraday/INTRADAY_ENGINEERING_ARCHITECTURE.md)
- [ODR Engineering Architecture](docs/intraday/ODR_ENGINEERING_ARCHITECTURE.md)
- [Swing Engineering Architecture](docs/swing/SWING_ENGINEERING_ARCHITECTURE.md)

Keep each bot's detailed history in its own register. Update the master register whenever a project-level status or important cross-project decision changes.


## Research and project registers

- [Master Task Register V32 Archive](docs/MASTER_TASK_REGISTER_V32.md)
- [Project Master Index](docs/PROJECT_MASTER_REGISTER.md)
- [ODR Project Register](docs/intraday/ODR_PROJECT_REGISTER.md)
- [AAPL Future Holdout V1 preregistration](docs/intraday/AAPL_FUTURE_HOLDOUT_V1_PROTOCOL.md)
- [AAPL Indicator Audit V5 report](docs/intraday/AAPL_INDICATOR_AUDIT_V5.md)

The AAPL future-holdout evaluator is isolated on `research/aapl-holdout-v1-main`. Its offline CI validates code and input safeguards only; the actual holdout remains blocked until at least 60 genuinely new completed XNYS sessions and valid SIP quote/fee evidence are available. No production signal is approved.


## Latest research verification

- [Current Master Task Register V35](docs/MASTER_TASK_REGISTER_V35.md) — IN-032 implementation and deployment evidence; Telegram end-to-end confirmation remains pending.

- [Master Task Register V34](docs/MASTER_TASK_REGISTER_V35.md)
- [Project Master Index V2.8](docs/PROJECT_MASTER_REGISTER_V2.8.md)
- [ODR Project Register V1.13](docs/intraday/ODR_PROJECT_REGISTER_V1.13.md)
- [AAPL Discovery Multiple Testing V1](docs/intraday/AAPL_DISCOVERY_MULTIPLE_TESTING_V1.md)
- Latest CI run [47576707110](https://github.com/floowerg-bot/USStocksScanner2026/actions/runs/47576707110), artifact 15956980274.

The discovery-family correction covered all 60 fixed V5 combinations and found zero Holm-significant candidates at family-wise alpha 0.05. This remains research-only; IN-024 awaits a future untouched holdout and measured execution validation.

- [AAPL Discovery Multiple Testing V1](docs/intraday/AAPL_DISCOVERY_MULTIPLE_TESTING_V1.md) — complete 60-candidate session-cluster bootstrap and Holm results.

- [Daily Task Board — 2026-12-06](docs/DAILY_TASK_BOARD_2026-12-06.md) — current priorities, blockers, and verified completions.


The current master register is V35. Every revision carries forward the complete previous ledger, all unfinished tasks, and the historical evidence for completed tasks. Previous versions remain immutable archives.


- Intraday Analyze Stock input-path issue and isolation safeguards: [IN-032 in Master Task Register V35](docs/MASTER_TASK_REGISTER_V35.md#40-intraday-analyze-stock-telegram-input-and-menu-isolation-v34-2026-12-06).
