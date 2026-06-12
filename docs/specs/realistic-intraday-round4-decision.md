# Round 4 Decision — NO-GO (honest negative result)

Date: 2026-06-12. Decision: **NO-GO to live and to paper.** No strategy found in
this research program survives realistic cost out-of-sample. This is the decisive,
documented negative result the Round 4 plan was designed to produce. It protects
real capital.

## What was tested (full program)
On 1-minute OHLCV for 257 Upbit KRW coins over 365 days (+ BTC/market state),
retail-scale spot, ~20bps base round-trip cost:
- v1: 12 rule-based intraday candidates (breakout/momentum/pullback/mean-reversion/
  volume-spike), full 257x365 artifact lab -> fallback (0 paper; 0 of 1,920
  full-history candidates cleared the 15% bar).
- Trade-level study (152,971 round trips): reward<=risk+cost; entry edge directionless
  (~33% win across all buckets); cost is the binding constraint.
- v2 data-driven candidates (asymmetric R/R, contrarian, range-only, range_fade):
  cut losses but per-trade expectancy stayed negative (-0.11 seed units/trade).
- Stop / exit-structure / volatility-scaled-exit experiments: reduce loss, never
  reach positive expectancy.
- Portfolio aggregation: negative; the apparent +50% was a 17.7x leverage artifact.
- Deep research (literature, 26 sources, adversarial verification): independently
  confirmed cost is the binding constraint; most documented edges live at horizons/
  venues/cost regimes unreachable at retail Upbit spot; "survives cost" claims for
  lead-lag / cross-coin / OFI / funding were refuted.
- Event studies: the only GROSS signal was a market-wide capitulation bounce (alt
  fast drop + BTC drop -> short bounce). Round 2 showed +2.38% net (flat slippage).

## Round 4 validation (the decision round)
The Round 4 controls (insisted on by the multi-persona reviews) dismantled the
remaining hope:

**4-C crash-bounce, OOS + realistic execution:**
- With TIERED crash slippage (0.12-0.40 x drop by liquidity) + a -3% stop + a
  chronological OOS split, per-trade NET was -0.078% (train) / -0.263% (test).
- Episode-level (the correct unit; ~37 independent crash episodes/yr): mean
  -0.034%, SE 0.301%, t=-0.11, 95% CI [-0.62%, +0.56%] -> includes zero.
- Fixed episode-exposure portfolio (E=10%, no leverage): +0.32%/yr, ~flat.
- BTC-stabilization entry gate made it worse (-0.38%): waiting forfeits the
  V-bottom. => The Round-2 +2.38% was an artifact of optimistic flat slippage;
  under realistic crash slippage the edge is statistically indistinguishable from
  zero.

**4-V volume diversifier (all three sub-hypotheses fail out-of-crash):**
- Abnormal-turnover spike buy: -0.40% net out-of-crash (win 22%, n=222k); the only
  positive cell is the BTC-crash column = the crash edge re-skinned (double-count).
- Dry-up -> first expansion (early entry): -0.22% to -0.44% net out-of-crash (n=641).
- Cross-sectional abnormal-turnover factor (top vs bottom decile, 15m grid):
  -0.40%/grid everywhere including out-of-crash (n=30k).

## Decision matrix outcome
4-C FAIL and 4-V FAIL -> **C✗ V✗ -> honest negative result: stop, no real money.**

## Conclusion
For a retail-scale automated bot on Upbit KRW SPOT under ~20bps round-trip cost,
there is **no cost-surviving, out-of-sample-stable edge in 1-minute OHLCV or
turnover-derived signals** (rule-based, contrarian, event-conditioned, or
cross-sectional). A tiny gross signal exists in market-wide capitulations, but
realistic crash-time slippage consumes it. Cost — not signal discovery — is the
wall, confirmed empirically and in the literature.

## Legitimate remaining avenues (all require NEW DATA / a different program)
These are out of scope for the current OHLCV dataset and were explicitly flagged
by the deep research as the only places real edge plausibly lives:
- L2 order-book / trade-tick microstructure (needs ms-latency + depth data; HFT-
  adjacent, likely out of reach at retail scale anyway).
- Funding-rate / perp-spot basis (needs derivatives; not Upbit-spot).
- Cross-exchange / kimchi-premium (needs global price feed + transfer infra;
  capital-control constrained).
- On-chain / sentiment / event data.
- Lower-cost execution (maker/limit/post-only) to shift the cost wall — but the
  edges themselves were ~zero gross out-of-crash, so cost reduction alone does not
  manufacture an edge.

Any of these is a new data-collection-first research program, not a tweak to the
present pipeline. Absent that, the correct action is to NOT deploy capital.

## What was delivered (durable value)
A reproducible research pipeline (preprocessing, artifact-validated lab, event/
edge studies, portfolio and risk tooling), an exhaustive, cost-realistic, out-of-
sample-tested evaluation, and a documented, money-saving NO-GO. Outputs live under
the git-ignored reports/ tree; all scripts are committed.
