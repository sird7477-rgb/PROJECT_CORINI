# Phase 1 Development Index

Phase 1의 목표는 코인 자동매매 시스템의 첫 실행 가능한 기반을 만드는 것이다.
도착지는 실거래가 아니라 재현 가능한 로컬 백테스트다.

## Status

- phase: phase-1 local backtest scaffold
- app code: started
- default stack: Python standard library + unittest; pytest is optional when installed
- DB: deferred until implementation chooses whether local files or Postgres are
  needed
- trading mode: backtest only
- live trading: blocked by default
- default seed: 100
- default start equity: 100
- default conservative cost model: 10 bps fee and 10 bps slippage per execution
- baseline strategy: deterministic SMA cross strategy selected by Codex for
  framework validation only; it is not a profitability claim
- implemented research-derived strategies: deterministic DCA, Swing, and Grid
  backtest modules
- implemented analysis-only research input: synthetic cross-venue arbitrage
  premium scan
- implemented read-only market data contract: deterministic adapter test double
  with fail-closed readiness validation
- implemented CSV historical data intake: local CSV to `MinuteBar` with explicit
  timezone handling and data quality reports
- implemented public market-data adapter scaffold: Bithumb public 1-minute
  candles, read-only only, no credentials, tests use fake payloads only
- latest approved public collection: BTC-KRW 7 days, 10,080 normalized 1-minute
  bars, 4 gap-filled no-trade minutes, analysis-only backtest reports
- implemented universe policy: Top-N controls new entries only; tracking
  universe is the union of all symbols that entered Top-N during the experiment
  window and must be retained for exits
- implemented research-cycle gate: market pattern analysis, strategy candidate
  matrix, walk-forward rows, simulated dry-run rows, and fallback decision
- implemented Ralph prelive hardening gate and Upbit 365-day Top-N planning
- primary read-only exchange target: Upbit public market data
- latest Upbit public collection: BTC-KRW, ETH-KRW, XRP-KRW 90 days, raw
  payloads preserved, 129,600 normalized 1-minute bars per symbol, 10 bps fee
  and 10 bps slippage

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

- Live exchange choice is not confirmed; read-only Phase 1 market data is
  proceeding with Upbit first and Bithumb as secondary comparison.
- Bithumb MCP vs full-code adapter choice is deferred until after Phase 1
  backtest validation and a separate read-only market-data plan.
- Persistence choice is not confirmed.
- Fee/slippage is conservatively fixed for Phase 1 defaults at 10 bps fee and
  10 bps slippage per execution; funding assumptions remain unconfirmed.
- Gemini shared research link could not be read from this environment; paste or
  export the content before relying on it as evidence.
- Strategy research HTML was provided locally and summarized in
  `docs/research/coin-trading-strategy-decision.md`.

These blockers do not prevent Phase 1 documentation and local dummy-backtest
scaffold work.

## Latest Implementation Checkpoint

- Added `corini/` Python package for 1-minute OHLCV bars, deterministic dummy
  data, validation, SMA-cross strategy, backtest execution, and report writing.
- Added DCA backtest support with fixed interval/fixed notional local buys,
  ending mark-to-market report fields, and no live order surface.
- Backtest defaults now apply conservative execution costs: 10 bps fee and 10
  bps slippage per execution, with tests guarding the default.
- Added common risk config and Swing backtest support with bounded position
  sizing, stop-loss, take-profit, max-hold exits, and deterministic local
  reports.
- Added Grid backtest support with explicit price band, grid count, order
  notional, max inventory notional, open slot tracking, and deterministic local
  reports.
- Added strategy comparison runner for SMA-cross, DCA, Swing, and Grid on the
  same deterministic seed/config. Output is explicitly marked `analysis_only`
  and is not live readiness or profitability evidence.
- Added synthetic cross-venue premium scan for arbitrage research. It records
  synchronized domestic/foreign prices, FX rate, premium threshold counts, and
  is explicitly not executable arbitrage or live readiness evidence.
- Added read-only market data intake contract with deterministic adapter test
  double and fail-closed readiness checks for stale, incomplete, degraded,
  rate-limited, clock-drift, timezone-invalid, and contract-invalid batches.
