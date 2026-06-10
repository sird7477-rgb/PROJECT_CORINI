# Universe Selection Policy

This document defines how symbol universes are selected for historical
backtests. It prevents look-ahead bias and survivorship bias from entering
strategy comparisons.

## Core Rule

Do not use full-period future volume to choose a historical universe.

For any backtest period, the tradable universe must be one of:

1. an explicit static list chosen before the period begins, or
2. a point-in-time rolling selection that uses only data available before each
   rebalance timestamp.

## Static Universe

Allowed for early Phase 1 experiments:

- `BTC-KRW`
- `ETH-KRW`
- `XRP-KRW`

This is a benchmark/debug universe, not a market-wide strategy claim.

## Rolling Top-N Universe

When using "top volume" symbols, selection must be:

- based on `quote_volume`
- computed from normalized `minute_bars.v1`
- computed using only candles before `as_of`
- parameterized by `lookback_days`
- recorded with `as_of`, `lookback_days`, `top_n`, selected symbols, and
  volume totals

Default future candidate:

- `top_n = 50`
- `lookback_days = 7`
- rebalance interval: daily

## Entry vs Tracking Universe

Top-N selection controls new entries only.

If a symbol is already held and later drops out of the Top-N entry universe, the
backtest must still track it until the position is closed.

Definitions:

- `entry_universe`: symbols eligible for new positions at a rebalance timestamp
- `tracking_universe`: all symbols that need price data for open-position
  management, risk checks, and exits

For a historical Top-N experiment, the collection universe should include:

- every symbol that enters Top-N at least once during the experiment window
- any symbol held by the simulated portfolio until its exit timestamp

This means a Top-N backtest should usually collect the union of all point-in-time
Top-N memberships over the period, not only the Top-N membership on the final
day.

Recommended default:

- universe drop means "no new buys"
- existing positions continue until normal exit, stop-loss, take-profit,
  max-hold, or an explicit forced-exit policy

Forced exit on universe drop is allowed only when the report explicitly records
that policy and includes turnover/fee impact.

## Collection vs Backtest Universe

Collection may use a broader source universe than a backtest consumes.

Examples:

- collect current KRW market metadata for discovery
- collect fixed benchmark symbols for early tests
- later collect all current KRW markets only as raw historical inventory

Backtest reports must state the universe mode:

- `static_benchmark`
- `point_in_time_quote_volume`
- `point_in_time_quote_volume_with_tracking_union`
- `current_snapshot_inventory_only`

`current_snapshot_inventory_only` must not be used as evidence for historical
strategy performance across earlier periods.

## Implementation

Code location:

- `corini.universe.UniverseSelectionConfig`
- `corini.universe.select_top_quote_volume_universe`

The implementation ignores bars at or after `as_of` to avoid future leakage.
