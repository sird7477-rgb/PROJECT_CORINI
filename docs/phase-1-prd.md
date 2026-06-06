# Phase 1 PRD: Local Crypto Backtest Foundation

## Purpose

Build the first executable foundation for Project Corini: a local, reproducible
backtest framework for crypto strategy iteration.

Phase 1 must prove that the project can generate deterministic 1-minute OHLCV
data, validate the data contract, run at least one simple strategy, and produce
a minimal backtest report. It does not need to prove strategy profitability.

## Users

- Project owner running development on a personal local PC.
- Codex/OMX agents executing bounded implementation and verification loops.
- Future strategy work that needs a stable backtest harness.

## Non-Goals

- Real exchange integration
- Real orders
- API keys, account IDs, credentials, tokens, or secret handling
- Paper trading
- Production server or cloud deployment
- Final strategy tuning or profitability claims

## Runtime

- Language: Python by default
- Test runner: pytest by default
- Execution location: local personal PC
- Market assumption: crypto trades 24/7, but exchange-specific maintenance,
  symbol status, fee, funding, and settlement assumptions must be explicit when
  introduced.

## Required Capabilities

### 1. Project Scaffold

The repository must contain a Python application/test layout that can be run
from the repo root. Exact module names may change if the implementation remains
clear and `./scripts/verify.sh` is kept current.

### 2. 1-Minute Bar Contract

Initial logical fields:

```text
symbol
timestamp
open
high
low
close
volume
quote_volume
source
ingested_at
```

Required constraints:

- `symbol + timestamp` unique inside a dataset
- `open`, `high`, `low`, `close` not null
- `volume >= 0`
- `quote_volume >= 0`
- `high >= low`
- `high >= open`
- `high >= close`
- `low <= open`
- `low <= close`
- timezone handling is explicit

### 3. Dummy Data Generator

Generate deterministic dummy 1-minute bars.

Requirements:

- accepts a seed
- produces the same data for the same seed
- supports at least one symbol and one continuous period
- produces valid OHLCV/quote-volume data
- creates data that can trigger at least one simple strategy signal

The dummy data exists to validate the framework, not to model market realism.

### 4. Data Validator

Positive cases:

- valid dummy bars pass
- generated data can be consumed by the backtest runner

Negative cases:

- missing required field fails
- negative volume or quote volume fails
- invalid OHLC relationship fails
- duplicate `symbol + timestamp` fails
- out-of-order timestamps are rejected or explicitly sorted with evidence

### 5. Backtest Engine

Minimum behavior:

- reads bars in `symbol`, `timestamp` order
- emits buy/sell/hold or equivalent decisions
- records trades or positions
- accounts for start equity
- supports configurable fee and slippage assumptions
- produces a deterministic report

The strategy may be deliberately simple. The framework is the product of Phase
1, not the strategy.

### 6. Report

The minimum report must include:

```text
trade_count
gross_pnl
net_pnl
max_drawdown
start_equity
end_equity
```

The same dummy data and config must produce the same report.

### 7. Safety Guardrails

The Phase 1 codebase must not contain real exchange calls, real order
placement, account identifiers, API keys, tokens, or secret files.

## Acceptance Criteria

Phase 1 is complete when:

- `./scripts/verify.sh` exits 0.
- deterministic dummy data generation is tested.
- validator positive and negative cases are tested.
- at least one backtest smoke test runs and produces the minimum report fields.
- safety guardrails reject live-trading/API/secret scope creep.
- no live trading, paper trading, real exchange API, or secret behavior is
  introduced.

## Deferred Decisions

- Exchange choice
- Historical data vendor/source
- Persistence layer
- Strategy family
- Operator dashboard
- Deployment target
