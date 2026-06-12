#!/usr/bin/env python
"""Round 4 Gate 1 (4-V): does a VOLUME edge exist OUT-OF-CRASH?

Per-symbol abnormal turnover via a causal EMA baseline (strictly past data).
Event = 5m turnover >= R x its expected level, de-clustered per symbol. For each
event we record forward NET returns (enter t+1 open) at 5/15/30/60m, the bar's
close-location-in-range (ignition vs exhaustion separator), the 1m displacement
sign, and BTC's 60m move (in-crash vs out-of-crash control). Aggregations answer:
(H) out-of-crash vs in-crash edge, (S) sign-separation by close-location, plus
cost stress, effective N and concentration. ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, statistics, sys
from collections import Counter, defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

HORIZONS = (5, 15, 30, 60)
EMA_HALFLIFE = 720          # ~12h causal baseline for per-minute turnover
RATIOS = (3.0, 5.0, 8.0, 12.0)
GAP = 15                    # de-cluster per symbol
UNIVERSE = ("ETH-KRW XRP-KRW SOL-KRW DOGE-KRW ADA-KRW AVAX-KRW LINK-KRW DOT-KRW TRX-KRW POL-KRW "
            "ATOM-KRW NEAR-KRW APT-KRW ARB-KRW SUI-KRW SEI-KRW INJ-KRW TIA-KRW LTC-KRW BCH-KRW "
            "ETC-KRW XLM-KRW HBAR-KRW ALGO-KRW VET-KRW SAND-KRW AAVE-KRW STX-KRW IMX-KRW GRT-KRW")


def btc_bucket(b):
    if b <= -0.02: return "1_crash(btc<=-2%)"
    if b <= -0.005: return "2_milddown"
    if b < 0.005: return "3_QUIET(out-of-crash)"
    return "4_up"


def closeloc_bucket(o, h, l, c):
    if h <= l: return "flat"
    p = (c - l) / (h - l)
    return "hi(close>0.66)" if p > 0.66 else "lo(close<0.33)" if p < 0.33 else "mid"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--ratio", type=float, default=5.0, help="abnormal-turnover ratio for the primary event set")
    ap.add_argument("--universe", default=UNIVERSE)
    args = ap.parse_args()

    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    if not validate_artifact_manifest(args.manifest_path, validation_as_of=as_of).ready:
        print("artifact_not_ready"); return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)

    btc60 = {}
    with gzip.open(root / "market" / "btc-state-1m.csv.gz", "rt", encoding="utf-8") as h:
        for r in csv.DictReader(h):
            ts = r.get("timestamp_utc")
            if ts: btc60[ts] = float(r.get("btc_return_60m") or 0.0)

    alpha = 1.0 - 0.5 ** (1.0 / EMA_HALFLIFE)
    events = []          # primary-ratio events (dicts), de-clustered
    ratio_hist = defaultdict(lambda: defaultdict(lambda: [0, 0.0, 0]))  # ratio -> btcbucket -> [n,sum_net30(40bps),win]
    maxh = max(HORIZONS)
    for sym in args.universe.split():
        path = root / "features" / "1m" / f"{sym}.csv.gz"
        if not path.exists():
            continue
        o = []; hi = []; lo = []; cl = []; ts = []; qv = []; r1 = []
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                o.append(float(r["open"])); hi.append(float(r["high"])); lo.append(float(r["low"])); cl.append(float(r["close"]))
                ts.append(r["timestamp_utc"]); qv.append(float(r.get("quote_volume") or 0.0)); r1.append(float(r.get("return_1m") or 0.0))
        N = len(o)
        ema = None; last = -10 ** 9
        for i in range(N - maxh - 1):
            v = qv[i]
            # causal baseline = EMA through bar i-1 (update AFTER using)
            base = ema
            if ema is None:
                ema = v
            else:
                ema = ema + alpha * (v - ema)
            if base is None or base <= 0 or o[i + 1] <= 0:
                continue
            ratio = v / base
            if ratio < RATIOS[0]:
                continue
            b = btc_bucket(btc60.get(ts[i], 0.0))
            net30_40 = (o[i + 1 + 30] / o[i + 1] - 1.0) - 0.004
            for R in RATIOS:
                if ratio >= R:
                    cell = ratio_hist[R][b]; cell[0] += 1; cell[1] += net30_40
                    if net30_40 > 0: cell[2] += 1
            if ratio >= args.ratio and i - last >= GAP:
                last = i
                events.append({
                    "sym": sym, "ts": ts[i], "ratio": ratio, "btc": b,
                    "cl": closeloc_bucket(o[i], hi[i], lo[i], cl[i]),
                    "disp": "up" if r1[i] >= 0 else "down",
                    "fwd": {hh: o[i + 1 + hh] / o[i + 1] - 1.0 for hh in HORIZONS},
                })
        print(f"{sym} ok (events {len(events)})", flush=True)

    def agg(evs, keyfn, hold, cost):
        d = defaultdict(lambda: [0, 0.0, 0])
        for e in evs:
            k = keyfn(e)
            if k is None: continue
            y = e["fwd"][hold] - cost
            c = d[k]; c[0] += 1; c[1] += y
            if y > 0: c[2] += 1
        return d

    def fmt(c):
        n, s, w = c
        return f"net{s/n*100:+.3f}% win{100*w/n:.0f}% n={n}" if n else "n=0"

    L = [f"# Round 4 Gate 1 (4-V): volume edge out-of-crash?  (primary ratio>={args.ratio:g}x, {len(events)} de-clustered events)\n"]

    L.append("## Ratio x BTC-state grid (forward 30m NET @40bps): does the edge live ONLY in crashes?")
    L.append(f"{'ratio>=':>8} | " + " | ".join(b for b in ('1_crash(btc<=-2%)', '2_milddown', '3_QUIET(out-of-crash)', '4_up')))
    for R in RATIOS:
        cells = []
        for b in ('1_crash(btc<=-2%)', '2_milddown', '3_QUIET(out-of-crash)', '4_up'):
            c = ratio_hist[R].get(b, [0, 0.0, 0])
            cells.append(f"{c[1]/c[0]*100:+.2f}/{100*c[2]/c[0]:.0f}/{c[0]}" if c[0] else "-")
        L.append(f"{R:>7.0f}x | " + " | ".join(f"{x:>20}" for x in cells))

    OUT = [e for e in events if e["btc"].startswith("3_QUIET")]
    L.append(f"\n## OUT-OF-CRASH headline (BTC quiet, {len(OUT)} events) -- forward NET, cost stress")
    for cost, tag in ((0.002, "20bps"), (0.004, "40bps")):
        L.append(f"  -- cost {tag} --")
        for h in HORIZONS:
            c = agg(OUT, lambda e: "all", h, cost)["all"]
            L.append(f"    hold {h:>2}m: {fmt(c)}")

    L.append("\n## Sign separation OUT-OF-CRASH (close-location x displacement), forward 30m NET @40bps")
    for k, c in sorted(agg(OUT, lambda e: f"{e['cl']:<14} {e['disp']}", 30, 0.004).items()):
        L.append(f"  {k}: {fmt(c)}")

    L.append("\n## In-crash sign separation (for contrast), 30m NET @40bps")
    INC = [e for e in events if e["btc"].startswith("1_crash")]
    for k, c in sorted(agg(INC, lambda e: f"{e['cl']:<14} {e['disp']}", 30, 0.004).items()):
        L.append(f"  {k}: {fmt(c)}")

    L.append("\n## Effective N / concentration (out-of-crash event set)")
    cby = Counter(e["sym"] for e in OUT); mby = Counter(e["ts"][:7] for e in OUT)
    L.append(f"  de-clustered out-of-crash events={len(OUT)}; top symbol share={ (max(cby.values())/max(1,len(OUT))*100 if cby else 0):.0f}% ; top month share={ (max(mby.values())/max(1,len(OUT))*100 if mby else 0):.0f}%")
    L.append(f"  by symbol (top): {dict(cby.most_common(8))}")

    report = "\n".join(L) + "\n"
    (args.output_dir / "round4-volume.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "round4-volume.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
