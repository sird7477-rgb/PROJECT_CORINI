# Pivot P3 / P4 Plan (new-data and venue/instrument directions)

P1 (longer-horizon) and P2 (allocation) are done and both confirm: on a LONG-ONLY
Upbit KRW SPOT account, this ~1y sample is an alt bear market (alts -57%, BTC
-35%) and NO strategy makes money long-only; only a trend/regime CASH-DEFENSIVE
overlay preserves capital (EW -57.6% -> -33.5%). Positive expectancy in a regime
like this is structurally impossible without shorting / market-neutral exposure.

P3 and P4 cannot be backtested on the current 1m-OHLCV dataset -- they require NEW
data and/or a different venue. This document is their actionable form: concrete
data-acquisition and validation plans, ranked.

## Phase boundary
Existing-data research (intraday + daily, spot, OHLCV/turnover) is EXHAUSTED with a
documented NO-GO. P3/P4 are a NEW program (collect data + build a new pipeline),
a larger commitment than the backtests run so far. Decide explicitly whether to
start it.

## P4 -- different venue / instrument (RECOMMENDED structural unlock)
Rationale: P1+P2 proved the binding problem is "long-only spot in a bear cannot
win." A venue with shorting + perpetual futures removes that constraint and is the
only structural path to positive return across regimes.
- Data to collect: perpetual OHLCV (1m) + funding rate + open interest for the
  same ~30-coin universe on a futures venue (Binance/Bybit/OKX); spot for basis.
- Edges to (re)test, now SHORTABLE / market-neutral:
  - Cross-sectional momentum/reversal as LONG-SHORT (market-neutral), which P1
    could only test long-only; market-neutral removes the bear-beta that buried it.
  - "Buying strength loses" (documented here) becomes a tradable SHORT.
  - Trend-following with a short leg (profit in downtrends, not just cash).
- Acquisition: exchange REST/websocket; ~weeks to assemble a clean multi-month
  history (or buy historical from a data vendor). Going-forward collection is easy.
- Caveats: derivatives risk (liquidation, funding cost), venue/regulatory access
  from KR, and the deep-research warning that documented edges are thin -- but the
  structural ability to be market-neutral is the key change.
- Priority: HIGH (the one change that addresses the proven root cause).

## P3 -- new data on/around the current venue
### P3a Kimchi premium (Upbit KRW vs global), KR-specific (RECOMMENDED within P3)
- Data: Upbit KRW price (have), global USD price (e.g. Binance USDT), USD/KRW FX.
  Premium = KRW_price / (USD_price * FX) - 1.
- Edge: the premium mean-reverts and spikes in retail-FOMO; a high premium has
  historically preceded KRW-market pullbacks (a directional/timing signal usable
  even without cross-exchange arbitrage, which capital controls make hard).
- Acquisition: public APIs (Binance + an FX feed); collect going forward + any
  available history. Cheap and feasible.
- Priority: MEDIUM-HIGH (KR-specific, collectable, usable as a timing/risk signal).
### P3b Funding-rate / perp-spot basis capture
- Overlaps P4 data; cash-and-carry / funding harvest is market-neutral income.
  Needs derivatives venue. Priority: MEDIUM (do with P4).
### P3c Order-book L2 / trade-tick microstructure
- Collect Upbit websocket orderbook + trades going forward; test OFI/queue.
- Deep research: real but lives at 100ms-3s with ms-latency execution -> NOT
  realistic at retail. Priority: LOW for a retail bot.
### P3d On-chain / sentiment
- Exchange flows, stablecoin supply, social. Noisy, weak, hard to validate.
  Priority: LOW.

## Recommendation
1. If continuing: **P4 (futures/short-enabled, market-neutral)** is the highest-
   value direction because it fixes the proven root cause (long-only bear trap),
   with **P3b funding-carry** as a natural companion (same data).
2. **P3a kimchi premium** is the best low-cost, KR-specific addition usable even on
   the existing spot account as a timing/defensive signal.
3. Deprioritize P3c (microstructure, HFT-only) and P3d (on-chain, weak).
4. If NOT continuing: the documented NO-GO on long-only spot stands; the honest
   action is to not deploy capital, optionally keeping only the P2 defensive
   overlay as a capital-preservation rule.

All P3/P4 work is data-collection-first; none can be validated on the current
dataset. Each requires a new collector + a new validation pass mirroring the
discipline used here (forward-NET measurement, OOS, realistic cost, episode-level
significance).
