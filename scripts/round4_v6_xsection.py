#!/usr/bin/env python
"""Round 4 (4-V6): cross-sectional abnormal-turnover factor.

On a 15-min grid, each coin's abnormal turnover = 5m turnover / (causal EMA
baseline x 5). At each grid time, rank coins cross-sectionally; compare the
forward NET return of the TOP abnormal-turnover decile vs the BOTTOM decile
(long-short spread) and the top-decile excess over the cross-sectional mean
(long-only), at 30/60m, split by BTC state (out-of-crash control). This is the
relative-value view a single-coin event study cannot produce. ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, sys
from collections import defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

GRID = 15
HORIZONS = (30, 60)
EMA_HL = 720
ONEWAY = 0.002   # one-way cost (fee+slip) ~20bps; long-short pays 2x, long-only 1x round trip handled below
UNIVERSE = ("ETH-KRW XRP-KRW SOL-KRW DOGE-KRW ADA-KRW AVAX-KRW LINK-KRW DOT-KRW TRX-KRW POL-KRW "
            "ATOM-KRW NEAR-KRW APT-KRW ARB-KRW SUI-KRW SEI-KRW INJ-KRW TIA-KRW LTC-KRW BCH-KRW "
            "ETC-KRW XLM-KRW HBAR-KRW ALGO-KRW VET-KRW SAND-KRW AAVE-KRW STX-KRW IMX-KRW GRT-KRW")


def btc_bucket(b):
    if b <= -0.02: return "crash"
    if -0.005 < b < 0.005: return "QUIET"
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
    # grid_ts -> list of (at, fwd30, fwd60)
    grid = defaultdict(list)
    maxh = max(HORIZONS)
    for sym in UNIVERSE.split():
        path = root / "features" / "1m" / f"{sym}.csv.gz"
        if not path.exists():
            continue
        o = []; ts = []; qv = []; qv5 = []
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                o.append(float(r["open"])); ts.append(r["timestamp_utc"]); qv.append(float(r.get("quote_volume") or 0.0)); qv5.append(float(r.get("rolling_quote_volume_5m") or 0.0))
        N = len(o); ema = None
        for i in range(N - maxh - 1):
            base = ema
            ema = qv[i] if ema is None else ema + alpha * (qv[i] - ema)
            # Align the cross-section by wall-clock minute (:00/:15/:30/:45) so all
            # coins record at the SAME grid timestamp (index-based grid misaligns
            # coins with different start times -> empty cross-sections).
            if int(ts[i][14:16]) % GRID != 0 or base is None or base <= 0 or o[i + 1] <= 0:
                continue
            exp5 = base * 5.0
            at = qv5[i] / exp5 if exp5 > 0 else 0.0
            grid[ts[i]].append((at, o[i + 1 + 30] / o[i + 1] - 1.0, o[i + 1 + 60] / o[i + 1] - 1.0))
        print(f"{sym} ok", flush=True)

    # aggregate spreads per BTC bucket
    res = {bk: {h: {"ls": [0, 0.0], "lo": [0, 0.0]} for h in HORIZONS} for bk in ("QUIET", "crash", "other", "ALL")}
    for gt, rows in grid.items():
        if len(rows) < 10:
            continue
        bk = btc_bucket(btc60.get(gt, 0.0))
        ranked = sorted(rows, key=lambda x: x[0])
        d = max(1, len(ranked) // 10)
        bottom = ranked[:d]; top = ranked[-d:]
        for hi_idx, h in enumerate(HORIZONS):
            col = 1 + hi_idx
            xmean = sum(r[col] for r in rows) / len(rows)
            top_m = sum(r[col] for r in top) / len(top)
            bot_m = sum(r[col] for r in bottom) / len(bottom)
            ls = (top_m - bot_m) - 2 * ONEWAY            # long-short, 2 legs cost
            lo = (top_m - xmean) - 2 * ONEWAY            # long-only excess vs market, round-trip cost
            for key in (bk, "ALL"):
                res[key][h]["ls"][0] += 1; res[key][h]["ls"][1] += ls
                res[key][h]["lo"][0] += 1; res[key][h]["lo"][1] += lo

    L = [f"# Round 4 V6 cross-sectional abnormal-turnover factor (15m grid)\n",
         "long-short = top-decile minus bottom-decile NET; long-only = top-decile excess vs xs-mean NET.\n"]
    for bk in ("QUIET", "crash", "other", "ALL"):
        L.append(f"\n## BTC={bk}")
        for h in HORIZONS:
            ls = res[bk][h]["ls"]; lo = res[bk][h]["lo"]
            lsm = ls[1] / ls[0] * 100 if ls[0] else 0
            lom = lo[1] / lo[0] * 100 if lo[0] else 0
            L.append(f"  h{h}: long-short {lsm:+.4f}%/grid (n={ls[0]})   long-only {lom:+.4f}%/grid")
    L.append("\nHEADLINE: QUIET long-short or long-only must be net-positive to be a diversifier.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "round4-v6.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "round4-v6.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
