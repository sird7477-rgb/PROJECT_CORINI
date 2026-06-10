# Realistic Intraday Ralph Plan

This document defines the Ralph execution plan for implementing and running the
`realistic-intraday-v1` backtest pipeline.

## Goal

Implement the `realistic-intraday-v1` spec in code, then evaluate 257 symbols x
365 days x intraday strategy candidates only from validated preprocessing
artifacts.

If at least 3 paper candidates pass, store the candidate matrix and replayable
evidence. If fewer than 3 pass, fall back to the strategy review and
rehypothesis loop.

## Completion Conditions

Ralph is not complete until all items below are true:

1. `preprocess -> validate artifacts -> lab run` exists and is enforced.
2. Catalog-direct realistic backtests are downgraded to legacy/research-only.
3. All 20 common filters are implemented or explicitly fail-closed.
4. `entry_universe_eligible` controls new buys.
5. `held_position_active` keeps exits/risk evaluation active outside Top-N.
6. 1/5/15/30/60m feature shards are generated.
7. BTC, market, session, and regime filters are generated.
8. Required policy input schemas are validated.
9. Artifact validator returns `ready` before any paper-eligible lab run.
10. 257-symbol chunks run and combine deterministically.
11. Output contains either at least 3 paper candidates or
    `fallback_to_strategy_review`.
12. All required logs/reports are stored.
13. `python -m unittest discover -s tests` passes.
14. `./scripts/verify.sh` passes.
15. `./scripts/review-gate.sh` passes.

## Execution Phases

### 1. Artifact Foundation

Add:

- `corini/realistic_artifacts.py`

Responsibilities:

- manifest schema
- required file list
- SHA-256 input hashes
- stale input rules
- policy JSON validation
- artifact status: `ready | fail_closed`
- run classification: `research_only | paper_eligible`

### 2. Preprocessing

Add:

- `corini/realistic_preprocessing.py`

Responsibilities:

- read collection catalog and Top-N plan
- build daily entry universe
- build symbol entry windows
- generate 1m feature shards
- generate 5/15/30/60m aggregate feature shards
- generate BTC state
- generate market state
- write manifest and quality summaries

### 3. Common Filters

Add:

- `corini/common_filters.py`

Responsibilities:

- `tradable_bar`
- `gap_filled_entry_block`
- `liquidity_ok`
- `spread_proxy_ok`
- `volatility_halt_proxy`
- `cooldown_after_spike`
- `btc_trend_filter`
- `btc_volatility_filter`
- `market_breadth_filter`
- `market_volatility_filter`
- `market_regime_filter`
- `session_window_filter`
- blocked reason vocabulary

### 4. Backtester Conversion

Update:

- `corini/realistic_intraday_lab.py`
- `corini/cli.py`

Responsibilities:

- lab reads validated artifact manifests, not raw catalog CSVs
- legacy catalog-direct path is research-only
- `common_entry_allowed=false` blocks new buys
- `entry_universe_eligible=false` blocks new buys
- held positions continue exit/risk checks outside Top-N
- stop/take/trailing/max-hold priority follows the v1 spec
- gap-filled exit recovery follows the v1 spec
- simulated recent-window output is not labeled as real dry-run success

### 5. Portfolio and Risk

Implement common risk limits:

- `max_position_notional = 25`
- `max_total_exposure = 75`
- `max_concurrent_positions = 3`
- `max_symbol_positions = 1`
- `min_cash_after_entry = 5`
- `same_symbol_reentry_cooldown_minutes = 30`

Metrics must use completed round trips for:

- trade count
- win rate
- profit factor
- single-trade PnL share

### 6. Reports and Logs

Required outputs:

- `run-config.json`
- `candidate-matrix.csv`
- `paper-candidates.csv`
- `research-candidates.csv`
- `rejected-candidates.csv`
- `strategy-review-queue.csv`
- `blocked-signal-summary.csv`
- `filter-impact-summary.csv`
- `trade-ledger.csv`
- `position-ledger.csv`
- `equity-curve.csv`
- `drawdown-curve.csv`
- `walk-forward-results.csv`

Promoted paper candidates must also store replay evidence:

- `candidate-run-config.json`
- `candidate-filter-thresholds.json`
- `candidate-trade-ledger.csv`
- `candidate-position-ledger.csv`
- `candidate-blocked-signal-summary.csv`
- `candidate-equity-curve.csv`

## Full Run Plan

Run order:

```text
1. build preprocessing artifacts
2. validate preprocessing artifacts
3. run artifact-based realistic intraday lab by chunks
4. combine chunks deterministically
5. generate candidate matrix and review queue
6. if paper candidates >= 3, store replay evidence
7. if paper candidates < 3, fallback to strategy review and rehypothesis
8. run unittest, verify.sh, review-gate.sh
```

Parallelism:

- Use 1-2 local lanes only.
- Do not stack full verify, review-gate, Docker, and broad scans in parallel.
- If WSL/terminal instability appears, checkpoint and reduce to solo lane.

## Non-Negotiable Rules

- No live orders.
- No exchange credentials.
- No account payloads.
- No real balance payloads.
- No real order payloads.
- No paper/live promotion from legacy catalog-direct runs.
- No paper/live promotion before artifact validation returns `ready`.
- No paper candidate unless `run_classification=paper_eligible`.
- Existing 4h and catalog-direct results are not valid candidate evidence.

## Fallback Rule

If fewer than 3 paper candidates pass:

```text
decision = fallback_to_strategy_review
```

The fallback output must include:

- rejection reasons
- filter-impact summary
- regime weakness summary
- next rehypothesis action

The next strategy cycle must use the same validated preprocessing artifacts
unless the common filter spec or source data changes.
