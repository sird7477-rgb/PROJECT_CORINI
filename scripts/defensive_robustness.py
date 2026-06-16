#!/usr/bin/env python
"""D4 stress-test: apply the SAME rigor to the one positive result as to the NO-GOs.

The verification panel found D4 (EW BTC-trend defensive overlay, Calmar 1.87) had no
look-ahead bug but was (a) parameter-fragile (window 20->0.98, 25->2.98, 30->1.87,
45->0.93), (b) survivorship-inflated in absolute terms, and (c) never subjected to the
clustered/robustness scrutiny the NO-GO results got. This re-runs it honestly, reusing
the cached Binance 2020-2022 daily data (no re-fetch):
  1) parameter grid: trend window x rebalance period -> EW_defensive Calmar vs EW_BH;
  2) per-year (2020/2021/2022) Calmar attribution;
  3) block-bootstrap CI on Calmar (resample contiguous 21d blocks) for EW_defensive vs
     EW_BH -- is the edge separable from noise on a single path?;
  4) universe sensitivity: full list vs coverage-filtered vs leave-one-out range.
The honest question is NOT "is Calmar 1.87" (it isn't robust) but "is EW_defensive
Calmar reliably > EW_BH across windows / years / bootstrap?" -- i.e. does trend-gating
robustly reduce drawdown vs buy-hold, even if the magic number is overfit. ASCII output.
"""
from __future__ import annotations
import argparse, datetime, json, math, random, sys
from pathlib import Path

REBALS = (1, 7, 14)
WINDOWS = (10, 15, 20, 25, 30, 40, 50, 60)
UNIVERSE = "ETH XRP LTC BCH ADA DOT LINK XLM TRX ETC ATOM XMR EOS XTZ ALGO AAVE SOL AVAX MATIC FIL"


def metrics(eq, dates):
    if len(eq) < 3:
        return (0.0, 0.0, 0.0)
    yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[0])).days / 365.0, 0.1)
    cagr = (eq[-1] / eq[0]) ** (1 / yrs) - 1
    peak = eq[0]; mdd = 0.0
    for v in eq:
        peak = max(peak, v); mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
    calmar = cagr / mdd if mdd > 0 else 0.0
    return (cagr * 100, mdd * 100, calmar)


def build(dates, btc_close, keep, window, rebal):
    """Return daily return series for EW_BH and EW_defensive."""
    def ret(c, i):
        a = c.get(dates[i]); b = c.get(dates[i - 1])
        return (a / b - 1) if (a and b and b > 0) else 0.0
    def btc_mom(i):
        if i < window + 1: return None
        a = btc_close[i - 1]; b = btc_close[i - 1 - window]
        return (a / b - 1) if (a and b and b > 0) else None
    r_bh = []; r_def = []
    for i in range(1, len(dates)):
        avail = [b for b in keep if dates[i] in keep[b] and dates[i - 1] in keep[b]]
        rew = sum(ret(keep[b], i) for b in avail) / len(avail) if avail else 0.0
        bm = btc_mom(i); inmkt = (bm is not None and bm > 0)
        rebal_day = (i % rebal == 0)
        r_bh.append(rew)
        rd = rew if inmkt else 0.0
        if rebal_day and inmkt:
            rd = (1 + rd) * (1 - 0.002) - 1
        r_def.append(rd)
    return r_bh, r_def


def eq_from(rets):
    eq = [1.0]
    for r in rets:
        eq.append(eq[-1] * (1 + r))
    return eq


