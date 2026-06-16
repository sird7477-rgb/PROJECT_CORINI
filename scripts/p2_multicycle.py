#!/usr/bin/env python
"""#4 Re-test: allocation / risk-engineering (P2) on 6y MULTI-CYCLE Binance daily.

The original P2 ran on 1y of a single Upbit alt-bear -- illegitimate for an allocation
objective whose whole value is cross-regime robustness. Re-run on 2017-2026 (bull/bear/
recovery): EW buy-hold; EW weekly-rebal; inverse-vol (risk-parity) weekly; portfolio
VOL-TARGET (scale gross exposure to a constant target vol, cash the rest); and the
trend-defensive overlay as the benchmark to beat. Metrics over full cycle + per year +
Calmar/Ulcer. 20bps rebal cost. ASCII.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, math, sys
from pathlib import Path

REBAL = 7
VOL_LB = 30
TARGET_VOL = 0.60        # annualized target for vol-target sleeve
COST = 0.002


def load_close(p):
    out = {}
    for r in csv.reader(gzip.open(p, "rt", encoding="utf-8", newline="")):
        if r[0] == "symbol" or r[15] == "false":
            continue
        out[r[4][:10]] = float(r[9])
    return out


def metrics(eq, dates):
    if len(eq) < 3: return (0, 0, 0, 0, 0)
    yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[0])).days / 365.0, 0.1)
    cagr = (eq[-1] / eq[0]) ** (1 / yrs) - 1 if eq[-1] > 0 else -1
    peak = eq[0]; mdd = 0; sq = 0
    for v in eq:
        peak = max(peak, v); dd = (peak - v) / peak if peak > 0 else 0; mdd = max(mdd, dd); sq += dd * dd
    ulcer = math.sqrt(sq / len(eq)) * 100
    return (cagr * 100, mdd * 100, (cagr / mdd if mdd > 0 else 0), ulcer, (eq[-1] / eq[0] - 1) * 100)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    d1 = args.root / "binance" / "spot" / "1d"
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    btc = load_close(d1 / "BTCUSDT.csv.gz")
    coins = {}
    for s in uni["symbols"]:
        p = d1 / f"{s['binance_spot']}.csv.gz"
        if p.exists() and s["binance_spot"] != "BTCUSDT":
            coins[s["base"]] = load_close(p)
    dates = sorted(set(btc) & set().union(*[set(c) for c in coins.values()]))
    bcl = [btc.get(d) for d in dates]

    def ret(c, i):
        a = c.get(dates[i]); b = c.get(dates[i - 1]); return (a / b - 1) if (a and b and b > 0) else None
    def vol(c, i):
        rs = [ret(c, j) for j in range(max(1, i - VOL_LB), i)]; rs = [x for x in rs if x is not None]
        if len(rs) < 8: return None
        m = sum(rs) / len(rs); return (sum((x - m) ** 2 for x in rs) / len(rs)) ** 0.5 or None
    def btc_up(i):
        if i < 51: return False
        return bcl[i - 1] and bcl[i - 1] > sum(x for x in bcl[i - 51:i - 1] if x) / 50
    def ew_vol(i):  # portfolio realized vol proxy (EW) for vol-target
        rs = []
        for j in range(max(1, i - VOL_LB), i):
            vals = [ret(c, j) for c in coins.values()]; vals = [x for x in vals if x is not None]
            if vals: rs.append(sum(vals) / len(vals))
        if len(rs) < 8: return None
        m = sum(rs) / len(rs); sd = (sum((x - m) ** 2 for x in rs) / len(rs)) ** 0.5
        return sd * math.sqrt(365) or None

    strat = ("EW_BH", "EW_rebal", "RiskParity", "VolTarget", "EW_defensive")
    eq = {s: [1.0] for s in strat}
    byyear = {s: {} for s in strat}
    for i in range(1, len(dates)):
        avail = [c for c in coins.values() if ret(c, i) is not None]
        rew = sum(ret(c, i) for c in avail) / len(avail) if avail else 0.0
        rebal = (i % REBAL == 0)
        eq["EW_BH"].append(eq["EW_BH"][-1] * (1 + rew))
        eq["EW_rebal"].append(eq["EW_rebal"][-1] * (1 + rew) * (1 - (COST if rebal else 0)))
        # risk parity (inverse vol)
        ws = [(c, 1.0 / v) for c in avail for v in [vol(c, i)] if v]
        tw = sum(w for _, w in ws) or 1.0
        rrp = sum(w / tw * ret(c, i) for c, w in ws)
        eq["RiskParity"].append(eq["RiskParity"][-1] * (1 + rrp) * (1 - (COST if rebal else 0)))
        # vol-target: scale EW exposure to TARGET_VOL
        ev = ew_vol(i); lev = min(1.0, TARGET_VOL / ev) if ev else 1.0
        eq["VolTarget"].append(eq["VolTarget"][-1] * (1 + lev * rew) * (1 - (COST if rebal else 0)))
        # trend-defensive (benchmark)
        inm = btc_up(i)
        eq["EW_defensive"].append(eq["EW_defensive"][-1] * (1 + (rew if inm else 0)) * (1 - (COST if rebal and inm else 0)))
        y = dates[i][:4]
        for s in strat:
            byyear[s].setdefault(y, [1.0]); byyear[s][y].append(byyear[s][y][-1] * (eq[s][-1] / eq[s][-2]))

    years = sorted(set(d[:4] for d in dates))
    L = [f"# #4 Allocation re-test on 6y multi-cycle ({dates[0]}..{dates[-1]}, {len(coins)} alts)\n"]
    L.append(f"{'strategy':>14} {'total%':>10} {'CAGR%':>7} {'MDD%':>6} {'Calmar':>7} {'Ulcer':>7}")
    for s in strat:
        m = metrics(eq[s], dates)
        L.append(f"{s:>14} {m[4]:>10.0f} {m[0]:>7.0f} {m[1]:>6.0f} {m[2]:>7.2f} {m[3]:>7.1f}")
    L.append("\n## per-year total return %")
    L.append("  " + "".join(f"{y[2:]:>7}" for y in years))
    for s in strat:
        L.append(f"  {s:>14}" + "".join(f"{(byyear[s].get(y,[1,1])[-1]-1)*100:>7.0f}" for y in years))
    L.append("\nNote: survivorship-inflated absolutes; judge RELATIVE Calmar/Ulcer/MDD vs EW_BH and")
    L.append("vs the trend-defensive overlay. Allocation = risk-engineering, not alpha.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "p2-multicycle.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "p2-multicycle.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
