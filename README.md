# USStocksScanner2026

## Research and project registers

- [Current Master Task Register V30](docs/MASTER_TASK_REGISTER_V30.md)
- [Project Master Index V2.7](docs/PROJECT_MASTER_REGISTER_V2.7.md)
- [ODR Project Register V1.12](docs/intraday/ODR_PROJECT_REGISTER_V1.12.md)
- [AAPL Future Holdout V1 preregistration](docs/intraday/AAPL_FUTURE_HOLDOUT_V1_PROTOCOL.md)
- [AAPL Indicator Audit V5 report](docs/intraday/AAPL_INDICATOR_AUDIT_V5.md)

The AAPL future-holdout evaluator is isolated on `research/aapl-holdout-v1`. Its offline CI validates code and input safeguards only; the actual holdout remains blocked until at least 60 genuinely new completed XNYS sessions and valid SIP quote/fee evidence are available. No production signal is approved.