- Added CSV historical data intake support. CSV rows are normalized into
  `MinuteBar`, naive timestamps are rejected unless `--csv-timezone UTC|KST` is
  explicitly set, and a data quality report is written before backtest output.
- Added Bithumb public candle adapter scaffold for future approved read-only
  historical/recent market-data collection. The adapter has no credential,
  account, balance, order, withdrawal, leverage, or margin surface, and tests
  use injected fake payloads instead of network.
- Added Bithumb public candle pagination support. The adapter formats `to` as
  KST after live diagnosis showed UTC-formatted `to` created page gaps.
- Added Upbit public candle adapter as the primary read-only market-data path,
  plus multi-symbol collection for benchmark symbols.
- Added `corini.research` support for data-driven pattern analysis, candidate
  generation, walk-forward scoring, and simulated parallel dry-run rows.
- Added code-driven Ralph loops, prelive readiness checks, Top-N manifests,
  storage estimates, and daily quote-volume collection planning.
- Added explicit missing-candle gap fill for historical public candle datasets:
  previous close, zero volume, `:gap-filled` source suffix, and
  `gap_filled_count` in data quality reports.
- Added `docs/specs/universe-selection-policy.md` and `corini.universe` support for
  point-in-time Top-N selection without future leakage. Top-N is now split into
  `entry_universe` for new buys and `tracking_universe` for ongoing position
  management.
- Added `data/README.md` and `data/normalized/.gitkeep`; raw/runtime market data
  remains git-ignored.
- Added `docs/specs/market-data-readonly-plan.md` to define the provider/MCP gate
  before any real read-only exchange integration.
- Added `tests/` coverage for seed determinism, validator positive/negative
  cases, deterministic SMA/DCA/Swing/Grid backtest reports, fee/slippage
  impact, invalid DCA/Swing/Grid/risk config, and Phase 1 live order surface
  guard.
- Report writers now include strategy-specific scalar config fields in CSV/text
  output while preserving the minimum common report fields.
- Updated `scripts/verify.sh` so test discovery runs with pytest when present
  and falls back to Python unittest when pytest is not installed.
- Older local smoke commands are covered by unit tests and report artifacts.
- Upbit public benchmark collection command:
  `python -m corini.cli --data-source upbit-public --symbols BTC-KRW,ETH-KRW,XRP-KRW --history-days 7 --strategy all --start-equity 100 --output-dir reports/phase-1-upbit-public-3x7d --request-delay-seconds 0.12 --fill-missing-candles`
- Upbit public 90-day benchmark collection command:
  `python -m corini.cli --data-source upbit-public --symbols BTC-KRW,ETH-KRW,XRP-KRW --history-days 90 --strategy all --start-equity 100 --output-dir reports/phase-1-upbit-public-3x90d --request-delay-seconds 0.12 --fill-missing-candles`
- Research-cycle smoke command:
  `python -m corini.cli --strategy research-cycle --research-data-dir reports/phase-1-upbit-public-3x90d --start-equity 100 --output-dir reports/phase-1-research-cycle-3x90d --walk-forward-folds 3 --dry-run-bars 1440`
- Ralph prelive hardening command:
  `python -m corini.cli --strategy ralph --research-data-dir reports/phase-1-upbit-public-3x90d --start-equity 100 --output-dir reports/phase-1-ralph-3x90d --walk-forward-folds 3 --dry-run-bars 1440 --top-n 50 --topn-history-days 365 --topn-lookback-days 7 --topn-rebalance-days 1 --ralph-max-iterations 3`
- Upbit Top-N daily planning command:
  `python -m corini.cli --strategy upbit-topn-daily-plan --top-n 50 --topn-history-days 365 --topn-lookback-days 7 --topn-rebalance-days 1 --request-delay-seconds 0.12 --output-dir reports/phase-1-upbit-topn-daily-plan-365d`
