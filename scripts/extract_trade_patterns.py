#!/usr/bin/env python
"""Extract data-driven win/loss trade patterns from a validated realistic-intraday-v1
artifact run. Re-simulates the full-history universe (same gating as the lab),
collects per-round-trip records with entry context, and aggregates win-rate /
average net by exit reason, session, regime, volatility, liquidity, hold time,
family and signal timeframe.

Memory-lean and resumable: aggregates + done-symbol list are checkpointed after
each symbol so a crash resumes without rework.

Usage:
  python scripts/extract_trade_patterns.py \
    --manifest-path data/runtime/preprocessed/realistic-intraday-v1/<run_id>/manifest.json \
    --output-dir reports/realistic-intraday-v1/<run_id>/trade-patterns
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.backtest import BacktestConfig
from corini.realistic_artifacts import validate_artifact_manifest
from corini.realistic_intraday_lab import (
    FastMinuteBar,
    _artifact_state_and_regime,
    _signal_execution_indices,
    _strategy_filter_allowed_indices,
    aggregate_1m_bars,
    default_realistic_intraday_candidates,
    _simulate_candidate,
)


def vol_bucket(v: float) -> str:
    if v < 0.002: return "1_calm(<0.2%)"
    if v < 0.005: return "2_normal(0.2-0.5%)"
    if v < 0.010: return "3_active(0.5-1%)"
    return "4_wild(>1%)"


def liq_bucket(v: float) -> str:
    if v < 50_000_000: return "1_thin(<50M)"
    if v < 200_000_000: return "2_ok(50-200M)"
    if v < 1_000_000_000: return "3_deep(200M-1B)"
    return "4_heavy(>1B)"


def hold_bucket(m: int) -> str:
    if m < 5: return "1_<5m"
    if m < 30: return "2_5-30m"
    if m < 120: return "3_30-120m"
    if m < 360: return "4_2-6h"
    return "5_>6h"


def load_shard(path: Path, symbol: str):
    bars: list[FastMinuteBar] = []
    common_allowed: set[int] = set()
    session: list[str] = []
    vol: list[float] = []
    liq: list[float] = []
    ret5: list[float] = []
    with gzip.open(path, "rt", newline="", encoding="utf-8") as handle:
        for i, row in enumerate(csv.DictReader(handle)):
            close = float(row["close"]); volume = float(row["volume"])
            bars.append(FastMinuteBar(symbol, str(row["timestamp_utc"]), float(row["open"]), float(row["high"]), float(row["low"]), close, volume, float(row.get("quote_volume") or close * volume)))
            session.append(str(row.get("session_window", "")))
            vol.append(float(row.get("realized_volatility_15m") or 0.0))
            liq.append(float(row.get("rolling_quote_volume_5m") or 0.0))
            ret5.append(float(row.get("return_5m") or 0.0))
            if str(row.get("entry_universe_eligible")).strip().lower() in {"true", "1"} and str(row.get("common_entry_allowed")).strip().lower() in {"true", "1"}:
                common_allowed.add(i)
    return bars, common_allowed, session, vol, liq, ret5


def add(agg: dict, dim: str, key: str, net: float) -> None:
    d = agg.setdefault(dim, {}).setdefault(key, [0, 0.0, 0])
    d[0] += 1
    d[1] += net
    if net > 0:
        d[2] += 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--start-equity", type=float, default=100.0)
    ap.add_argument("--fee-bps", type=float, default=10.0)
    ap.add_argument("--slippage-bps", type=float, default=10.0)
    args = ap.parse_args()

    validation = validate_artifact_manifest(args.manifest_path)
    if not validation.ready:
        print("artifact_not_ready:", ";".join(validation.failure_reasons)); return 1
    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    args.output_dir.mkdir(parents=True, exist_ok=True)
    ckpt = args.output_dir / "patterns-checkpoint.json"

    history_limited: dict[str, bool] = {}
    qpath = root / "quality" / "data-quality-summary.csv"
    if qpath.exists():
        with qpath.open("r", newline="", encoding="utf-8") as h:
            for row in csv.DictReader(h):
                history_limited[row["symbol"]] = str(row.get("history_limited", "")).lower() == "true"

    feature_files = []
    for rel in manifest.get("required_files", []):
        t = str(rel)
        if t.startswith("features/1m/") and t.endswith(".csv.gz"):
            sym = Path(t).name[:-7]
            if not history_limited.get(sym, False):  # full-history only (paper-eligible pool)
                feature_files.append((sym, root / t))
    feature_files.sort()

    if ckpt.exists():
        state = json.loads(ckpt.read_text(encoding="utf-8"))
        agg = state["agg"]; done = set(state["done"])
        print(f"resume: {len(done)} symbols already done", flush=True)
    else:
        agg = {}; done = set()

    state_allowed, regime = _artifact_state_and_regime(root)
    candidates = default_realistic_intraday_candidates()
    config = BacktestConfig(start_equity=args.start_equity, fee_bps=args.fee_bps, slippage_bps=args.slippage_bps)
    timeframes = sorted({c.signal_timeframe_minutes for c in candidates})

    for n, (symbol, path) in enumerate(feature_files, 1):
        if symbol in done:
            continue
        bars, common_allowed, session, vol, liq, ret5 = load_shard(path, symbol)
        base_allowed = {i for i in common_allowed if bars[i].timestamp in state_allowed}
        grouped = {tf: aggregate_1m_bars(bars, tf) for tf in timeframes}
        for c in candidates:
            sig = _signal_execution_indices(c, grouped[c.signal_timeframe_minutes], len(bars))
            strat_allowed = _strategy_filter_allowed_indices(c, base_allowed, bars, regime)
            gated = sig.intersection(strat_allowed)
            if not gated:
                continue
            res = _simulate_candidate(c, bars, gated, config=config, include_trades=True)
            for t in res.report.get("round_trips", []):
                ei = int(t["entry_index"]); net = float(t["net"])
                add(agg, "exit_reason", str(t["exit_reason"]), net)
                add(agg, "hold_time", hold_bucket(int(t["hold_minutes"])), net)
                add(agg, "session", session[ei] or "unknown", net)
                add(agg, "entry_regime", regime.get(bars[ei].timestamp, "unknown"), net)
                add(agg, "entry_volatility", vol_bucket(vol[ei]), net)
                add(agg, "entry_liquidity", liq_bucket(liq[ei]), net)
                add(agg, "entry_prior_5m_move", "up" if ret5[ei] >= 0 else "down", net)
                add(agg, "family", c.family, net)
                add(agg, "signal_timeframe", f"{c.signal_timeframe_minutes}m", net)
        done.add(symbol)
        ckpt.write_text(json.dumps({"agg": agg, "done": sorted(done)}), encoding="utf-8")
        print(f"[{n}/{len(feature_files)}] {symbol} done", flush=True)

    # final report
    lines = ["# Trade-level win/loss patterns (full-history universe)\n"]
    order = ["exit_reason", "signal_timeframe", "family", "hold_time", "session", "entry_regime", "entry_volatility", "entry_liquidity", "entry_prior_5m_move"]
    total_trips = sum(v[0] for v in agg.get("exit_reason", {}).values())
    lines.append(f"total completed round trips analysed: {total_trips}\n")
    for dim in order:
        if dim not in agg:
            continue
        lines.append(f"\n## {dim}")
        lines.append(f"{'value':<22} {'trips':>8} {'win%':>7} {'avg_net':>9} {'total_net':>11}")
        for key, (cnt, snet, wins) in sorted(agg[dim].items(), key=lambda kv: kv[1][1]):
            lines.append(f"{key:<22} {cnt:>8} {100*wins/cnt:>6.1f}% {snet/cnt:>9.4f} {snet:>11.2f}")
    report = "\n".join(lines) + "\n"
    (args.output_dir / "trade-patterns.md").write_text(report, encoding="utf-8")
    (args.output_dir / "trade-patterns.json").write_text(json.dumps(agg, indent=2, sort_keys=True), encoding="utf-8")
    print("=" * 60)
    print(report)
    print("WROTE", args.output_dir / "trade-patterns.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
