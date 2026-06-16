#!/usr/bin/env python
"""Pre-registered theory-free pattern mine (implements docs/specs/pattern-mining-preregistration.md).

Vol-scaled triple-barrier labels (tradeable, realistic asymmetric fills), hand-rolled CART
regression, strict chronological split (train 2020-2024 / validation 2025-H1 / SEALED holdout
2025-09..2026-05), non-overlapping trades per coin, day-block bootstrap + shuffle control.
Holdout is evaluated ONLY with --unseal (one shot). Pure Python (no numpy). ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, pickle, random, sys
from array import array
from pathlib import Path

# ---- FROZEN config (pre-registration) ----
TRAIN_END = "2025-01-01"      # train: date < this
VAL_END = "2025-09-01"        # validation: TRAIN_END <= date < this ; holdout: date >= this
H = 120                       # vertical time limit (minutes)
K_UP, K_DOWN = 1.5, 1.0       # asymmetric barriers
TAU_UP = (0.010, 0.05); TAU_DN = (0.007, 0.025)   # (floor, cap)
TAU_UP_MIN = 0.006           # hard filter: drop event if tau_up below this
FEE_TAKER, FEE_MAKER, SLIP = 0.0010, 0.00002, 0.0010
VOLLB = 60                   # minutes for entry vol estimate
K_SPIKE, ABS_FLOOR = 5.0, 0.03   # abnormal pump/dump: |5m ret| >= max(K_SPIKE*5m-sigma, 3%)
CAND_STRIDE = 20             # advance when not entering
SUB_TRAIN = 200000           # subsample cap for tree fit
MAXDEPTH, MINLEAF = 4, 600
FEATS = ["ret1", "ret5", "ret15", "ret60", "vol15", "vol60", "volz", "tbr", "tbr15", "tradez", "relbtc", "mod",
         "px_ma50d", "px_ma200d", "ma50_200d"]   # +daily MA position (multi-day context)


def shards(root, sym):
    d = root / "binance" / "spot" / "1m" / sym
    return sorted(d.glob(f"{sym}-1m-*.csv.gz")) if d.exists() else []


# fast csv.reader with fixed KLINE_HEADER indices (verified against actual header):
# 4 ts,6 open,7 high,8 low,9 close,10 volume,11 quote_volume,12 trades,14 taker_buy_quote,15 is_real
def load_coin(root, sym):
    o = array('d'); hi = array('d'); lo = array('d'); cl = array('d'); qv = array('d'); tbq = array('d'); tr = array('d')
    ts = []; rl = bytearray()   # array.array = 8B/val (vs ~28B list); bytearray for is_real
    for sh in shards(root, sym):
        with gzip.open(sh, "rt", encoding="utf-8", newline="") as fh:
            rd = csv.reader(fh); next(rd, None)
            for c in rd:
                o.append(float(c[6])); hi.append(float(c[7])); lo.append(float(c[8]))
                cl.append(float(c[9])); qv.append(float(c[11])); tbq.append(float(c[14]))
                tr.append(float(c[12])); ts.append(c[4])
                rl.append(1 if (c[15] == "true" and float(c[10]) > 0) else 0)
    return o, hi, lo, cl, qv, tbq, tr, ts, rl


def load_daily_ma(root, sym):
    """date 'YYYY-MM-DD' -> (ma50, ma200) of daily close, CAUSAL (uses days strictly before)."""
    p = root / "binance" / "spot" / "1d" / f"{sym}.csv.gz"
    if not p.exists():
        return {}
    dts = []; cls = []
    with gzip.open(p, "rt", encoding="utf-8", newline="") as fh:
        rd = csv.reader(fh); next(rd, None)
        for c in rd:
            if c[15] == "false":
                continue
            dts.append(c[4][:10]); cls.append(float(c[9]))
    out = {}
    for k in range(len(dts)):
        ma50 = sum(cls[k - 50:k]) / 50 if k >= 50 else 0.0     # days before k (causal)
        ma200 = sum(cls[k - 200:k]) / 200 if k >= 200 else 0.0
        out[dts[k]] = (ma50, ma200)
    return out


def load_btc60(root):
    out = {}; cl = []; ts = []
    for sh in shards(root, "BTCUSDT"):
        with gzip.open(sh, "rt", encoding="utf-8", newline="") as fh:
            rd = csv.reader(fh); next(rd, None)
            for c in rd:
                if c[15] == "false":
                    continue
                ts.append(c[4]); cl.append(float(c[9]))
    for i in range(60, len(cl)):
        if cl[i - 60] > 0:
            out[ts[i]] = cl[i] / cl[i - 60] - 1.0
    return out


def prefix(cl):
    n = len(cl)
    p1 = array('d', bytes(8 * (n + 1))); p2 = array('d', bytes(8 * (n + 1)))
    for i in range(1, n):   # ret[0]=0 so p1[1]=0 (zero-init); accumulate from i=1
        r = cl[i] / cl[i - 1] - 1.0 if cl[i - 1] > 0 else 0.0
        p1[i + 1] = p1[i] + r; p2[i + 1] = p2[i] + r * r
    return p1, p2


def std_at(p1, p2, i, w=VOLLB):
    a = i - w + 1
    if a < 0: return 0.0
    m = (p1[i + 1] - p1[a]) / w; v = (p2[i + 1] - p2[a]) / w - m * m
    return math.sqrt(v) if v > 0 else 0.0


def btc_month_regime(root):
    """month 'YYYY-MM' -> up/side/down by BTC monthly return (daily 1d file)."""
    p = root / "binance" / "spot" / "1d" / "BTCUSDT.csv.gz"
    monthly = {}
    for r in csv.DictReader(gzip.open(p, "rt", encoding="utf-8")):
        monthly[r["timestamp_utc"][:7]] = float(r["close"])  # last close seen in month
    months = sorted(monthly)
    reg = {}
    for k in range(1, len(months)):
        prev = monthly[months[k - 1]]; cur = monthly[months[k]]
        ret = (cur / prev - 1) if prev > 0 else 0.0
        reg[months[k]] = "up" if ret > 0.05 else ("down" if ret < -0.05 else "side")
    return reg


def extract(root, syms, btc60):
    """Return dict period -> {'X':[], 'y':[], 'date':[], 'diag':[]}."""
    out = {p: {"X": [], "y": [], "date": [], "reason": []} for p in ("train", "val", "hold")}
    diag = {"target": 0, "stop": 0, "timeout": 0, "filtered": 0, "spike": 0, "mae": 0.0, "mfe": 0.0, "n": 0}
    CAPS = {"train": 300000, "val": 150000, "hold": 150000}   # reservoir caps (bound 32-bit memory)
    seen = {"train": 0, "val": 0, "hold": 0}
    ext_rng = random.Random(1)

    def store(per, x, y, d, reason):
        seen[per] += 1; pool = out[per]
        if len(pool["y"]) < CAPS[per]:
            pool["X"].append(x); pool["y"].append(y); pool["date"].append(d); pool["reason"].append(reason)
        else:
            j = ext_rng.randrange(seen[per])
            if j < CAPS[per]:
                pool["X"][j] = x; pool["y"][j] = y; pool["date"][j] = d; pool["reason"][j] = reason
    for ni, sym in enumerate(syms, 1):
        o, hi, lo, cl, qv, tbq, tr, ts, rl = load_coin(root, sym)
        N = len(o)
        if N < 5000:
            continue
        p1, p2 = prefix(cl)
        dma = load_daily_ma(root, sym)   # daily MA position (multi-day context)
        i = VOLLB + 1
        while i < N - H - 2:
            if not rl[i] or not rl[i + 1] or o[i + 1] <= 0:
                i += 1; continue
            sd = std_at(p1, p2, i)   # entry vol (pre-entry), O(1)
            if sd <= 0:
                i += CAND_STRIDE; continue
            vscaled = sd * math.sqrt(H)
            tau_up = min(max(K_UP * vscaled, TAU_UP[0]), TAU_UP[1])
            tau_dn = min(max(K_DOWN * vscaled, TAU_DN[0]), TAU_DN[1])
            if tau_up < TAU_UP_MIN:
                diag["filtered"] += 1; i += CAND_STRIDE; continue
            # exclude ABNORMAL spike entries from the NORMAL mine (studied separately)
            ret5_now = cl[i] / cl[i - 5] - 1.0 if cl[i - 5] > 0 else 0.0
            if abs(ret5_now) >= max(K_SPIKE * sd * math.sqrt(5), ABS_FLOOR):
                diag["spike"] += 1; i += CAND_STRIDE; continue
            entry = o[i + 1]
            up = entry * (1 + tau_up); dn = entry * (1 - tau_dn)
            exit_idx = -1; reason = "timeout"; mae = 0.0; mfe = 0.0
            for j in range(i + 1, min(i + 1 + H, N)):
                if not rl[j]:
                    continue
                ad = lo[j] / entry - 1; fa = hi[j] / entry - 1
                if ad < mae: mae = ad
                if fa > mfe: mfe = fa
                hit_dn = lo[j] <= dn; hit_up = hi[j] >= up
                if hit_dn:               # tie -> stop first (conservative)
                    exit_idx = j; reason = "stop"; break
                if hit_up:
                    exit_idx = j; reason = "target"; break
            if exit_idx < 0:
                exit_idx = min(i + 1 + H, N - 1)
            if reason == "target":
                y = tau_up - (FEE_TAKER + FEE_MAKER)
            elif reason == "stop":
                y = -tau_dn - (FEE_TAKER + FEE_TAKER) - SLIP
            else:
                ex = o[exit_idx]
                y = (ex / entry - 1) - (FEE_TAKER + FEE_TAKER) if ex > 0 else -(FEE_TAKER + FEE_TAKER)
            # features (pre-entry only)
            def rr(w):
                return cl[i] / cl[i - w] - 1.0 if (i - w >= 0 and cl[i - w] > 0) else 0.0
            vol15 = sum(abs(cl[j] / cl[j - 1] - 1) for j in range(i - 14, i + 1) if cl[j - 1] > 0) / 15
            q60 = sum(qv[i - 59:i + 1]) / 60; volz = (qv[i] / q60) if q60 > 0 else 1.0
            t60 = sum(tr[i - 59:i + 1]) / 60; tradez = (tr[i] / t60) if t60 > 0 else 1.0
            tbr = (tbq[i] / qv[i]) if qv[i] > 0 else 0.5
            sq = sum(qv[i - 14:i + 1]); stk = sum(tbq[i - 14:i + 1]); tbr15 = (stk / sq) if sq > 0 else 0.5
            relb = rr(60) - btc60.get(ts[i], 0.0)
            mod = int(ts[i][11:13]) * 60 + int(ts[i][14:16])
            d = ts[i][:10]
            ma50d, ma200d = dma.get(d, (0.0, 0.0)); px = cl[i]
            f_ma50 = (px / ma50d - 1) if ma50d > 0 else 0.0
            f_ma200 = (px / ma200d - 1) if ma200d > 0 else 0.0
            f_align = (ma50d / ma200d - 1) if (ma50d > 0 and ma200d > 0) else 0.0
            x = [rr(1), rr(5), rr(15), rr(60), vol15, sd, volz, tbr, tbr15, tradez, relb, mod, f_ma50, f_ma200, f_align]
            per = "train" if d < TRAIN_END else ("val" if d < VAL_END else "hold")
            # purge/embargo: skip events whose holding window crosses a seam (approx by date)
            d_exit = ts[exit_idx][:10]
            cross = (d < TRAIN_END <= d_exit) or (d < VAL_END <= d_exit)
            if not cross:
                store(per, x, y, d, reason)
            diag[reason] += 1; diag["mae"] += mae; diag["mfe"] += mfe; diag["n"] += 1
            i = exit_idx + 1   # NON-OVERLAPPING per coin
        print(f"[{ni}/{len(syms)}] {sym} N={N} tr={len(out['train']['y'])} val={len(out['val']['y'])} hold={len(out['hold']['y'])}", flush=True)
    return out, diag


# ---- CART ----
def build(X, y, idx, depth):
    n = len(idx); mean = sum(y[i] for i in idx) / n
    if depth >= MAXDEPTH or n < 2 * MINLEAF:
        return ("leaf", mean)
    best = None
    for f in range(len(FEATS)):
        order = sorted(idx, key=lambda i: X[i][f]); ys = [y[i] for i in order]; n2 = len(ys)
        pre = [0.0] * (n2 + 1); pre2 = [0.0] * (n2 + 1)
        for k in range(n2):
            pre[k + 1] = pre[k] + ys[k]; pre2[k + 1] = pre2[k] + ys[k] * ys[k]
        for k in range(MINLEAF, n2 - MINLEAF + 1):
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
        tree = tree[3] if x[tree[1]] <= tree[2] else tree[4]
    return tree[1]


def print_tree(t, depth, lines):
    pad = "  " * depth
    if t[0] == "leaf":
        lines.append(f"{pad}=> net {t[1] * 100:+.3f}%")
    else:
        _, f, thr, l, r = t
        lines.append(f"{pad}if {FEATS[f]} <= {thr:.5g}:")
        print_tree(l, depth + 1, lines)
        lines.append(f"{pad}else ({FEATS[f]} > {thr:.5g}):")
        print_tree(r, depth + 1, lines)
    return lines


def feat_usage(t, cnt):
    if t[0] == "node":
        cnt[FEATS[t[1]]] = cnt.get(FEATS[t[1]], 0) + 1
        feat_usage(t[3], cnt); feat_usage(t[4], cnt)
    return cnt


def evaluate(tree, X, y, dates, rng, reasons=None):
    n = len(y)
    preds = [predict(tree, X[i]) for i in range(n)]
    longs = [i for i in range(n) if preds[i] > 0]
    strat = sum(y[i] for i in longs) / len(longs) if longs else 0.0
    asym = None
    if reasons is not None and longs:
        wr = {"target": [0, 0.0], "stop": [0, 0.0], "timeout": [0, 0.0]}
        for i in longs:
            c = wr.get(reasons[i])
            if c: c[0] += 1; c[1] += y[i]
        asym = wr
    order = sorted(range(n), key=lambda i: preds[i]); k = max(1, n // 10)
    topnet = sum(y[i] for i in order[-k:]) / k
    # day-block bootstrap on the long strategy
    byd = {}
    for i in longs:
        byd.setdefault(dates[i], []).append(y[i])
    daymeans = {d: sum(v) / len(v) for d, v in byd.items()}
    days = list(daymeans)
    t = 0.0; p = 1.0; lo = hi = 0.0
    if len(days) > 3:
        dm = [daymeans[d] for d in days]
        m = sum(dm) / len(dm); sd = (sum((x - m) ** 2 for x in dm) / (len(dm) - 1)) ** 0.5
        t = m / (sd / math.sqrt(len(dm))) if sd > 0 else 0.0
        boots = []
        for _ in range(1000):
            s = sum(daymeans[days[rng.randrange(len(days))]] for _ in days) / len(days)
            boots.append(s)
        boots.sort()
        lo = boots[25]; hi = boots[974]
        p = sum(1 for b in boots if b <= 0) / len(boots)
    return {"strat": strat, "topnet": topnet, "n": len(longs), "ndays": len(days),
            "t": t, "ci": (lo, hi), "p_le0": p, "asym": asym}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--unseal", action="store_true", help="ONE-SHOT: evaluate the sealed holdout")
    ap.add_argument("--fast", type=int, default=0, help="quick run on first N coins (tree inspection)")
    ap.add_argument("--from-cache", action="store_true", help="load extracted pools from cache (skip re-parse)")
    ap.add_argument("--ensemble", type=int, default=0, help="bag N bootstrap trees, average preds (combination test)")
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    syms = [s["binance_spot"] for s in uni["symbols"]]
    if args.fast:
        syms = syms[:args.fast]
    rng = random.Random(42)
    cache = args.output_dir / "extract_cache.pkl"
    if args.from_cache and cache.exists():
        print("loading extract cache...", flush=True)
        with open(cache, "rb") as f:
            data, diag = pickle.load(f)
    else:
        print("loading BTC60...", flush=True); btc60 = load_btc60(args.root)
        print("extracting (triple-barrier, non-overlapping)...", flush=True)
        data, diag = extract(args.root, syms, btc60)
        with open(cache, "wb") as f:
            pickle.dump((data, diag), f, protocol=4)

    Xtr, ytr, dtr, Rtr = data["train"]["X"], data["train"]["y"], data["train"]["date"], data["train"]["reason"]
    if len(ytr) > SUB_TRAIN:
        keep = sorted(rng.sample(range(len(ytr)), SUB_TRAIN))
        Xtr = [Xtr[i] for i in keep]; ytr = [ytr[i] for i in keep]; dtr = [dtr[i] for i in keep]; Rtr = [Rtr[i] for i in keep]
    tree = build(Xtr, ytr, list(range(len(Xtr))), 0)
    if args.ensemble:
        M = args.ensemble; B = min(80000, len(Xtr)); vX0 = data["val"]["X"]; vY0 = data["val"]["y"]; vD0 = data["val"]["date"]
        acc = [0.0] * len(vX0)
        for m in range(M):
            idx = [rng.randrange(len(Xtr)) for _ in range(B)]
            tm = build([Xtr[i] for i in idx], [ytr[i] for i in idx], list(range(B)), 0)
            for j in range(len(vX0)):
                acc[j] += predict(tm, vX0[j])
            print(f"  ensemble tree {m+1}/{M}", flush=True)
        preds = [a / M for a in acc]
        longs = [j for j in range(len(vY0)) if preds[j] > 0]
        net = sum(vY0[j] for j in longs) / len(longs) if longs else 0.0
        byd = {}
        for j in longs:
            byd.setdefault(vD0[j], []).append(vY0[j])
        dm = [sum(v) / len(v) for v in byd.values()]
        t = 0.0
        if len(dm) > 2:
            mm = sum(dm) / len(dm); sd = (sum((x - mm) ** 2 for x in dm) / (len(dm) - 1)) ** 0.5
            t = mm / (sd / math.sqrt(len(dm))) if sd > 0 else 0.0
        ln = f"ENSEMBLE({M} bagged trees) VALIDATION long-net {net*100:+.4f}%/trade n={len(longs)} days={len(dm)} t={t:+.1f}"
        (args.output_dir / "ensemble.md").write_text(ln + "\n", encoding="utf-8")
        print(ln); return 0
    res_tr = evaluate(tree, Xtr, ytr, dtr, rng, Rtr)
    vX, vY, vD, vR = data["val"]["X"], data["val"]["y"], data["val"]["date"], data["val"]["reason"]
    res_val = evaluate(tree, vX, vY, vD, rng, vR)
    # shuffle control
    ysh = ytr[:]; rng.shuffle(ysh)
    tree_sh = build(Xtr, ysh, list(range(len(Xtr))), 0)
    res_sh = evaluate(tree_sh, vX, vY, vD, rng, vR)

    # ---- stationarity diagnostics (train+val zone; holdout stays sealed) ----
    regmap = btc_month_regime(args.root)
    aX = data["train"]["X"] + data["val"]["X"]; aY = data["train"]["y"] + data["val"]["y"]; aD = data["train"]["date"] + data["val"]["date"]
    years = sorted(set(d[:4] for d in aD))
    def fit_sub(idx, cap=90000):
        if len(idx) > cap:
            idx = sorted(rng.sample(idx, cap))
        return build([aX[i] for i in idx], [aY[i] for i in idx], list(range(len(idx))), 0), idx
    wf = []  # (trainY, testY, net, n, t)
    for Y in years[:-1]:
        iY = [i for i in range(len(aD)) if aD[i][:4] == Y]
        iN = [i for i in range(len(aD)) if aD[i][:4] == str(int(Y) + 1)]
        if len(iY) < 2 * MINLEAF or len(iN) < 50:
            continue
        tY, sub = fit_sub(iY)
        r = evaluate(tY, [aX[i] for i in iN], [aY[i] for i in iN], [aD[i] for i in iN], rng)
        wf.append((Y, str(int(Y) + 1), r["strat"] * 100, r["n"], r["t"]))
    # regime breakdown of the MAIN tree on the val zone
    def regime_net(tree, X, y, dates):
        res = {"up": [0, 0.0], "side": [0, 0.0], "down": [0, 0.0]}
        for i in range(len(y)):
            if predict(tree, X[i]) > 0:
                reg = regmap.get(dates[i][:7], "side"); c = res[reg]; c[0] += 1; c[1] += y[i]
        return {k: (v[1] / v[0] * 100 if v[0] else 0.0, v[0]) for k, v in res.items()}
    reg_val = regime_net(tree, data["val"]["X"], data["val"]["y"], data["val"]["date"])

    # META-LABEL: train a classifier to predict target-vs-stop and FILTER OUT stop-bound entries
    mi = [i for i, r in enumerate(data["train"]["reason"]) if r in ("target", "stop")]
    if len(mi) > 200000:
        mi = sorted(rng.sample(mi, 200000))
    Xm = [data["train"]["X"][i] for i in mi]
    ym = [1.0 if data["train"]["reason"][i] == "target" else 0.0 for i in mi]
    mtree = build(Xm, ym, list(range(len(Xm))), 0)
    vX2 = data["val"]["X"]; vY2 = data["val"]["y"]; vR2 = data["val"]["reason"]
    vp = [predict(mtree, x) for x in vX2]
    morder = sorted(range(len(vp)), key=lambda i: vp[i])
    meta_rows = []
    for q, lab in ((1.0, "all"), (0.5, "top50%"), (0.25, "top25%"), (0.10, "top10%")):
        k = max(1, int(len(morder) * q)); top = morder[-k:]
        net = sum(vY2[i] for i in top) / k
        nt = sum(1 for i in top if vR2[i] == "target"); ns = sum(1 for i in top if vR2[i] == "stop")
        meta_rows.append((lab, net * 100, (nt / (nt + ns) * 100 if (nt + ns) else 0.0), k))

    L = ["# Pre-registered triple-barrier CART mine (Binance 1m 2020-2026)\n"]
    n = diag["n"] or 1
    L.append(f"events: target {diag['target']} stop {diag['stop']} timeout {diag['timeout']} filtered {diag['filtered']} spike-excluded {diag['spike']}")
    L.append(f"mean MAE {diag['mae']/n*100:+.3f}%  mean MFE {diag['mfe']/n*100:+.3f}%")
    L.append(f"samples: train {len(data['train']['y'])} val {len(data['val']['y'])} hold {len(data['hold']['y'])} (train fit on {len(ytr)})\n")
    def line(tag, r):
        return (f"  {tag:>10}: long-net {r['strat']*100:+.4f}%/trade  top-decile {r['topnet']*100:+.4f}%  "
                f"n={r['n']} days={r['ndays']} t={r['t']:+.1f} 95%CI[{r['ci'][0]*100:+.3f},{r['ci'][1]*100:+.3f}] p(<=0)={r['p_le0']:.3f}")
    L.append("## results (long-if-pred>0, net of realistic asymmetric cost)")
    L.append(line("train(IS)", res_tr))
    L.append(line("VALIDATION", res_val))
    L.append(line("shuffle", res_sh) + "   <- control, must be ~0 / p~0.5")

    def asym_line(tag, r):
        a = r.get("asym")
        if not a:
            return f"  {tag}: (no longs / n/a)"
        tot = sum(a[k][0] for k in a) or 1
        parts = []
        for k in ("target", "stop", "timeout"):
            nn, ss = a[k]
            parts.append(f"{k} {100*nn/tot:.0f}% avg{ss/nn*100:+.3f}%" if nn else f"{k} 0%")
        return f"  {tag}: " + " | ".join(parts)
    L.append("\n## stop/take-profit asymmetry (predicted-long trades: hit-rate & avg net by exit)")
    L.append(asym_line("train(IS)", res_tr))
    L.append(asym_line("VALIDATION", res_val))
    L.append("\n## per-year walk-forward (train year Y -> test Y+1, long-net %/trade)")
    for ty, te, net, nn, tt in wf:
        L.append(f"  {ty}->{te}: {net:+.4f}%  n={nn} t={tt:+.1f}")
    pos_years = sum(1 for _, _, net, _, _ in wf if net > 0)
    L.append(f"  -> positive in {pos_years}/{len(wf)} year-transitions (need majority + same sign for robustness)")
    L.append("\n## monthly regime breakdown of main tree (validation zone)")
    for reg in ("up", "side", "down"):
        net, nn = reg_val[reg]
        L.append(f"  {reg:>5} months: long-net {net:+.4f}%/trade  n={nn}")
    L.append("  -> edge confined to one regime = regime-specific, not a general pattern")
    L.append("\n## META-LABEL stop-filter (take only val trades the meta-tree predicts most likely TARGET)")
    L.append(f"  {'filter':>8} {'val_net%':>10} {'target_rate%':>13} {'n':>7}")
    for lab, net, tr, k in meta_rows:
        L.append(f"  {lab:>8} {net:>+10.4f} {tr:>13.1f} {k:>7}")
    L.append("  works ONLY if tighter filters raise val_net above 0 AND target_rate climbs OOS;")
    L.append("  flat/declining => can't predict which entries stop (= the direction wall again).")
    if args.unseal:
        res_h = evaluate(tree, data["hold"]["X"], data["hold"]["y"], data["hold"]["date"], rng)
        L.append("\n## SEALED HOLDOUT (one-shot)")
        L.append(line("HOLDOUT", res_h))
    else:
        L.append("\n(holdout NOT touched; rerun with --unseal only ONCE if validation passes the bar)")
    L.append("\n## WHAT THE TREE LEARNED (splits = the 'pattern'; feature usage)")
    fu = feat_usage(tree, {})
    L.append("  feature split-count: " + ", ".join(f"{k}:{v}" for k, v in sorted(fu.items(), key=lambda x: -x[1])))
    L += ["  " + ln for ln in print_tree(tree, 0, [])]
    L.append("\nDecision bar: VALIDATION long-net comfortably > 0 after cost, p(<=0)<0.01, t>3, AND")
    L.append("shuffle ~0; then ONE-SHOT holdout must replicate (same sign, >=60%, p<0.05).")
    report = "\n".join(L) + "\n"
    (args.output_dir / "data-mine-v2.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "data-mine-v2.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