- Last approved Upbit collection result:
  `reports/phase-1-upbit-public-3x90d` contains 129,600 normalized 1m bars per
  symbol from 2026-03-09 to 2026-06-07 UTC with 10 bps fee and 10 bps
  slippage. Gap-filled candles: BTC 346, ETH 377, XRP 336. All naive strategies
  were net-negative; Grid was least bad by net PnL and drawdown. Grid net PnL:
  BTC -3.16324948, ETH -6.01840621, XRP -4.69458229. Output remains
  `analysis_only`.
- Last approved public collection result:
  `reports/phase-1-bithumb-public-7d` contains 10,080 normalized BTC-KRW 1m
  bars from 2026-05-31T02:06:00+00:00 to 2026-06-07T02:05:00+00:00, with 4
  gap-filled candles. Output remains `analysis_only` and is not live readiness
  or profitability evidence.
- Last research-cycle result:
  `reports/phase-1-research-cycle-3x90d` tested 3 candidates over BTC/ETH/XRP
  walk-forward folds and simulated dry-run rows. No candidate passed the
  research gate; decision is `fallback_to_strategy_review`.
- Last Ralph prelive hardening result:
  `reports/phase-1-ralph-3x90d` produced a Top-N tracking manifest and strategy
  review queue from the 90-day BTC/ETH/XRP dataset. Final decision is
  `fail_closed_strategy_review`: no candidate passed, actual history is 89
  days, tracking universe is 3 symbols, and worst drawdown exceeded the prelive
  gate.
- Last Upbit Top-N daily planning result:
  `reports/phase-1-upbit-topn-daily-plan-365d/upbit-topn-daily-plan.json`
  scanned 263 KRW markets for 365 days with 0 failures. Top-50 entry history
  created a 257-symbol tracking union, 26 minute-collection batches, and an
  estimated 365-day 1-minute normalized plus raw storage footprint of about
  79.2555 GiB. This is collection planning evidence only; prelive research
  still requires normalized 1-minute bars for the full tracking universe.
- Last Upbit Top-N minute collection result:
  257/257 tracking symbols collected; catalog reports 0 missing, 160
  full-history symbols, and 97 history-limited symbols.
- Last catalog strategy-lab readiness result:
  `reports/phase-1-strategy-lab-top20-tail30d-v4-readiness` reused the
  257-symbol/365-day catalog, 20 selected research symbols, 20 strategy
  hypotheses, 1,200 walk-forward rows, and 400 simulated dry-run rows. It
  selected 5 symbol-scoped valid candidates and 5 universe-scoped research
  candidates. All 5 valid candidates passed the dry-run readiness screen;
  output remains `analysis_only` and only promotes to parallel paper dry-run.
- Last candidate chart result:
  `reports/phase-1-strategy-lab-top20-tail365d-charts-v1` contains SVG graphs
  and a CSV summary for all 10 selected candidates using the 365-day catalog
  data, 10 bps fee, and 10 bps slippage.
- Last multi-period lab result:
  `reports/phase-1-multi-period-lab-257x365d-v1/combined` evaluated 8
  prior selected/research base candidates across all 257 catalog symbols with
  30/90/180/365-day checks, 4-fold walk-forward, recent dry-run, 10 bps fee,
  and 10 bps slippage. It selected 3 paper candidates and 10 research/fallback
  candidates; output remains `analysis_only` and only promotes to parallel
  paper dry-run.
- Last regime-adaptive lab result:
  `reports/phase-1-regime-adaptive-lab-257x365d-v1/combined` classified 257
  catalog symbols into 4h regimes and tested the 3 paper candidates with
  regime gates. All 3 candidates remained paper candidates; NEAR reduced MDD
  with lower net PnL, SUI blocked dead-market losses, and CBK was unchanged.
- Superseding intraday backtest standard:
  the prior 4h candidate path is no longer valid as a pre-live candidate
  source because it does not match the intended 1m operational execution
  model. New candidate extraction must use `realistic-intraday-lab`: 1m source
  data, closed 1/5/15/30/60m signal bars only, next-1m open execution,
  conservative fee/slippage, stop/take/max-hold checked on the 1m path, and no
  4h signal candidates. Any candidate set that does not pass this path remains
  `analysis_only` and falls back to strategy review.
