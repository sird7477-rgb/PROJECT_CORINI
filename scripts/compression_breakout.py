#!/usr/bin/env python
"""Consolidation -> breakout test ('sideways then move'), separate from crash-bounce.

The free CART mine's only IS signal was buy-the-dip-after-a-drop. The user's point: there
are also UP moves from consolidation (a tight sideways range that breaks out). This isolates
that specific pattern: detect a TIGHT 60m range (range_pct below threshold = 'coiled'), then
a BREAKOUT (close exceeds the prior 60-bar high = up-break; below prior low = down-break);
enter t+1 open, measure forward NET return (continuation) at 15/30/60/120m, conditioned on
the breakout's ORDER FLOW (taker-buy ratio) and idiosyncratic-vs-market. OOS train(<2025-01)
/ test(>=), per year, day-clustered. Cost = 25bps round trip (breakout chase = taker+impact).
Real prints only; rolling max/min via monotonic deque (O(N)). ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from array import array
from collections import deque, defaultdict
from pathlib import Path

W = 60                       # consolidation / range window (minutes)
TIGHT = 0.04                 # range_pct < this = consolidation
HZ = (15, 30, 60, 120)
COST = 0.0025                # round trip: 10 fee + 15 breakout slippage/impact
COOLDOWN = 60
SPLIT = "2025-01-01"


def shards(root, sym):
    d = root / "binance" / "spot" / "1m" / sym
    return sorted(d.glob(f"{sym}-1m-*.csv.gz")) if d.exists() else []


def load(root, sym):
    o = array('d'); hi = array('d'); lo = array('d'); cl = array('d'); qv = array('d'); tbq = array('d'); ts = []; rl = bytearray()
    for sh in shards(root, sym):
        with gzip.open(sh, "rt", encoding="utf-8", newline="") as fh:
            rd = csv.reader(fh); next(rd, None)
            for c in rd:
                o.append(float(c[6])); hi.append(float(c[7])); lo.append(float(c[8])); cl.append(float(c[9]))
                qv.append(float(c[11])); tbq.append(float(c[14])); ts.append(c[4])
                rl.append(1 if (c[15] == "true" and float(c[10]) > 0) else 0)
    return o, hi, lo, cl, qv, tbq, ts, rl


def roll_max(a, w):
    n = len(a); out = [0.0] * n; dq = deque()
    for i in range(n):
        while dq and a[dq[-1]] <= a[i]: dq.pop()
        dq.append(i)
        while dq[0] <= i - w: dq.popleft()
        out[i] = a[dq[0]]
    return out


def roll_min(a, w):
    n = len(a); out = [0.0] * n; dq = deque()
    for i in range(n):
        while dq and a[dq[-1]] >= a[i]: dq.pop()
        dq.append(i)
        while dq[0] <= i - w: dq.popleft()
        out[i] = a[dq[0]]
    return out


def btc_5m_set(root):
    o, hi, lo, cl, qv, tbq, ts, rl = load(root, "BTCUSDT")
    n = len(cl); sp = set()
    for i in range(W, n):
        if cl[i - 5] > 0 and abs(cl[i] / cl[i - 5] - 1) >= 0.02:
            sp.add(ts[i])
    return sp


class Agg:
    __slots__ = ("n", "s");
    def __init__(self): self.n = 0; self.s = 0.0
    def add(self, y): self.n += 1; self.s += y
    def mean(self): return self.s / self.n * 100 if self.n else 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    syms = [s["binance_spot"] for s in uni["symbols"]]
    print("BTC 5m spikes...", flush=True); btcsp = btc_5m_set(args.root)

    cond = ["all", "buy_driven", "sell_driven", "idiosyncratic", "market_wide"]
    up = {(c, h, sp): Agg() for c in cond for h in HZ for sp in ("train", "test")}
    dn = {(c, h, sp): Agg() for c in cond for h in HZ for sp in ("train", "test")}
    yr = defaultdict(lambda: {"up": Agg(), "dn": Agg()})   # follow@60 by year
    day = {"up": defaultdict(lambda: [0, 0.0]), "dn": defaultdict(lambda: [0, 0.0])}  # test @60
    nev = {"up": 0, "dn": 0}

    for ni, sym in enumerate(syms, 1):
        o, hi, lo, cl, qv, tbq, ts, rl = load(args.root, sym)
        N = len(o)
        if N < 5000:
            continue
        rhi = roll_max(hi, W); rlo = roll_min(lo, W)
        i = W + 1
        while i < N - max(HZ) - 2:
            if not rl[i] or not rl[i + 1] or cl[i] <= 0 or o[i + 1] <= 0:
                i += 1; continue
            rng_pct = (rhi[i - 1] - rlo[i - 1]) / cl[i] if cl[i] > 0 else 9
            if rng_pct >= TIGHT:        # not consolidating
                i += 1; continue
            up_break = cl[i] > rhi[i - 1]; dn_break = cl[i] < rlo[i - 1]
            if not (up_break or dn_break):
                i += 1; continue
            typ = "up" if up_break else "dn"; nev[typ] += 1
            entry = o[i + 1]; sgn = 1 if up_break else -1
            tbr = (tbq[i] / qv[i]) if qv[i] > 0 else 0.5
            sp = "train" if ts[i][:10] < SPLIT else "test"
            conds = ["all", "buy_driven" if tbr > 0.55 else ("sell_driven" if tbr < 0.45 else None),
                     "market_wide" if ts[i] in btcsp else "idiosyncratic"]
            tgt = up if up_break else dn
            for h in HZ:
                if i + 1 + h >= N or not rl[i + 1 + h] or o[i + 1 + h] <= 0:
                    continue
                net = sgn * (o[i + 1 + h] / entry - 1.0) - COST     # continuation (follow break)
                for c in conds:
                    if c: tgt[(c, h, sp)].add(net)
                if h == 60:
                    yr[ts[i][:4]][typ].add(net)
                    if sp == "test":
                        dd = day[typ][ts[i][:10]]; dd[0] += 1; dd[1] += net
            i += COOLDOWN
        print(f"[{ni}/{len(syms)}] {sym} up={nev['up']} dn={nev['dn']}", flush=True)

    def clt(daymap):
        m = [v[1] / v[0] for v in daymap.values() if v[0] > 0]; nd = len(m)
        if nd < 3: return 0.0
        mu = sum(m) / nd; sd = (sum((x - mu) ** 2 for x in m) / (nd - 1)) ** 0.5
        return mu / (sd / math.sqrt(nd)) if sd > 0 else 0.0

    L = ["# Consolidation -> breakout study (tight 60m range then break, continuation net)\n"]
    L.append(f"consolidation range_pct<{TIGHT*100:.0f}%; up-break=close>prior60 high; cost {COST*1e4:.0f}bps rt")
    L.append(f"events: up-breaks={nev['up']} dn-breaks={nev['dn']}\n")
    for tgt, name in ((up, "UP-BREAKOUT (long continuation)"), (dn, "DOWN-BREAKOUT (short continuation)")):
        L.append(f"## {name} -- net %/trade, train | test")
        L.append(f"  {'condition':>14} " + " ".join(f"h{h}" for h in HZ))
        for c in cond:
            tr = " ".join(f"{tgt[(c,h,'train')].mean():+.2f}" for h in HZ)
            te = " ".join(f"{tgt[(c,h,'test')].mean():+.2f}" for h in HZ)
            L.append(f"  {c:>14} train[{tr}]  test[{te}]")
        L.append("")
    L.append("## per-year FOLLOW net @60m")
    for y in sorted(yr):
        d = yr[y]
        L.append(f"  {y}: up {d['up'].mean():+.2f}% (n{d['up'].n})  dn {d['dn'].mean():+.2f}% (n{d['dn'].n})")
    L.append(f"\n## test day-clustered t @60m: up-break t={clt(day['up']):+.1f}  dn-break t={clt(day['dn']):+.1f}")
    L.append("Edge if: continuation net >0 AND same sign train&test AND clustered t>3 (prior: low --")
    L.append("breakout = chasing into impact; classic retail breakout strategies fail net of cost).")
    report = "\n".join(L) + "\n"
    (args.output_dir / "compression-breakout.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "compression-breakout.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
