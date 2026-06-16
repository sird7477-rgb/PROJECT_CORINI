# Pattern-Mining PRE-REGISTRATION (frozen before any OOS look)

Purpose: a theory-free statistical mine of Binance 1m data for a cost-surviving, tradeable
pattern, designed by a 3-persona panel (financial-ML / trader / skeptical statistician).
This document is the PRE-REGISTRATION: the label, split, features, rigor, and decision bar
are fixed HERE, before looking at validation/holdout results, to prevent data-snooping.
Any change after seeing OOS numbers invalidates the holdout. Default conclusion = no edge
until the protocol says otherwise.

## 1. Data and temporal split (FROZEN)
- Source: Binance 1m klines, 2020-01 .. 2026-05 (~77 months), 75-coin universe; coins enter at
  their listing date (early years have fewer coins -- ~11 pre-2019, ~48 pre-2021 -- recorded,
  not back-filled). Real prints only (is_real=true & volume>0). Daily 2017-2026 for context.
- Fields incl. ORDER FLOW: taker_buy_base/quote, trades (the genuinely new inputs).
- Split (chronological; 5y extraction strictly separated from selection and final test):
  - TRAIN (mine):            2020-01-01 .. 2024-12-31  (~5 years)
  - VALIDATION (select):     2025-01-01 .. 2025-08-31  (~8 mo)
  - SEALED HOLDOUT (1 shot): 2025-09-01 .. 2026-05-31  (~9 mo)
- Purge + embargo of >= H minutes at every split seam (labels whose holding window crosses a
  seam are dropped; embargo after each block).

## 2. Primary label (FROZEN): volatility-scaled TRIPLE-BARRIER net return
Resolution of the panel's tension (statistician favored low-knob fixed-horizon; ML/trader
favored tradeable barriers): use a vol-scaled triple-barrier (tradeable) but enforce ALL
anti-overfit rigor below. Fixed-horizon return is kept only as a SECONDARY confirmation.
- At each entry bar i (info <= close of i), entry executes at open[i+1] (no look-ahead).
- vol = realized 1m volatility known at entry (e.g. EWMA of |1m ret|, ~45m half-life, or
  atr_proxy_12). Strictly pre-entry.
- Barriers (asymmetric 1.5:1):
  - tau_up   = clamp(1.5 * vol_scaled, 0.010, 0.05)
  - tau_down = clamp(1.0 * vol_scaled, 0.007, 0.025)
  - HARD FILTER: drop the event if tau_up < 0.006 (target must be >= ~3x the 20bps cost).
  - vertical time limit H = 120 min (PRE-REGISTERED). Allowed alternatives (max 2): H=60, H=240.
- First-touch on REAL bars only. SAME-BAR TIE (low<=-tau_down AND high>=tau_up) -> STOP first
  (conservative). 
- Exit fills / cost (20bps is the optimistic floor; survivors re-tested with this realistic model):
  - target leg: limit fill at +tau_up, maker fee (~1bp); require a 1-tick buffer beyond.
  - stop leg:   -tau_down - slippage(10bps) - gap-through (worse of barrier vs next real print); taker.
  - timeout:    market at open of bar i+1+H; taker.
- Target value y_i = net realized return of the barrier trade (side=+1 long-only first pass).
  CART regression minimizes variance of net tradeable PnL.

## 3. Features (FROZEN; pre-entry information ONLY)
ret_1m/5m/15m/60m, realized vol_15m/60m, quote-volume z (vs 60m), taker_buy_ratio,
taker_buy_ratio_15m, trades z (vs 60m), rel-return vs BTC 60m, minute-of-day.
FORBIDDEN as features: anything from the forward/label window (MFE, MAE, forward vol,
time-to-target), whole-sample normalization, survivorship-curated target encodings.

## 4. Path diagnostics (logged, NOT features): MAE, MFE, time-to-target, exit reason,
hold minutes, MFE/MAE ratio. Used for stop-sizing analysis and exit-mix sanity only.

## 5. Sampling & one-account realism (FROZEN)
- De-overlap: per coin, NON-OVERLAPPING trades (after entry, jump cursor to the exit bar).
- Portfolio/eval: MAX_CONCURRENT positions = 5 (sensitivity 3/10), drop excess by deterministic
  priority (strongest predicted), log skipped count. Fixed-fractional sizing, one equity curve.
- Statistical study (significance of the raw edge) may use strided overlapping samples WITH
  uniqueness weighting; the GO/NO-GO decision is on the non-overlapping, concurrency-capped run.

## 6. Significance & controls (FROZEN)
- Inference unit = a DAY across all coins. Day-block bootstrap (resample whole days x full
  cross-section) for net-PnL CIs; report effective sample size N_eff (uniqueness-based).
- Two-way clustered (day x coin) t-stat as cross-check (necessary, not sufficient).
- SHUFFLE control: rerun the full pipeline with train target shuffled -> must find NO edge at
  the same thresholds (placebo false-positive baseline). Also block-shuffle returns control.
