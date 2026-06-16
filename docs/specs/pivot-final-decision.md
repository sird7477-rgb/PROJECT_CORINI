# Pivot-Phase Final Decision (P3a kimchi premium + P4 market-neutral feasibility)

This closes the "do everything feasible" pivot phase. Two remaining structural
unlocks were tested with REAL newly-collected data and a market-neutral simulation
on existing data. Both fail out-of-sample. The program-wide NO-GO now rests on a
structural finding, not just the long-only-spot constraint.

## What was newly executed this phase
1. **P3a Kimchi premium (real data).** Collected Binance daily USDT closes for 27
   alts + BTC (cached) and aligned to our 366-day Upbit KRW daily closes. Computed
   two premiums:
   - BTC-relative cross-exchange premium: premium_i = (KRW_i/USDT_i)/(KRW_BTC/USDT_BTC) - 1.
   - TRUE absolute market-wide kimchi premium via the Upbit USDT-KRW pair (no
     external FX feed needed): premium = (BTC_KRW/USDT_KRW)/BTC_USDT - 1.
2. **P4 feasibility (market-neutral on existing data).** Dollar-neutral long-short
   (long top quintile / short bottom quintile, weekly rebal, 20bps/side) on daily
   cross-sectional signals: 7d/30d momentum, 7d reversal, cross-exchange premium.
   This is exactly the beta-removed condition a shorting venue (P4) would provide.

## Results
### P3a kimchi premium -- NO OOS-stable edge
- Absolute market-wide premium magnitude in this sample is tiny: range
  [-0.49%, +0.69%], median -0.01% (no 2017/2021-style large premium present).
- Cross-sectional premium-reversion long-short: train -0.226%/day, test
  +0.546%/day -> sign FLIPS train<->test (not stable).
- Market premium tercile -> forward 7d EW-alt NET: the classic "high premium ->
  pullback" hypothesis is NOT supported; test actually showed high-premium with the
  best forward return (+1.57%, win63%), reversing train -> unstable.
