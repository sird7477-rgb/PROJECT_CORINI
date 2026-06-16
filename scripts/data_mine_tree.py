#!/usr/bin/env python
"""Theory-free pattern mining: a hand-rolled CART regression tree on Binance 1m features
-> forward 30m NET return, judged purely by chronological OOS. No economic assumptions;
the tree finds any interaction. The honest judge is the in-sample vs OOS gap: if the
strategy is great in-sample and dead OOS, the 'patterns' were overfit noise.

Features per sampled real bar (all causal, info up to bar i): ret_1m/5m/15m/60m, realized
vol_15m/60m, volume z (vs 60m), taker_buy_ratio + tbr_15m (ORDER FLOW), trades z, rel vs
BTC 60m, minute-of-day. Target: (open[i+1+30]/open[i+1]-1) - 20bps. Train < 2025-06, test
>= 2025-06. Subsampled (stride + keep-1-in-K) for 32-bit pure Python. Reports OOS IC,
top-predicted-decile actual net, a long-if-pred>0 strategy net (day-clustered), vs the
in-sample versions, plus a SHUFFLE control (train target shuffled -> OOS IC should be ~0).
ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, random, sys
from pathlib import Path

COST = 0.002
STRIDE = 30
KEEPK = 6          # keep 1 of every K strided samples -> ~ manageable size
SPLIT = "2025-06-01"
MAXDEPTH = 4
MINLEAF = 800
FEATS = ["ret1", "ret5", "ret15", "ret60", "vol15", "vol60", "volz", "tbr", "tbr15", "tradez", "relbtc", "mod"]


def shards(root, sym):
    d = root / "binance" / "spot" / "1m" / sym
    return sorted(d.glob(f"{sym}-1m-*.csv.gz")) if d.exists() else []


def load_btc60(root):
    out = {}; cl = []; ts = []
    for sh in shards(root, "BTCUSDT"):
        for r in csv.DictReader(gzip.open(sh, "rt", encoding="utf-8")):
            if str(r.get("is_real")).lower() == "false":
                continue
            ts.append(r["timestamp_utc"]); cl.append(float(r["close"]))
    for i in range(60, len(cl)):
        if cl[i - 60] > 0:
            out[ts[i]] = cl[i] / cl[i - 60] - 1.0
    return out


def extract(root, syms, btc60):
    Xtr = []; ytr = []; Xte = []; yte = []; dte = []
    cnt = 0
    for ni, sym in enumerate(syms, 1):
        o = []; cl = []; qv = []; tbq = []; tr = []; ts = []; rl = []
        for sh in shards(root, sym):
            for r in csv.DictReader(gzip.open(sh, "rt", encoding="utf-8")):
                rl.append(str(r.get("is_real")).lower() == "true" and float(r.get("volume") or 0) > 0)
                o.append(float(r["open"])); cl.append(float(r["close"])); qv.append(float(r.get("quote_volume") or 0))
                tbq.append(float(r.get("taker_buy_quote") or 0)); tr.append(float(r.get("trades") or 0)); ts.append(r["timestamp_utc"])
        N = len(o)
        for i in range(60, N - 32, STRIDE):
            cnt += 1
            if cnt % KEEPK != 0:
                continue
            if not rl[i] or not rl[i + 1] or not rl[i + 1 + 30] or o[i + 1] <= 0:
                continue
            def rr(w):
                return cl[i] / cl[i - w] - 1.0 if cl[i - w] > 0 else 0.0
            vol15 = sum(abs(cl[j] / cl[j - 1] - 1) for j in range(i - 14, i + 1) if cl[j - 1] > 0) / 15
            vol60 = sum(abs(cl[j] / cl[j - 1] - 1) for j in range(i - 59, i + 1) if cl[j - 1] > 0) / 60
            q60 = sum(qv[i - 59:i + 1]) / 60
            volz = (qv[i] / q60) if q60 > 0 else 1.0
            t60 = sum(tr[i - 59:i + 1]) / 60
            tradez = (tr[i] / t60) if t60 > 0 else 1.0
            tbr = (tbq[i] / qv[i]) if qv[i] > 0 else 0.5
            st = sum(tbq[i - 14:i + 1]); sq = sum(qv[i - 14:i + 1]); tbr15 = (st / sq) if sq > 0 else 0.5
            relb = rr(60) - btc60.get(ts[i], 0.0)
            mod = int(ts[i][11:13]) * 60 + int(ts[i][14:16])
            x = [rr(1), rr(5), rr(15), rr(60), vol15, vol60, volz, tbr, tbr15, tradez, relb, mod]
            y = o[i + 1 + 30] / o[i + 1] - 1.0 - COST
            if ts[i][:10] < SPLIT:
                Xtr.append(x); ytr.append(y)
            else:
                Xte.append(x); yte.append(y); dte.append(ts[i][:10])
        print(f"[{ni}/{len(syms)}] {sym} train={len(Xtr)} test={len(Xte)}", flush=True)
    return Xtr, ytr, Xte, yte, dte


# ---- hand-rolled CART regression tree ----
def build(X, y, idx, depth):
    n = len(idx)
    mean = sum(y[i] for i in idx) / n
    if depth >= MAXDEPTH or n < 2 * MINLEAF:
        return ("leaf", mean)
    best = None  # (sse, feat, thr)
    for f in range(len(FEATS)):
        order = sorted(idx, key=lambda i: X[i][f])
        ys = [y[i] for i in order]
        n2 = len(ys)
        pre = [0.0] * (n2 + 1); pre2 = [0.0] * (n2 + 1)
        for k in range(n2):
            pre[k + 1] = pre[k] + ys[k]; pre2[k + 1] = pre2[k] + ys[k] * ys[k]
        for k in range(MINLEAF, n2 - MINLEAF + 1):
            # split between k-1 and k; ensure value strictly increases
            if X[order[k - 1]][f] == X[order[k]][f]:
                continue
            sl = pre[k]; sr = pre[n2] - pre[k]
            sse = (pre2[k] - sl * sl / k) + ((pre2[n2] - pre2[k]) - sr * sr / (n2 - k))
            if best is None or sse < best[0]:
                best = (sse, f, (X[order[k - 1]][f] + X[order[k]][f]) / 2, order[:k], order[k:])
    if best is None:
        return ("leaf", mean)
    _, f, thr, li, ri = best
    return ("node", f, thr, build(X, y, li, depth + 1), build(X, y, ri, depth + 1))


def predict(tree, x):
    while tree[0] == "node":
        _, f, thr, l, r = tree
        tree = l if x[f] <= thr else r
    return tree[1]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    syms = [s["binance_spot"] for s in uni["symbols"]]
    print("loading BTC60...", flush=True)
    btc60 = load_btc60(args.root)
    print("extracting features...", flush=True)
    Xtr, ytr, Xte, yte, dte = extract(args.root, syms, btc60)
    print(f"train={len(Xtr)} test={len(Xte)}", flush=True)

    def evaluate(tree, X, y, dates=None):
        preds = [predict(tree, x) for x in X]
        n = len(y)
        # IC: Spearman (rank corr)
        def ranks(v):
            order = sorted(range(len(v)), key=lambda i: v[i]); rk = [0] * len(v)
            for p, i in enumerate(order): rk[i] = p
            return rk
        rp = ranks(preds); ry = ranks(y)
        m = sum((rp[i] - ry[i]) ** 2 for i in range(n))
        rho = 1 - 6 * m / (n * (n * n - 1)) if n > 2 else 0
        # decile by prediction
        order = sorted(range(n), key=lambda i: preds[i]); k = max(1, n // 10)
        top = order[-k:]; bot = order[:k]
        top_net = sum(y[i] for i in top) / k; bot_net = sum(y[i] for i in bot) / k
        # strategy: long when pred>0
        longs = [i for i in range(n) if preds[i] > 0]
        strat = sum(y[i] for i in longs) / len(longs) if longs else 0.0
        # day-clustered t of the long strategy (test only)
        t = 0.0
        if dates is not None and longs:
            byd = {}
            for i in longs:
                byd.setdefault(dates[i], []).append(y[i])
            dm = [sum(v) / len(v) for v in byd.values()]
            if len(dm) > 2:
                mm = sum(dm) / len(dm); sd = (sum((x - mm) ** 2 for x in dm) / (len(dm) - 1)) ** 0.5
                t = mm / (sd / math.sqrt(len(dm))) if sd > 0 else 0.0
        return rho, top_net, bot_net, strat, (len(longs) if longs else 0), t

    tree = build(Xtr, ytr, list(range(len(Xtr))), 0)
    is_rho, is_top, is_bot, is_strat, is_nl, _ = evaluate(tree, Xtr, ytr)
    oos_rho, oos_top, oos_bot, oos_strat, oos_nl, oos_t = evaluate(tree, Xte, yte, dte)

    # shuffle control: shuffle train target, refit, OOS IC should be ~0
    rng = random.Random(0)
    ysh = ytr[:]; rng.shuffle(ysh)
    tree_sh = build(Xtr, ysh, list(range(len(Xtr))), 0)
    sh_rho, _, _, sh_strat, _, _ = evaluate(tree_sh, Xte, yte, dte)

    L = ["# Theory-free CART pattern mining on Binance 1m (fwd 30m NET, 20bps, OOS)\n"]
    L.append(f"features: {', '.join(FEATS)}")
    L.append(f"train={len(Xtr)} (<{SPLIT})  test={len(Xte)} (>=)  depth={MAXDEPTH} minleaf={MINLEAF}\n")
    L.append(f"{'metric':>22} {'in-sample':>11} {'OOS':>11}")
    L.append(f"{'Spearman IC':>22} {is_rho:>11.4f} {oos_rho:>11.4f}")
    L.append(f"{'top-decile net%/trade':>22} {is_top*100:>11.4f} {oos_top*100:>11.4f}")
    L.append(f"{'bottom-decile net%':>22} {is_bot*100:>11.4f} {oos_bot*100:>11.4f}")
    L.append(f"{'long-if-pred>0 net%':>22} {is_strat*100:>11.4f} {oos_strat*100:>11.4f}")
    L.append(f"\nOOS long-strategy: n_trades={oos_nl}, day-clustered t={oos_t:.2f}")
    L.append(f"SHUFFLE control OOS IC={sh_rho:.4f} (should be ~0), OOS strat net={sh_strat*100:.4f}%")
    L.append("\nVerdict: a real pattern needs OOS top-decile net>0 AND OOS long-strat net>0 AND")
    L.append("clustered t>3, with the SHUFFLE control near 0. If in-sample is strong but OOS ~ -cost,")
    L.append("the tree mined overfit noise -> confirms no cost-surviving pattern even theory-free.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "data-mine-tree.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "data-mine-tree.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
