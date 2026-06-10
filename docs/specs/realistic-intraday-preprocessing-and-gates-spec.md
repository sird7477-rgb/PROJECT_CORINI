# Realistic Intraday Preprocessing and Gates Spec

This document fixes the v1 preprocessing, common filter, strategy filter, and
candidate promotion specification for the realistic 1-minute event-driven
backtester.

Until this spec is implemented, a 257-symbol rerun is not valid paper-candidate
evidence.

## Scope

The v1 backtester uses:

- exchange: Upbit KRW public market data
- internal symbol format: `BASE-KRW` such as `BTC-KRW`
- external Upbit API market format: `KRW-BASE` such as `KRW-BTC`
- adapter/report rule: adapters translate external format into internal format;
  all normalized data, artifacts, reports, and strategy code use internal
  `BASE-KRW`
- source bars: normalized 1-minute OHLCV
- rebalance time: 09:00 KST daily
- entry universe: point-in-time Top 50 by prior 7 UTC daily quote-volume rows
- tracking universe: union of all symbols that entered Top 50 during the
  365-day experiment window
- execution: next 1-minute open after a closed signal bar
- costs: 10 bps fee + 10 bps slippage per execution
- live orders: not allowed

## Implementation Must-Fix Before Full Rerun

The following items are mandatory before any 257-symbol run can be treated as
valid candidate evidence:

- implement preprocessing build and validation before strategy evaluation
- enforce canonical symbol mapping between Upbit API symbols and internal
  `BASE-KRW` symbols
- enforce multi-timeframe closed-bar availability and no-lookahead rules
- implement artifact validator with status `ready` or `fail_closed`
- implement common filter artifact loading in the lab path
- implement date-specific `entry_universe_eligible` filtering
- preserve `held_position_active` exit/risk evaluation outside Top-N
- define stop/take/trailing/max-hold execution priority and exit reasons
- distinguish historical simulated recent-window backtest from real paper run
- implement walk-forward protocol and deterministic chunk combine
- include blacklist/news/risk-defense/readiness inputs as fail-closed required
  inputs, or explicitly mark output as research-only
- record blocked signal and filter-impact summaries

## Artifact Layout

Large generated artifacts are stored outside git.

Canonical root:

```text
data/runtime/preprocessed/realistic-intraday-v1/{run_id}/
```

Review summaries are stored under:

```text
reports/realistic-intraday-v1/{run_id}/
```

Required files:

```text
manifest.json
universe/daily-entry-universe.csv
universe/symbol-entry-windows.csv
features/1m/{symbol}.csv.gz
features/5m/{symbol}.csv.gz
features/15m/{symbol}.csv.gz
features/30m/{symbol}.csv.gz
features/60m/{symbol}.csv.gz
market/market-state-1m.csv.gz
market/btc-state-1m.csv.gz
quality/data-quality-summary.csv
```

Rationale:

- `data/runtime/` is git-ignored and suitable for large local runtime artifacts.
- per-symbol shards avoid loading all 257 symbols at once.
- `csv.gz` is standard-library friendly and streamable.
- summaries in `reports/` are also git-ignored and can be regenerated.

## Manifest Schema

`manifest.json` must contain:

```text
schema_version: realistic_intraday_preprocessing.v1
status: ready | fail_closed
run_id
created_at
validator_version
code_version
git_commit
dirty_worktree
hash_algorithm: sha256
source_catalog_path
topn_plan_path
blacklist_policy_path
news_risk_policy_path
risk_defense_policy_path
readiness_signal_path
symbol_count
full_history_symbol_count
history_limited_symbol_count
start_timestamp_utc
end_timestamp_utc
rebalance_time_kst: 09:00
top_n: 50
lookback_days: 7
fee_bps: 10
slippage_bps: 10
feature_timeframes: [1, 5, 15, 30, 60]
common_filter_thresholds
required_files
input_hashes
```

If any required input is missing, stale, incomplete, degraded, or
contract-invalid, the manifest status is `fail_closed` and candidate promotion
is forbidden.