- Last realistic intraday probe:
  `reports/phase-1-realistic-intraday-lab-257x365d-v1/probe-1symbol-allcandidates`
  evaluated 12 newly defined intraday candidates on one full-history catalog
  symbol with the new execution model. It selected 0 paper candidates and 5
  research candidates, with decision `fallback_to_strategy_review`. The probe
  runtime was 86.8 seconds for one symbol, so the 257-symbol run must be
  executed as a long-running 1-2 lane chunked job and then combined with
  `realistic-intraday-combine`.
- Universe/rebalance checkpoint:
  `docs/specs/realistic-intraday-universe-and-rebalance.md` records that the
  257-symbol set is a Top-50 point-in-time tracking union, not the daily entry
  universe. The realistic intraday lab still needs to apply date-specific
  `entry_universe` filters before full candidate promotion can be treated as
  policy-complete. The same document now fixes the 20 common backtester filters
  required before another 257-symbol strategy rerun can be treated as valid
  candidate evidence, including `entry_universe_eligible` for new buys and
  `held_position_active` for strategy-specific ongoing tracking. It also fixes
  the strategy-specific filter layer and persistence/review-log policy:
  reproducibility data and logs are stored, while secrets, account identifiers,
  real balances, real order payloads, and personal data are never stored.
- Preprocessing/gate spec checkpoint:
  `docs/specs/realistic-intraday-preprocessing-and-gates-spec.md` fixes the v1
  artifact layout, common filter thresholds, strategy filter requirements,
  logging requirements, blocked reason vocabulary, candidate promotion gates,
  and fail-closed rules. A full 257-symbol rerun is not valid paper-candidate
  evidence until preprocessing artifacts pass this spec.
- Subagent audit checkpoint:
  A two-lane review found must-fix gaps before implementation: canonical Upbit
  symbol mapping, multi-timeframe feature availability, artifact validator
  rules, stop/take same-bar priority, gap-filled exit recovery, walk-forward
  protocol, dry-run terminology, blacklist/news/risk-defense/readiness inputs,
  deterministic chunk combine, and current lab promotion-gate weakness. These
  are now captured in the v1 preprocessing/gate spec and must be implemented
  before another full rerun is considered valid candidate evidence.
- Subagent consensus loop:
  A second-pass review reduced remaining spec blockers to stale-input rules and
  required policy input schemas. The v1 preprocessing/gate spec now fixes
  `validation_as_of_utc`, 24-hour validation/readiness freshness, hash/version
  stale checks, historical market-data staleness semantics, and JSON schemas for
  blacklist, news-risk, risk-defense, and readiness-signal inputs.
- Current consensus:
  Two independent review lanes returned `NO_MUST_FIX` on the updated v1
  preprocessing/gate spec. Remaining items are implementation tasks, not spec
  blockers: centralized `run_classification=paper_eligible` validation,
  deterministic stale-policy tests with injected `validation_as_of_utc`, policy
  window validation, and replacing or downgrading the legacy catalog-direct
  realistic lab path to research-only.
- Ralph implementation plan:
  `docs/specs/realistic-intraday-ralph-plan.md` defines the implementation phases,
  completion conditions, required reports, 1-2 lane full-run plan, and
  non-negotiable safety rules for the realistic intraday v1 Ralph run.
- Realistic intraday v1 implementation checkpoint:
  the code now has a `realistic-preprocess -> realistic-validate-artifacts ->
  realistic-artifact-lab -> realistic-intraday-charts` path. The artifact
  validator checks schema/version/hash/policy/readiness freshness and fails
  closed. The artifact lab consumes only validated `features/1m/*.csv.gz`
  shards, gates entries through `entry_universe_eligible`,
  `common_entry_allowed`, BTC state, and market state, and keeps catalog-direct
  realistic intraday lab output marked as `catalog_direct_legacy_research_only`.
  Held positions continue to be tracked on the 1m path after entry regardless
  of later Top-N eligibility.
