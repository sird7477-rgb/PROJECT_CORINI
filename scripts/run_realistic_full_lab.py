#!/usr/bin/env python
"""Resumable chunked runner for the realistic-intraday-v1 artifact lab.

Runs the validated-artifact lab over the full tracking universe in symbol chunks
(each chunk writes its own report directory, so a crash resumes by skipping
already-completed chunks), then combines the chunk reports deterministically and
renders the graphical report.

Usage:
  python scripts/run_realistic_full_lab.py \
    --manifest-path data/runtime/preprocessed/realistic-intraday-v1/<run_id>/manifest.json \
    --output-root reports/realistic-intraday-v1/<run_id> \
    --chunk-size 30
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from corini.backtest import BacktestConfig
from corini.realistic_artifacts import validate_artifact_manifest
from corini.realistic_intraday_charts import generate_realistic_intraday_charts
from corini.realistic_intraday_lab import (
    combine_realistic_intraday_reports,
    run_realistic_intraday_lab_from_artifacts,
    write_realistic_intraday_lab_reports,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest-path", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--chunk-size", type=int, default=30)
    parser.add_argument("--start-equity", type=float, default=100.0)
    parser.add_argument("--fee-bps", type=float, default=10.0)
    parser.add_argument("--slippage-bps", type=float, default=10.0)
    parser.add_argument("--target-paper", type=int, default=3)
    parser.add_argument("--target-research", type=int, default=10)
    args = parser.parse_args()

    validation = validate_artifact_manifest(args.manifest_path)
    if not validation.ready:
        print("artifact_not_ready:", ";".join(validation.failure_reasons))
        return 1
    print(f"artifact_status=ready run_classification={validation.run_classification}", flush=True)

    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    symbol_count = int(manifest.get("symbol_count", 0))
    if symbol_count <= 0:
        print("manifest symbol_count is zero")
        return 1
    config = BacktestConfig(start_equity=args.start_equity, fee_bps=args.fee_bps, slippage_bps=args.slippage_bps)

    chunks_dir = args.output_root / "chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    chunk_report_paths: list[Path] = []
    for offset in range(0, symbol_count, args.chunk_size):
        chunk_dir = chunks_dir / f"offset-{offset:04d}"
        report_json = chunk_dir / "realistic-intraday-lab-report.json"
        if report_json.exists():
            print(f"skip chunk offset={offset} (already complete)", flush=True)
            chunk_report_paths.append(report_json)
            continue
        print(f"run chunk offset={offset} size={args.chunk_size}", flush=True)
        report = run_realistic_intraday_lab_from_artifacts(
            args.manifest_path,
            config=config,
            symbol_offset=offset,
            max_symbols=args.chunk_size,
            target_paper=args.target_paper,
            target_research=args.target_research,
        )
        write_realistic_intraday_lab_reports(report, chunk_dir)
        chunk_report_paths.append(report_json)
        print(
            f"done chunk offset={offset} symbols={report['symbol_count']} "
            f"matrix={report['matrix_count']} paper={len(report['paper_candidates'])}",
            flush=True,
        )

    reports = [json.loads(path.read_text(encoding="utf-8")) for path in chunk_report_paths]
    combined = combine_realistic_intraday_reports(
        reports, target_paper=args.target_paper, target_research=args.target_research
    )
    combined_dir = args.output_root / "combined"
    write_realistic_intraday_lab_reports(combined, combined_dir)
    charts = generate_realistic_intraday_charts(
        combined_dir / "realistic-intraday-lab-report.json",
        combined_dir / "charts",
        display_seed_krw=1_000_000.0,
        top_n=args.target_paper + args.target_research,
    )
    print("=" * 60, flush=True)
    print(f"COMBINED decision={combined['decision']}", flush=True)
    print(f"combined_symbol_count={combined['symbol_count']} expected={symbol_count}", flush=True)
    print(f"matrix_count={combined['matrix_count']} duplicate_rows={combined['duplicate_candidate_row_count']}", flush=True)
    print(f"paper_candidates={len(combined['paper_candidates'])} research_candidates={len(combined['research_candidates'])}", flush=True)
    print(f"report_dir={combined_dir}", flush=True)
    print(f"charts_index={charts['index_html']}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