For v1, blacklist/news/risk-defense/readiness inputs may be explicit local
empty policy files. If they are missing, paper promotion is forbidden and the
run is `research_only`.

Manifest status vs run classification:

- `status=fail_closed` means preprocessing artifacts are invalid and strategy
  evaluation must not start.
- `status=ready` with one or more required policy inputs missing is not allowed.
- valid empty policy inputs are allowed and keep `status=ready`.
- a run may be classified as `research_only` when artifacts are valid but a
  later candidate/promotion requirement is incomplete.
- paper promotion requires both `status=ready` and `run_classification=paper_eligible`.

## Required Policy Input Schemas

All required policy files are JSON and must use UTC ISO-8601 timestamps with
timezone. Missing, malformed, expired, or schema-invalid policy files make the
manifest `fail_closed`.

### Blacklist Policy

Empty valid file:

```json
{
  "schema_version": "blacklist_policy.v1",
  "updated_at": "2026-06-10T00:00:00+00:00",
  "valid_until": null,
  "symbols": [],
  "reason": "empty policy"
}
```

Fields:

```text
schema_version: blacklist_policy.v1
updated_at: UTC timestamp
valid_until: UTC timestamp or null
symbols: list of internal BASE-KRW symbols
reason: string
```

Any listed symbol is blocked for new buys. Existing held positions still follow
exit/risk rules unless a separate risk-defense policy requires fail-closed exit
recovery.

### News Risk Policy

Empty valid file:

```json
{
  "schema_version": "news_risk_policy.v1",
  "updated_at": "2026-06-10T00:00:00+00:00",
  "valid_until": null,
  "windows": []
}
```

Window schema:

```text
start_utc
end_utc
symbols: list of internal BASE-KRW symbols or ["*"]
severity: low | medium | high
reason
```

New buys are blocked during windows with `severity=medium` or `severity=high`.
`low` windows are recorded but do not block by default.

### Risk Defense Policy

Empty valid file:

```json
{
  "schema_version": "risk_defense_policy.v1",
  "updated_at": "2026-06-10T00:00:00+00:00",
  "valid_until": null,
  "windows": []
}
```

Window schema:

```text
start_utc
end_utc
symbols: list of internal BASE-KRW symbols or ["*"]
action: block_new_buys | reduce_exposure | fail_closed
reason
```

`block_new_buys` blocks entries only. `reduce_exposure` keeps entries blocked
and records a required exit review reason. `fail_closed` makes paper promotion
invalid for the affected window.

### Readiness Signal

Minimal ready file:

```json
{
  "schema_version": "readiness_signal.v1",
  "updated_at": "2026-06-10T00:00:00+00:00",
  "valid_until": null,
  "ready": true,
  "reasons": []
}
```

Fields:

```text
schema_version: readiness_signal.v1
updated_at: UTC timestamp
valid_until: UTC timestamp or null
ready: boolean
reasons: list of strings
```

If `ready=false`, paper promotion is forbidden and the run classification is
`research_only` when all artifacts are otherwise valid.

## Stale Input Rules

The validation reference time is `validation_as_of_utc`.

Staleness is fixed as follows:

- preprocessing artifacts must be validated within 24 hours before a lab run
  starts
- `validated_at` later than `validation_as_of_utc` is invalid
- an artifact is stale if any source input hash differs from the manifest
- an artifact is stale if it was created before any required input
  `updated_at`
- an artifact is stale if its `schema_version`, `validator_version`, or
  `code_version` differs from the expected version for the run
- historical market data is not stale merely because wall-clock time has passed
  when `start_timestamp_utc`, `end_timestamp_utc`, source hashes, and expected
  experiment window match
- Top-N plan input is stale if its history window does not cover the
  preprocessing experiment window
- required policy files are stale if `valid_until` is not null and
  `valid_until <= validation_as_of_utc`
- required policy files are stale if `updated_at` is later than
  `validation_as_of_utc`
