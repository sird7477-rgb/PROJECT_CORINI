# Phase 1 Baseline

This repository does not currently have an `(old)/` archive like the stock
trading reference project. The active baseline is therefore this document plus
`AGENTS.md`, `docs/WORKFLOW.md`, `docs/phase-1-prd.md`, and
`docs/phase-1-test-spec.md`.

## Starting Assumptions

- The product is an automatic crypto trading system.
- Phase 1 targets local reproducible backtesting only.
- The implementation starts from deterministic dummy 1-minute OHLCV data.
- Crypto markets are 24/7, but exchange-specific maintenance and symbol status
  can interrupt tradability.
- Real exchange API integration is deferred.
- Real orders, account actions, and secrets are out of scope.

## Conservative Conflict Handling

When requirements conflict or are ambiguous:

- choose lower exposure
- skip the trade rather than forcing a signal
- prefer read-only over state-changing behavior
- prefer backtest/paper evidence over live assumptions
- document the reason before implementation depends on the decision

## Initial Risk Controls

Future paper/live designs must include:

- mode gate: `backtest`, `paper`, `live-readonly`, `live-trading`
- exchange and symbol allowlist
- max order notional
- max open position
- max orders per period
- max daily loss
- stale-data guard
- duplicate-order guard
- cooldown
- kill switch
- credential redaction

## Data Assumptions

Initial 1-minute bar fields:

- `symbol`
- `timestamp`
- `open`
- `high`
- `low`
- `close`
- `volume`
- `quote_volume`
- `source`
- `ingested_at`

Data is invalid when required fields are missing, OHLC relationships are
impossible, volume is negative, timestamps are duplicated, or timezone handling
is unclear.

## Direction Changes

This baseline is not absolute. If tests, implementation constraints, or user
decisions show a better path, update current docs and tests before depending on
the changed behavior.
