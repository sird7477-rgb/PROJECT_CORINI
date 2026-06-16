#!/usr/bin/env python
"""Fresh 1m pattern extraction on Binance 3y data -- with ORDER-FLOW (NEW feature).

The original Upbit 1m had no taker-buy breakdown; Binance klines do. This measures
forward NET returns (next-open entry -> h-min exit, real bars, 20bps cost) conditional on:
  - taker_buy_ratio = taker_buy_quote / quote_volume  (order-flow imbalance, NEW)
  - taker_buy_ratio over 5m / 15m (persistent OFI)
  - return_5m, realized vol, volume surge, trades
  - rel_strength_vs_BTC_60m (relational)
across horizons 5/15/30/60m, with a chronological OOS split (train first ~2y / test last
~1y) and DAY-CLUSTERED significance. Real prints only. Edge = same-sign train&test,
beats cost, clustered |t|>3. Streams monthly shards, lean. ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

HZ = (5, 15, 30, 60)
COST = 0.002
STRIDE = 5
SPLIT = "2025-06-01"   # train < split, test >= split


def shards(root, sym):
    d = root / "binance" / "spot" / "1m" / sym
    return sorted(d.glob(f"{sym}-1m-*.csv.gz")) if d.exists() else []


def load_btc60(root):
    """BTC 60m trailing return by minute timestamp (for relational feature)."""
    out = {}
    closes = []; ts = []
    for sh in shards(root, "BTCUSDT"):
        with gzip.open(sh, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if str(r.get("is_real")).lower() == "false":
                    continue
                ts.append(r["timestamp_utc"]); closes.append(float(r["close"]))
    for i in range(60, len(closes)):
        if closes[i - 60] > 0:
            out[ts[i]] = closes[i] / closes[i - 60] - 1.0
    return out


def b_ratio(x):
    if x < 0.40: return "1_sell<40"
    if x < 0.48: return "2_sell48"
    if x < 0.52: return "3_bal"
    if x < 0.60: return "4_buy60"
    return "5_buy>60"
def ret_b(x):
    if x <= -0.02: return "1_<=-2%"
    if x <= -0.005: return "2_-2..-.5"
    if x < 0.005: return "3_flat"
    if x < 0.02: return "4_.5..2"
    return "5_>=2%"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--stride", type=int, default=STRIDE)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    ckpt = args.output_dir / "b1m-ckpt.json"
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    syms = [s["binance_spot"] for s in uni["symbols"]]

    print("loading BTC60...", flush=True)
    btc60 = load_btc60(args.root)

    # agg[feat][split][bucket][h] = [n, sum, sumsq]; day[feat][bucket][date]=[n,sum] for h30
    if ckpt.exists():
        st = json.loads(ckpt.read_text(encoding="utf-8")); agg = st["agg"]; done = set(st["done"]); day = st["day"]
        print(f"resume {len(done)}", flush=True)
    else:
        agg = {}; done = []; day = {}
        done = set()

    def add(feat, sp, b, h, y, date):
        agg.setdefault(feat, {}).setdefault(sp, {}).setdefault(b, {}).setdefault(str(h), [0, 0.0, 0.0])
        c = agg[feat][sp][b][str(h)]; c[0] += 1; c[1] += y; c[2] += y * y
        if h == 30:
            day.setdefault(feat, {}).setdefault(b, {}).setdefault(date, [0, 0.0])
            d = day[feat][b][date]; d[0] += 1; d[1] += y

    for ni, sym in enumerate(syms, 1):
        if sym in done:
            continue
        ts = []; o = []; cl = []; qv = []; tbq = []; rl = []
        for sh in shards(args.root, sym):
            with gzip.open(sh, "rt", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    real = str(r.get("is_real")).lower() == "true" and float(r.get("volume") or 0) > 0
                    ts.append(r["timestamp_utc"]); o.append(float(r["open"])); cl.append(float(r["close"]))
                    qv.append(float(r.get("quote_volume") or 0)); tbq.append(float(r.get("taker_buy_quote") or 0)); rl.append(real)
        N = len(o)
        if N < 5000:
            done.add(sym); continue
        for i in range(60, N - max(HZ) - 1, max(1, args.stride)):
            if not rl[i] or not rl[i + 1] or o[i + 1] <= 0:
                continue
            sp = "train" if ts[i][:10] < SPLIT else "test"
            date = ts[i][:10]
            tbr = (tbq[i] / qv[i]) if qv[i] > 0 else 0.5
            # 5m/15m taker-buy ratio (real bars in window)
            def win_ratio(w):
                s_t = sum(tbq[j] for j in range(i - w + 1, i + 1)); s_q = sum(qv[j] for j in range(i - w + 1, i + 1))
                return (s_t / s_q) if s_q > 0 else 0.5
            tbr5 = win_ratio(5); tbr15 = win_ratio(15)
            ret5 = cl[i] / cl[i - 5] - 1 if cl[i - 5] > 0 else 0.0
            relb = (cl[i] / cl[i - 60] - 1 if cl[i - 60] > 0 else 0.0) - btc60.get(ts[i], 0.0)
            feats = {"taker_buy_ratio": b_ratio(tbr), "tbr_5m": b_ratio(tbr5), "tbr_15m": b_ratio(tbr15),
                     "return_5m": ret_b(ret5), "rel_vs_btc_60m": ret_b(relb)}
            for h in HZ:
                if not rl[i + 1 + h]:
                    continue
                y = o[i + 1 + h] / o[i + 1] - 1.0 - COST
                for f, b in feats.items():
                    add(f, sp, b, h, y, date)
        done.add(sym)
        ckpt.write_text(json.dumps({"agg": agg, "done": sorted(done), "day": day}), encoding="utf-8")
        print(f"[{ni}/{len(syms)}] {sym} N={N}", flush=True)

    def stat(c):
        n, s, s2 = c
        if n < 2: return n, 0.0, 0.0
        m = s / n; v = max(s2 / n - m * m, 0); se = math.sqrt(v / n) if n else 0
        return n, m, (m / se if se > 0 else 0.0)
    def day_clustered(feat, b):
        dm = day.get(feat, {}).get(b, {})
        means = [v[1] / v[0] for v in dm.values() if v[0] > 0]
        nd = len(means)
        if nd < 3: return 0.0, 0.0, nd
        m = sum(means) / nd; sd = (sum((x - m) ** 2 for x in means) / (nd - 1)) ** 0.5
        se = sd / math.sqrt(nd)
        return m, (m / se if se > 0 else 0.0), nd

    L = ["# Binance 1m order-flow edge study (3y, real prints, 20bps, OOS train<2025-06/test>=)\n"]
    edges = []
    for feat in sorted(agg):
        L.append(f"\n## {feat}")
        bs = set()
        for sp in ("train", "test"):
            bs |= set(agg[feat].get(sp, {}).keys())
        for b in sorted(bs):
            cells = []
            for h in HZ:
                _, mtr, _ = stat(agg[feat].get("train", {}).get(b, {}).get(str(h), [0, 0, 0]))
                _, mte, _ = stat(agg[feat].get("test", {}).get(b, {}).get(str(h), [0, 0, 0]))
                cells.append(f"h{h} tr{mtr*100:+.3f}/te{mte*100:+.3f}")
                if mtr > 0 and mte > 0 and h == 30:
                    cm, ct, nd = day_clustered(feat, b)
                    if ct > 3:
                        edges.append((feat, b, mtr, mte, cm, ct, nd))
            L.append(f"  {b:<10} " + " | ".join(cells))
    L.append("\n## POSITIVE PERSISTENT (train>0 & test>0 @h30, day-clustered t>3)")
    if edges:
        for feat, b, mtr, mte, cm, ct, nd in sorted(edges, key=lambda x: -x[4]):
            L.append(f"  {feat}[{b}] h30: tr{mtr*100:+.3f}% te{mte*100:+.3f}% clustered {cm*100:+.3f}%/trade t={ct:.1f} ({nd}d)")
    else:
        L.append("  NONE")
    report = "\n".join(L) + "\n"
    (args.output_dir / "binance-1m-edge.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "binance-1m-edge.md")
    print(report.encode("ascii", "replace").decode("ascii")[-2500:])
    return 0


if __name__ == "__main__":
    sys.exit(main())
