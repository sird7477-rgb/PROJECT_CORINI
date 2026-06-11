#!/usr/bin/env python
"""Single-account portfolio backtest (option A): empirically test whether
aggregating the per-symbol intraday edges into ONE compounding account, under
realistic concurrency/capital limits, can clear what no single symbol does.

Method (first-order, capital-independent signals): entry signals and their
price-path-determined exits are computed per symbol exactly as the lab does
(gated by common + state + strategy filters). Signals are then merged
chronologically and admitted into one account subject to:
  max_concurrent_positions, max_symbol_positions=1, position_notional,
  min_cash_after_entry, same_symbol_reentry_cooldown_minutes.
Each admitted round trip realises its already-cost-adjusted net PnL (for a
position_notional-sized position) at its exit time, so cash compounds and gates
future admissions. Equity is reported on a 1,000,000 KRW display seed.

Resumable: per-symbol signal extraction is checkpointed; the portfolio replay is
deterministic and fast.

Usage:
  python scripts/portfolio_backtest.py \
    --manifest-path .../manifest.json --output-dir .../portfolio \
    --candidate-set v2 --candidate-ids revert-60m-capitulation-v2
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
from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest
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
DISPLAY = 1_000_000.0
MAX_CONCURRENT = 3
POSITION_NOTIONAL = 25.0
MIN_CASH_AFTER_ENTRY = 5.0
REENTRY_COOLDOWN_MIN = 30


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--candidate-set", default="v2", choices=["v1", "v2", "all"])
    ap.add_argument("--candidate-ids", default="", help="comma list to restrict; empty = whole set")
    ap.add_argument("--fee-bps", type=float, default=10.0)
    ap.add_argument("--slippage-bps", type=float, default=10.0)
    args = ap.parse_args()

    val = validate_artifact_manifest(args.manifest_path)
    if not val.ready:
        print("artifact_not_ready:", ";".join(val.failure_reasons)); return 1
    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    args.output_dir.mkdir(parents=True, exist_ok=True)
    trades_path = args.output_dir / "portfolio-signals.json"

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

    # Stage 1: extract capital-independent round trips per symbol (resumable).
    if trades_path.exists():
        signals = json.loads(trades_path.read_text(encoding="utf-8"))
        print(f"reuse {len(signals)} extracted trades", flush=True)
    else:
        files = []
        for rel in manifest.get("required_files", []):
            t = str(rel)
            if t.startswith("features/1m/") and t.endswith(".csv.gz"):
                sym = Path(t).name[:-7]
                if not hist.get(sym, False):
                    files.append((sym, root / t))
        files.sort()
        state_allowed, regime = _artifact_state_and_regime(root)
        ck = args.output_dir / "extract-checkpoint.json"
        if ck.exists():
            cs = json.loads(ck.read_text(encoding="utf-8")); signals = cs["signals"]; done = set(cs["done"])
            print(f"resume extract: {len(done)} symbols, {len(signals)} trades", flush=True)
        else:
            signals = []; done = set()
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
                res = _simulate_candidate(c, bars, gated, config=config, include_trades=True)
                for t in res.report.get("round_trips", []):
                    signals.append([bars[int(t["entry_index"])].timestamp, bars[int(t["exit_index"])].timestamp, sym, c.candidate_id, float(t["net"])])
            done.add(sym)
            ck.write_text(json.dumps({"signals": signals, "done": sorted(done)}), encoding="utf-8")
            print(f"[{n}/{len(files)}] {sym} trades so far={len(signals)}", flush=True)
        trades_path.write_text(json.dumps(signals), encoding="utf-8")

    # Stage 2: deterministic portfolio replay over merged signals.
    events = []  # (timestamp, kind, idx) kind: 0=exit before 1=entry so exits free slots first
    for i, s in enumerate(signals):
        events.append((s[0], 1, i))
        events.append((s[1], 0, i))
    events.sort(key=lambda e: (e[0], e[1]))

    cash = SEED
    open_positions = {}  # idx -> exit_ts
    held_symbols = {}    # symbol -> exit_ts
    last_exit_by_symbol = {}
    realized = []
    equity_curve = []
    taken = 0
    rejected = 0
    peak = SEED
    max_dd = 0.0
    for ts, kind, idx in events:
        if kind == 0:  # exit
            if idx in open_positions:
                cash += signals[idx][4]
                sym = signals[idx][2]
                last_exit_by_symbol[sym] = ts
                held_symbols.pop(sym, None)
                open_positions.pop(idx, None)
                realized.append(signals[idx][4])
                peak = max(peak, cash)
                if peak > 0:
                    max_dd = max(max_dd, (peak - cash) / peak)
                equity_curve.append((ts, cash))
        else:  # entry
            sym = signals[idx][2]
            if len(open_positions) >= MAX_CONCURRENT:
                rejected += 1; continue
            if sym in held_symbols:
                rejected += 1; continue
            if cash - POSITION_NOTIONAL < MIN_CASH_AFTER_ENTRY:
                rejected += 1; continue
            le = last_exit_by_symbol.get(sym)
            if le is not None:
                gap = (parse_utc_datetime(ts, field_name="t") - parse_utc_datetime(le, field_name="t")).total_seconds() / 60.0
                if gap < REENTRY_COOLDOWN_MIN:
                    rejected += 1; continue
            open_positions[idx] = signals[idx][1]
            held_symbols[sym] = signals[idx][1]
            taken += 1

    wins = sum(1 for r in realized if r > 0)
    net = cash - SEED
    lines = [
        "# Portfolio backtest (single compounding account, option A)",
        f"candidate_set={args.candidate_set} candidate_ids={args.candidate_ids or '(all in set)'}",
        f"limits: max_concurrent={MAX_CONCURRENT} position_notional={POSITION_NOTIONAL} reentry_cooldown={REENTRY_COOLDOWN_MIN}m",
        "",
        f"signals_generated   : {len(signals)}",
        f"trades_taken        : {taken}",
        f"trades_rejected     : {rejected} (slots/capital/cooldown/dup-symbol)",
        f"admission_rate      : {100*taken/max(1,len(signals)):.1f}%",
        f"completed_round_trips: {len(realized)}",
        f"win_rate            : {100*wins/max(1,len(realized)):.1f}%",
        f"start_equity (seed) : {SEED:.2f}",
        f"end_equity          : {cash:.4f}",
        f"net_pnl             : {net:+.4f}  (return on seed {100*net/SEED:+.2f}%)",
        f"max_drawdown        : {100*max_dd:.2f}%",
        f"display @1,000,000  : start 1,000,000 KRW -> end {DISPLAY*cash/SEED:,.0f} KRW",
        f"VERDICT             : {'POSITIVE' if net>0 else 'NEGATIVE'} portfolio expectancy",
    ]
    report = "\n".join(lines) + "\n"
    (args.output_dir / "portfolio-result.md").write_text(report, encoding="utf-8")
    # downsample equity curve for a chart
    pts = equity_curve[:: max(1, len(equity_curve) // 1500)] if equity_curve else []
    (args.output_dir / "portfolio-equity.json").write_text(json.dumps([[t, DISPLAY * c / SEED] for t, c in pts]), encoding="utf-8")
    print("=" * 60)
    print(report)
    print("WROTE", args.output_dir / "portfolio-result.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
