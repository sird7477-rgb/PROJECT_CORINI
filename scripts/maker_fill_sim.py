#!/usr/bin/env python
"""Maker-execution simulation with adverse selection -- the decisive cost test.

The break-even analysis showed the mild mean-reversion signal (a small dip, then
a short hold) has a tiny GROSS edge (~0.06-0.15%/trade, break-even 6-15 bps) that
a 20 bps TAKER round trip kills but a cheaper MAKER execution might survive. The
catch is adverse selection: a passive limit buy only fills when price keeps falling
TO your price (you're on the losing side) and misses when it bounces away. This
simulates that honestly instead of just assuming a lower cost.

Signal: return_5m in [-2%, -0.5%] at bar i (info up to close of i).
- TAKER baseline (reproduces the edge study): buy open[i+1], sell open[i+1+H];
  cost = fee_rt + slip_rt (default 20 bps).
- MAKER variant: place a limit buy at close[i]; it fills ONLY if some bar in
  i+1..i+W has low <= close[i] (price comes down to you), at fill price close[i];
  otherwise NO trade. Then sell taker at open[fill_bar+H]; cost = fee_rt + exit
  slippage only (maker entry crosses no spread). Default Upbit-like fees: 0.05%/side
  (10 bps round trip), exit slip 5 bps, entry slip 0.

Reports, OOS (train first 60% / test last 40% of each symbol): fill rate, filled-
trade net (maker cost), per-signal net counting non-fills as flat, and the adverse-
selection diagnostic = taker return ON FILLED signals vs taker return ON ALL
signals (if filling selects the losers, the former is worse). Memory-lean streaming,
resumable per-symbol checkpoint. ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

HOLDS = (15, 30, 60)
SIG_LO, SIG_HI = -0.02, -0.005      # mild dip band on return_5m
FILL_WINDOW = 5                      # bars the limit order stays live
FEE_RT = 0.001                       # 0.05%/side round trip (Upbit-like, no rebate)
EXIT_SLIP = 0.0005                   # taker exit half-spread+impact
TAKER_SLIP_RT = 0.001                # taker round-trip slippage (=> 20bps total taker)
STRIDE = 5


class Acc:
    __slots__ = ("n", "s", "s2")
    def __init__(self): self.n = 0; self.s = 0.0; self.s2 = 0.0
    def add(self, y): self.n += 1; self.s += y; self.s2 += y * y
    def mean(self): return self.s / self.n if self.n else 0.0
    def t(self):
        if self.n < 2: return 0.0
        m = self.s / self.n; var = max(self.s2 / self.n - m * m, 0.0)
        se = math.sqrt(var / self.n) if self.n else 0.0
        return m / se if se > 0 else 0.0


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
    ckpt = args.output_dir / "maker-checkpoint.json"

    files = sorted(Path(p).name[:-7] for p in manifest["required_files"]
                   if p.startswith("features/1m/") and p.endswith(".csv.gz"))

    # accumulators: per split per hold
    keys = [(sp, h) for sp in ("train", "test") for h in HOLDS]
    if ckpt.exists():
        st = json.loads(ckpt.read_text(encoding="utf-8"))
        done = set(st["done"])
        A = {k: _restore(st["A"][f"{k[0]}_{k[1]}"]) for k in keys}
        nsig = st["nsig"]; nfill = st["nfill"]
        print(f"resume {len(done)} done", flush=True)
    else:
        done = set()
        A = {k: {"maker_fill": Acc(), "maker_persig": Acc(), "taker_all": Acc(), "taker_onfill": Acc()} for k in keys}
        nsig = {"train": 0, "test": 0}; nfill = {"train": 0, "test": 0}

    for ni, sym in enumerate(files, 1):
        if sym in done:
            continue
        p = root / "features" / "1m" / f"{sym}.csv.gz"
        if not p.exists():
            done.add(sym); continue
        o = []; hi = []; lo = []; cl = []; r5 = []
        with gzip.open(p, "rt", newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                o.append(float(r["open"])); hi.append(float(r["high"]))
                lo.append(float(r["low"])); cl.append(float(r["close"]))
                r5.append(float(r.get("return_5m") or 0.0))
        N = len(o); split_idx = int(N * 0.6); maxh = max(HOLDS)
        for i in range(0, N - maxh - FILL_WINDOW - 2, max(1, args.stride)):
            if not (SIG_LO <= r5[i] <= SIG_HI):
                continue
            if o[i + 1] <= 0 or cl[i] <= 0:
                continue
            sp = "train" if i < split_idx else "test"
            nsig[sp] += 1
            limit = cl[i]
            # maker fill: first bar in i+1..i+W whose low <= limit
            fill_j = -1
            for j in range(i + 1, min(i + 1 + FILL_WINDOW, N)):
                if lo[j] <= limit:
                    fill_j = j; break
            filled = fill_j >= 0
            if filled:
                nfill[sp] += 1
            for h in HOLDS:
                # taker baseline on ALL signals
                ex_t = o[i + 1 + h]
                if o[i + 1] > 0 and ex_t > 0:
                    y_tk = ex_t / o[i + 1] - 1.0 - (FEE_RT + TAKER_SLIP_RT)
                    A[(sp, h)]["taker_all"].add(y_tk)
                if filled and fill_j + h < N:
                    ex_m = o[fill_j + h]
                    if ex_m > 0:
                        y_mk = ex_m / limit - 1.0 - (FEE_RT + EXIT_SLIP)
                        A[(sp, h)]["maker_fill"].add(y_mk)
                        A[(sp, h)]["maker_persig"].add(y_mk)
                        # taker return on this filled signal (adverse-selection probe)
                        if o[i + 1] > 0 and ex_t > 0:
                            A[(sp, h)]["taker_onfill"].add(ex_t / o[i + 1] - 1.0 - (FEE_RT + TAKER_SLIP_RT))
                elif not filled:
                    A[(sp, h)]["maker_persig"].add(0.0)   # no trade => flat
        done.add(sym)
        ckpt.write_text(json.dumps({
            "done": sorted(done),
            "A": {f"{k[0]}_{k[1]}": _dump(A[k]) for k in keys},
            "nsig": nsig, "nfill": nfill}), encoding="utf-8")
        print(f"[{ni}/{len(files)}] {sym} N={N}", flush=True)

    L = ["# Maker-execution simulation w/ adverse selection (mild dip return_5m in [-2%,-0.5%])\n"]
    L.append(f"fill window {FILL_WINDOW} bars | fee_rt {FEE_RT*1e4:.0f}bp | maker entry slip 0, taker exit slip {EXIT_SLIP*1e4:.0f}bp")
    L.append(f"taker baseline slip_rt {TAKER_SLIP_RT*1e4:.0f}bp (=> {(FEE_RT+TAKER_SLIP_RT)*1e4:.0f}bp total). stride {args.stride}\n")
    for sp in ("train", "test"):
        fr = (nfill[sp] / nsig[sp] * 100) if nsig[sp] else 0.0
        L.append(f"===== {sp.upper()} =====  signals={nsig[sp]}  fill_rate={fr:.1f}%")
        L.append(f"  {'hold':>5} {'maker_fill_net':>15} {'maker_perSig_net':>17} {'taker_all_net':>14} {'taker_onFill_net':>17} {'adv_sel':>9}")
        for h in HOLDS:
            a = A[(sp, h)]
            mf = a["maker_fill"]; mp = a["maker_persig"]; ta = a["taker_all"]; tof = a["taker_onfill"]
            adv = (tof.mean() - ta.mean()) * 100   # negative => filled signals are worse (adverse selection)
            L.append(f"  {h:>5} {mf.mean()*100:>+13.3f}%(t{mf.t():+.0f}) {mp.mean()*100:>+14.3f}% "
                     f"{ta.mean()*100:>+12.3f}% {tof.mean()*100:>+14.3f}% {adv:>+8.3f}%")
        L.append("")
    L.append("Read: maker_fill_net = net on trades that actually filled (Upbit maker-ish cost).")
    L.append("maker_perSig_net = same but non-fills counted as flat 0 (capital-idle view).")
    L.append("adv_sel = taker_onFill - taker_all; NEGATIVE means the limit fills the losers")
    L.append("(adverse selection eating the edge). Positive maker_fill_net with |t|>3 AND adv_sel")
    L.append("not wiping it out => the mild signal survives realistic maker execution.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "maker-fill-sim.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "maker-fill-sim.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


def _dump(d): return {k: [v.n, v.s, v.s2] for k, v in d.items()}
def _restore(d):
    out = {}
    for k, (n, s, s2) in d.items():
        a = Acc(); a.n = n; a.s = s; a.s2 = s2; out[k] = a
    return out


if __name__ == "__main__":
    sys.exit(main())