- readiness signal files are stale if `updated_at` is older than 24 hours before
  `validation_as_of_utc` for paper promotion

Research-only historical analysis may still read stale policy inputs for
diagnostics, but paper promotion is forbidden.

## Artifact Validator Requirements

The preprocessing validator must verify:

- all required files exist
- `manifest.json` status is `ready`
- `schema_version` matches `realistic_intraday_preprocessing.v1`
- file hashes match `input_hashes`/`required_files`
- all timestamps are UTC ISO-8601 with timezone
- rows are strictly monotonic by `symbol,timestamp_utc`
- duplicate `symbol,timestamp_utc` rows are rejected
- OHLC invariants hold: `low <= open/close <= high`
- volume and quote volume are non-negative
- NaN, inf, blank required fields, and malformed gzip are rejected
- feature shard row counts match the source 1m bar count or documented
  aggregated timeframe count
- gap-filled ratio per symbol is recorded
- stale artifact age is recorded and stale artifacts cannot support paper
  promotion
- BTC and market-state joins cover every row where paper promotion is evaluated

Validator result fields:

```text
artifact_status: ready | fail_closed
run_classification: research_only | paper_eligible
failure_reasons
validated_at
validation_as_of_utc
validator_version
```

## Universe Artifacts

### `universe/daily-entry-universe.csv`

One row per rebalance day and selected symbol.

Columns:

```text
rebalance_as_of_utc
rebalance_as_of_kst
symbol
rank
quote_volume_7d
top_n
lookback_days
eligible_start_utc
eligible_end_utc
```

### `universe/symbol-entry-windows.csv`

One row per symbol and eligibility window.

Columns:

```text
symbol
eligible_start_utc
eligible_end_utc
entry_universe_eligible
rank
quote_volume_7d
```

Rules:

- `D` entry universe is based on `D-7` through `D-1`.
- `D` entry window starts at `D 00:00 UTC`, which is `D 09:00 KST`.
- `D` entry window ends just before `D+1 00:00 UTC`.
- `entry_universe_eligible=false` blocks new buys only.
- `held_position_active=true` keeps exit/risk evaluation active regardless of
  entry eligibility.

## 1m Feature Shard Schema

`features/1m/{symbol}.csv.gz` columns:

```text
timestamp_utc
symbol
open
high
low
close
volume
quote_volume
source
entry_universe_eligible
universe_rank
universe_quote_volume_7d
tradable_bar
gap_filled_bar
liquidity_ok
spread_proxy_ok
volatility_halt_proxy
cooldown_after_spike
session_window
common_entry_allowed
common_block_reasons
blacklist_blocked
news_risk_blocked
risk_defense_blocked
readiness_blocked
rolling_quote_volume_5m
rolling_quote_volume_15m
return_1m
return_5m
range_pct_1m
spread_proxy_score
realized_volatility_15m
```

`common_entry_allowed` is true only when all common entry filters pass.

`common_block_reasons` is a semicolon-separated list from the fixed reason
vocabulary.

## Aggregated Feature Shard Schema

`features/{timeframe}m/{symbol}.csv.gz` for 5/15/30/60m:

```text
timestamp_utc
bar_start_utc
bar_end_utc
available_after_utc
symbol
timeframe_minutes
open
high
low
close
volume
quote_volume
entry_universe_eligible
common_entry_allowed
session_window
return_1
return_3
return_6
rolling_quote_volume_12
rolling_quote_volume_24
rolling_high_12
rolling_low_12
atr_proxy_12
realized_volatility_12
volume_zscore_24
range_position_24
drawdown_from_recent_high_24
bounce_from_recent_low_24
market_regime
btc_trend_state
btc_volatility_state
market_breadth_state
market_volatility_state
```

Strategy-specific filters may use these cached features but must not weaken
common filters.

Timestamp semantics:

