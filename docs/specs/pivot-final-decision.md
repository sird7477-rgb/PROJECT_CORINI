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

## Program-wide bottom line (unchanged and now reinforced)
Across intraday (v1/v2/exits/portfolio/events/Round 4), daily horizon (P1),
allocation (P2), kimchi premium (P3a, real data), and market-neutral long-short
(P4 feasibility): **no cost-surviving, OOS-stable directional or cross-sectional
edge exists in this universe/data.** The honest action is NOT to deploy directional
capital. The only durable, defensible artifact is a capital-PRESERVATION rule (the
P2 BTC-trend defensive overlay), which reduces bear-market drawdown but does not
generate alpha. Any genuinely new attempt must change the inputs (a non-directional
income mechanism like funding-carry on a derivatives venue, or richer data /
different venue), not re-mine 1m spot OHLCV.
