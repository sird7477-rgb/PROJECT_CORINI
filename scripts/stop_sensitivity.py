#!/usr/bin/env python
"""Stop-loss sensitivity experiment.

Tests empirically whether widening the stop rescues a candidate, isolating the
stop: entries (and their gating) are identical across variants; only stop_loss
changes. For each stop width we re-simulate the SAME gated entries and aggregate
net PnL, win rate and exit-reason mix over the full-history universe.

This directly probes the hypothesis that a tight stop, hit by 1m downside wicks,
buries trades that would otherwise have reached their target.

Resumable per-symbol checkpoint.

Usage:
  python scripts/stop_sensitivity.py --manifest-path .../manifest.json \
    --output-dir .../stop-sensitivity --candidate-set v2 \
    --candidate-ids revert-60m-capitulation-v2,pullback-60m-wideRR-v2
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import replace
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.backtest import BacktestConfig
from corini.realistic_artifacts import validate_artifact_manifest
from corini.realistic_intraday_lab import (
    _artifact_state_and_regime,
    _signal_execution_indices,
    _strategy_filter_allowed_indices,
    _load_fast_feature_bars,
    aggregate_1m_bars,
    resolve_candidate_set,
    _simulate_candidate,
)

STOPS = [-0.01, -0.02, -0.03, -0.05, -0.10, -0.99]  # -0.99 == effectively no stop (time/target exit)
SEED = 100.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--candidate-set", default="v2", choices=["v1", "v2", "all"])
    ap.add_argument("--candidate-ids", default="revert-60m-capitulation-v2,pullback-60m-wideRR-v2")
    ap.add_argument("--fee-bps", type=float, default=10.0)
    ap.add_argument("--slippage-bps", type=float, default=10.0)
    args = ap.parse_args()

    val = validate_artifact_manifest(args.manifest_path)
    if not val.ready:
        print("artifact_not_ready:", ";".join(val.failure_reasons)); return 1
    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    args.output_dir.mkdir(parents=True, exist_ok=True)
    ckpt = args.output_dir / "stop-checkpoint.json"

    hist = {}
    qp = root / "quality" / "data-quality-summary.csv"
    if qp.exists():
        with qp.open("r", newline="", encoding="utf-8") as h:
            for r in csv.DictReader(h):
                hist[r["symbol"]] = str(r.get("history_limited", "")).lower() == "true"
    wanted = {c.strip() for c in args.candidate_ids.split(",") if c.strip()}
    candidates = [c for c in resolve_candidate_set(args.candidate_set) if not wanted or c.candidate_id in wanted]
    config = BacktestConfig(start_equity=SEED, fee_bps=args.fee_bps, slippage_bps=args.slippage_bps)
    timeframes = sorted({c.signal_timeframe_minutes for c in candidates})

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
    else:
        agg = {}; done = set()  # agg[candidate_id][str(stop)] = [trips, sum_net, wins, n_stop, n_take, n_maxhold]

    state_allowed, regime = _artifact_state_and_regime(root)
    for n, (sym, path) in enumerate(files, 1):
        if sym in done:
            continue
        bars, common_allowed = _load_fast_feature_bars(path, symbol=sym)
        base_allowed = {i for i in common_allowed if bars[i].timestamp in state_allowed}
        grouped = {tf: aggregate_1m_bars(bars, tf) for tf in timeframes}
        for c in candidates:
            sig = _signal_execution_indices(c, grouped[c.signal_timeframe_minutes], len(bars))
            gated = sig.intersection(_strategy_filter_allowed_indices(c, base_allowed, bars, regime))
            if not gated:
                continue
            for stop in STOPS:
                variant = replace(c, params={**c.params, "stop_loss": stop})
                res = _simulate_candidate(variant, bars, gated, config=config, include_trades=True)
                cell = agg.setdefault(c.candidate_id, {}).setdefault(str(stop), [0, 0.0, 0, 0, 0, 0])
                for t in res.report.get("round_trips", []):
                    net = float(t["net"]); cell[0] += 1; cell[1] += net
                    if net > 0: cell[2] += 1
                    er = t["exit_reason"]
                    cell[3 if er == "stop" else 4 if er == "take" else 5] += 1
        done.add(sym)
        ckpt.write_text(json.dumps({"agg": agg, "done": sorted(done)}), encoding="utf-8")
        print(f"[{n}/{len(files)}] {sym} done", flush=True)

    lines = ["# Stop-loss sensitivity (same entries; only stop width varies)\n"]
    for cid in sorted(agg):
        lines.append(f"\n## {cid}")
        lines.append(f"{'stop':>7} {'trips':>7} {'net_total':>11} {'avg_net':>9} {'win%':>6} {'stop%':>6} {'take%':>6} {'hold%':>6}")
        for stop in STOPS:
            cell = agg[cid].get(str(stop))
            if not cell:
                continue
            trips, snet, wins, ns, nt, nh = cell
            tot = max(1, trips)
            label = "none" if stop == -0.99 else f"{stop*100:.0f}%"
            lines.append(f"{label:>7} {trips:>7} {snet:>11.2f} {snet/tot:>9.4f} {100*wins/tot:>5.1f}% {100*ns/tot:>5.1f}% {100*nt/tot:>5.1f}% {100*nh/tot:>5.1f}%")
    report = "\n".join(lines) + "\n"
    (args.output_dir / "stop-sensitivity.md").write_text(report, encoding="utf-8")
    print("=" * 60)
    print(report)
    print("WROTE", args.output_dir / "stop-sensitivity.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