- `bar_start_utc` is the first 1m candle in the aggregate.
- `bar_end_utc` is the last 1m candle in the aggregate.
- `timestamp_utc` equals `bar_end_utc`.
- `available_after_utc` is exactly one minute after `bar_end_utc`.
- a strategy may use an aggregated feature only at or after
  `available_after_utc`.
- entry execution occurs at the next 1m open after the signal is available.

## Common Filter Thresholds v1

These thresholds are conservative defaults for seed capital 100 and public
1-minute OHLCV-only data. They are fixed for the first valid full rerun.

### Data and Universe

```text
entry_universe_eligible: true required for new buys
held_position_active: exits always evaluated
tradable_bar: true required for new buys
gap_filled_entry_block: block new buys on gap_filled_bar=true
blacklist_policy: required; blocks new buys for listed symbols
news_risk_policy: required; blocks new buys during listed risk windows
risk_defense_policy: required; blocks new buys during listed defense windows
readiness_signal: required; blocks paper promotion if not ready
```

### Liquidity

Use quote volume in KRW.

```text
rolling_quote_volume_5m_min: 5,000,000 KRW
rolling_quote_volume_15m_min: 15,000,000 KRW
liquidity_ok: both thresholds must pass
```

Rationale: the system starts with seed 100, but poor-liquidity candles distort
market-order backtests and should not be trusted even for small size.

### Spread Proxy

```text
range_pct_1m = (high - low) / close
spread_proxy_score = range_pct_1m / max(rolling_quote_volume_5m / 100,000,000, 0.1)
spread_proxy_score_max: 0.020
spread_proxy_ok: spread_proxy_score <= 0.020
```

This is not a real orderbook spread. It is a conservative OHLCV proxy for bad
microstructure.

### Volatility Halt Proxy

```text
abs(return_1m)_max: 0.035
abs(return_5m)_max: 0.080
volatility_halt_proxy: true when either max is exceeded
```

New buys are blocked while `volatility_halt_proxy=true`.

### Cooldown After Spike

```text
spike_condition: abs(return_1m) >= 0.030 or abs(return_5m) >= 0.060
cooldown_minutes_after_spike: 10
```

New buys are blocked during cooldown. Exits are not blocked.

### BTC State

BTC-KRW state is computed from BTC 1-minute bars.

```text
btc_return_60m_danger: <= -0.015
btc_return_240m_danger: <= -0.030
btc_realized_volatility_60m_high: >= 0.030
btc_trend_filter: block alt new buys when either BTC danger return threshold passes
btc_volatility_filter: block alt new buys when BTC volatility threshold passes
```

BTC itself still uses the same BTC filters, but the block reason must record
`btc_self_risk_blocked` instead of `btc_alt_risk_blocked`.

### Market Breadth and Volatility

Market state is computed from current entry universe symbols when available.
If entry universe data is unavailable, fail closed for paper promotion.

```text
market_breadth_60m = count(symbol return_60m > 0) / eligible_symbol_count
market_breadth_min: 0.35
market_avg_abs_return_60m_high: >= 0.040
market_breadth_filter: block new buys when market_breadth_60m < 0.35
market_volatility_filter: block new buys when market_avg_abs_return_60m >= 0.040
```

### Market Regime

v1 regime is rule-based:

```text
bull: market_breadth_60m >= 0.60 and BTC return_240m > 0
bear: market_breadth_60m < 0.35 or BTC return_240m <= -0.030
high_volatility: market_avg_abs_return_60m >= 0.040 or btc_realized_volatility_60m >= 0.030
low_liquidity: median rolling_quote_volume_15m below 15,000,000 KRW
range: none of the above
```

Common blocked regimes:

```text
bear
high_volatility
low_liquidity
```

Strategies may add stricter allowed/blocked regimes.

### Session Window

KST session labels:

```text
rebalance_open: 09:00-09:29
morning: 09:30-11:59
midday: 12:00-14:59
afternoon: 15:00-17:59
evening: 18:00-23:59
overnight: 00:00-05:59
pre_rebalance: 06:00-08:59
```

v1 common session rule:

