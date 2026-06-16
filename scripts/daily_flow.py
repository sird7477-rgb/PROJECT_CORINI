#!/usr/bin/env python
"""Consensus subagent idea: daily cross-sectional TAKER-FLOW imbalance + trend conditioner.

Daily 1d klines already carry taker_buy_quote, so daily TBR = taker_buy_quote/quote_volume
needs no 1m resample. Per the panel:
  H1 cross-sectional: per coin, TBR_z = (TBR - trailing30d mean)/std (PER-COIN de-mean, as
     insisted -- coins have structural taker-mix differences). Each day rank coins by TBR_z;
     long top decile (and long-short top-minus-bottom). Forward 1/3/5d NET return, OOS
     train/test, DAY-CLUSTERED t. Falsification: compare to ranking by past-5d RETURN
     (does flow add anything beyond momentum?).
  Conditioner: split trend-up days (close>MA50) by TBR>0.5 vs <0.5 -- does buy-flow
     confirmation improve the (only-working) trend signal's forward return?
Daily Binance 2017-2026 (survivorship: current survivors -> relative reads, caveat).
20bps round-trip cost. ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

COST = 0.002
HZ = (1, 3, 5)
SPLIT = "2022-06-01"   # ~ first 60% train


def load(p):
    rows = []
    for r in csv.DictReader(gzip.open(p, "rt", encoding="utf-8")):
        if r.get("is_real", "true") == "false":
            continue
        qv = float(r["quote_volume"]); tb = float(r["taker_buy_quote"])
        rows.append((r["timestamp_utc"][:10], float(r["close"]), (tb / qv) if qv > 0 else 0.5))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    d1 = args.root / "binance" / "spot" / "1d"
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))

    close = {}; tbr = {}
    for s in uni["symbols"]:
        p = d1 / f"{s['binance_spot']}.csv.gz"
        if not p.exists():
            continue
        rows = load(p)
        b = s["base"]
        close[b] = {d: c for d, c, _ in rows}
        tbr[b] = {d: t for d, _, t in rows}
    dates = sorted(set().union(*[set(c) for c in close.values()]))
    di = {d: i for i, d in enumerate(dates)}

    def tbr_z(b, d):
        i = di[d]
        if i < 30: return None
        hist = [tbr[b].get(dates[j]) for j in range(i - 30, i)]
        hist = [x for x in hist if x is not None]
        if len(hist) < 20: return None
        m = sum(hist) / len(hist); sd = (sum((x - m) ** 2 for x in hist) / len(hist)) ** 0.5
        cur = tbr[b].get(d)
        return ((cur - m) / sd) if (cur is not None and sd > 0) else None
    def ret5(b, d):
        i = di[d]
        a = close[b].get(d); bb = close[b].get(dates[i - 5]) if i >= 5 else None
        return (a / bb - 1) if (a and bb and bb > 0) else None
    def fwd(b, d, h):
        i = di[d]
        a = close[b].get(dates[i + h]) if i + h < len(dates) else None
        e = close[b].get(d)
        return (a / e - 1) if (a and e and e > 0) else None
    def ma_up(b, d, w=50):
        i = di[d]
        if i < w: return None
        seg = [close[b].get(dates[j]) for j in range(i - w, i)]
        seg = [x for x in seg if x]
        cur = close[b].get(d)
        return (cur > sum(seg) / len(seg)) if (cur and len(seg) >= w * 0.6) else None

    # cross-sectional, per horizon, by TBR_z and (falsification) by past-5d return
    def xsec(rankfn, h, split):
        ls = [0, 0.0]; lo = [0, 0.0]; day = {}
        for d in dates:
            if (d < SPLIT) != (split == "train"):
                continue
            row = []
            for b in close:
                rv = rankfn(b, d); f = fwd(b, d, h)
                if rv is not None and f is not None:
                    row.append((b, rv, f))
            if len(row) < 20:
                continue
            row.sort(key=lambda x: x[1])
            k = max(1, len(row) // 10)
            low = row[:k]; high = row[-k:]
            xm = sum(x[2] for x in row) / len(row)
            hm = sum(x[2] for x in high) / k; lm = sum(x[2] for x in low) / k
            ls[0] += 1; ls[1] += (hm - lm) - 2 * COST
            lo[0] += 1; lo[1] += (hm - xm) - COST
            day[d] = (hm - lm) - 2 * COST
        # day-clustered t on long-short
        vals = list(day.values()); nd = len(vals)
        t = 0.0
        if nd > 2:
            m = sum(vals) / nd; sd = (sum((x - m) ** 2 for x in vals) / (nd - 1)) ** 0.5
            t = (m / (sd / math.sqrt(nd))) if sd > 0 else 0.0
        return (ls[1] / ls[0] * 100 if ls[0] else 0, lo[1] / lo[0] * 100 if lo[0] else 0, t, ls[0])

    L = ["# Daily cross-sectional TAKER-FLOW + trend conditioner (Binance 2017-2026, 20bps)\n"]
    L.append("H1: rank coins by per-coin TBR_z (30d). long-short = top10%-bottom10%; long-only = top vs xmean.\n")
    L.append(f"{'signal':>14} {'half':>6} {'h':>3} {'longshort%/reb':>14} {'longonly%':>10} {'clustered_t':>11} {'n':>5}")
    for name, fn in (("TBR_z", tbr_z), ("past5d_ret(falsif)", ret5)):
        for half in ("train", "test"):
            for h in HZ:
                lsv, lov, t, n = xsec(fn, h, half)
                L.append(f"{name:>14} {half:>6} {h:>3} {lsv:>+13.3f} {lov:>+10.3f} {t:>11.1f} {n:>5}")
    # conditioner: trend-up split by TBR>0.5
    L.append("\n## Conditioner: trend-up (close>MA50) days, forward 5d NET, split by daily TBR")
    for half in ("train", "test"):
        buck = defaultdict(lambda: [0, 0.0])
        for d in dates:
            if (d < SPLIT) != (half == "train"):
                continue
            for b in close:
                up = ma_up(b, d); f = fwd(b, d, 5); t = tbr[b].get(d)
                if up is None or f is None or t is None:
                    continue
                key = ("trendUp_TBR>0.5" if t > 0.5 else "trendUp_TBR<0.5") if up else ("trendDn_TBR>0.5" if t > 0.5 else "trendDn_TBR<0.5")
                c = buck[key]; c[0] += 1; c[1] += f - COST
        L.append(f"  --- {half} ---")
        for k in sorted(buck):
            c = buck[k]
            L.append(f"    {k:<16}: net5d {c[1]/c[0]*100:+.3f}% n={c[0]}")
    L.append("\nEdge if: TBR_z long-short positive AND same-sign train&test AND clustered t>3 AND")
    L.append("it beats the past5d-return falsification (flow adds beyond momentum). Conditioner helps")
    L.append("if trendUp_TBR>0.5 forward return > trendUp_TBR<0.5 consistently (free, no new trades).")
    report = "\n".join(L) + "\n"
    (args.output_dir / "daily-flow.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "daily-flow.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
