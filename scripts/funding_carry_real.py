#!/usr/bin/env python
"""P3b funding carry -- REALISTIC model (basis P&L + execution), deflating the naive Sharpe.

The naive carry counted only funding flow (Sharpe ~7.6, MDD ~2% -- too good, because it
ignored the mark-to-market of the delta-neutral legs). This adds the real per-day P&L of a
long-spot / short-perp position:
   daily_pnl(coin) = funding_received + (spot_ret - perp_ret) - costs
where (spot_ret - perp_ret) is the basis / tracking P&L (perp and spot do NOT move in
lockstep; in crashes perp dumps below spot -> favorable to the short; in squeezes perp runs
above spot -> adverse). This is the dominant missing RISK and will lower Sharpe to a
realistic level. Selective funding-regime timing (hold only coins with trailing funding>thr),
switch costs on enter/exit. Uses collected spot 1d + perp 1d + funding. Per-year + Sharpe/MDD.
Still ignores intraday liquidation of the short and venue/borrow access -- flagged. ASCII.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

FEE_LEG = 0.0004
SWITCH_COST = 2 * FEE_LEG
SIGW = 7
THR = 0.0


def load_close(p):
    out = {}
    if not p.exists():
        return out
    for r in csv.reader(gzip.open(p, "rt", encoding="utf-8", newline="")):
        if r[0] == "symbol" or r[15] == "false":
            continue
        out[r[4][:10]] = float(r[9])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--thr", type=float, default=THR)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    fdir = args.root / "binance" / "funding"
    sdir = args.root / "binance" / "spot" / "1d"
    pdir = args.root / "binance" / "perp" / "1d"

    fund = {}; spot = {}; perp = {}
    for f in sorted(fdir.glob("*.csv.gz")):
        sym = f.name[:-7]
        sp = load_close(sdir / f"{sym}.csv.gz"); pp = load_close(pdir / f"{sym}.csv.gz")
        if not sp or not pp:
            continue
        acc = defaultdict(float)
        for r in csv.reader(gzip.open(f, "rt", encoding="utf-8", newline="")):
            if r[0] == "symbol":
                continue
            acc[r[2][:10]] += float(r[3])
        fund[sym] = dict(acc); spot[sym] = sp; perp[sym] = pp
    print(f"coins with spot+perp+funding: {len(fund)}", flush=True)
    dates = sorted(set().union(*[set(v) for v in fund.values()]))
    di = {d: i for i, d in enumerate(dates)}

    def sret(sym, d):
        i = di[d]
        a = spot[sym].get(d); b = spot[sym].get(dates[i - 1]) if i else None
        return (a / b - 1) if (a and b and b > 0) else None
    def pret(sym, d):
        i = di[d]
        a = perp[sym].get(d); b = perp[sym].get(dates[i - 1]) if i else None
        return (a / b - 1) if (a and b and b > 0) else None
    def trail(sym, d):
        i = di[d]
        if i < SIGW: return None
        v = [fund[sym].get(dates[j]) for j in range(i - SIGW, i)]; v = [x for x in v if x is not None]
        return sum(v) / len(v) if v else None

    eq = {"naive_funding_only": [1.0], "real_with_basis": [1.0]}
    byyear = {s: defaultdict(lambda: [1.0]) for s in eq}
    in_carry = set()
    for d in dates[1:]:
        sel = [s for s in fund if d in fund[s] and trail(s, d) is not None and trail(s, d) > args.thr
               and sret(s, d) is not None and pret(s, d) is not None]
        if not sel:
            for s in eq: eq[s].append(eq[s][-1])
            if in_carry: in_carry = set()
            continue
        newset = set(sel); switches = len(newset ^ in_carry); in_carry = newset
        sw = SWITCH_COST * switches / len(sel)
        funding_only = sum(fund[s][d] for s in sel) / len(sel) - sw
        basis_pnl = sum((sret(s, d) - pret(s, d)) for s in sel) / len(sel)
        real = funding_only + basis_pnl
        eq["naive_funding_only"].append(eq["naive_funding_only"][-1] * (1 + funding_only))
        eq["real_with_basis"].append(eq["real_with_basis"][-1] * (1 + real))
        for s in eq:
            byyear[s][d[:4]].append(byyear[s][d[:4]][-1] * (eq[s][-1] / eq[s][-2]))

    def stats(e):
        ds = dates[-len(e):]
        yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[1])).days / 365.0, 0.1)
        cagr = (e[-1] / e[0]) ** (1 / yrs) - 1 if e[-1] > 0 else -1
        peak = e[0]; mdd = 0
        for v in e:
            peak = max(peak, v); mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
        rets = [e[i] / e[i - 1] - 1 for i in range(1, len(e))]
        mu = sum(rets) / len(rets); sd = (sum((x - mu) ** 2 for x in rets) / len(rets)) ** 0.5
        return cagr * 100, mdd * 100, (mu / sd * math.sqrt(365) if sd > 0 else 0), (e[-1] - 1) * 100

    years = sorted(set(d[:4] for d in dates[1:]))
    L = [f"# P3b funding carry -- REALISTIC (basis P&L added) ({dates[1]}..{dates[-1]}, {len(fund)} coins)\n"]
    L.append(f"{'model':>20} {'CAGR%':>7} {'MDD%':>6} {'Sharpe':>7} {'total%':>8}")
    for s in ("naive_funding_only", "real_with_basis"):
        c, m, sh, t = stats(eq[s])
        L.append(f"{s:>20} {c:>7.1f} {m:>6.1f} {sh:>7.2f} {t:>8.0f}")
    L.append("\n## per-year net % (real_with_basis)")
    L.append("  " + "".join(f"{y[2:]:>7}" for y in years))
    L.append("  real" + "".join(f"{(byyear['real_with_basis'][y][-1]-1)*100:>7.1f}" for y in years))
    L.append("  naive" + "".join(f"{(byyear['naive_funding_only'][y][-1]-1)*100:>6.1f}" for y in years))
    L.append("\nThe basis P&L is the dominant missing risk; the realistic Sharpe is the honest number.")
    L.append("STILL ignored: intraday short-perp liquidation in squeezes, real slippage/borrow, and")
    L.append("KR futures-venue access (Upbit has no perp). Treat as feasibility, not deployable yet.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "funding-carry-real.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "funding-carry-real.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