```text
block new buys in rebalance_open for first 5 minutes only: 09:00-09:04 KST
record session_window for all rows
```

Do not block overnight by default. Crypto trades 24/7; session behavior is
recorded first and can become strategy-specific later.

## Position and Portfolio Risk v1

For seed 100:

```text
max_position_notional: 25
max_total_exposure: 75
max_concurrent_positions: 3
max_symbol_positions: 1
min_cash_after_entry: 5
same_symbol_reentry_cooldown_minutes: 30
```

These limits are common risk controls. Strategies may use smaller limits but
cannot exceed them.

## Exit Risk Controls v1

Each strategy candidate must define:

```text
stop_loss_pct
take_profit_pct
max_hold_minutes
```

Optional:

```text
trailing_stop_pct
strategy_exit_signal
```

Common rule:

- exits are evaluated for held positions even when `entry_universe_eligible=false`
- gap-filled bars are not treated as normal executable liquidity
- if a stop/take threshold is crossed on a gap-filled bar, mark
  `exit_pending_gap_filled_recovery`
- execute that pending exit at the next valid `tradable_bar=true` 1m open using
  the worse of threshold price and next valid open for the position
- if required exit inputs are missing, close at the next valid tradable bar and
  mark `fail_closed_exit_recovery`

Same-candle priority:

- if stop-loss and take-profit are both touched in the same 1m candle, use the
  stop-loss first for long positions
- if trailing stop and take-profit are both touched in the same 1m candle, use
  the trailing stop first for long positions
- this conservative priority must be recorded as `same_bar_conservative_stop`

Required exit log fields:

```text
exit_reason
exit_signal_timestamp_utc
exit_execution_timestamp_utc
exit_recovery_reason
same_bar_priority_applied
```

## Strategy-Specific Filter v1

Every paper candidate must include:

```text
strategy_filter_applied: true
allowed_market_regimes
blocked_market_regimes
min_liquidity_percentile_or_absolute_threshold
max_btc_volatility_state
required_btc_trend_state
min_market_breadth
session_allowlist_or_blocklist
feature_thresholds
```

Research candidates may have incomplete strategy filters, but the report must
mark `strategy_filter_applied=false` and `paper_eligible=false`.

## Logging Requirements

Required logs:

```text
run-config.json
candidate-matrix.csv
paper-candidates.csv
research-candidates.csv
rejected-candidates.csv
strategy-review-queue.csv
blocked-signal-summary.csv
filter-impact-summary.csv
trade-ledger.csv
position-ledger.csv
equity-curve.csv
drawdown-curve.csv
walk-forward-results.csv
```

Full signal logs are optional by default because they can be large.

Required mode:

```text
signal_log_mode: summary
```

Allowed modes:

```text
summary
sampled_debug
full
```

`full` signal logging is allowed only for targeted debug runs or small symbol
subsets.

For promoted paper candidates, the run must store enough evidence to replay the
candidate:

```text
candidate-run-config.json
candidate-filter-thresholds.json
candidate-trade-ledger.csv
candidate-position-ledger.csv
candidate-blocked-signal-summary.csv
candidate-equity-curve.csv
```

## Blocked Reason Vocabulary

Common reasons:

```text
not_in_entry_universe
not_tradable_bar
gap_filled_entry_block
liquidity_blocked
spread_proxy_blocked
volatility_halt_blocked
cooldown_after_spike_blocked
btc_trend_blocked
btc_volatility_blocked
market_breadth_blocked
market_volatility_blocked
market_regime_blocked
session_window_blocked
position_limit_blocked
cash_limit_blocked
same_symbol_reentry_cooldown_blocked
strategy_filter_blocked
blacklist_blocked
news_risk_blocked
risk_defense_blocked
readiness_blocked
btc_self_risk_blocked
btc_alt_risk_blocked
```

Readiness reasons:

```text
missing_common_filter_artifact
stale_common_filter_artifact
incomplete_common_filter_artifact
contract_invalid_common_filter_artifact
missing_strategy_filter
history_limited_symbol
insufficient_walk_forward_history
```

