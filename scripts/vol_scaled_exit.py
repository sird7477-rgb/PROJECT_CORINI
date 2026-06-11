#!/usr/bin/env python
"""Volatility-scaled exit experiment.

Fixed-% stops/trails are wrong across a universe whose per-symbol 1m volatility
spans ~150x. Here stop / take / trailing widths are scaled by EACH symbol's own
volatility unit u = max(p90 of 1m range, floor), so a volatile coin (DOGE) gets a
wide stop and a calm coin a tight one. Same gated entries; only the exit rule
(now per-symbol vol-scaled) changes. Reports net, win rate, avg win/loss,
exit-reason mix and avg hold per variant. Resumable per-symbol checkpoint.
"""
from __future__ import annotations
import argparse, csv, json, sys
from dataclasses import replace
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.backtest import BacktestConfig
from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest
from corini.realistic_intraday_lab import (
    _artifact_state_and_regime, _signal_execution_indices, _strategy_filter_allowed_indices,
    _load_fast_feature_bars, aggregate_1m_bars, resolve_candidate_set, _simulate_candidate,
)

SEED = 100.0
FLOOR = 0.003  # 0.3% minimum vol unit so near-dead coins don't get absurd ~0 stops
# (label, builder(u) -> param overrides). u = symbol vol unit (p90 1m range).
VARIANTS = [
    ("fixed_orig", lambda u: {}),
    ("fix_s1.5u_t3u", lambda u: {"stop_loss": -1.5 * u, "take_profit": 3.0 * u}),
    ("fix_s2u_t4u", lambda u: {"stop_loss": -2.0 * u, "take_profit": 4.0 * u}),
    ("fix_s3u_t6u", lambda u: {"stop_loss": -3.0 * u, "take_profit": 6.0 * u}),
    ("trail1u_stop4u", lambda u: {"take_profit": 9.99, "stop_loss": -4.0 * u, "trailing_stop_pct": 1.0 * u}),
    ("trail1.5u_stop4u", lambda u: {"take_profit": 9.99, "stop_loss": -4.0 * u, "trailing_stop_pct": 1.5 * u}),
    ("trail2u_stop5u", lambda u: {"take_profit": 9.99, "stop_loss": -5.0 * u, "trailing_stop_pct": 2.0 * u}),
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--vol-csv", required=True, type=Path)
    ap.add_argument("--candidate-set", default="all", choices=["v1", "v2", "all"])
    ap.add_argument("--candidate-ids", default="revert-60m-capitulation-v2,pullback-60m-wideRR-v2,bo-30m-volume-follow,mom-60m-tight")
    ap.add_argument("--fee-bps", type=float, default=10.0)
    ap.add_argument("--slippage-bps", type=float, default=10.0)
    args = ap.parse_args()

    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    # Research read: validate hash/structure integrity but anchor freshness to the
    # artifact's own build time so the 24h paper-promotion staleness gates (which
    # are irrelevant for offline analysis of a fixed historical dataset) don't
    # spuriously fail a 2-day-old artifact.
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    val = validate_artifact_manifest(args.manifest_path, validation_as_of=as_of)
    if not val.ready:
        print("artifact_not_ready:", ";".join(val.failure_reasons)); return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)
    ckpt = args.output_dir / "vscaled-checkpoint.json"

    vol_unit = {}
    with args.vol_csv.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            vol_unit[r["symbol"]] = max(float(r["p90_range"]), FLOOR)

    hist = {}
    with (root / "quality" / "data-quality-summary.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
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
        agg = {}; done = set()  # agg[cid][variant] = [trips,net,wins,win_net,loss_net,n_stop,n_take,n_trail,n_hold,hold_sum]

    state_allowed, regime = _artifact_state_and_regime(root)
    for n, (sym, path) in enumerate(files, 1):
        if sym in done:
            continue
        u = vol_unit.get(sym, FLOOR)
        bars, common_allowed = _load_fast_feature_bars(path, symbol=sym)
        base_allowed = {i for i in common_allowed if bars[i].timestamp in state_allowed}
        grouped = {tf: aggregate_1m_bars(bars, tf) for tf in timeframes}
        for c in candidates:
            sig = _signal_execution_indices(c, grouped[c.signal_timeframe_minutes], len(bars))
            gated = sig.intersection(_strategy_filter_allowed_indices(c, base_allowed, bars, regime))
            if not gated:
                continue
            for label, build in VARIANTS:
                variant = replace(c, params={**c.params, **build(u)})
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
        print(f"[{n}/{len(files)}] {sym} u={u*100:.3f}% done", flush=True)

    lines = ["# Volatility-scaled exit experiment (stop/take/trail = multiple of per-symbol p90 1m range)\n"]
    for cid in sorted(agg):
        lines.append(f"\n## {cid}")
        lines.append(f"{'variant':>18} {'trips':>6} {'net_tot':>9} {'avg_net':>8} {'win%':>6} {'avgWin':>7} {'avgLoss':>8} {'stop/take/trail/hold%':>22} {'avgHold':>8}")
        for label, _ in VARIANTS:
            cell = agg[cid].get(label)
            if not cell:
                continue
            trips, net, wins, wnet, lnet, ns, nt, ntr, nh, hold = cell
            tot = max(1, trips); losses = max(1, trips - wins)
            mix = f"{100*ns/tot:.0f}/{100*nt/tot:.0f}/{100*ntr/tot:.0f}/{100*nh/tot:.0f}"
            lines.append(f"{label:>18} {trips:>6} {net:>9.2f} {net/tot:>8.4f} {100*wins/tot:>5.1f}% {wnet/max(1,wins):>7.4f} {lnet/losses:>8.4f} {mix:>22} {hold/tot:>7.0f}m")
    report = "\n".join(lines) + "\n"
    (args.output_dir / "vol-scaled-exit.md").write_text(report, encoding="utf-8")
    print("=" * 60); print(report); print("WROTE", args.output_dir / "vol-scaled-exit.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