- Realistic intraday v1 smoke evidence:
  `realistic-preprocess` with `--preprocess-max-bars-per-symbol 1440` produced
  `data/runtime/preprocessed/realistic-intraday-v1/smoke-realistic-v1-small`
  with `artifact_status=ready` and `run_classification=paper_eligible`.
  `realistic-validate-artifacts` passed on that manifest. `realistic-artifact-lab`
  produced one matrix row and `fallback_to_strategy_review` for the one-symbol,
  one-candidate smoke. `realistic-intraday-charts` produced Korean SVG/HTML
  graph outputs for cumulative return, 1,000,000 KRW seed-equity change, trade
  count, and held-position changes.
- Resumable preprocessing + performance checkpoint:
  `corini/realistic_preprocessing.py` now supports symbol-level resume. Each
  symbol is trusted only when all five feature shards already exist, and shard
  writes are atomic (temp file then `os.replace`) so a crashed run never leaves a
  half-written shard that resume would trust. On resume the 1m shard is read back
  to rebuild the global market/BTC state without recompute/rewrite. CLI exposes
  `--preprocess-no-resume`. Speed/memory: gzip `compresslevel=1` with `mtime=0`
  (decompressed content stays byte-identical, so determinism holds), faster
  manual-split catalog CSV parsing, `RawBar` slots, and per-symbol release plus
  `gc.collect()`. Measured full-history cost dropped from ~137.7s to ~100s per
  symbol; per-symbol Python peak is ~0.66GB tracked. New unit tests cover resume
  reuse determinism and rebuild-on-missing-shard.
- Full-run execution checkpoint:
  the 257-symbol artifact build was started as a long-running background job
  (`run_id=realistic-v1-full-257x365`, `--research-max-symbols 300`, resume on).
  Until it finishes and validates `ready`, no new paper-candidate claim is valid.
  Remaining pipeline: validate -> chunked artifact lab -> deterministic combine
  -> candidate matrix/review queue -> graphical report -> verify/review-gate.
- Paper-gate + strategy-filter implementation checkpoint:
  the artifact lab now applies the full v1 paper-candidate promotion gate
  (`PaperGateThresholds`): 365d net_pnl >= 15, return_on_seed >= 15%, worst
  drawdown <= 0.15, completed round trips >= 50, 30/90/180d net all > 0,
  walk-forward positive ratio >= 0.60 and min net >= -3, profit_factor >= 1.20,
  win_rate >= 0.42, single-trade net-PnL share <= 0.35, dry-run non-negative,
  not history-limited, and strategy_filter_applied. `_simulate_candidate` now
  emits completed round-trip metrics (win_rate, profit_factor, gross
  profit/loss, single-trade share). A per-family strategy-filter layer restricts
  entries to allowed market regimes using the real per-timestamp market-state
  artifact and records `strategy_filter_applied`; the legacy catalog-direct path
  stays `strategy_filter_applied=false` and research-only. New tests cover the
  round-trip metrics and the strengthened gate.
- Graphical report checkpoint:
  `corini/realistic_intraday_charts.py` now renders a fuller human report on a
  1,000,000 KRW seed scale: per-candidate equity curves, cumulative return, max
  drawdown, round-trip trade count, win rate, concurrent held-position changes,
  rejection-reason frequency, and a key-metrics table with the paper-gate
  decision banner in `index.html`.
- Full-run memory hardening checkpoint:
  the artifact lab now uses slotted `FastMinuteBar`/`AggregatedBar` and a single
  lean BTC/market state pass (`_artifact_state_and_regime`) that builds the
  common-allowed timestamp set and regime map without materializing full CSV row
  dicts. `scripts/run_realistic_full_lab.py` runs each symbol chunk in a fresh
  subprocess so the OS reclaims memory between chunks; on this ~15.7GB host with
  often <2GB free, an in-process chunk loop OOM-killed the run at a chunk
  boundary after chunk 0. The runner is resumable: completed chunk report
  directories are skipped on rerun. Preprocessing resume was also validated end
  to end after a forced reboot (243 reused + 14 processed, artifact `ready` /
  `paper_eligible`).
