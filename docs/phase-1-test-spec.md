# Phase 1 Test Spec

## Purpose

Define the minimum verification suite for the Phase 1 local crypto backtest
foundation. The suite should be reproducible without real market data,
credentials, or exchange access.

## Verification Command

The project-level command remains:

```bash
./scripts/verify.sh
```

Once implementation begins, this command must run the relevant pytest suite and
any non-destructive config checks.

## Test Groups

### 1. Automation Baseline

- `scripts/test-review-summary.sh` passes.
- `DOCTOR_SKIP_DIRTY_CHECK=1 ./scripts/automation-doctor.sh` passes without
  failures.
- Required workflow scripts are executable.

### 2. Documentation Contract

- `AGENTS.md` defines Phase 1 as reproducible local backtest.
- `docs/WORKFLOW.md` defines live trading as blocked by default.
- `docs/phase-1-development.md` exists.
- `docs/phase-1-prd.md` exists.
- `docs/phase-1-test-spec.md` exists.
- `docs/phase-1-baseline.md` exists.
- `references/api/README.md` defines API reference storage without secrets.

### 3. Data Contract Tests

Required once implementation starts:

- required OHLCV fields exist.
- `symbol + timestamp` uniqueness is enforced in memory, file, or DB.
- negative volume and quote volume are rejected.
- invalid OHLC relationships are rejected.
- timezone handling is explicit.

### 4. Dummy Data Tests

Required once implementation starts:

- same seed produces identical bars.
- different seed may produce different bars.
- generated bars satisfy the 1-minute-bar contract.
- generated bars are sorted or sortable by `symbol`, `timestamp`.
- generated bars cover at least one symbol and one continuous period.

### 5. Validator Tests

Required once implementation starts:

- valid dummy bars pass.
- missing required fields fail.
- negative volume fails.
- negative quote volume fails.
- `high < low` fails.
- `open` outside low/high fails.
- `close` outside low/high fails.
- duplicate `symbol + timestamp` fails.

### 6. Backtest Tests

Required once implementation starts:

- at least one simple strategy runs end to end on dummy data.
- report contains `trade_count`, `gross_pnl`, `net_pnl`, `max_drawdown`,
  `start_equity`, `end_equity`.
- same input/config produces the same report.
- fee and slippage assumptions affect net result in a tested way.
- default fee and slippage assumptions are conservative: at least 10 bps fee
  and 10 bps slippage per execution.
- realistic intraday lab candidates use only 1/5/15/30/60m closed-bar signals.
- realistic intraday lab entries execute on the next 1m bar, not on the signal
  candle close, and 4h signal candidates are rejected.

### 7. Safety Tests

Required once implementation starts:

- no exchange API package or endpoint is used without explicit plan approval.
- no files matching common secret patterns are required for tests.
- no real order placement function exists in Phase 1 code.
- docs continue to state that live trading, paper trading, exchange API, and
  production deployment are out of scope.

## Passing Standard

Phase 1 implementation is not complete until:

- `./scripts/verify.sh` exits 0.
- a local dummy-data backtest path can run end to end.
- failing tests identify the broken contract clearly.
- no live-trading/API/secret behavior is introduced.
- any degraded review-gate result is reported with reviewer status.
