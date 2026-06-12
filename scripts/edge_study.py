#!/usr/bin/env python
"""Statistical edge study over a validated realistic-intraday-v1 artifact.

Instead of guessing strategies, this measures whether any entry-time feature has
predictive power over net forward returns, out-of-sample. For every 1m bar it
computes net forward returns (next-open entry -> h-min-later-open exit, minus a
20 bps round-trip cost) at horizons 5/15/30/60m, then accumulates the conditional
mean forward return per feature bucket, split into train (first 60% of each
symbol) and test (last 40%). A real edge must beat cost AND keep the same sign in
both train and test.

Lookahead-safe: features use information up to bar i; execution is at i+1.
Memory-lean and resumable (per-symbol checkpoint).

Usage:
  python scripts/edge_study.py \
    --manifest-path data/runtime/preprocessed/realistic-intraday-v1/<run_id>/manifest.json \
    --output-dir reports/realistic-intraday-v1/<run_id>/edge-study
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest
from corini.realistic_intraday_lab import _artifact_state_and_regime

HORIZONS = (5, 15, 30, 60)
COST = 0.002  # 20 bps round trip (10 fee + 10 slippage)


def signed_ret_bucket(x: float) -> str:
    if x <= -0.02: return "1_<=-2%"
    if x <= -0.005: return "2_-2..-0.5%"
    if x < 0.005: return "3_-0.5..0.5%"
    if x < 0.02: return "4_0.5..2%"
    return "5_>=2%"


def mag_bucket(x: float, edges: tuple[float, ...], labels: tuple[str, ...]) -> str:
    for e, lab in zip(edges, labels):
        if x < e:
            return lab
    return labels[-1]


def vol_b(x): return mag_bucket(x, (0.002, 0.005, 0.01, 1e9), ("1_calm", "2_normal", "3_active", "4_wild"))
def liq_b(x): return mag_bucket(x, (50e6, 200e6, 1e9, 1e18), ("1_thin", "2_ok", "3_deep", "4_heavy"))
def range_b(x): return mag_bucket(x, (0.003, 0.007, 0.015, 1e9), ("1_tight", "2_mid", "3_wide", "4_huge"))
def spread_b(x): return mag_bucket(x, (0.005, 0.02, 0.05, 1e9), ("1_good", "2_ok", "3_bad", "4_awful"))
def volratio_b(x): return mag_bucket(x, (0.7, 1.0, 1.5, 1e9), ("1_fading", "2_flat", "3_rising", "4_surge"))


def feature_buckets(row, regime, btc_ok):
    qv5 = float(row.get("rolling_quote_volume_5m") or 0.0)
    qv15 = float(row.get("rolling_quote_volume_15m") or 0.0)
    volratio = (qv5 / (qv15 / 3.0)) if qv15 > 0 else 0.0
    return {
        "return_1m": signed_ret_bucket(float(row.get("return_1m") or 0.0)),
        "return_5m": signed_ret_bucket(float(row.get("return_5m") or 0.0)),
        "return_60m": signed_ret_bucket(float(row.get("return_60m") or 0.0)),
        "volatility_15m": vol_b(float(row.get("realized_volatility_15m") or 0.0)),
        "liquidity_5m": liq_b(qv5),
        "volume_ratio_5v15": volratio_b(volratio),
        "range_pct_1m": range_b(float(row.get("range_pct_1m") or 0.0)),
        "spread_proxy": spread_b(float(row.get("spread_proxy_score") or 0.0)),
        "session": str(row.get("session_window") or "unknown"),
        "market_regime": regime,
        "btc_state": "ok" if btc_ok else "risk",
    }


def relational_feature_buckets(row, btc_ret60, btc_vol60, breadth):
    own_ret60 = float(row.get("return_60m") or 0.0)
    rel = own_ret60 - btc_ret60  # relative strength vs BTC over 60m
    return {
        "rel_strength_vs_btc_60m": signed_ret_bucket(rel),
        "btc_return_60m": signed_ret_bucket(btc_ret60),
        "btc_volatility_60m": vol_b(btc_vol60),
        "market_breadth_60m": mag_bucket(breadth, (0.35, 0.5, 0.65, 1e9), ("1_weak<35", "2_soft35-50", "3_firm50-65", "4_strong>65")),
    }


def add(agg, feat, split, bucket, h, y):
    d = agg.setdefault(feat, {}).setdefault(split, {}).setdefault(bucket, {}).setdefault(str(h), [0, 0.0, 0.0])
    d[0] += 1; d[1] += y; d[2] += y * y


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--train-frac", type=float, default=0.6)
    ap.add_argument("--stride", type=int, default=5, help="sample every Nth bar (adjacent forward returns are autocorrelated, so striding gives near-independent samples and is faster)")
    ap.add_argument("--feature-set", default="own", choices=["own", "relational"], help="own = single-symbol OHLCV features (C); relational = BTC-relative / market-context features (B)")
    ap.add_argument("--real-only", action="store_true", help="skip fabricated gap-fill / zero-volume bars at signal, entry, AND exit (de-contaminate)")
    args = ap.parse_args()

    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    val = validate_artifact_manifest(args.manifest_path, validation_as_of=as_of)
    if not val.ready:
        print("artifact_not_ready:", ";".join(val.failure_reasons)); return 1
    root = args.manifest_path.parent
    args.output_dir.mkdir(parents=True, exist_ok=True)
    ckpt = args.output_dir / "edge-checkpoint.json"

    hist = {}
    qp = root / "quality" / "data-quality-summary.csv"
    if qp.exists():
        with qp.open("r", newline="", encoding="utf-8") as h:
            for r in csv.DictReader(h):
                hist[r["symbol"]] = str(r.get("history_limited", "")).lower() == "true"

    files = []
    for rel in manifest.get("required_files", []):
        t = str(rel)
        if t.startswith("features/1m/") and t.endswith(".csv.gz"):
            sym = Path(t).name[:-7]
            if not hist.get(sym, False):
                files.append((sym, root / t))
    files.sort()

    if ckpt.exists():
        st = json.loads(ckpt.read_text(encoding="utf-8")); agg = st["agg"]; done = set(st["done"])
        print(f"resume: {len(done)} done", flush=True)
    else:
        agg = {}; done = set()

    _, regime_map = _artifact_state_and_regime(root)
    btc_ok_map = {}
    btc_ret60_map = {}
    btc_vol60_map = {}
    bpath = root / "market" / "btc-state-1m.csv.gz"
    if bpath.exists():
        with gzip.open(bpath, "rt", newline="", encoding="utf-8") as h:
            for r in csv.DictReader(h):
                ts = r.get("timestamp_utc")
                if ts:
                    btc_ok_map[ts] = (r.get("btc_trend_state") == "ok" and r.get("btc_volatility_state") == "ok")
                    if args.feature_set == "relational":
                        btc_ret60_map[ts] = float(r.get("btc_return_60m") or 0.0)
                        btc_vol60_map[ts] = float(r.get("btc_realized_volatility_60m") or 0.0)
    breadth_map = {}
    if args.feature_set == "relational":
        mpath = root / "market" / "market-state-1m.csv.gz"
        if mpath.exists():
            with gzip.open(mpath, "rt", newline="", encoding="utf-8") as h:
                for r in csv.DictReader(h):
                    ts = r.get("timestamp_utc")
                    if ts:
                        breadth_map[ts] = float(r.get("market_breadth_60m") or 0.0)

    for n, (sym, path) in enumerate(files, 1):
        if sym in done:
            continue
        # load needed columns
        rows = []
        opens = []
        real = []
        with gzip.open(path, "rt", newline="", encoding="utf-8") as h:
            for r in csv.DictReader(h):
                rows.append(r); opens.append(float(r["open"]))
                real.append(str(r.get("gap_filled_bar")).lower() == "false" and float(r.get("volume") or 0.0) > 0.0)
        N = len(rows)
        split_idx = int(N * args.train_frac)
        max_h = max(HORIZONS)
        for i in range(0, N - max_h - 1, max(1, args.stride)):
            ts = rows[i]["timestamp_utc"]
            entry = opens[i + 1]
            if entry <= 0:
                continue
            # de-contaminate: signal bar i and entry bar i+1 must be genuine trades
            if args.real_only and not (real[i] and real[i + 1]):
                continue
            split = "train" if i < split_idx else "test"
            if args.feature_set == "relational":
                fb = relational_feature_buckets(rows[i], btc_ret60_map.get(ts, 0.0), btc_vol60_map.get(ts, 0.0), breadth_map.get(ts, 0.0))
            else:
                fb = feature_buckets(rows[i], regime_map.get(ts, "unknown"), btc_ok_map.get(ts, False))
            for h in HORIZONS:
                if args.real_only and not real[i + 1 + h]:   # exit bar must be a real trade too
                    continue
                exit_open = opens[i + 1 + h]
                y = (exit_open / entry - 1.0) - COST  # net forward return
                for feat, bucket in fb.items():
                    add(agg, feat, split, bucket, h, y)
        done.add(sym)
        ckpt.write_text(json.dumps({"agg": agg, "done": sorted(done)}), encoding="utf-8")
        print(f"[{n}/{len(files)}] {sym} N={N} done", flush=True)

    # report
    def stat(cell):
        n, s, s2 = cell
        if n < 2:
            return n, 0.0, 0.0
        mean = s / n
        var = max(s2 / n - mean * mean, 0.0)
        se = math.sqrt(var / n) if n else 0.0
        t = mean / se if se > 0 else 0.0
        return n, mean, t

    lines = ["# Statistical edge study (net forward returns, 20bps cost, train60/test40)\n"]
    lines.append("Edge criterion: train & test means SAME SIGN and both |mean| > 0 (cost already subtracted).\n")
    edges_found = []
    for feat in sorted(agg):
        lines.append(f"\n## {feat}")
        buckets = set()
        for split in ("train", "test"):
            buckets |= set(agg[feat].get(split, {}).keys())
        for bucket in sorted(buckets):
            row = [f"{bucket:<14}"]
            persist = {}
            for h in HORIZONS:
                tr = agg[feat].get("train", {}).get(bucket, {}).get(str(h), [0, 0, 0])
                te = agg[feat].get("test", {}).get(bucket, {}).get(str(h), [0, 0, 0])
                ntr, mtr, ttr = stat(tr)
                nte, mte, tte = stat(te)
                persist[h] = (mtr > 0 and mte > 0) or (mtr < 0 and mte < 0)
                star = "*" if (persist[h] and mtr > 0 and mte > 0 and abs(tte) > 3) else " "
                row.append(f"h{h}: tr={mtr*100:+.3f}%(t{ttr:+.0f}) te={mte*100:+.3f}%(t{tte:+.0f}){star}")
                if persist[h] and mtr > 0 and mte > 0 and abs(tte) > 3 and mte > 0:
                    edges_found.append((feat, bucket, h, mtr, mte, nte))
            lines.append("  " + " | ".join(row))
    lines.append("\n\n## POSITIVE PERSISTENT EDGES (train>0 & test>0 & |t_test|>3, net of cost)")
    if edges_found:
        for feat, bucket, h, mtr, mte, nte in sorted(edges_found, key=lambda x: -x[4]):
            lines.append(f"  {feat} [{bucket}] h{h}: train {mtr*100:+.3f}% / test {mte*100:+.3f}% net (n_test={nte:.0f})")
    else:
        lines.append("  NONE — no feature bucket shows a positive, cost-beating, out-of-sample-persistent forward edge.")
    report = "\n".join(lines) + "\n"
    (args.output_dir / "edge-study.md").write_text(report, encoding="utf-8")
    (args.output_dir / "edge-study.json").write_text(json.dumps(agg, sort_keys=True), encoding="utf-8")
    print("=" * 60)
    print(report[-4000:])
    print("WROTE", args.output_dir / "edge-study.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
