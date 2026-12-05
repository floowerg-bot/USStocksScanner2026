# USStocksScanner2026

## Project documentation

- [Project Operating Manual](docs/PROJECT_OPERATING_MANUAL.md) — shared working rules, testing, deployment, and handoff.
- [Project Master Register](docs/PROJECT_MASTER_REGISTER.md) — central index of projects, tasks, and decisions.
- [Current Master Task Register V28](docs/MASTER_TASK_REGISTER_V28.md) — cumulative project ledger and verified AAPL indicator V1–V4 results.\n- [AAPL Indicator Research V4 Results](docs/intraday/AAPL_INDICATOR_RESEARCH_V4.md) — expanded 1m/5m indicator research, 60 comparisons, bootstrap intervals, and decision.\n- [AAPL Indicator Research V4 Protocol](docs/intraday/AAPL_INDICATOR_RESEARCH_V4_PROTOCOL.md) — fixed indicators, method, and references.\n- [AAPL Indicator Research V4 Workflow](.github/workflows/aapl-indicator-research-v4.yml) — isolated read-only GitHub Actions workflow.\n- [AAPL Indicator Research V4 Runner](research/aapl_indicator_research_v4.py) — expanded read-only research runner.\n- [V4 Indicator Unit Tests](research/test_aapl_indicator_research_v4.py) — no-lookahead, same-slot volume, and 5m aggregation checks.\n- [Master Task Register V27 Archive](docs/MASTER_TASK_REGISTER_V26.md) — preserved implementation/test status before V3 result verification.\n- [Master Task Register V25 Archive](docs/MASTER_TASK_REGISTER_V25.md) — preserved V3 implementation status before formula audit.\n- [Master Task Register V24 Archive](docs/MASTER_TASK_REGISTER_V24.md) — preserved Phase 1/2 research and earlier project state.\n- [AAPL Indicator Research V3 Runner](research/aapl_indicator_research_v3.py) — read-only adaptive/modern indicator event-study runner.\n- [AAPL Indicator Research V3 Workflow](.github/workflows/aapl-indicator-research-v3.yml) — isolated GitHub Actions workflow.\n- [AAPL Indicator Research V3 Protocol](docs/intraday/AAPL_INDICATOR_RESEARCH_V3_PROTOCOL.md) — indicator definitions, safeguards, and external references.\n- [AAPL Indicator Research V3 Results](docs/intraday/AAPL_INDICATOR_RESEARCH_V3.md) — verified 24 signal/horizon combinations, costs, and decision.\n- [V3 Indicator Unit Tests](research/test_aapl_indicator_research_v3.py) — calculation, no-lookahead, and session VWAP checks.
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
