#!/usr/bin/env python
"""Exact 1-minute volatility/range statistics over the full-history universe,
WITH a full per-symbol breakdown.

Reads EVERY row of every full-history 1m shard (no sampling) and computes exact
mean and percentiles via a 1bp-resolution histogram (low memory) for:
range_pct_1m = (high-low)/close, |return_1m|, realized_volatility_15m.
Outputs a universe summary AND a per-symbol table so per-coin heterogeneity is
visible (fixed-% stops/trails are wrong if coins differ a lot). Resumable per
symbol.
"""
from __future__ import annotations
import gzip, csv, json
from pathlib import Path

ROOT = Path("data/runtime/preprocessed/realistic-intraday-v1/realistic-v1-full-257x365")
NBIN = 5000          # 1bp bins (0.0001) covering 0..50%
BINW = 0.0001
CKPT = ROOT / "vol-stats-checkpoint.json"


def new_hist():
    return [0] * (NBIN + 1)


def add(h, x):
    b = int(x / BINW)
    h[b if b < NBIN else NBIN] += 1


def summ(h):
    n = sum(h)
    if n == 0:
        return 0, 0.0, {}
    s = sum(c * ((i + 0.5) * BINW if i < NBIN else NBIN * BINW) for i, c in enumerate(h))
    mean = s / n
    targets = [("p25", .25), ("p50", .50), ("p75", .75), ("p90", .90), ("p95", .95), ("p99", .99)]
    qs = {}; cum = 0; ti = 0
    for i, c in enumerate(h):
        cum += c
        while ti < len(targets) and cum >= n * targets[ti][1]:
            qs[targets[ti][0]] = (i + 0.5) * BINW; ti += 1
    return n, mean, qs


def frac_ge(h, thr):
    n = sum(h); b = int(thr / BINW)
    return sum(h[b:]) / n if n else 0.0


def main():
    man = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    hist_limited = {}
    with (ROOT / "quality" / "data-quality-summary.csv").open(encoding="utf-8") as h:
        for r in csv.DictReader(h):
            hist_limited[r["symbol"]] = str(r.get("history_limited", "")).lower() == "true"
    syms = sorted({Path(p).name[:-7] for p in man["required_files"]
                   if p.startswith("features/1m/") and p.endswith(".csv.gz")
                   and not hist_limited.get(Path(p).name[:-7], False)})

    if CKPT.exists():
        st = json.loads(CKPT.read_text(encoding="utf-8"))
        H_range = st["H_range"]; H_abs = st["H_abs"]; H_vol = st["H_vol"]
        per = st["per"]; done = set(st["done"])
        print(f"resume: {len(done)} symbols", flush=True)
    else:
        H_range, H_abs, H_vol = new_hist(), new_hist(), new_hist()
        per = {}; done = set()

    for n, sym in enumerate(syms, 1):
        if sym in done:
            continue
        sh_r = new_hist(); sh_v = new_hist()
        with gzip.open(ROOT / "features" / "1m" / f"{sym}.csv.gz", "rt", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    rp = float(row["range_pct_1m"]); ar = abs(float(row["return_1m"])); rv = float(row["realized_volatility_15m"])
                except (KeyError, ValueError):
                    continue
                add(H_range, rp); add(H_abs, ar); add(H_vol, rv)
                add(sh_r, rp); add(sh_v, rv)
        nr, mr, qr = summ(sh_r); _, mv, qv = summ(sh_v)
        per[sym] = {"n": nr, "mean_range": mr, "med_range": qr.get("p50", 0), "p90_range": qr.get("p90", 0),
                    "p99_range": qr.get("p99", 0), "med_vol": qv.get("p50", 0)}
        done.add(sym)
        CKPT.write_text(json.dumps({"H_range": H_range, "H_abs": H_abs, "H_vol": H_vol, "per": per, "done": sorted(done)}), encoding="utf-8")
        print(f"[{n}/{len(syms)}] {sym} med_range={per[sym]['med_range']*100:.3f}%", flush=True)

    out = ["# Exact 1-minute volatility statistics (full-history universe, every bar)\n"]
    for name, h in (("range_pct_1m = (high-low)/close", H_range), ("abs(return_1m)", H_abs), ("realized_volatility_15m", H_vol)):
        n, mean, q = summ(h)
        out.append(f"\n## {name}   (n={n:,})")
        out.append(f"  mean={mean*100:.4f}%  p25={q.get('p25',0)*100:.4f}%  median={q.get('p50',0)*100:.4f}%  p75={q.get('p75',0)*100:.4f}%  p90={q.get('p90',0)*100:.4f}%  p95={q.get('p95',0)*100:.4f}%  p99={q.get('p99',0)*100:.4f}%")
    out.append("\n## Fraction of single 1m bars whose range exceeds a stop/trail width")
    for thr in (0.003, 0.005, 0.007, 0.01, 0.015, 0.02):
        out.append(f"  range >= {thr*100:.1f}% : {frac_ge(H_range, thr)*100:.2f}% of all bars")

    rows = sorted(per.items(), key=lambda kv: kv[1]["med_range"], reverse=True)
    out.append(f"\n## Per-symbol 1m range (all {len(rows)} full-history symbols, sorted by median range)")
    out.append(f"{'symbol':<13}{'mean%':>8}{'median%':>9}{'p90%':>8}{'p99%':>8}{'medVol%':>9}")
    for sym, s in rows:
        out.append(f"{sym:<13}{s['mean_range']*100:>8.3f}{s['med_range']*100:>9.3f}{s['p90_range']*100:>8.3f}{s['p99_range']*100:>8.3f}{s['med_vol']*100:>9.3f}")
    pv = sorted(x["med_range"] for x in per.values())
    out.append(f"\n## Per-symbol median-range spread: min={pv[0]*100:.3f}% / p25={pv[len(pv)//4]*100:.3f}% / median={pv[len(pv)//2]*100:.3f}% / p75={pv[3*len(pv)//4]*100:.3f}% / max={pv[-1]*100:.3f}%")
    report = "\n".join(out) + "\n"
    (ROOT / "vol-stats.md").write_text(report, encoding="utf-8")
    # machine-readable per-symbol table for later volatility-scaled stop design
    with (ROOT / "vol-stats-per-symbol.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["symbol", "bars", "mean_range", "median_range", "p90_range", "p99_range", "median_realized_vol_15m"])
        for sym, s in rows:
            w.writerow([sym, s["n"], f"{s['mean_range']:.6f}", f"{s['med_range']:.6f}", f"{s['p90_range']:.6f}", f"{s['p99_range']:.6f}", f"{s['med_vol']:.6f}"])
    print("=" * 60); print(report[:3000]); print("... WROTE", ROOT / "vol-stats.md", "and vol-stats-per-symbol.csv")


if __name__ == "__main__":
    main()
