#!/usr/bin/env python
"""Round 4 (4-V7): dry-up -> first-expansion (early entry), out-of-crash.

Per symbol, causal EMA baseline of per-minute turnover. State machine: count
consecutive 'compressed' minutes (5m turnover < 0.6x expected); when compression
has lasted >= K minutes AND the current bar EXPANDS (5m turnover >= THETA x
expected), fire an event (de-clustered). Enter t+1 open in the breakout direction
(long only when the expansion bar is up). Measure forward NET return at 15/30/60m
split by BTC state (out-of-crash control) with cost stress. ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, sys
from collections import defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

HORIZONS = (15, 30, 60)
EMA_HL = 720
COMPRESS = 0.6
K_MIN = 30
THETA = 4.0
GAP = 30
UNIVERSE = ("ETH-KRW XRP-KRW SOL-KRW DOGE-KRW ADA-KRW AVAX-KRW LINK-KRW DOT-KRW TRX-KRW POL-KRW "
            "ATOM-KRW NEAR-KRW APT-KRW ARB-KRW SUI-KRW SEI-KRW INJ-KRW TIA-KRW LTC-KRW BCH-KRW "
            "ETC-KRW XLM-KRW HBAR-KRW ALGO-KRW VET-KRW SAND-KRW AAVE-KRW STX-KRW IMX-KRW GRT-KRW")


def btc_bucket(b):
    if b <= -0.02: return "crash"
    if b < 0.005 and b > -0.005: return "QUIET"
    return "other"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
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
            t = r.get("timestamp_utc")
            if t: btc60[t] = float(r.get("btc_return_60m") or 0.0)

    alpha = 1.0 - 0.5 ** (1.0 / EMA_HL)
    events = []
    maxh = max(HORIZONS)
    for sym in UNIVERSE.split():
        path = root / "features" / "1m" / f"{sym}.csv.gz"
        if not path.exists():
            continue
        o = []; ts = []; qv = []; qv5 = []; r5 = []
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                o.append(float(r["open"])); ts.append(r["timestamp_utc"])
                qv.append(float(r.get("quote_volume") or 0.0)); qv5.append(float(r.get("rolling_quote_volume_5m") or 0.0)); r5.append(float(r.get("return_5m") or 0.0))
        N = len(o); ema = None; comp = 0; last = -10 ** 9
        for i in range(N - maxh - 1):
            base = ema
            ema = qv[i] if ema is None else ema + alpha * (qv[i] - ema)
            if base is None or base <= 0 or o[i + 1] <= 0:
                continue
            exp5 = base * 5.0
            ratio5 = qv5[i] / exp5 if exp5 > 0 else 0.0
            if ratio5 < COMPRESS:
                comp += 1
            else:
                # potential expansion
                if comp >= K_MIN and ratio5 >= THETA and r5[i] > 0 and i - last >= GAP:
                    last = i
                    events.append({"sym": sym, "ts": ts[i], "btc": btc_bucket(btc60.get(ts[i], 0.0)),
                                   "fwd": {h: o[i + 1 + h] / o[i + 1] - 1.0 for h in HORIZONS}})
                comp = 0
        print(f"{sym} ok (events {len(events)})", flush=True)

    def agg(evs, hold, cost):
        n = len(evs)
        if not n: return (0, 0, 0)
        vals = [e["fwd"][hold] - cost for e in evs]
        return (n, sum(vals) / n * 100, 100 * sum(1 for v in vals if v > 0) / n)

    L = [f"# Round 4 V7 dry-up->expansion (early entry, up-breakout)  ({len(events)} events)\n"]
    for bk in ("QUIET", "crash", "other"):
        sub = [e for e in events if e["btc"] == bk]
        L.append(f"\n## BTC={bk} ({len(sub)} events)")
        for cost, tag in ((0.002, "20bps"), (0.004, "40bps")):
            row = "  cost %s: " % tag + "  ".join(f"h{h} net{agg(sub,h,cost)[1]:+.3f}%/win{agg(sub,h,cost)[2]:.0f}%" for h in HORIZONS)
            L.append(row)
    L.append("\nHEADLINE: QUIET (out-of-crash) must be net-positive @40bps to be a diversifier.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "round4-v7.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "round4-v7.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