- Trade-level pattern + v2 hypothesis checkpoint:
  the v1 257-symbol full run returned `fallback_to_strategy_review` (0 paper / 10
  research; 0 of 1,920 full-history candidates cleared the 15% return bar).
  `scripts/extract_trade_patterns.py` analysed 152,971 completed round trips and
  found: (a) reward<=risk+cost — avg take +0.209 vs avg stop -0.288 needs ~58%
  win rate but actual was ~33%; (b) entry edge is directionless (~31-35% win
  across every session/liquidity/volatility/timeframe bucket), so filtering can't
  fix it; (c) the only relative edge is contrarian (mean_reversion 44.7%,
  exhaustion-fade 40%), range regime (35.3% vs bull 30.2%), buying weakness, and
  longer holds. `hypothesis_candidates_v2()` encodes these: asymmetric
  reward:risk (take >= ~2.5x stop), contrarian/range-only entries, a new
  `range_fade` mechanic (buy near rolling low), and a pullback R/R-fix control;
  selectable via `--candidate-set v1|v2|all`. Run as a parallel artifact-lab pass
  over the same artifacts. Outputs and the trade-pattern tables live under the
  git-ignored reports tree.
- Statistical edge-study checkpoint:
  v2 vs v1 comparison showed v2 cut losses (avg net -8.8 -> -3.6, winners 5.4% ->
  18%) purely by trading less, but per-trade expectancy stayed negative (v1
  -0.110, v2 -0.114 seed units/round trip), walk-forward persistence was near
  zero, and symbol trade-count correlated -0.95 to -0.99 with net (the system
  trades most where it loses most). Portfolio aggregation cannot rescue a
  negative, non-persistent per-trade expectancy. `scripts/edge_study.py` measures
  this directly: net forward returns (next-open entry, h-min exit, 20bps cost) at
  5/15/30/60m, conditional mean per entry-feature bucket, train(60%)/test(40%)
  split; an edge must beat cost AND keep sign out-of-sample. This reframes the
  search from guess-a-strategy-then-backtest to measure-edge-first.
- Round 4 decision checkpoint (NO-GO):
  `docs/specs/realistic-intraday-round4-decision.md` records the final, money-
  saving negative result. The market-wide capitulation bounce (the only gross
  signal) does NOT survive Round 4: with tiered crash slippage + stop +
  chronological OOS, per-trade NET was -0.08%/train and -0.26%/test, episode-level
  mean -0.034% (t=-0.11, 95% CI includes 0), and a no-leverage fixed-episode-
  exposure portfolio returned ~+0.3%/yr (flat); the Round-2 +2.38% was an
  optimistic-slippage artifact and the BTC-stabilization gate made it worse. The
  volume-diversifier track failed on all three sub-hypotheses out-of-crash
  (spike-buy -0.40% n=222k; dry-up->expansion -0.22..-0.44% n=641; cross-sectional
  turnover factor -0.40% n=30k). Decision matrix C-fail x V-fail -> NO-GO, no real
  capital. Conclusion: under ~20bps retail Upbit-spot cost there is no cost-
  surviving, OOS-stable edge in 1m OHLCV / turnover signals; remaining avenues
  (order-book microstructure, funding/basis, cross-exchange, on-chain) require a
  new data-collection program. Round 4 research scripts: scripts/round4_volume.py,
  round4_v7_dryup.py, round4_v6_xsection.py, round4_crash_validate.py.
- Spec/plan doc location:
  the realistic-intraday and market-data spec/plan docs were moved under
  `docs/specs/` (the doc-budget exempt content area already used for
  `universe-selection-policy.md` and `market-data-schema.md`) to keep the
  guidance budget reserved for actual guidance docs.
- Last local focused verification before project verify:
  `python -m unittest discover -s tests` passed with 67 tests after adding the
  realistic artifact validator, artifact lab, replay log, market/BTC-state gate,
  and Korean chart checks.
- Last project verify:
  `./scripts/verify.sh` passed after the realistic intraday lab update.
- Last review-gate:
  `./scripts/review-gate.sh` passed after the realistic intraday lab update.
- Current system direction: full-coded core first; Upbit is primary read-only
  data target, Bithumb remains a secondary comparison/MCP candidate.

## Index Update Rule

Update this file when phase status, blockers, accepted scope, verification,
review-gate state, next actions, or promotion/fallback gates change.
