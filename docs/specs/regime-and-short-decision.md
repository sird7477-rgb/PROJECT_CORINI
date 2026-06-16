# Regime-Criterion + Short-Leg Decision (multi-cycle, Binance daily 2017-2026)

Context: the long-only-spot program reached a NO-GO; the user opened the door to LIMITED
shorting (futures) IF a bear-detection criterion is solid. We collected ~8.5y Binance
daily (75-symbol universe, multi-cycle) and tested both the criterion and the short leg.

## What was tested
- scripts/regime_criterion.py: 9 bear/regime criteria on BTC daily, evaluated across
  2017-2026 and per-year: whipsaw flips, long/flat Calmar vs buy-hold, bootstrap CI, and
  the off-day mean return (does the market actually fall when the criterion says bear?).
- scripts/short_backtest.py: a whipsaw-controlled (band/hysteresis) FAST signal (BTC vs
  MA50) driving LONG/SHORT vs LONG/FLAT on the EW basket and BTC, with realistic turnover
  cost and funding parameterized in {-15%, 0, +10%}/yr (perp not collected).

## Findings
### The regime criterion has a fundamental reliability-vs-predictiveness tension
- FAST signals (ma50, mom60) give the best long/flat Calmar (0.86-0.95 vs buy-hold 0.28)
  and slightly NEGATIVE off-day returns (shortable-ish) but WHIPSAW (156-170 flips).
- RELIABLE signals (multi_confirm 50 flips, dead_cross 18 flips) have POSITIVE off-day
  returns (+0.11% to +0.20%/day): when they finally confirm "bear", the crash is over and
  the market is bouncing -> they LAG and would short the bottom.
- So there is NO criterion that is both reliable AND predictive of further downside.

### The short leg LOSES vs cash in every configuration (the decider)
long/short Calmar < long/flat Calmar for every band and asset, even at optimistic +10%
funding, and long/short has HIGHER drawdown (short squeezes in crypto's violent bear
rallies). Per-year: shorting helped only 2022 (-34%->-2%) but hurt 2018 (-42->-47),
2025-26 (-53->-58 / -14->-26), and all bull years (2020 +162->+60, 2021 +1226->+773).

EW band 2%: long/flat CAGR 62% MDD 71% Calmar 0.87  vs  long/short(fund 0) CAGR 40%
MDD 86% Calmar 0.46.

## Decision
- SHORT LEG: NO-GO. Regime-timed shorting is strictly worse than going to cash. Crypto
  bear rallies (short squeezes) crush trend-following shorts; fast signals whipsaw into
  them, reliable signals lag into them. Limited shorting via this approach does not help.
- THEREFORE perp/funding/OI collection is NOT justified for this strategy -> SKIPPED.
  (Re-open only if a genuinely PREDICTIVE forward-downside signal is found, which the
  directional-alpha work already showed does not exist in OHLCV/turnover.)
- DEPLOYABLE ARTIFACT: the LONG/FLAT trend overlay (hold basket when BTC fast trend up,
  else cash). Multi-cycle validated 2017-2026: Calmar ~1.0 (buy-hold 0.28), MDD 90%->67%.
  It is risk-managed beta / capital preservation, NOT alpha and NOT bear-market profit.

## The honest answer to "profit IN a bear?"
Structurally unavailable here: long-only spot has no cost-beating bounce edge (proven),
and regime-timed shorting loses to squeezes (proven). The system's role is to PARTICIPATE
in bull/recovery and PRESERVE (go to cash) in bear -- profit comes across the cycle, not
inside the downtrend. Collected data: Binance daily 2017-2026 (kept, drives this overlay);
Binance 1m 3y (collecting, for long-leg execution realism); Upbit (long-leg venue). Perp:
not needed.
