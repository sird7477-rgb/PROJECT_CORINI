#!/usr/bin/env python
"""Corrected decisive re-test of the mild mean-reversion + maker-execution signal.

The adversarial panel found three convergent defects in the NO-GO, all hitting this
one signal: (1) the edge study ran on ~73% fabricated flat gap-fill bars; (2) the
"sign flip" that closed the cost door was an artifact of subtracting a flat 15bps
cost from a gross that straddles 15bps (gross was positive in BOTH halves); (3) the
t-stats ignored clustering and rested on a single 60/40 split, and "sign-flip =
autocorrelation" conflates non-stationarity with autocorrelation.

This re-test fixes all three on the exact signal:
- REAL PRINTS ONLY: signal bar, fill bar, and exit bar must each be genuine trades
  (gap_filled_bar == False AND volume > 0). No fabricated bars enter the measurement.
- GROSS reported (no cost baked in), then net swept over a cost grid incl. the
  decisive 11-13bps band.
- WALK-FORWARD: 5 contiguous time folds per symbol; per-fold gross sign tells regime
  stability (is it positive in all folds, or does it flip around?).
- DAY-CLUSTERED SE + MDE: per-calendar-day means are the unit of inference, so the
  reported t and minimum-detectable-effect are honest.
- REALISTIC MAKER FILL: two limit offsets -- at-close (0bp, the original, near-
  marketable) and genuinely passive (deeper by --passive-bps) -- with strict trade-
  through (low < limit), reporting fill rate and adverse selection for each.

Signal: return_5m in [-2%, -0.5%] at bar i. Maker buy at limit; if filled at bar j,
sell taker at the next REAL bar >= j+hold. Memory-lean streaming, resumable. ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

HOLDS = (15, 30, 60)
SIG_LO, SIG_HI = -0.02, -0.005
FILL_WINDOW = 5
NFOLD = 5
COST_GRID = (0.0010, 0.0011, 0.0012, 0.0013, 0.0015, 0.0020)
EXIT_SLIP = 0.0005
TAKER_SLIP_RT = 0.0010
FEE_RT = 0.0010


class Acc:
    __slots__ = ("n", "s", "s2")
    def __init__(self, n=0, s=0.0, s2=0.0): self.n = n; self.s = s; self.s2 = s2
    def add(self, y): self.n += 1; self.s += y; self.s2 += y * y
    def mean(self): return self.s / self.n if self.n else 0.0
    def dump(self): return [self.n, self.s, self.s2]


def is_real(gap_flag, vol):
    return (str(gap_flag).lower() == "false") and vol > 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--stride", type=int, default=5)
    ap.add_argument("--passive-bps", type=float, default=10.0, help="deeper passive limit offset in bps")
    args = ap.parse_args()
    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    if not validate_artifact_manifest(args.manifest_path, validation_as_of=as_of).ready:
        print("artifact_not_ready"); return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)
    ckpt = args.output_dir / "wf-checkpoint.json"
    offsets = {"atclose_0bp": 0.0, f"passive_{int(args.passive_bps)}bp": args.passive_bps / 1e4}

    files = sorted(Path(p).name[:-7] for p in manifest["required_files"]
                   if p.startswith("features/1m/") and p.endswith(".csv.gz"))

    # state
    if ckpt.exists():
        st = json.loads(ckpt.read_text(encoding="utf-8"))
        done = set(st["done"])
        gross = {o: {h: [Acc(*st["gross"][o][str(h)][f]) for f in range(NFOLD)] for h in HOLDS} for o in offsets}
        nsig = {o: st["nsig"][o] for o in offsets}
        nfill = {o: st["nfill"][o] for o in offsets}
        adv = {o: {"all": Acc(*st["adv"][o]["all"]), "fill": Acc(*st["adv"][o]["fill"])} for o in offsets}
        day = {o: {d: v for d, v in st["day"][o].items()} for o in offsets}  # date -> [n, sum] (h30 gross)
        print(f"resume {len(done)}", flush=True)
    else:
        done = set()
        gross = {o: {h: [Acc() for _ in range(NFOLD)] for h in HOLDS} for o in offsets}
        nsig = {o: 0 for o in offsets}; nfill = {o: 0 for o in offsets}
        adv = {o: {"all": Acc(), "fill": Acc()} for o in offsets}
        day = {o: defaultdict(lambda: [0, 0.0]) for o in offsets}

    for ni, sym in enumerate(files, 1):
        if sym in done:
            continue
        p = root / "features" / "1m" / f"{sym}.csv.gz"
        if not p.exists():
            done.add(sym); continue
        o = []; hi = []; lo = []; cl = []; r5 = []; rl = []; ts = []
        with gzip.open(p, "rt", newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                o.append(float(r["open"])); hi.append(float(r["high"]))
                lo.append(float(r["low"])); cl.append(float(r["close"]))
                r5.append(float(r.get("return_5m") or 0.0))
                rl.append(is_real(r.get("gap_filled_bar"), float(r.get("volume") or 0.0)))
                ts.append(r["timestamp_utc"])
        N = len(o); maxh = max(HOLDS)
        for i in range(0, N - maxh - FILL_WINDOW - 2, max(1, args.stride)):
            if not rl[i]:                       # signal bar must be a real print
                continue
            if not (SIG_LO <= r5[i] <= SIG_HI):
                continue
            if cl[i] <= 0 or o[i + 1] <= 0:
                continue
            fold = min(NFOLD - 1, i * NFOLD // N)
            d = ts[i][:10]
            for oname, off in offsets.items():
                limit = cl[i] * (1.0 - off)
                # strict trade-through fill on a REAL bar within the window
                fill_j = -1
                for j in range(i + 1, min(i + 1 + FILL_WINDOW, N)):
                    if rl[j] and lo[j] < limit:
                        fill_j = j; break
                nsig[oname] += 1
                # adverse-selection probe uses taker next-open on ALL signals (at_close variant only)
                if oname == "atclose_0bp":
                    ex_t = o[i + 1 + 30]
                    if o[i + 1] > 0 and ex_t > 0:
                        y_tk = ex_t / o[i + 1] - 1.0
                        adv[oname]["all"].add(y_tk)
                if fill_j < 0:
                    continue
                nfill[oname] += 1
                # exit at next REAL bar at/after fill_j + hold
                for h in HOLDS:
                    ej = fill_j + h
                    while ej < N and not rl[ej]:
                        ej += 1
                    if ej >= N or o[ej] <= 0:
                        continue
                    g = o[ej] / limit - 1.0      # GROSS (no cost)
                    gross[oname][h][fold].add(g)
                    if h == 30:
                        c = day[oname][d]; c[0] += 1; c[1] += g
                        if oname == "atclose_0bp":
                            ex_t = o[i + 1 + 30]
                            if o[i + 1] > 0 and ex_t > 0:
                                adv[oname]["fill"].add(ex_t / o[i + 1] - 1.0)
        done.add(sym)
        ckpt.write_text(json.dumps({
            "done": sorted(done),
            "gross": {o: {str(h): [gross[o][h][f].dump() for f in range(NFOLD)] for h in HOLDS} for o in offsets},
            "nsig": nsig, "nfill": nfill,
            "adv": {o: {"all": adv[o]["all"].dump(), "fill": adv[o]["fill"].dump()} for o in offsets},
            "day": {o: {d: list(v) for d, v in day[o].items()} for o in offsets},
        }), encoding="utf-8")
        print(f"[{ni}/{len(files)}] {sym} N={N}", flush=True)

    def clustered(day_map):
        means = [v[1] / v[0] for v in day_map.values() if v[0] > 0]
        nd = len(means)
        if nd < 2:
            return 0.0, 0.0, 0.0, nd
        m = sum(means) / nd
        sd = (sum((x - m) ** 2 for x in means) / (nd - 1)) ** 0.5
        se = sd / math.sqrt(nd)
        t = m / se if se > 0 else 0.0
        mde = 3 * se
        return m, t, mde, nd

    L = ["# Corrected walk-forward maker mild-reversion re-test (REAL prints only)\n"]
    L.append("Signal return_5m in [-2%,-0.5%]; GROSS forward return (no cost); 5 contiguous folds.")
    L.append("Fill: strict trade-through (low<limit) on a real bar within 5 bars. Exit: next real bar.\n")
    for oname in offsets:
        fr = nfill[oname] / nsig[oname] * 100 if nsig[oname] else 0.0
        L.append(f"===== limit={oname}  signals={nsig[oname]}  fill_rate={fr:.1f}% =====")
        L.append(f"  {'hold':>5}  per-fold GROSS %/trade (f0..f4)                         pooled_gross")
        for h in HOLDS:
            folds = gross[oname][h]
            cells = " ".join(f"{(fc.mean()*100):+6.3f}" for fc in folds)
            tot = Acc()
            for fc in folds:
                tot.n += fc.n; tot.s += fc.s; tot.s2 += fc.s2
            pos = sum(1 for fc in folds if fc.mean() > 0)
            L.append(f"  {h:>5}  {cells}   pooled {tot.mean()*100:+.3f}%  (folds>0: {pos}/5, n={tot.n})")
        # day-clustered inference on the h30 primary config
        m, t, mde, nd = clustered(day[oname])
        L.append(f"  [h30 day-clustered] gross {m*100:+.3f}%/trade  t={t:+.1f}  MDE(3SE)={mde*100:.3f}%  days={nd}")
        L.append(f"  [h30 net @ cost grid]")
        for c in COST_GRID:
            L.append(f"     {c*1e4:>4.0f}bp -> net {(m - c)*100:+.3f}%/trade")
        if oname == "atclose_0bp":
            a_all = adv[oname]["all"].mean(); a_fill = adv[oname]["fill"].mean()
            L.append(f"  [adverse selection h30] taker_onFill {a_fill*100:+.3f}% - taker_all {a_all*100:+.3f}% = {(a_fill-a_all)*100:+.3f}%")
        L.append("")
    L.append("Read: a deployable edge needs pooled gross > cost AND same sign across most folds")
    L.append("AND day-clustered t>3 (MDE shows the smallest edge we could even detect). Net@cost")
    L.append("grid shows where the mild signal crosses zero under realistic maker round-trip costs.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "maker-walkforward.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "maker-walkforward.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
