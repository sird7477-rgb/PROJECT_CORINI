#!/usr/bin/env python
"""Abnormal pump/dump event study (separate from the normal-regime mine).

Crypto's big spikes are the double-edge: caught wrong = wiped out, caught right = large gain.
Detect spikes per coin (|5m return| >= max(K_SPIKE*5m-sigma, ABS_FLOOR)), pump vs dump,
non-overlapping. Then study, with SPIKE-STATE slippage (slip scales with the move magnitude):
  CATCH: enter at t+1 open, FOLLOW (spike direction) and FADE (opposite), forward NET at
         5/15/30/60m, conditioned on the spike's taker-buy ratio (buy- vs sell-driven) and
         idiosyncratic (BTC not spiking) vs market-wide. Per year.
  AVOID: forward adverse-move (MAE) mean and 5th-pct tail after pump/dump -> the damage if
         you're holding the wrong way; informs de-risking / stop sizing.
Episode counts reported. Real prints only. Rolling std via prefix sums (O(1)/bar). ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

K_SPIKE, ABS_FLOOR = 5.0, 0.03
HZ = (5, 15, 30, 60)
FEE_RT = 0.0010
SLIP_FRAC = 0.25
SLIP_MIN, SLIP_MAX = 0.0010, 0.02
COOLDOWN = 60
VOLLB = 60


def shards(root, sym):
    d = root / "binance" / "spot" / "1m" / sym
    return sorted(d.glob(f"{sym}-1m-*.csv.gz")) if d.exists() else []


# KLINE_HEADER fixed indices (fast csv.reader; far faster than DictReader on 4GB):
# 4 ts, 6 open, 7 high, 8 low, 9 close, 10 volume, 11 quote_volume, 14 taker_buy_quote, 15 is_real
def load_arrays(root, sym):
    o = []; hi = []; lo = []; cl = []; qv = []; tbq = []; ts = []; rl = []
    for sh in shards(root, sym):
        with gzip.open(sh, "rt", encoding="utf-8", newline="") as fh:
            rd = csv.reader(fh); next(rd, None)
            for c in rd:
                o.append(float(c[6])); hi.append(float(c[7])); lo.append(float(c[8]))
                cl.append(float(c[9])); qv.append(float(c[11])); tbq.append(float(c[14])); ts.append(c[4])
                rl.append(c[15] == "true" and float(c[10]) > 0)
    return o, hi, lo, cl, qv, tbq, ts, rl


def prefix(cl):
    n = len(cl); ret = [0.0] * n
    for i in range(1, n):
        ret[i] = cl[i] / cl[i - 1] - 1.0 if cl[i - 1] > 0 else 0.0
    p1 = [0.0] * (n + 1); p2 = [0.0] * (n + 1)
    for i in range(n):
        p1[i + 1] = p1[i] + ret[i]; p2[i + 1] = p2[i] + ret[i] * ret[i]
    return p1, p2


def std_at(p1, p2, i, w=VOLLB):
    a = i - w + 1
    if a < 0: return 0.0
    m = (p1[i + 1] - p1[a]) / w; v = (p2[i + 1] - p2[a]) / w - m * m
    return math.sqrt(v) if v > 0 else 0.0


def btc_5m_spikes(root):
    o, hi, lo, cl, qv, tbq, ts, rl = load_arrays(root, "BTCUSDT")
    p1, p2 = prefix(cl); sp = set()
    for i in range(VOLLB, len(cl)):
        if cl[i - 5] > 0:
            if abs(cl[i] / cl[i - 5] - 1) >= max(K_SPIKE * std_at(p1, p2, i) * math.sqrt(5), ABS_FLOOR):
                sp.add(ts[i])
    return sp


def month_regime(root):
    p = root / "binance" / "spot" / "1d" / "BTCUSDT.csv.gz"
    m = {}
    for r in csv.DictReader(gzip.open(p, "rt", encoding="utf-8")):
        m[r["timestamp_utc"][:7]] = float(r["close"])
    ms = sorted(m); reg = {}
    for k in range(1, len(ms)):
        ch = m[ms[k]] / m[ms[k - 1]] - 1
        reg[ms[k]] = "up" if ch > 0.05 else ("down" if ch < -0.05 else "side")
    return reg


class Agg:
    __slots__ = ("n", "s")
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
    print("BTC spikes + regimes...", flush=True)
    btcsp = btc_5m_spikes(args.root); reg = month_regime(args.root)

    cond = ["all", "buy_driven", "sell_driven", "idiosyncratic", "market_wide"]
    follow = {(c, h): Agg() for c in cond for h in HZ}
    fade = {(c, h): Agg() for c in cond for h in HZ}
    by_year = defaultdict(lambda: {"pump": Agg(), "dump": Agg()})
    mae_after = {"pump": [], "dump": []}
    nev = {"pump": 0, "dump": 0}

    for ni, sym in enumerate(syms, 1):
        o, hi, lo, cl, qv, tbq, ts, rl = load_arrays(root=args.root, sym=sym)
        N = len(o)
        if N < 5000:
            continue
        p1, p2 = prefix(cl)
        i = VOLLB + 1
        while i < N - max(HZ) - 2:
            if not rl[i] or not rl[i + 1] or cl[i - 5] <= 0 or o[i + 1] <= 0:
                i += 1; continue
            r5 = cl[i] / cl[i - 5] - 1
            sd = std_at(p1, p2, i)
            if abs(r5) < max(K_SPIKE * sd * math.sqrt(5), ABS_FLOOR):
                i += 1; continue
            typ = "pump" if r5 > 0 else "dump"; nev[typ] += 1
            entry = o[i + 1]; sgn = 1 if typ == "pump" else -1
            tbr = (tbq[i] / qv[i]) if qv[i] > 0 else 0.5
            slip = min(max(SLIP_FRAC * abs(r5), SLIP_MIN), SLIP_MAX); cost = FEE_RT + 2 * slip
            conds = ["all", "buy_driven" if tbr > 0.55 else ("sell_driven" if tbr < 0.45 else None),
                     "market_wide" if ts[i] in btcsp else "idiosyncratic"]
            for h in HZ:
                if i + 1 + h >= N or not rl[i + 1 + h] or o[i + 1 + h] <= 0:
                    continue
                gross = o[i + 1 + h] / entry - 1.0
                fnet = sgn * gross - cost; dnet = -sgn * gross - cost
                for c in conds:
                    if c is None: continue
                    follow[(c, h)].add(fnet); fade[(c, h)].add(dnet)
                if h == 30:
                    by_year[ts[i][:4]][typ].add(fnet)
            mae = 0.0
            for j in range(i + 1, min(i + 31, N)):
                if rl[j]:
                    ad = (lo[j] / entry - 1) if sgn > 0 else -(hi[j] / entry - 1)
                    if ad < mae: mae = ad
            mae_after[typ].append(mae)
            i += COOLDOWN
        print(f"[{ni}/{len(syms)}] {sym} pumps={nev['pump']} dumps={nev['dump']}", flush=True)

    def p5(lst):
        if not lst: return 0.0
        s = sorted(lst); return s[int(0.05 * len(s))] * 100

    L = ["# Abnormal pump/dump event study (Binance 1m, spike-state slippage)\n"]
    L.append(f"detection |5m ret|>=max({K_SPIKE}sigma,{ABS_FLOOR*100:.0f}%); slip/side=clamp({SLIP_FRAC}*|move|,{SLIP_MIN*100:.1f}%,{SLIP_MAX*100:.0f}%); cooldown {COOLDOWN}m")
    L.append(f"events: pumps={nev['pump']} dumps={nev['dump']}\n")
    L.append("## CATCH: FOLLOW (trade spike direction) net %/trade after cost+spike-slippage")
    L.append(f"  {'condition':>14} " + " ".join(f"h{h:>3}" for h in HZ) + "   n@30")
    for c in cond:
        L.append(f"  {c:>14} " + " ".join(f"{follow[(c,h)].mean():>+6.2f}" for h in HZ) + f"   {follow[(c,30)].n}")
    L.append("\n## CATCH: FADE (trade opposite) net %/trade")
    for c in cond:
        L.append(f"  {c:>14} " + " ".join(f"{fade[(c,h)].mean():>+6.2f}" for h in HZ))
    L.append("\n## per-year FOLLOW net @30m (regime drift)")
    for y in sorted(by_year):
        d = by_year[y]
        L.append(f"  {y}: pump {d['pump'].mean():>+6.2f}% (n{d['pump'].n})  dump {d['dump'].mean():>+6.2f}% (n{d['dump'].n})")
    L.append("\n## AVOID: adverse excursion in 30m after spike (damage if caught wrong)")
    for t in ("pump", "dump"):
        lst = mae_after[t]; mean = sum(lst) / len(lst) * 100 if lst else 0
        L.append(f"  {t}: mean MAE {mean:+.2f}%  5th-pct(tail) {p5(lst):+.2f}%  n={len(lst)}")
    L.append("\nRead: FOLLOW/FADE must be >0 after spike-slippage to be tradeable (prior: low). AVOID")
    L.append("tail shows why de-risking around spikes matters.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "abnormal-events.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "abnormal-events.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