def calmar_of(rets, dates):
    return metrics(eq_from(rets), dates[: len(rets) + 1])[2]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--cache", required=True, type=Path, help="binance_cycle_cache.json from defensive_fullcycle")
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    cache = json.loads(args.cache.read_text(encoding="utf-8"))
    btc = cache.get("BTCUSDT", {})
    coins = {b: cache[b + "USDT"] for b in UNIVERSE.split() if cache.get(b + "USDT")}
    dates = sorted(set(btc) & set().union(*[set(c) for c in coins.values()]))
    btc_close = [btc.get(d) for d in dates]
    full_keep = {b: c for b, c in coins.items() if sum(1 for d in dates if d in c) >= 0.95 * len(dates)}

    L = ["# D4 stress-test: parameter / year / bootstrap / universe robustness\n"]
    L.append(f"Cached Binance daily {dates[0]}..{dates[-1]}. Honest question: is EW_defensive")
    L.append("Calmar reliably > EW_BH (trend-gating reduces drawdown), beyond the overfit 1.87?\n")

    # 1) parameter grid
    L.append("## 1) Parameter grid -- EW_defensive Calmar (EW_BH baseline shown once per rebal)")
    L.append(f"  {'rebal':>6} | " + " ".join(f"w{w:>2}" for w in WINDOWS) + " | EW_BH")
    grid_vals = []
    for rb in REBALS:
        rbh, _ = build(dates, btc_close, full_keep, 30, rb)
        bh_cal = calmar_of(rbh, dates)
        row = []
        for w in WINDOWS:
            _, rdef = build(dates, btc_close, full_keep, w, rb)
            cal = calmar_of(rdef, dates); row.append(cal); grid_vals.append(cal)
        L.append(f"  {rb:>6} | " + " ".join(f"{c:>4.2f}" for c in row) + f" | {bh_cal:.2f}")
    beats = sum(1 for c in grid_vals if c > calmar_of(build(dates, btc_close, full_keep, 30, 7)[0], dates))
    L.append(f"  -> EW_defensive Calmar range [{min(grid_vals):.2f}, {max(grid_vals):.2f}]; "
             f"{beats}/{len(grid_vals)} configs beat EW_BH(w-indep ~{bh_cal:.2f})")

    # 2) per-year attribution (window 30, rebal 7)
    L.append("\n## 2) Per-year attribution (window 30, rebal 7)")
    rbh, rdef = build(dates, btc_close, full_keep, 30, 7)
    rdates = dates[1:]
    for yr in ("2020", "2021", "2022"):
        idx = [i for i, d in enumerate(rdates) if d[:4] == yr]
        if not idx:
            continue
        sub_d = [dates[0]] + [rdates[i] for i in idx]
        cb = metrics(eq_from([rbh[i] for i in idx]), sub_d)
        cd = metrics(eq_from([rdef[i] for i in idx]), sub_d)
        L.append(f"  {yr}: EW_BH (cagr {cb[0]:+.0f}% mdd {cb[1]:.0f}% calmar {cb[2]:.2f})  "
                 f"EW_def (cagr {cd[0]:+.0f}% mdd {cd[1]:.0f}% calmar {cd[2]:.2f})")

    # 3) block bootstrap CI on Calmar (resample 21d blocks)
    L.append("\n## 3) Block-bootstrap Calmar CI (21d blocks, 500 draws, window 30 rebal 7)")
    rng = random.Random(12345)
    def boot(rets):
        n = len(rets); cals = []
        for _ in range(500):
            out = []
            while len(out) < n:
                s = rng.randint(0, n - 21)
                out.extend(rets[s:s + 21])
            cals.append(calmar_of(out[:n], dates))
        cals.sort()
        return cals[int(0.05 * len(cals))], cals[len(cals) // 2], cals[int(0.95 * len(cals))]
    blo, bmd, bhi = boot(rbh); dlo, dmd, dhi = boot(rdef)
    L.append(f"  EW_BH  Calmar  5/50/95: {blo:.2f} / {bmd:.2f} / {bhi:.2f}")
    L.append(f"  EW_def Calmar  5/50/95: {dlo:.2f} / {dmd:.2f} / {dhi:.2f}")
    L.append(f"  -> CIs {'SEPARATED (def edge robust)' if dlo > bhi else 'OVERLAP (edge not separable on one path)'}")

    # 4) universe sensitivity (window 30 rebal 7): full, drop-each leave-one-out range
    L.append("\n## 4) Universe sensitivity (window 30, rebal 7)")
    base = calmar_of(build(dates, btc_close, full_keep, 30, 7)[1], dates)
    loo = []
    for drop in list(full_keep):
        sub = {b: c for b, c in full_keep.items() if b != drop}
        loo.append(calmar_of(build(dates, btc_close, sub, 30, 7)[1], dates))
    L.append(f"  full({len(full_keep)} coins) EW_def Calmar {base:.2f}; leave-one-out range [{min(loo):.2f}, {max(loo):.2f}]")
    L.append(f"  NOTE: cannot include DELISTED coins (Binance API lacks them) -> all variants share")
    L.append(f"  survivorship; absolute returns remain optimistic. This tests only included-survivor mix.")

    L.append("\n## Verdict guide")
    L.append("Robust if: most grid configs beat EW_BH, per-year shows drawdown-cut in the bear (2022),")
    L.append("and bootstrap CIs separate. Fragile-but-directional if defensive usually >= BH but the")
    L.append("specific Calmar swings widely. Refuted if defensive often <= BH or CIs overlap badly.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "defensive-robustness.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "defensive-robustness.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
