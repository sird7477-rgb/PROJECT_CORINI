#!/usr/bin/env python
"""Direction 2: per-coin train->test expectancy persistence.

Every prior study POOLED all 257 coins; the pool mean is ~-cost. But the cross-section
of per-coin expectancies was never reported. If a stable SUBSET of coins carries
positive net expectancy, pooling hides it. The honest test of "is there a tradeable
subset" is persistence: rank coins by TRAIN net forward return, take the top-k, and
measure those SAME coins' TEST net. If train-winners stay positive OOS, the subset is
real; if they regress to ~-cost, it was in-sample luck.

Measured on REAL prints only (no fabricated bars). Two signal sets: (a) UNCONDITIONAL
(every real bar), (b) mild dip (return_5m in [-2%,-0.5%]). Horizon 30m, 20bps cost.
Reports top-decile train mean vs its test mean, plus a random-selection baseline and
the rank correlation of per-coin train vs test means (the real diagnostic). ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

H = 30
COST = 0.002
STRIDE = 5
SIG_LO, SIG_HI = -0.02, -0.005


def is_real(r):
    return str(r.get("gap_filled_bar")).lower() == "false" and float(r.get("volume") or 0.0) > 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--stride", type=int, default=STRIDE)
    args = ap.parse_args()
    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    if not validate_artifact_manifest(args.manifest_path, validation_as_of=as_of).ready:
        print("artifact_not_ready"); return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)
    ckpt = args.output_dir / "percoin-checkpoint.json"

    files = sorted(Path(p).name[:-7] for p in manifest["required_files"]
                   if p.startswith("features/1m/") and p.endswith(".csv.gz"))

    if ckpt.exists():
        st = json.loads(ckpt.read_text(encoding="utf-8")); done = set(st["done"]); per = st["per"]
        print(f"resume {len(done)}", flush=True)
    else:
        done = set(); per = {}   # sym -> {uncond:{train:[n,s],test:[n,s]}, dip:{...}}

    for ni, sym in enumerate(files, 1):
        if sym in done:
            continue
        p = root / "features" / "1m" / f"{sym}.csv.gz"
        if not p.exists():
            done.add(sym); continue
        o = []; r5 = []; rl = []
        with gzip.open(p, "rt", newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                o.append(float(r["open"])); r5.append(float(r.get("return_5m") or 0.0)); rl.append(is_real(r))
        N = len(o); split_idx = int(N * 0.6)
        acc = {"uncond": {"train": [0, 0.0], "test": [0, 0.0]}, "dip": {"train": [0, 0.0], "test": [0, 0.0]}}
        for i in range(0, N - H - 2, max(1, args.stride)):
            if not rl[i] or not rl[i + 1] or not rl[i + 1 + H]:
                continue
            entry = o[i + 1]
            if entry <= 0:
                continue
            y = o[i + 1 + H] / entry - 1.0 - COST
            sp = "train" if i < split_idx else "test"
            c = acc["uncond"][sp]; c[0] += 1; c[1] += y
            if SIG_LO <= r5[i] <= SIG_HI:
                c = acc["dip"][sp]; c[0] += 1; c[1] += y
        per[sym] = acc
        done.add(sym)
        ckpt.write_text(json.dumps({"done": sorted(done), "per": per}), encoding="utf-8")
        print(f"[{ni}/{len(files)}] {sym} N={N}", flush=True)

    def analyze(kind, minn=200):
        rows = []
        for sym, a in per.items():
            tr = a[kind]["train"]; te = a[kind]["test"]
            if tr[0] >= minn and te[0] >= minn:
                rows.append((sym, tr[1] / tr[0], te[1] / te[0], tr[0], te[0]))
        if len(rows) < 10:
            return [f"  {kind}: too few coins with n>={minn} (got {len(rows)})"]
        rows.sort(key=lambda x: -x[1])   # by train mean desc
        k = max(1, len(rows) // 10)
        top = rows[:k]
        top_train = sum(r[1] for r in top) / k
        top_test = sum(r[2] for r in top) / k          # SAME coins, test
        all_test = sum(r[2] for r in rows) / len(rows)  # universe test (random baseline)
        # rank correlation (Spearman) train vs test
        def ranks(vals):
            order = sorted(range(len(vals)), key=lambda i: vals[i])
            rk = [0] * len(vals)
            for pos, idx in enumerate(order): rk[idx] = pos
            return rk
        rtr = ranks([r[1] for r in rows]); rte = ranks([r[2] for r in rows])
        n = len(rows); dd = sum((rtr[i] - rte[i]) ** 2 for i in range(n))
        rho = 1 - 6 * dd / (n * (n * n - 1))
        out = [f"  {kind}: coins={len(rows)} (n>={minn})  top-decile k={k}",
               f"    top-decile TRAIN net {top_train*100:+.3f}%  -> same coins TEST net {top_test*100:+.3f}%",
               f"    universe TEST net (random baseline) {all_test*100:+.3f}%   persistence edge {(top_test-all_test)*100:+.3f}%",
               f"    Spearman rank corr (train vs test per-coin net): rho={rho:+.3f}"]
        return out

    L = ["# Per-coin train->test expectancy persistence (REAL prints, h30, 20bps)\n"]
    L.append("Tradeable subset exists only if top-decile-by-train coins stay net-positive OOS")
    L.append("AND beat the random (universe) test baseline AND rank corr rho is meaningfully >0.\n")
    for kind in ("uncond", "dip"):
        L += analyze(kind)
        L.append("")
    report = "\n".join(L) + "\n"
    (args.output_dir / "per-coin-persistence.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "per-coin-persistence.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
