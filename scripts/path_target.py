#!/usr/bin/env python
"""Direction 1: path-dependent targets (first-touch / MFE-MAE) on the mild-dip family.

Every prior measure used a fixed-horizon open-to-open mean, which is blind to intrabar
path. A signal can have ~0 fixed-horizon mean yet reliably touch +tau before -tau
(harvestable by a bracket order). This measures, for the mild mean-reversion signal
(return_5m in [-2%,-0.5%]) on REAL prints only:
  - first-touch: P(high hits +tau before low hits -tau) within H bars; SAME-BAR ties
    resolved to the STOP (conservative -- assume the adverse leg fills first);
  - bracket net expectancy = p*tau - (1-p)*tau - cost (time-exit at horizon if neither);
  - MFE/MAE: mean max-favorable and max-adverse excursion over H.
Conditioned additionally on calm/normal volatility (where slippage is bounded, unlike
crashes). OOS train/test, day-clustered SE. tau in {0.5%,1%,2%}, H=60m, 20bps cost.
ASCII output. Honest caveat: intrabar first-touch is optimistic about fill order even
with the conservative tie rule; treat positives as upper bounds.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

SIG_LO, SIG_HI = -0.02, -0.005
H = 60
TAUS = (0.005, 0.01, 0.02)
COST = 0.002
STRIDE = 5
CALM_VOL = 0.01   # realized_volatility_15m below this = calm/normal (exclude wild)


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
    ckpt = args.output_dir / "path-checkpoint.json"

    files = sorted(Path(p).name[:-7] for p in manifest["required_files"]
                   if p.startswith("features/1m/") and p.endswith(".csv.gz"))

    # per split: tau -> [n, n_target_first]; mfe/mae sums; bracket net sums; per-day for clustering
    def fresh():
        return {
            "tau": {t: [0, 0] for t in TAUS},          # n, target_first
            "bracket": {t: [0, 0.0] for t in TAUS},     # n, sum_net
            "mfe": [0, 0.0], "mae": [0, 0.0],
            "day": defaultdict(lambda: [0, 0.0]),       # date -> [n, sum_net] for tau=0.01
        }
    if ckpt.exists():
        st = json.loads(ckpt.read_text(encoding="utf-8")); done = set(st["done"])
        S = {sp: _restore(st["S"][sp]) for sp in ("train", "test")}
        print(f"resume {len(done)}", flush=True)
    else:
        done = set(); S = {"train": fresh(), "test": fresh()}

    for ni, sym in enumerate(files, 1):
        if sym in done:
            continue
        p = root / "features" / "1m" / f"{sym}.csv.gz"
        if not p.exists():
            done.add(sym); continue
        o = []; hi = []; lo = []; r5 = []; v15 = []; rl = []; ts = []
        with gzip.open(p, "rt", newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                o.append(float(r["open"])); hi.append(float(r["high"])); lo.append(float(r["low"]))
                r5.append(float(r.get("return_5m") or 0.0))
                v15.append(float(r.get("realized_volatility_15m") or 0.0))
                rl.append(is_real(r)); ts.append(r["timestamp_utc"])
        N = len(o); split_idx = int(N * 0.6)
        for i in range(0, N - H - 2, max(1, args.stride)):
            if not rl[i] or not rl[i + 1]:
                continue
            if not (SIG_LO <= r5[i] <= SIG_HI):
                continue
            if v15[i] >= CALM_VOL:                  # restrict to bounded-slippage conditions
                continue
            entry = o[i + 1]
            if entry <= 0:
                continue
            sp = "train" if i < split_idx else "test"
            st_ = S[sp]; d = ts[i][:10]
            # walk forward over REAL bars, track first-touch per tau, and MFE/MAE
            mfe = 0.0; mae = 0.0
            first = {t: 0 for t in TAUS}            # 0 none, +1 target, -1 stop
            for j in range(i + 1, min(i + 1 + H, N)):
                if not rl[j]:
                    continue
                up = hi[j] / entry - 1.0; dn = lo[j] / entry - 1.0
                if up > mfe: mfe = up
                if dn < mae: mae = dn
                for t in TAUS:
                    if first[t] == 0:
                        hit_stop = dn <= -t; hit_tgt = up >= t
                        if hit_stop:               # same-bar tie -> stop first (conservative)
                            first[t] = -1
                        elif hit_tgt:
                            first[t] = 1
            st_["mfe"][0] += 1; st_["mfe"][1] += mfe
            st_["mae"][0] += 1; st_["mae"][1] += mae
            for t in TAUS:
                c = st_["tau"][t]; c[0] += 1
                if first[t] == 1:
                    c[1] += 1; net = t - COST
                elif first[t] == -1:
                    net = -t - COST
                else:
                    net = o[min(i + 1 + H, N - 1)] / entry - 1.0 - COST   # time exit
                b = st_["bracket"][t]; b[0] += 1; b[1] += net
                if t == 0.01:
                    dd = st_["day"][d]; dd[0] += 1; dd[1] += net
        done.add(sym)
        ckpt.write_text(json.dumps({"done": sorted(done), "S": {sp: _dump(S[sp]) for sp in S}}), encoding="utf-8")
        print(f"[{ni}/{len(files)}] {sym} N={N}", flush=True)

    def clustered(daymap):
        means = [v[1] / v[0] for v in daymap.values() if v[0] > 0]
        nd = len(means)
        if nd < 2: return 0.0, 0.0, 0.0, nd
        m = sum(means) / nd
        sd = (sum((x - m) ** 2 for x in means) / (nd - 1)) ** 0.5
        se = sd / math.sqrt(nd)
        return m, (m / se if se > 0 else 0.0), 3 * se, nd

    L = ["# Path-dependent target study (mild dip, calm/normal vol, REAL prints)\n"]
    L.append(f"Signal return_5m in [-2%,-0.5%] & vol_15m<{CALM_VOL}. H={H}m, cost {COST*1e4:.0f}bp.")
    L.append("first-touch ties -> STOP (conservative). bracket net = +/-tau - cost; time-exit if neither.\n")
    for sp in ("train", "test"):
        st_ = S[sp]
        nmf = st_["mfe"][0]
        L.append(f"===== {sp.upper()}  (n={nmf}) =====")
        L.append(f"  MFE mean {st_['mfe'][1]/nmf*100:+.3f}%   MAE mean {st_['mae'][1]/nmf*100:+.3f}%" if nmf else "  n=0")
        for t in TAUS:
            c = st_["tau"][t]; b = st_["bracket"][t]
            if c[0]:
                p = c[1] / c[0]
                need = (COST / t + 1) / 2     # break-even P(target first)
                L.append(f"  tau={t*100:.1f}%: P(target first)={p*100:.1f}% (need>{need*100:.1f}%)  bracket_net={b[1]/b[0]*100:+.4f}%/trade  n={c[0]}")
        m, tt, mde, nd = clustered(st_["day"])
        L.append(f"  [tau=1% day-clustered] net {m*100:+.4f}%/trade  t={tt:+.1f}  MDE={mde*100:.4f}%  days={nd}\n")
    L.append("Deployable bracket edge needs P(target first) > break-even AND bracket_net>0 AND")
    L.append("clustered t>3, in BOTH halves. Positives are upper bounds (optimistic intrabar fill).")
    report = "\n".join(L) + "\n"
    (args.output_dir / "path-target.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "path-target.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


def _dump(s):
    return {"tau": s["tau"], "bracket": s["bracket"], "mfe": s["mfe"], "mae": s["mae"],
            "day": {k: list(v) for k, v in s["day"].items()}}
def _restore(s):
    out = {"tau": {float(k): v for k, v in s["tau"].items()},
           "bracket": {float(k): v for k, v in s["bracket"].items()},
           "mfe": s["mfe"], "mae": s["mae"], "day": defaultdict(lambda: [0, 0.0])}
    for k, v in s["day"].items():
        out["day"][k] = v
    return out


if __name__ == "__main__":
    sys.exit(main())