## Candidate Promotion Gates v1

Paper candidate promotion requires all of the following:

```text
common_filter_artifact_status: ready
strategy_filter_applied: true
history_limited: false
30d net_pnl > 0
90d net_pnl > 0
180d net_pnl > 0
365d net_pnl >= 15
365d return_on_seed >= 15%
worst_max_drawdown <= 0.15
365d trade_count >= 50
walk_forward_positive_ratio >= 0.60
walk_forward_min_net_pnl >= -3
recent_dry_run_net_pnl >= 0
recent_dry_run_trade_count >= 1
profit_factor >= 1.20
win_rate >= 0.42
single_trade_net_pnl_share <= 0.35
```

Metric definitions:

- `net_pnl` is expressed in seed currency units where start equity is 100.
- `return_on_seed = net_pnl / start_equity`.
- `trade_count` in promotion gates means completed round trips, not individual
  buy/sell executions.
- `win_rate` is winning round trips divided by completed round trips.
- `profit_factor = gross_profit / abs(gross_loss)` over completed round trips.
- `single_trade_net_pnl_share` is max absolute round-trip net PnL divided by
  absolute total net PnL; if total net PnL is zero, the gate fails.
- `recent_dry_run_*` in v1 means a historical simulated recent-window backtest,
  not real paper trading. Reports must label it
  `simulated_recent_window`, and it cannot be described as real dry-run success.

Research candidate criteria:

```text
common_filter_artifact_status: ready
365d net_pnl > 0 or walk_forward_positive_ratio >= 0.50
worst_max_drawdown <= 0.25
365d trade_count >= 20
```

If fewer than 3 paper candidates pass, decision is:

```text
fallback_to_strategy_review
```

The review queue must rank failures by:

```text
score
rejection_reasons
filter impact
regime weakness
next_rehypothesis_action
```

## Data Limits and Fail-Closed Rules

- history-limited symbols can be evaluated for research but cannot become paper
  candidates in v1
- missing BTC state blocks paper promotion
- missing market breadth/volatility blocks paper promotion
- missing entry universe flags block new buys and paper promotion
- missing feature shards block strategy execution
- stale artifact timestamps block paper promotion
- missing blacklist/news/risk-defense/readiness policy inputs block paper
  promotion

## Walk-Forward Protocol v1

Walk-forward is fixed as:

```text
fold_count: 4
mode: rolling chronological test folds
parameter_fitting: not allowed inside evaluation folds
candidate_generation_data: must be recorded
evaluation_data: must be later than or disjoint from generation data when
  parameter fitting is used
```

For initial rule-based candidates with fixed parameters, folds are chronological
equal-sized evaluation folds over the available period. If future parameter
search is added, candidate generation and evaluation periods must be separated
and recorded.

## Deterministic Chunk Combine

Chunk outputs must include:

```text
chunk_index
symbol_offset
symbol_count
candidate_count
completed_symbol_count
failed_symbol_count
failure_reasons
artifact_manifest_hash
```

Combine rules:

- failed chunks make the combined report `fail_closed`
- duplicate `candidate_id,symbol` rows are rejected
- sorting is deterministic by score descending, then candidate_id, then symbol
- combined `symbol_count` must equal the expected tracking universe count for
  paper promotion
- partial combined reports may be research-only but cannot promote paper
  candidates

## Execution Performance

The implementation must support:

```text
1-2 local lanes
symbol-level checkpointing
resume by completed shard/report detection
chunk combine command
```

A full rerun must not start until preprocessing artifacts pass validation.

## First Valid Rerun Command Shape

The first valid rerun must follow this order:

```text
1. build preprocessing artifacts
2. validate preprocessing artifacts
3. run realistic intraday lab using artifacts
4. combine chunks
5. generate candidate matrix and review queue
6. run verify and review-gate
```

No strategy result before step 2 is paper-candidate evidence.
