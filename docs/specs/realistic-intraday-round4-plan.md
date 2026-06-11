# Round 4 — Unified Validation Plan (Crash-Bounce + Volume Diversifier)

Status: planned 2026-06-12. This is the GO/NO-GO decision round. It does NOT add
new candidate ideas; it validates the two surviving research threads against the
controls that the multi-persona reviews (volume panel + round-3 risk panel) all
insisted on. All experiments are lightweight forward-NET-return measurements on
the existing validated artifact `realistic-v1-full-257x365` (no preprocessing),
memory-lean, resumable, and run under self-healing wrappers.

## Goal (restated)
Decide GO / PAPER / NO-GO on a *deployable* edge. Success = at least one strategy
whose per-trade NET expectancy is positive after realistic crash-time costs, is
out-of-sample sign-stable, has enough INDEPENDENT episodes to trust, and is risk-
bounded — promoted to paper dry-run. Otherwise: documented negative result, no
real money. Return-on-idle-capital targets are abandoned; the unit is per-trade
NET edge x independent-episode frequency x risk.

## Two tracks, one decision
- **4-C** — does the validated crash-bounce edge survive OOS + realistic execution
  (is it a real, deployable strategy)?
- **4-V** — does a volume / cross-sectional edge exist OUT-OF-CRASH (do we have an
  uncorrelated diversifier sleeve, without which the round-3 panel says crash-
  bounce cannot be deployed standalone)?

Both feed the combined decision matrix at the end.

---

## Track 4-C — Crash-bounce validation
Baseline edge (in-sample): enter coin when 15m drop >= 2.5% AND BTC 60m <= -2%;
mean-reversion bounce, ~30m hold. Round-3 read: real but THIN (+0.2% net w/ stop),
only ~37 independent crash episodes/yr, -22% un-stopped tail, and the +50% headline
was a 17.7x leverage artifact (delete it from all summaries).

- **C1 Strict OOS holdout.** Split chronologically: train = first ~8 months,
  test = last ~4 months, LOCKED and untouched during any tuning. The thresholds
  (2.5% / 2%), stop (-3%), hold (30m) were chosen in-sample -> re-confirm on the
  test half with NO retuning. Pre-register before running.
- **C2 Realistic tiered slippage.** Replace flat `0.10 x drop` with entry slippage
  = base + k x drop, k by liquidity tier (~0.12 liquid majors / 0.25 mid / 0.40
  thin), plus a correlated-crash stress. Also report the whole edge at a flat
  `0.25 x drop`. Exclude the thinnest names from the tradable set.
- **C3 BTC-stabilization entry gate.** Arm the signal; ENTER only when BTC makes
  no new 5m low for 2 consecutive 1m bars AND the last 1m BTC return >= 0;
  ABANDON if not confirmed within ~6-8 min. Compare gated vs immediate entry on
  mean / left-tail / win / Sharpe / entries-taken.
- **C4 Fixed episode-exposure sizing.** The unit is the EPISODE (N_eff ~ 1).
  Episode exposure E = 10% of equity (quarter-Kelly); per-name = E / K; K =
  min(signals, 10) into the most-oversold names (DIVIDE, never multiply -> slots
  are diversification, not leverage). Report episode-level return, max drawdown,
  and equity curve. Hard -3% stop always; no no-stop variant in production. The
  cap-10/unlimited/leverage configs are removed, not just disabled.
- **C5 Episode-level significance.** Compute the edge and a confidence interval on
  ~37 INDEPENDENT episodes (block-bootstrap by day). Does the per-episode mean-net
  CI exclude zero? (At n~37 the in-sample t was ~0.7 — not significant — so this
  is the credibility gate.)
- **C6 Conditioned exit.** Exit = first of {profit target, BTC makes a new 5m low
  post-entry (thesis broke), -3% hard stop, time cap 45-60m}.

**4-C pass bar (advance to paper):** OOS per-trade NET > +0.15% AND OOS win within
~3 pts of in-sample AND episode-level CI excludes 0 AND edge survives the 0.25x
tiered slippage AND the stabilization gate cuts the left tail without erasing the
edge. **Else:** kill as a standalone; revisit only as a deeply-capped tail sleeve.

