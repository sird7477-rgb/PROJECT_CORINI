#!/usr/bin/env python
"""P3b cash-and-carry funding harvest -- with FUNDING-REGIME TIMING/SELECTION.

Long spot + short perp = delta-neutral; short-perp receives funding when funding>0. The
always-on version earns in bull (longs crowded) but LOSES in bears (funding flips negative).
Funding is persistent, so we can TIME it (not directional -- funding-regime timing):
  always_on : hold EW delta-neutral on all coins, every day (baseline).
  timed_agg : hold all only when the basket trailing-7d funding > threshold, else flat.
  selective : each day hold carry ONLY on coins whose own trailing-7d funding > threshold
              (EW across selected), skipping negative-funding coins -- harvest positive-
              funding names, dodge negative ones. Switch cost (2 legs) charged on enter/exit.
Reports net CAGR/MDD/Sharpe + per-year for each, to see if timing dodges the bear-negative
years. Honest caveats unchanged (ignores basis P&L/liquidation/borrow/venue access). ASCII.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

FEE_LEG = 0.0004
SWITCH_COST = 2 * FEE_LEG     # enter or exit the carry = trade spot+perp legs
HOLD_AMORT = 30
DAILY_DRAG = (2 * FEE_LEG) / HOLD_AMORT   # always-on amortized drag
SIGW = 7                       # trailing funding signal window (days)
THR = 0.0                      # include coin if trailing daily-funding mean > THR


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--thr", type=float, default=THR)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    fdir = args.root / "binance" / "funding"
    fund = {}   # coin -> {date: daily funding sum}
    for f in sorted(fdir.glob("*.csv.gz")):
        sym = f.name[:-7]; acc = defaultdict(float)
        for r in csv.reader(gzip.open(f, "rt", encoding="utf-8", newline="")):
            if r[0] == "symbol":
                continue
            acc[r[2][:10]] += float(r[3])
        fund[sym] = dict(acc)
    dates = sorted(set().union(*[set(v) for v in fund.values()]))
    di = {d: i for i, d in enumerate(dates)}

    def trail(sym, d):   # trailing SIGW-day mean daily funding through prior day (causal)
        i = di[d]
        if i < SIGW: return None
        vals = [fund[sym].get(dates[j]) for j in range(i - SIGW, i)]
        vals = [x for x in vals if x is not None]
        return sum(vals) / len(vals) if vals else None

    eq = {"always_on": [1.0], "timed_agg": [1.0], "selective": [1.0]}
    byyear = {s: defaultdict(lambda: [1.0]) for s in eq}
    in_carry = set()        # coins currently in carry (selective) for switch cost
    agg_in = False
    for d in dates:
        present = [s for s in fund if d in fund[s]]
        if not present:
            for s in eq: eq[s].append(eq[s][-1])
            continue
        # always_on
        carry_all = sum(fund[s][d] for s in present) / len(present)
        eq["always_on"].append(eq["always_on"][-1] * (1 + carry_all - DAILY_DRAG))
        # timed_agg: hold all only if basket trailing funding > thr
        tsig = [trail(s, d) for s in present]; tsig = [x for x in tsig if x is not None]
        agg_on = (sum(tsig) / len(tsig) > args.thr) if tsig else False
        sw = SWITCH_COST if agg_on != agg_in else 0.0; agg_in = agg_on
        eq["timed_agg"].append(eq["timed_agg"][-1] * (1 + (carry_all if agg_on else 0.0) - sw - (DAILY_DRAG if agg_on else 0)))
        # selective: per-coin trailing funding > thr
        sel = [s for s in present if (trail(s, d) is not None and trail(s, d) > args.thr)]
        if sel:
            csel = sum(fund[s][d] for s in sel) / len(sel)
            # switch cost: coins entering/leaving the selected set
            newset = set(sel); switches = len(newset ^ in_carry); in_carry = newset
            sw2 = SWITCH_COST * switches / max(len(sel), 1)
            eq["selective"].append(eq["selective"][-1] * (1 + csel - sw2 - DAILY_DRAG))
        else:
            if in_carry: in_carry = set()
            eq["selective"].append(eq["selective"][-1])
        for s in eq:
            byyear[s][d[:4]].append(byyear[s][d[:4]][-1] * (eq[s][-1] / eq[s][-2]))

    def stats(e):
        yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[0])).days / 365.0, 0.1)
        cagr = (e[-1] / e[0]) ** (1 / yrs) - 1 if e[-1] > 0 else -1
        peak = e[0]; mdd = 0
        for v in e:
            peak = max(peak, v); mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
        rets = [e[i] / e[i - 1] - 1 for i in range(1, len(e))]
        mu = sum(rets) / len(rets); sd = (sum((x - mu) ** 2 for x in rets) / len(rets)) ** 0.5
        return cagr * 100, mdd * 100, (mu / sd * math.sqrt(365) if sd > 0 else 0), (e[-1] - 1) * 100

    years = sorted(set(d[:4] for d in dates))
    L = [f"# P3b funding carry + REGIME TIMING ({dates[0]}..{dates[-1]}, {len(fund)} coins, thr={args.thr})\n"]
    L.append(f"{'strategy':>12} {'CAGR%':>7} {'MDD%':>6} {'Sharpe':>7} {'total%':>8}")
    for s in ("always_on", "timed_agg", "selective"):
        c, m, sh, t = stats(eq[s])
        L.append(f"{s:>12} {c:>7.1f} {m:>6.1f} {sh:>7.2f} {t:>8.0f}")
    L.append("\n## per-year net %")
    L.append("  " + "".join(f"{y[2:]:>7}" for y in years))
    for s in ("always_on", "timed_agg", "selective"):
        L.append(f"  {s:>12}" + "".join(f"{(byyear[s][y][-1]-1)*100:>7.1f}" for y in years))
    L.append("\nWin if timing/selection turns the bear-negative years (2022/2025/2026) flat-to-positive")
    L.append("while keeping most of the bull carry, raising Sharpe and shrinking drawdown.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "funding-carry.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "funding-carry.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
