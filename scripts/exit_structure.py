#!/usr/bin/env python
"""Exit-structure experiment: fixed take-profit vs trailing stop.

Same gated entries; only the exit rule changes. Compares the current fixed
take/stop against trailing-stop variants (let winners run, exit on pullback from
peak) and a trailing+hard-stop hybrid. Reports net PnL, win rate, average win/
loss, exit-reason mix and average hold per variant over the full-history universe.

Resumable per-symbol checkpoint.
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

SEED = 100.0
# (label, param overrides). take_profit 9.99 disables the fixed cap; stop_loss
# -0.99 disables the hard stop so the trailing stop is the active exit.
VARIANTS = [
    ("fixed_baseline", {}),
    ("trail_0.5pct", {"take_profit": 9.99, "stop_loss": -0.99, "trailing_stop_pct": 0.005}),
    ("trail_1pct", {"take_profit": 9.99, "stop_loss": -0.99, "trailing_stop_pct": 0.01}),
    ("trail_1.5pct", {"take_profit": 9.99, "stop_loss": -0.99, "trailing_stop_pct": 0.015}),
    ("trail_2pct", {"take_profit": 9.99, "stop_loss": -0.99, "trailing_stop_pct": 0.02}),
    ("trail_3pct", {"take_profit": 9.99, "stop_loss": -0.99, "trailing_stop_pct": 0.03}),
    ("trail_2pct_hardstop3pct", {"take_profit": 9.99, "stop_loss": -0.03, "trailing_stop_pct": 0.02}),
    # Stagnation exit ("dead money" safety) instead of the dumb max-hold timer.
    ("trail2_stag30_0.5pct", {"take_profit": 9.99, "stop_loss": -0.03, "trailing_stop_pct": 0.02, "stagnation_window": 30, "stagnation_range_pct": 0.005}),
    ("fixed_stag60_1pct", {"stagnation_window": 60, "stagnation_range_pct": 0.01}),
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--candidate-set", default="all", choices=["v1", "v2", "all"])
    ap.add_argument("--candidate-ids", default="revert-60m-capitulation-v2,pullback-60m-wideRR-v2,bo-30m-volume-follow,mom-60m-tight")
    ap.add_argument("--fee-bps", type=float, default=10.0)
    ap.add_argument("--slippage-bps", type=float, default=10.0)
    args = ap.parse_args()

    val = validate_artifact_manifest(args.manifest_path)
    if not val.ready:
        print("artifact_not_ready:", ";".join(val.failure_reasons)); return 1
    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    args.output_dir.mkdir(parents=True, exist_ok=True)
    ckpt = args.output_dir / "exit-checkpoint.json"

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
        agg = {}; done = set()  # agg[cid][variant] = [trips, net, wins, win_net, loss_net, n_stop, n_take, n_trail, n_hold, hold_sum]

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
            for label, ov in VARIANTS:
                variant = replace(c, params={**c.params, **ov})
                res = _simulate_candidate(variant, bars, gated, config=config, include_trades=True)
                cell = agg.setdefault(c.candidate_id, {}).setdefault(label, [0, 0.0, 0, 0.0, 0.0, 0, 0, 0, 0, 0])
                for t in res.report.get("round_trips", []):
                    net = float(t["net"]); cell[0] += 1; cell[1] += net
                    if net > 0: cell[2] += 1; cell[3] += net
                    else: cell[4] += net
                    er = t["exit_reason"]
                    cell[5 if er == "stop" else 6 if er == "take" else 7 if er == "trailing" else 8] += 1
                    cell[9] += int(t["hold_minutes"])
        done.add(sym)
        ckpt.write_text(json.dumps({"agg": agg, "done": sorted(done)}), encoding="utf-8")
        print(f"[{n}/{len(files)}] {sym} done", flush=True)

    lines = ["# Exit-structure experiment: fixed take-profit vs trailing stop\n", "same entries; only exit rule varies.\n"]
    for cid in sorted(agg):
        lines.append(f"\n## {cid}")
        lines.append(f"{'variant':>22} {'trips':>6} {'net_tot':>9} {'avg_net':>8} {'win%':>6} {'avgWin':>7} {'avgLoss':>8} {'stop/take/trail/hold%':>24} {'avgHold':>8}")
        for label, _ in VARIANTS:
            cell = agg[cid].get(label)
            if not cell:
                continue
            trips, net, wins, wnet, lnet, ns, nt, ntr, nh, hold = cell
            tot = max(1, trips); losses = max(1, trips - wins)
            mix = f"{100*ns/tot:.0f}/{100*nt/tot:.0f}/{100*ntr/tot:.0f}/{100*nh/tot:.0f}"
            lines.append(f"{label:>22} {trips:>6} {net:>9.2f} {net/tot:>8.4f} {100*wins/tot:>5.1f}% {wnet/max(1,wins):>7.4f} {lnet/losses:>8.4f} {mix:>24} {hold/tot:>7.0f}m")
    report = "\n".join(lines) + "\n"
    (args.output_dir / "exit-structure.md").write_text(report, encoding="utf-8")
    print("=" * 60)
    print(report)
    print("WROTE", args.output_dir / "exit-structure.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
