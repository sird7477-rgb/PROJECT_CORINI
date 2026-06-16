# Funding-Carry Study + Project-Wide Final Conclusion

The exhaustive search for a deployable retail edge (Upbit KRW spot frame) ended by testing
the one genuinely NON-directional mechanism (cash-and-carry funding harvest) with real
multi-year data, and by re-testing every prior direction on upgraded data (6y multi-cycle
Binance 1m incl. ORDER FLOW). This documents the funding-carry result and the overall map.

## Funding carry (P3b) -- the one positive, with hard limits
Delta-neutral long-spot / short-perp harvests funding (short receives when funding>0). Data:
Binance perp funding 2019-2026 (69 coins), perp+spot daily, perp 1m for liquidation.
- Naive (funding only): CAGR +8.5%, but REGIME-DEPENDENT (bull +20/+43%/yr, bears negative).
- Funding-regime SELECTION (hold only coins with trailing funding>0): CAGR +13%, all years
  positive -- selection dodges the bear-negative funding.
- REALISTIC (+ basis P&L: spot_ret - perp_ret): CAGR +15.2%, MDD 1.6%, Sharpe 5.12, +159%
  over 6.75y, positive EVERY year 2019-2026. Basis even helped in the 2026 crash (perp dumped
  below spot -> short gained).
- INTRADAY LIQUIDATION (perp 1m): squeezes (perp intraday up >1/L) hit 0.35%/1.47%/7.77% of
  held coin-days at L=3/5/10. CROSS-MARGIN (spot collateralizes short) survives -> Sharpe ~5
  holds. ISOLATED leverage BLOWS UP: L=3 -84%, L=5/L=10 -100%. So it only works cross-margined
  / unlevered -> capital-intensive, ~15%/yr ceiling, cannot be levered.
- HARD BLOCKER (venue): KR retail cannot legally access crypto perp futures -- Binance/Bybit
  restricted under FSC; 17 foreign exchanges blocked 2025; domestic (Upbit/Bithumb) spot-only.
  So this real edge is NOT deployable in the project's KR-retail frame.

## Re-test campaign on upgraded data (all NO)
With 6y multi-cycle Binance 1m + order flow + daily MA + triple-barrier + meta-label + the
pre-registered protocol (purge/embargo, day-block bootstrap, shuffle, sealed holdout):
- #1 spike-AVOID overlay: NO (de-risking on vol kills the upside; crypto's biggest UP days are
  also high-vol days). trend_def 0.97 Calmar vs trend_def+spike 0.28.
- #2 taker-flow as trend confirmer: NO (flow gate cuts good trends; momentum subsumes flow;
  Calmar 0.92->0.38, MORE whipsaw).
- #3 meta-label stop-filter: NO (can't predict which entries stop; top10% target-rate 31->35%,
  net stays -0.22%; predicting stop=predicting direction=same wall).
- #4 allocation (risk-parity/vol-target) multi-cycle: NO (all <= EW buy-hold; only the trend
  overlay improves Calmar -- already known).
- COMBINATION (the CART tree itself = 15-feature combo): IS +0.48% -> OOS +0.05%, t=0.4.
  Bagged ENSEMBLE (15 trees): OOS +0.08%, t=1.8 -- improved but STILL below the t>3 bar.
  Tree's only positive branch is the capitulation bounce (ret60<=-9% -> buy). Order flow was
  NOT even selected by the tree. Holdout never unsealed (validation failed the bar).

## Program-wide final map
1. DIRECTIONAL / PATTERN / COMBINATION alpha: NONE. Every angle (intraday rules, capitulation
   bounce, cross-sectional, kimchi, market-neutral, maker/cost, path-dependent, per-coin,
   regime momentum, order flow, MA position, breakout, spikes, meta-label, ensemble) fails
   OOS after cost. Confirmed on de-contaminated real-print data with honest clustered stats.
2. RISK-MANAGED BETA: the BTC-trend defensive/long-flat overlay reduces drawdown across cycles
   (multi-cycle Calmar ~0.9-1.0 vs buy-hold ~0.3) -- real but not alpha, and needs a secular
   uptrend to make money (loses less in bears, doesn't profit in them).
3. NON-DIRECTIONAL INCOME: funding carry is real (cross-margined Sharpe ~5, ~15%/yr) but
   unleverable (squeeze liquidation) and venue-blocked for KR retail.

## Honest bottom line
There is NO deployable directional alpha for a KR-retail spot bot in this universe/cost/venue.
The durable, honest assets are: (a) a capital-PRESERVATION rule (trend overlay), and (b) a
rigorous, reproducible NO-GO map that prevents deploying capital into strategies that don't
work. The one positive non-directional edge (funding carry) is real but inaccessible from the
KR-retail frame. Profiting inside a sustained bear, long-only spot, is structurally impossible;
it requires shorting (venue-blocked) or an edge that does not exist after cost.
