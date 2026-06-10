# Read-Only Market Data Intake Plan

This document defines the next boundary after Phase 1 local dummy backtests. It
does not approve real exchange integration, paper trading, live trading, API
keys, or order execution.

## Current Decision

The system core stays full-coded first. Upbit is the primary read-only market
data target for the next Phase 1 runs. Bithumb remains a secondary comparison
source and may also be evaluated later through MCP, but every source must
satisfy the same local contract.

No downstream strategy comparison, paper run, readiness report, or arbitrage
analysis may consume raw exchange payloads directly. Payloads must first be
promoted into `MinuteBar` data and pass readiness validation.

The authoritative Phase 1 schema is `docs/specs/market-data-schema.md`.
Universe selection and Top-N tracking policy are defined in
`docs/specs/universe-selection-policy.md`.

## Implemented Contract

Code locations:

- `corini.market_data`
- `corini.csv_data`
- `corini.upbit`
- `corini.bithumb`

Supported Phase 1 sources: deterministic dummy, local CSV, Upbit public, and
Bithumb public. Public adapters are market-data only: no credentials, accounts,
balances, orders, withdrawals, leverage, or margin.

## Fail-Closed Rules

Market data is rejected when any of these are true:

- OHLCV contract invalid
- missing or incomplete bars
- stale `fetched_at`
- `fetched_at` is in the future relative to local `now`
- timezone is not explicit
- source marks the batch as degraded
- source marks the batch as rate-limited
- requested timeframe is not `1m`
- CSV timestamp timezone is missing and not explicitly declared
- public adapter payload is not normalized into continuous ascending
  `MinuteBar` data
- gap-filled candles are used without recording `gap_filled_count`

The adapter path is analysis/backtest input only. It is not operational
readiness evidence until a separate read-only provider plan records provider,
symbol universe, rate limits, stale threshold, and incident handling.

## Smoke Commands

```bash
python -m corini.cli --data-source adapter-dummy --strategy all --seed 100 --start-equity 100 --output-dir reports/phase-1-adapter-compare-smoke
python -m corini.cli --data-source adapter-dummy --strategy arbitrage-scan --seed 100 --start-equity 100 --output-dir reports/phase-1-adapter-arbitrage-scan-smoke
python -m corini.cli --data-source csv --csv-path tests/fixtures/sample_1m_ohlcv.csv --symbol BTC-KRW --periods 3 --strategy all --start-equity 100 --output-dir reports/phase-1-csv-smoke
python -m corini.cli --data-source upbit-public --symbols BTC-KRW,ETH-KRW,XRP-KRW --history-days 7 --strategy all --start-equity 100 --output-dir reports/phase-1-upbit-public-3x7d --request-delay-seconds 0.12 --fill-missing-candles
python -m corini.cli --data-source bithumb-public --symbol BTC-KRW --history-days 7 --strategy all --start-equity 100 --output-dir reports/phase-1-bithumb-public-7d --request-delay-seconds 0.12 --fill-missing-candles
```
