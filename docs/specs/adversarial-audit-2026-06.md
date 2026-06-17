# Adversarial Audit of the Strategy-Review History (2026-06-17)

A program-wide adversarial review of every recorded trading-strategy decision in
this repo, run by 4 independent reviewers (clusters: pattern-mining/intraday;
funding-carry/short/final; decision-arc/framing; data/code-vs-claims). Each
cross-checked the decision docs against the actual code in `scripts/` / `corini/`.

**This document does not overturn the NO-GO. It records that the NO-GO is
*directionally* sound but its *confidence* was over-claimed, names exactly where,
and is the formal closeout of the coin-trading research line.**

## One-line verdict
No deployable, OOS-stable, cost-surviving directional/cross-sectional alpha exists
for the KR-retail long-only KRW-spot frame — that conclusion is sound. But several
load-bearing NO-GOs rest on self-admittedly contaminated data/scripts, and the one
positive result (funding carry) received asymmetrically lenient scrutiny. The
honest statement is "no edge detectable above the (unstated) MDE in the box we
chose," not the categorical "no edge exists."

## What is genuinely robust (hard to attack)
- **mild mean-reversion + maker NO-GO** (`maker_walkforward.py`): real-prints-only,
  strict trade-through fills (`lo<limit`), day-clustered SE, 5 folds, MDE reported.
  Cleanest test in the repo; gross −0.107%, adverse selection −0.202%.
- **Cost-wall arithmetic**: a ~5bp gross signal trading thousands of times cannot
  clear a 20bp taker round trip. Artifact-independent.
- **Short / regime-timing NO-GO** (`short_backtest.py`, `regime_criterion.py`):
  loses across every band even at a generous +10%/yr funding tailwind; structural
  (squeeze asymmetry + signal lag), not a fixable cost/borrow issue.

## Adversarial findings, by severity
1. **The one surviving clean positive was killed with a contaminated script.**
   `edge_study.py --real-only` left exactly one OOS-positive cell
   (`market_regime[high_volatility]`, test +1.25% h30). The docs dismiss it via
   Round 4, but `round4_crash_validate.py` has **no real-only filter** (the exact
   contamination class the re-audit declared untrustworthy) and hard-codes a
   29-major universe, excluding the thin names where capitulation bounces are
   largest. → self-contradiction; that cell is asserted dead, not shown dead.
2. **The "pre-registration" was committed AFTER the verdict** (`pattern-mining-
   preregistration.md`, 2026-06-16; NO-GO/re-audit closed 06-12) and its frozen
   gates (BY-FDR, Deflated Sharpe, PBO, two-way day×coin clustering) are **not
   implemented anywhere** in code; the sealed holdout shows no `--unseal` run. The
   headline theory-free mine never reached its own decision bar.
3. **Funding-carry Sharpe ~5 is not defensible.** Cost is 4bp/leg only-at-switches
   (vs 20bp everywhere else); no borrow, spread, slippage, KRW-USDT FX, tax, or
   market impact; Sharpe is `mu/sd·√365` on an autocorrelated series (~2–3× inflated);
   "positive every year" is an in-sample selection rule (holds only trailing-funding>0
   coins); universe is `status==TRADING` (survivorship — the repo applies this
   discount to the overlay but not to carry); "cross-margin survives" is the unlevered
   carry relabeled, with correlated squeezes modeled as independent per-coin events.
   Realistic figure ~Sharpe 1–2 — and venue-blocked for KR retail regardless.
4. **Asymmetric scrutiny.** NO-GOs were held to a strict bar; the positives
   (funding carry; earlier Calmar 1.87, since retracted) got lenient scrutiny. The
   repo applied the correction to D4/Calmar but not to funding carry.
5. **Framing pre-loaded NO-GO.** Long-only KRW spot + 1m thin alts + a single
   bear year (alts −57%). A momentum NO-GO from a bear sample is near-circular.
   Intraday signals were never OOS-tested in a bull 1m regime (the multi-cycle
   repair is daily-only).
6. **In-frame retail categories never measured** (inside the box claimed exhausted):
   Upbit new-listing pumps (and the survivorship universe structurally excludes the
   listing events), intra-venue triangular arb (KRW/BTC/USDT, no transfers), and
   market-making / spread capture. Skipped, not refuted.
7. **"No edge" = "no edge above an unstated MDE."** Self-admitted ~0.1–0.6%/trade
   detection floor restated as categorical; `edge_study` t-stats use a per-bar SE
   the authors concede is inflated 2–3 orders of magnitude; hundreds of cells with
   no FWER/FDR correction.
8. **Non-reproducible evidence base.** `data/runtime/` and `reports/` are gitignored
   and absent; every headline number (t=−10.4, Sharpe 5.12, MDE 0.031%, Calmar 1.87)
   is verifiable only by code logic, not by re-running.

## Were the proposed re-tests worth running? (EV assessment)
- **Re-run crash-bounce real-only + full universe + day-block bootstrap** — the only
  cheap, decisive check (hours), but most likely *confirms* NO-GO (crash slippage +
  ~37 episodes/yr make it unexecutable even if statistically alive). Value = closing
  the self-contradiction honestly, not finding alpha. **Blocked here anyway:** the
  required `data/runtime/` is absent from the repo.
- **Re-cost funding carry** — negative EV: can only become "less attractive AND still
  inaccessible."
- **Intraday in a bull 1m regime** — the one genuinely open gap, but high cost (new
  data) and likely re-killed by regime-timing whipsaw + the cost wall.
- **Untested KR categories (new-listing first)** — highest EV, but that is a *new
  research line*, not a re-test, with steep retail execution headwinds.

## Decision — CLOSED
The coin auto-trading research line is **closed at NO-GO** (user decision,
2026-06-17). Re-mining the dead box only re-confirms the conclusion. If coin work
is ever reopened, the only positive-EV path is fresh research on the untested
in-frame categories (Upbit new-listing pumps first), treated as a new project, not
a continuation of this one. The durable artifacts that remain are the P2 BTC-trend
defensive overlay (drawdown control, not alpha) and this honest NO-GO map.
