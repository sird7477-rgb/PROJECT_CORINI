#!/usr/bin/env python
"""Edge-frontier scan: post-drop bounce on majors across many drop windows and a
fine cumulative threshold grid, so we can see exactly where the edge turns on and
how frequent (independent) the events are.

For each major and each drop window W in {15,30,60,120,240}m, every bar whose
W-minute return <= -threshold is a DOWN event. Events are de-clustered (min gap =
W) so one crash counts once per window. For each cumulative threshold we report
the forward NET return (next-open entry, 20bps cost) at 30 and 60m holds, the win
rate, and the de-clustered episode count.
"""
from __future__ import annotations
import argparse, csv, gzip, json, sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

WINDOWS = (15, 30, 60, 120, 240)
HOLDS = (30, 60)
THRESHOLDS = (0.02, 0.025, 0.03, 0.035, 0.04, 0.05, 0.06, 0.08)
COST = 0.002
MAJORS_DEFAULT = "BTC-KRW,ETH-KRW,XRP-KRW,SOL-KRW,DOGE-KRW,ADA-KRW"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--majors", default=MAJORS_DEFAULT)
    args = ap.parse_args()

    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    val = validate_artifact_manifest(args.manifest_path, validation_as_of=as_of)
    if not val.ready:
        print("artifact_not_ready:", ";".join(val.failure_reasons)); return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)

    # agg[window][threshold][hold] = [n, sum_net, wins]; counts use de-clustered events
    agg = {w: {t: {h: [0, 0.0, 0] for h in HOLDS} for t in THRESHOLDS} for w in WINDOWS}
    majors = [m.strip() for m in args.majors.split(",") if m.strip()]
    maxh = max(HOLDS)
    for sym in majors:
        path = root / "features" / "1m" / f"{sym}.csv.gz"
        if not path.exists():
            print(f"skip {sym}", flush=True); continue
        closes = []; opens = []
        with gzip.open(path, "rt", encoding="utf-8") as h:
            for row in csv.DictReader(h):
                closes.append(float(row["close"])); opens.append(float(row["open"]))
        N = len(closes)
        last_evt = {w: -10 ** 9 for w in WINDOWS}
        for i in range(N - maxh - 1):
            entry = opens[i + 1]
            if entry <= 0:
                continue
            fwd = {h: (opens[i + 1 + h] / entry - 1.0 - COST) for h in HOLDS}
            for w in WINDOWS:
                if i < w or closes[i - w] <= 0:
                    continue
                drop = closes[i] / closes[i - w] - 1.0
                if drop > -THRESHOLDS[0]:
                    continue
                if i - last_evt[w] < w:   # de-cluster: one event per window length
                    continue
                last_evt[w] = i
                mag = -drop
                for t in THRESHOLDS:
                    if mag >= t:
                        for hh in HOLDS:
                            c = agg[w][t][hh]; c[0] += 1; c[1] += fwd[hh]
                            if fwd[hh] > 0: c[2] += 1
        print(f"{sym} done", flush=True)

    lines = ["# Post-drop bounce edge frontier (majors, de-clustered, 20bps cost)\n",
             "Each cell: drop>=threshold over the window -> forward NET % long, win%, n=independent episodes.\n"]
    for w in WINDOWS:
        lines.append(f"\n## drop window = {w}m")
        lines.append(f"{'drop>=':>8} {'n_episodes':>11} {'fwd30 net':>11} {'win30':>6} {'fwd60 net':>11} {'win60':>6}")
        for t in THRESHOLDS:
            c30 = agg[w][t][30]; c60 = agg[w][t][60]
            n = c30[0]
            if n == 0:
                lines.append(f"{t*100:>7.1f}% {0:>11} {'-':>11} {'-':>6} {'-':>11} {'-':>6}"); continue
            lines.append(f"{t*100:>7.1f}% {n:>11} {c30[1]/n*100:>+10.3f}% {100*c30[2]/n:>5.0f}% {c60[1]/max(1,c60[0])*100:>+10.3f}% {100*c60[2]/max(1,c60[0]):>5.0f}%")
    report = "\n".join(lines) + "\n"
    (args.output_dir / "event-scan.md").write_text(report, encoding="utf-8")
    print("=" * 60); print(report); print("WROTE", args.output_dir / "event-scan.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
