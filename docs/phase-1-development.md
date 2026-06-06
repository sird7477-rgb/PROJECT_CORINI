# Phase 1 Development Index

Phase 1의 목표는 코인 자동매매 시스템의 첫 실행 가능한 기반을 만드는 것이다.
도착지는 실거래가 아니라 재현 가능한 로컬 백테스트다.

## Status

- phase: onboarding
- app code: not started
- default stack: Python + pytest
- DB: deferred until implementation chooses whether local files or Postgres are
  needed
- trading mode: backtest only
- live trading: blocked by default

## Target Deliverables

- 1분봉 OHLCV data contract
- deterministic dummy data generator
- schema/data validator
- 최소 하나의 단순 strategy
- backtest engine
- 최소 report: `trade_count`, `gross_pnl`, `net_pnl`, `max_drawdown`,
  `start_equity`, `end_equity`
- `./scripts/verify.sh`로 재현 가능한 검증

## Work Sequence

1. Define data contract and timezone/exchange assumptions.
2. Build deterministic dummy data and validator.
3. Add a simple strategy that can produce at least one signal.
4. Add a local backtest runner.
5. Write JSON/CSV/text reports.
6. Expand `./scripts/verify.sh` to run the implemented tests.
7. Only after Phase 1 passes, plan real exchange market-data intake.

## Promotion Gates

- Backtest promotion requires deterministic output for the same seed/config.
- Paper trading requires read-only market-data intake, stale-data guards, fee
  assumptions, risk limits, and incident reporting.
- Live trading requires a separate approved plan, credentials boundary, exchange
  allowlist, order limits, kill switch, duplicate-order guard, and review-gate.

## Current Blockers

- No application code exists yet.
- Exchange choice is not confirmed.
- Persistence choice is not confirmed.
- Fee/slippage/funding assumptions are not confirmed.

These blockers do not prevent Phase 1 documentation and local dummy-backtest
scaffold work.

## Index Update Rule

Update this file when phase status, blockers, accepted scope, verification,
review-gate state, next actions, or promotion/fallback gates change.