- The only "benefit" was a defensive overlay (cash when premium is high): train
  -70.2%->-49.7%, test -32.6%->-23.3%. But that is generic EXPOSURE REDUCTION in a
  bear market (already captured by P2's BTC-trend defensive overlay), not a
  premium-specific alpha, and it is confounded (any rule that sits in cash 1/3 of a
  -70% market "helps").

### P4 market-neutral feasibility -- NO signal is positive AND OOS-stable
    signal   train       test
    mom7     +21.3% S1.00  -20.5% S-1.84   <- sign flips
    mom30    -34.4%        -8.1%           <- consistently negative
    rev7     -42.2%        +5.3%           <- sign flips (mirror of mom7)
    premium  -8.0%         -8.5%           <- consistently negative
- Every signal either flips sign across the OOS split (mom7/rev7 -- mirror images,
  the textbook signature of regime luck rather than edge) or is consistently
  negative (mom30, premium).
- Removing beta (the proposed P4 unlock) does NOT reveal cross-sectional alpha
  underneath. There is nothing for a shorting venue to harvest from these signals.

## Decision
- **P3a: NO-GO** as an alpha/timing edge. The kimchi premium here is too small and
  its directional sign is not OOS-stable. Keep only the (generic) defensive-overlay
  insight already documented under P2.
- **P4 directional/cross-sectional thesis: NO-GO.** Market-neutral does not unlock
  positive expectancy from this signal set; the NO-GO is structural to the signals,
  not merely to the long-only constraint. P4's ONLY remaining rationale would be
  **funding-carry / basis (P3b)** -- a non-directional INCOME mechanism independent
  of signal alpha -- which still requires a derivatives venue + new data and was not
  contradicted here (it was simply not testable on spot OHLCV).

## Cost-side door (maker execution) -- also closed
Every backtest assumed a 20bps taker round trip. The break-even analysis
(scripts/cost_breakeven.py, recovering gross = stored-net + 0.002) showed that at
0bps, 58 feature buckets are OOS-persistent positive-gross -- i.e. cost, not signal
absence, was the binding wall. The large break-evens (BTC<=-2% bounce, 30-53bps)
are illusory (state-dependent crash slippage 0.12-0.40x the drop >> 20bps, already
shown fatal in Round 4). But the MILD mean-reversion family (return_5m in
[-2%,-0.5%], break-even 6-15bps) fires in normal volatility and looked rescuable by
cheaper maker execution.

scripts/maker_fill_sim.py tested this honestly: limit buy at close[i], fills only if
a later bar's low reaches it (adverse selection), Upbit-like 10bps fee + 5bps taker
exit slip, OOS train/test. Result:
- Maker helps as predicted: ~+0.08%/trade better than taker in BOTH halves
  (slippage saving + dip capture). Cost WAS the binding constraint. Confirmed.
- Adverse selection is negligible here (93% fill; the at-close limit fills readily
  after a dip), so it is not the killer for this signal.
- BUT the signal is STILL not OOS-stable: maker net = -0.01% train (t -6..-12) vs
  +0.02% test (t +8..+17). The sign FLIPS. Two oppositely-signed "significant"
  results across the split = spurious significance from autocorrelation, not edge.
=> Even with the cost wall lowered by maker execution, the mild mean-reversion
signal has no deployable, OOS-stable expectancy. The cost-side door is closed too.

## ADVERSARIAL RE-AUDIT (2026-06-12) -- the NO-GO was over-claimed; partial RETRACTION
A 5-persona adversarial review of the whole program surfaced convergent, verified
defects. The intraday quantitative evidence is NOT trustworthy as originally stated;
re-verification is in progress. Findings:

1. DATA CONTAMINATION (verified, severe for intraday). The 1m source is REAL Upbit
   data (not synthetic, not mass collection failure) but these alts trade SPARSELY at
   1-minute resolution: gaps are scattered (median run 2 min, tens of thousands of
   them) and `--fill-missing-candles` fabricated a flat O=H=L=C, volume=0 bar for
   every no-trade minute. The edge study keeps only "full_history" symbols, and those
   are a MEDIAN 73% gap-filled. None of edge_study.py / round4_crash_validate.py /
   event studies / the daily pivots filtered these bars. Effect on INTRADAY studies:
   forward returns over fill regions are mechanically 0 -> pinned to -cost, producing
   the t=-1700 "no edge" cells (false confidence) AND smearing real moves across
   stale bars (could hide a real edge). The 1m edge study, Round 4 per-trade numbers,
   and maker_fill_sim v1 are contaminated and must be re-run on REAL prints only.
   Effect on DAILY studies (P1/P2/P4/P3a): ROBUST -- daily resampling washes the 1m
   gaps out (daily-close staleness median 0 min, mean ~2 min, since coins still trade
   ~600x/day), so the daily-horizon conclusions stand.

2. "SIGN-FLIP closed the cost door" was an ARITHMETIC ARTIFACT (verified). The maker
   sim's GROSS was positive in BOTH halves (train +0.142%, test +0.175%); the net
   "flip" only happened because a flat 15bps cost straddles that 13-17.5bps gross
   band. At a maker round-trip <= ~12-13bps both halves go net-positive. The cost door
   is NOT cleanly closed. Counter-caveat: the 93% fill / ~0 adverse selection is itself
   suspect (an at-close limit after a dip is near-marketable), so realistic trade-
   through fills + a deeper passive limit must be tested before claiming the edge.

3. STATISTICS were invalid: t-stats ignored day/episode/cross-coin clustering
   (overstated ~2-3 orders of magnitude); a single 60/40 split cannot establish "no
   stable edge"; "sign-flip = autocorrelation" conflates non-stationarity with
   autocorrelation; power/MDE was never reported, so "no edge" only ever meant "no edge
   above an (unstated) ~0.1-0.6%/trade detection floor at the honest effective N."

CORRECTED RE-TESTS COMPLETED (de-contaminated, honest stats) -- intraday NO-GO
CONFIRMED, not overturned. The re-audit proved the original EVIDENCE was contaminated/
artifactual, but the corrected evidence reaches the same conclusion for sound reasons:
- maker_walkforward.py (REAL prints, strict trade-through fills, 5 folds, day-clustered
  SE): the mild mean-reversion signal's true GROSS is NEGATIVE -- pooled -0.107%/trade,
  day-clustered t=-10.4, negative in ALL 5/5 folds, at both an at-close and a deeper
  passive limit. Real fill rate is 45% (not the artifactual 93%), and adverse selection
  is brutal once trade-through is required: taker-on-filled -0.112% vs taker-on-all
  +0.090% = -0.202%. The passive limit fills exactly the losers. MDE(3SE)=0.031%, so we
  had the power to detect a 3bp edge and there is none. Both execution paths fail: taker
  gross +0.09% < 20bps cost; maker gross negative via adverse selection.
- edge_study.py --real-only (broad, 160 full-history symbols, REAL prints): "POSITIVE
  PERSISTENT EDGES: NONE." Every standard bucket is net-negative (~ -cost) in both
  train and test. Mild dips (return_5m/return_1m[-2..-0.5%]) are the LEAST negative
  (~-0.16%) -- a tiny real gross edge, still sub-cost -- consistent with the maker
  result. The ONLY positive-test cell is market_regime[high_volatility] (test +1.25%
  h30 t+30) but it is train-NEGATIVE (-0.46% t-12): this is the capitulation bounce,
  already killed in Round 4 by episode-level significance (~37 independent crash
  episodes/yr, not thousands of bars -> t collapses) and crash slippage (0.12-0.40x the
  drop > the gross bounce). Its train-/test+ flip is regime luck across ~37 episodes.
Daily-horizon NO-GO (no long-only spot alpha; only the P2 preservation overlay) stands
and was never contaminated.

UNTESTED HIGH-VALUE DIRECTIONS the panel flagged -- NOW ALL TESTED (2026-06-12):
- D1 path-dependent first-touch / MFE-MAE bracket expectancy on the mild-dip family
  (real prints, calm/normal vol): NO-GO. MFE (+1.36%) ~ MAE (-1.24%) -- symmetric, no
  harvestable asymmetry; P(target first) 50% at tau=0.5% (need >70%), worse for larger
  tau; bracket net -0.18%/trade, day-clustered t=-34/-26, MDE 0.015%. The fixed-horizon
  mean was NOT hiding a bounce path; the path is directionless. Path door closed.
- D2 per-coin train->test persistence (real prints, h30): NO-GO. Weak heterogeneity
  exists (Spearman rho +0.23-0.25; top-decile beats random baseline by +0.02 to
  +0.06%) but the best subset is STILL net-negative OOS (-0.17 to -0.22%). Pooling hid
  no tradeable subset -- just coins all losing to varying degrees.
- D3 regime-conditional momentum (daily, gated to BTC 30d trend up): NO-GO. Even in the
  btc_up regime, momentum/trend forward-7d is negative in train (-4.3 to -4.8%) and
  ~flat/mixed in test, because "BTC 30d up" in this bear sample is bear-market bounces
  (bull traps), not real bull. Momentum needs a true bull (confirmed by D4's 2020-21
  sub-period), so the deployable form is the defensive overlay, not momentum-timing.
- D4 defensive overlay across a FULL 2020-2022 cycle (real Binance daily): a real but
  MODEST risk-management effect, NOT the "deployable Calmar 1.87 product" first claimed.
  An adversarial verification + stress-test (defensive_robustness.py) corrected the
  over-claim: (a) NO look-ahead bug (positively confirmed -- lag=0 would give Calmar
  11.7; reported 1.87). (b) The specific 1.87 is NOT robust: across trend-window x
  rebalance, EW-defensive Calmar ranges [0.02, 3.28] and only 15/24 configs beat EW-BH
  (0.83) -- at DAILY rebalance it is mostly WORSE than buy-hold. (c) Block-bootstrap
  (21d blocks): EW-defensive Calmar 2.07 [0.26, 7.81] vs EW-BH 0.80 [-0.43, 5.42] -- CIs
  OVERLAP, so the edge is NOT statistically separable on a single 3-year path. (d)
  Absolute +609% is survivorship-inflated (Binance API lacks delisted coins). The ROBUST
  core that survives all this: trend-gating reliably REDUCES DRAWDOWN -- in all three
  years EW-defensive maxDD < EW-BH maxDD (2020 64->31%, 2021 63->22%, 2022 69->44%) with
  comparable/better CAGR. So it is a sensible drawdown-control overlay (risk-managed
  beta), magnitude not pin-downable, NOT a proven alpha. Earlier "Calmar 1.87 / dominates
  all / deployable cross-cycle product": RETRACTED.
- D3 correction: the one-line "negative even in btc_up" was WRONG -- the btc_up TEST half
  has positive cells (mom_neg +0.089%, below_ma50 +0.317%, both larger-n), but those are
  the ANTI-momentum legs, so the momentum thesis still fails; honest statement is "no
  same-sign-positive momentum signal in btc_up," not "all negative."

NET: the panel's alpha-hunting gaps (D1/D2 verified solid; D3 momentum fails though not
uniformly negative) all confirm NO-GO. The one positive, D4, survives only as a modest
drawdown-control overlay once stress-tested -- a reminder that the ONE favorable result
got asymmetric (too-lenient) scrutiny until it was held to the same bar as the NO-GOs.

## Program-wide bottom line (intraday re-verified on de-contaminated data)
Across intraday (v1/v2/exits/portfolio/events/Round 4), daily horizon (P1),
allocation (P2), kimchi premium (P3a, real data), and market-neutral long-short
(P4 feasibility): **no cost-surviving, OOS-stable directional or cross-sectional
edge exists in this universe/data.** The honest action is NOT to deploy directional
capital. The only durable, defensible artifact is a capital-PRESERVATION rule (the
P2 BTC-trend defensive overlay), which reduces bear-market drawdown but does not
generate alpha. Any genuinely new attempt must change the inputs (a non-directional
income mechanism like funding-carry on a derivatives venue, or richer data /
different venue), not re-mine 1m spot OHLCV.