- Multiplicity: label/horizon menu capped at M=6 (1 primary + 2 alt horizons + 2 barrier
  variants + 1 path-ratio). Correct across all with Benjamini-Yekutieli FDR <= 5%; report
  Deflated Sharpe (trials = labels x configs) and PBO < 5%.

## 7. DECISION BAR (FROZEN; all must pass, in order)
1. Net expectancy per trade >= ~1.5x margin above the 20bps cost (works only at zero cost = dead).
2. Validation: day-block-bootstrap one-sided p < 0.01 for net PnL; survives BY-FDR <= 5%; DSR > 0;
   PBO < 5%; N_eff reported and non-trivial.
3. Shuffle/placebo controls find NOTHING at these thresholds.
4. Stability: sign + rough magnitude hold across sub-periods and the majority of coins (not 1-2
   names), and across the allowed H alternatives.
5. SEALED HOLDOUT: unseal once, run the single pre-committed model+label; require replication
   (same sign, >= ~60% of validation effect) with block-bootstrap p < 0.05. One shot; failure =
   dead, and the holdout is NOT reused for the next candidate.

Miss any step -> pattern is noise; default "no edge" stands. Given the program's null history,
the expected outcome is death at step 2 or 3; that is the protocol working.

## 7b. Stationarity diagnostics (ADDED -- regime-drift defense)
Market regimes differ greatly across 2020-2026; a pattern is only trustworthy if it is
STABLE across years and regimes (else it is regime-specific or non-stationary). These run on
the train/validation zone (2020 .. 2025-08); the sealed holdout discipline is unchanged.
- PER-YEAR WALK-FORWARD: for each year Y in 2020..2024, train the tree on year Y alone and
  evaluate its strategy net on year Y+1 (and an expanding-window variant: train <=Y, test Y+1).
  Report a train-year x test-year edge table. Sign-flips / collapse across years => the pattern
  is non-stationary and NOT robust, regardless of pooled significance.
- MONTHLY REGIME BREAKDOWN: classify each calendar month by BTC monthly return -- UP (>+5%),
  DOWN (<-5%), SIDEWAYS (between). Tag each trade by its month's regime and report the strategy
  net edge separately in up/sideways/down months. Tells whether the edge is regime-specific.
- A pattern advances to the sealed holdout ONLY if it is positive in the MAJORITY of years AND
  not confined to a single regime (in addition to the section-7 bar).

## 7c. Abnormal pump/dump separation (ADDED -- the double-edge of crypto)
Big abnormal spikes are BOTH the main risk (caught wrong = wiped out) and the main prize
(caught right = large gain). They must be SEPARATED from normal-regime patterns (regardless
of year/regime), or they contaminate the normal edge and distort significance.
- DETECTION: a bar is an abnormal SPIKE if |5m return| >= max(K_SPIKE * vol_scaled, ABS_FLOOR),
  with K_SPIKE ~ 5 (sigma) and ABS_FLOOR ~ 0.03 (3%). Classify pump (up) vs dump (down).
  Optionally require a volume/trades surge too. Detection uses info up to the spike bar.
- NORMAL MINE: EXCLUDE entries that occur during/at an abnormal spike (and tag them), so the
  triple-barrier "normal pattern" edge is measured clean of fat tails. This is the "eat the
  normal edge well" track.
- ABNORMAL-EVENT STUDY (separate), two questions:
  - AVOID: when a spike hits an open position, what is the tail-loss distribution; does the
    stop protect or gap THROUGH it (state-dependent crash slippage 0.12-0.40x the move MUST be
    applied); does de-risking / not-entering in elevated-vol windows improve net.
  - CATCH: after a detected pump/dump, is the forward 5/15/30/60m move predictable
    (continuation vs reversion), conditioned on the spike's ORDER FLOW (taker-buy ratio),
    volume/trades, and idiosyncratic-vs-market-wide -- evaluated per year/regime, OOS, with
    spike-state slippage. HONEST PRIOR: low -- entering on the spike is the worst-fill moment
    (volume spike = the slippage moment); the capitulation-bounce (dump->bounce) already died
    under crash slippage + episode clustering. Avoiding is likely more valuable than catching.
- Episode clustering applies hard here (spikes are few independent events/yr); report
  independent-event counts, not raw bar counts.

## 8. Implementation notes
- Pure Python (no numpy/sklearn; 32-bit). Hand-rolled CART regression (variance-reduction
  splits via per-feature sort + prefix sums), depth ~4, min-leaf sized for N_eff.
- Heavy subsampling for tractability is allowed in the STUDY pass; the eval/decision pass uses
  non-overlapping trades (naturally far fewer).
- Script: scripts/data_mine_tree.py (to be rewritten to this spec). Outputs under reports/.
