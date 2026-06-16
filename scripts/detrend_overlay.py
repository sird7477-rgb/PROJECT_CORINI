#!/usr/bin/env python
"""Strip the secular drift: does the trend overlay have TIMING skill beyond just beta?

The overlay's headline return is BTC's 8y secular rise, captured. This isolates the part
that is NOT drift:
  timing_alpha = mean(pos*r) - mean(pos)*mean(r) = cov(position, return)   [annualized]
    -> return attributable to being IN on better-than-average days, drift removed.
  random benchmark: 1000 random masks with the SAME number of in-market days; where does
    the overlay's mean(pos*r) fall? (percentile). If not in the top tail, the overlay's
    selection of WHICH days beats random same-exposure only by luck.
  up-capture / down-exposure: % of up-move captured vs % of down-move still exposed to.
BTC (survivorship-free) and EW basket. Daily Binance 2017-2026. ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, random, sys
from pathlib import Path


def load_daily(p):
    out = {}
    for r in csv.DictReader(gzip.open(p, "rt", encoding="utf-8")):
        if r.get("is_real", "true") != "false":
            out[r["timestamp_utc"][:10]] = float(r["close"])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    d1 = args.root / "binance" / "spot" / "1d"
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    btc = load_daily(d1 / "BTCUSDT.csv.gz")
    coins = {}
    for s in uni["symbols"]:
        p = d1 / f"{s['binance_spot']}.csv.gz"
        if p.exists():
            coins[s["base"]] = load_daily(p)
    dates = sorted(set(btc) & set().union(*[set(c) for c in coins.values()]))
    bc = [btc[d] for d in dates]; N = len(dates)

    def sma(i, w):
        return sum(bc[i - w:i]) / w if i >= w else None
    def ewr(i):
        v = []
        for c in coins.values():
            a = c.get(dates[i]); b = c.get(dates[i - 1])
            if a and b and b > 0:
                v.append(a / b - 1)
        return sum(v) / len(v) if v else 0.0

    btr = [bc[i] / bc[i - 1] - 1 for i in range(1, N)]
    ewret = [ewr(i) for i in range(1, N)]

    def pos_ma50(band):
        out = []; st = False
        for i in range(1, N):
            s = sma(i, 50)
            if s:
                if bc[i - 1] > s * (1 + band): st = True
                elif bc[i - 1] < s * (1 - band): st = False
            out.append(1 if st else 0)
        return out

    rng = random.Random(11)
    def analyze(name, pos, r):
        n = len(r)
        expo = sum(pos) / n
        mr = sum(r) / n
        om = sum(pos[i] * r[i] for i in range(n)) / n
        drift = expo * mr
        timing = om - drift                      # cov(pos,r)
        # random same-exposure benchmark
        k = sum(pos); beat = 0; rand_means = []
        for _ in range(1000):
            mask = set(rng.sample(range(n), k))
            rm = sum(r[i] for i in mask) / n
            rand_means.append(rm)
            if om <= rm: beat += 1
        pct = 100 * (1 - beat / 1000)            # percentile of overlay among random
        # up-capture / down-exposure
        up = sum(x for x in r if x > 0); dn = sum(x for x in r if x < 0)
        up_cap = 100 * sum(pos[i] * r[i] for i in range(n) if r[i] > 0) / up if up else 0
        dn_exp = 100 * sum(pos[i] * r[i] for i in range(n) if r[i] < 0) / dn if dn else 0
        return (expo * 100, timing * 365 * 100, pct, up_cap, dn_exp)

    L = ["# Detrended overlay: is there TIMING skill beyond secular beta?\n"]
    L.append(f"BTC {dates[0]}..{dates[-1]}, N={N}. timing_alpha = cov(pos,r) annualized (drift removed).\n")
    L.append(f"{'asset/signal':>20} {'%inMkt':>7} {'timingAlpha/yr':>14} {'vsRandom%ile':>12} {'upCap%':>7} {'dnExp%':>7}")
    for band in (0.0, 0.02):
        p = pos_ma50(band)
        e, t, pct, uc, de = analyze("btc", p, btr)
        L.append(f"{'BTC ma50 b'+str(int(band*100))+'%':>20} {e:>7.0f} {t:>+13.1f}% {pct:>11.0f}% {uc:>7.0f} {de:>7.0f}")
        e, t, pct, uc, de = analyze("ew", p, ewret)
        L.append(f"{'EW ma50 b'+str(int(band*100))+'%':>20} {e:>7.0f} {t:>+13.1f}% {pct:>11.0f}% {uc:>7.0f} {de:>7.0f}")
    L.append("\nRead: timing_alpha/yr = return from being in on above-average days, DRIFT REMOVED.")
    L.append("vsRandom%ile = how the overlay ranks vs 1000 random same-exposure masks (>95 = real")
    L.append("timing skill; ~50 = no better than random). upCap = % of up-moves captured; dnExp =")
    L.append("% of down-moves still exposed (lower/more-negative-avoided = better). If timing_alpha")
    L.append("is small/positive and %ile is high, the overlay's drawdown-avoidance is genuine timing,")
    L.append("not just drift -- but the LEVEL of profit still needs the secular bull (drift).")
    report = "\n".join(L) + "\n"
    (args.output_dir / "detrend-overlay.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "detrend-overlay.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
