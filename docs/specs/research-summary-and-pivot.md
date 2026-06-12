# Research Summary (v1 -> Round 4) and Pivot Options

A single-source overview of the intraday-alpha research program, its decisive
negative result, the durable assets it produced, the key learnings, and the
candidate directions for the next phase.

## 1. Objective and constraints
- Build a reproducible local backtest and find a deployable edge for a RETAIL
  automated bot on Upbit KRW SPOT.
- Hard constraints: spot only (no shorting, no derivatives), ~20bps conservative
  round-trip cost (10bps fee + 10bps slippage), 1-minute OHLCV for 257 KRW coins
  over 365 days (+ BTC/market state), RAM-constrained single machine.

## 2. Timeline of what was done
1. Resumable preprocessing + artifact-validated lab; full 257x365 v1 run -> 0 paper
   candidates (fallback_to_strategy_review).
2. Trade-level study (152,971 round trips): entry edge directionless (~33% win),
   reward<=risk+cost; cost is the binding constraint.
3. v2 data-driven candidates (asymmetric R/R, contrarian, range-only, new
   range_fade): losses shrank, per-trade expectancy stayed negative (~-0.11).
4. Stop-sensitivity, exit-structure (fixed vs trailing vs stagnation), and
   per-symbol volatility-scaled exits: reduce loss, never reach positive.
5. Portfolio backtests: negative; the eye-catching +50% was a 17.7x leverage
   artifact (concurrency conflated with exposure).
6. Deep research (26 sources, adversarial verification): independently confirmed
   cost is the wall; documented edges live at horizons/venues/costs unreachable at
   retail Upbit spot; "survives cost" claims for lead-lag/cross-coin/OFI/funding
   were refuted.
7. Multi-persona design panels (5 volume personas, 4 risk/portfolio personas) to
   stress hypotheses and the portfolio result.
8. Event / edge-frontier studies: the only GROSS signal was a market-wide
   capitulation bounce (alt fast drop + BTC drop -> short bounce), strongest in
   FAST (15-30m) drops; v2 round showed +2.38% net under flat slippage.
9. Round 4 validation (the decision round): see section 3.

## 3. Decisive findings (the convergent truths)
- **No cost-surviving, OOS-stable edge exists in 1m OHLCV / turnover signals** for
  this venue/scale/cost: rule-based, contrarian, event-conditioned, dry-up, and
  cross-sectional turnover all fail out-of-sample after realistic cost.
- The only gross signal (capitulation bounce) DIES under Round-4 realism: with
  tiered crash slippage (0.12-0.40 x drop) + stop + chronological OOS, per-trade
  NET = -0.08%/train, -0.26%/test; episode-level mean -0.034% (t=-0.11, 95% CI
  includes 0); no-leverage fixed-episode-exposure portfolio ~ +0.3%/yr (flat). The
  +2.38% was an optimistic-slippage artifact; a BTC-stabilization gate made it
  worse.
- Volume diversifier track failed out-of-crash on all three sub-hypotheses
  (spike-buy -0.40% n=222k; dry-up->expansion -0.22..-0.44% n=641; cross-sectional
  factor -0.40% n=30k).
- Decision matrix C-fail x V-fail -> **NO-GO, no real capital** (see
  realistic-intraday-round4-decision.md).

## 4. Durable assets
- `corini/` package: data contract, dummy data, validator, preprocessing
  (resumable, atomic), artifact validator, realistic intraday lab (full v1 spec:
  common filters, entry-universe/held-position, multi-timeframe signals, paper
  gate, strategy filters, trailing/stagnation exits), deterministic combine,
  charts.
- `scripts/`: full-run orchestration, trade-pattern extraction, statistical edge
  study, portfolio backtest, stop/exit/vol-scaled experiments, event studies,
  Round-4 validation suite.
- `docs/specs/`: v1 preprocessing/gate spec, Round-4 plan, Round-4 decision.
- 77 unit tests; verify.sh and (env-permitting) review-gate pass.
- Outputs under git-ignored reports/; 34GB 1m source under reports/ (ignored).

## 5. Key learnings (carry forward)
- COST is the binding constraint at intraday horizons; a ~0.05% gross edge cannot
  beat a 0.2% round-trip. Any new direction must either earn >> cost per trade or
  trade far less often.
- VOLUME spikes mark events, not direction, and ARE the slippage moments; buying
  them loses net.
- The unit of independence for crash-conditioned signals is the EPISODE (~37/yr),
  not the trade; correlation makes apparent samples ~4x smaller.
- Backtests must enforce capital (no leverage artifacts), use OOS holdouts,
  state-dependent slippage, and episode-level significance, or they mislead.
- Measure edge first (forward-return / conditional expectancy), then build a
  strategy — not the reverse.

## 6. Pivot options for the next phase
The program above exhausted intraday directional alpha on OHLCV/turnover at this
venue. Genuinely different directions, ranked by feasibility with EXISTING data:

- **P1 Longer horizon (swing/position).** Abandon intraday; test daily / multi-day
  momentum, trend-following, and mean-reversion by resampling the 1m data to
  daily bars. RATIONALE: the cost wall that killed every intraday idea becomes
  negligible at daily+ horizons (few trades vs large moves). Cheapest, highest-
  value pivot using data we already have. STRONGLY RECOMMENDED first test.
- **P2 Non-directional / allocation objective.** Systematic accumulation (DCA),
  periodic rebalancing / risk-parity across the universe, or volatility-targeted
  allocation. Goal shifts from alpha to robust, low-turnover portfolio construction
  (cost-light). Buildable on existing data; modest but real, defensible objective.
- **P3 New data program (needs collection first).** Order-book L2 / trade ticks
  (microstructure), funding-rate / perp-spot basis (requires derivatives venue),
  cross-exchange / kimchi-premium (requires global price feed), on-chain /
  sentiment. These are where the literature says real edge plausibly remains, but
  each is a data-acquisition-first project and several are out of retail reach.
- **P4 Different venue / instrument.** Move off Upbit spot to a venue with
  shorting + derivatives (enables funding/basis capture, market-neutral, the short
  side of the documented patterns). Larger scope; changes the constraint set.

Recommendation: start the pivot with **P1 (longer-horizon)** — it directly attacks
the one thing that beat us (cost) and uses data already in hand, so it is the
fastest way to learn whether a deployable edge exists at all for this account.