---

## Track 4-V — Volume diversifier validation
Headline question (the pivot): is there a volume edge when BTC is QUIET? If yes ->
genuine uncorrelated sleeve; if no -> volume is just the crash edge re-skinned and
the track is dropped.

- **V1 Abnormal turnover, per symbol, strictly trailing.** `at = log(
  rolling_quote_volume_5m / trailing-N-day same-minute-of-day mean )`, all
  normalization stats end at t-1 (no look-ahead); entry at t+1 open.
- **V2 Sign-separation by close-location-in-range.** Bucket events by where the
  bar closes within its high-low range (ignition: close-on-high; exhaustion:
  close-off-low / lower wick) x return sign. This is the variable the behavioural
  + microstructure panel said flips continuation vs reversal.
- **V3 OUT-OF-CRASH control (the decision).** Tag every event as in-crash (inside
  the ~37 episodes +/- buffer) vs out-of-crash (`|btc_return_60m| < 0.5%`, regime
  != crash). Report edge SEPARATELY. The out-of-crash subset is the whole test.
- **V4 State-dependent cost stress.** Re-cost at 20 / 40 / 60 bps (volume spikes
  ARE the slippage events); enter t+1 open, never the event-bar close.
- **V5 De-cluster + effective N + concentration.** Collapse events per symbol per
  30-60m AND per market-minute across symbols; report effective independent N;
  require no single symbol > 25% and no single month > 35% of PnL.
- **V6 Cross-sectional turnover factor.** Rank the daily Top-50 by `at`
  (BTC/basket-neutralized); decile x horizon NET-return grid (5/15/30/60m) ->
  the continuation->reversal crossover; top-minus-bottom (or long-only top)
  spread. This is the part a single-coin event study cannot see.
- **V7 Dry-up -> first expansion (least-spurious pick).** Per-symbol volume
  compression then first expansion, idiosyncratic (out-of-crash), as the orthogonal
  trend-birth candidate.

**4-V pass bar (genuine diversifier):** the OUT-OF-CRASH subset shows positive NET
edge surviving 40bps, OOS sign-stable, effective N >= ~100-200 independent events,
not concentrated. **Else:** drop the volume track (it was the crash edge in a volume
costume).

---

## Combined decision matrix
- **4-C pass + 4-V pass** -> best case: crash-bounce sleeve + volume/cross-sectional
  sleeve; design the combined, exposure-budgeted book; advance to paper.
- **4-C pass + 4-V fail** -> crash-bounce real but no diversifier yet -> paper-only,
  deeply capped per-episode; keep hunting an uncorrelated sleeve.
- **4-C fail + 4-V pass** -> crash-bounce was overfit / execution-killed; pivot to
  the volume / cross-sectional edge as the primary candidate.
- **4-C fail + 4-V fail** -> honest negative result: document, stop, no real money.

## Discipline / anti-overfitting
- Lock OOS periods and pre-register all pass/kill thresholds BEFORE running.
- Family-wise multiple-testing: deflate significance across the set of variants;
  reserve a final untouched holdout for the single survivor only.
- Never report a backtest return from a config that does not enforce capital
  (the +50% leverage artifact is deleted).
- Treat all headroom as unearned: 20bps edge over a 20bps cost flips negative on
  one slippage-regime shift.

## Sequencing
Both tracks are independent forward-return passes; run as parallel self-healing
background jobs (memory permitting, else serialize). Recommended start: **4-V V1-V5
(out-of-crash volume) first or in parallel** — cheapest, highest-information,
gates the "do we even have a diversifier" question that is logically prior to
investing more in crash-bounce deployment. Then **4-C C1-C2 (OOS + realistic
slippage)** as the crash-bounce decision test.

## Deliverable
A decision memo with the combined-matrix outcome, a GO/PAPER/NO-GO call, and — if
any track passes — a paper-trading protocol (duration >= 6 months or >= 8-10 live
episodes; live-orderbook fill logging; per-episode exposure cap; regime kill-switch;
realized-vs-backtest slippage gate) before any real capital.
