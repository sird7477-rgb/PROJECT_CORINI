from __future__ import annotations

import csv
import json
from pathlib import Path

from corini.data import MinuteBar


REPORT_FIELDS = [
    "trade_count",
    "gross_pnl",
    "net_pnl",
    "max_drawdown",
    "start_equity",
    "end_equity",
    "fee_bps",
    "slippage_bps",
    "fees_paid",
]


def write_reports(report: dict[str, object], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "backtest-report.json"
    csv_path = output_dir / "backtest-report.csv"
    text_path = output_dir / "backtest-report.txt"
    report_fields = _scalar_report_fields(report)

    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")

    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=report_fields)
        writer.writeheader()
        writer.writerow({field: report[field] for field in report_fields})

    lines = [f"{field}: {report[field]}" for field in report_fields]
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {"json": json_path, "csv": csv_path, "text": text_path}


def write_comparison_reports(report: dict[str, object], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "strategy-comparison.json"
    csv_path = output_dir / "strategy-comparison.csv"
    text_path = output_dir / "strategy-comparison.txt"
    rows = list(report["strategies"])
    fieldnames = ["strategy", "trade_count", "gross_pnl", "net_pnl", "max_drawdown", "end_equity", "fees_paid"]

    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    lines = [
        f"mode: {report['mode']}",
        f"warning: {report['warning']}",
        f"start_equity: {report['start_equity']}",
        f"fee_bps: {report['fee_bps']}",
        f"slippage_bps: {report['slippage_bps']}",
        f"strategy_count: {report['strategy_count']}",
        f"best_by_net_pnl: {report['best_by_net_pnl']}",
        f"lowest_drawdown: {report['lowest_drawdown']}",
        "",
    ]
    lines.extend(
        (
            f"{row['strategy']}: trades={row['trade_count']} "
            f"net_pnl={row['net_pnl']} max_drawdown={row['max_drawdown']} "
            f"end_equity={row['end_equity']}"
        )
        for row in rows
    )
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": json_path, "csv": csv_path, "text": text_path}


def write_research_cycle_reports(report: dict[str, object], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "research-cycle-report.json"
    matrix_csv_path = output_dir / "strategy-candidate-matrix.csv"
    walk_csv_path = output_dir / "walk-forward-results.csv"
    dry_csv_path = output_dir / "dry-run-results.csv"
    text_path = output_dir / "research-cycle-summary.txt"

    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    _write_csv_rows(matrix_csv_path, list(report["matrix"]))
    _write_csv_rows(walk_csv_path, list(report["walk_forward_rows"]))
    _write_csv_rows(dry_csv_path, list(report["dry_run_rows"]))
    lines = [
        f"mode: {report['mode']}",
        f"warning: {report['warning']}",
        f"fee_bps: {report['fee_bps']}",
        f"slippage_bps: {report['slippage_bps']}",
        f"candidate_count: {report['candidate_count']}",
        f"decision: {report['decision']}",
        f"passed_candidate_count: {len(report['passed_candidates'])}",
    ]
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "json": json_path,
        "matrix_csv": matrix_csv_path,
        "walk_forward_csv": walk_csv_path,
        "dry_run_csv": dry_csv_path,
        "text": text_path,
    }


def write_ralph_reports(report: dict[str, object], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "ralph-report.json"
    topn_path = output_dir / "topn-tracking-manifest.json"
    queue_path = output_dir / "strategy-review-queue.csv"
    text_path = output_dir / "ralph-summary.txt"

    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    topn_path.write_text(json.dumps(report["topn_manifest"], indent=2, sort_keys=True), encoding="utf-8")
    queue_rows = [
        row
        for iteration in report["iterations"]
        for row in iteration["strategy_review_queue"]
    ]
    _write_csv_rows(queue_path, queue_rows)
    lines = [
        f"mode: {report['mode']}",
        f"objective: {report['objective']}",
        f"ready: {report['ready']}",
        f"final_decision: {report['final_decision']}",
        f"iteration_count: {len(report['iterations'])}",
        f"tracking_symbol_count: {report['topn_manifest']['tracking_symbol_count']}",
        f"actual_history_days: {report['topn_manifest']['actual_history_days']}",
        f"warning: {report['warning']}",
    ]
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "json": json_path,
        "topn_manifest_json": topn_path,
        "strategy_review_queue_csv": queue_path,
        "text": text_path,
    }


def write_data_quality_report(report: dict[str, object], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "data-quality-report.json"
    text_path = output_dir / "data-quality-report.txt"

    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    lines = [
        f"ready: {report['ready']}",
        f"reason: {report['reason']}",
        f"source: {report['source']}",
        f"bar_count: {report['bar_count']}",
        f"symbol_count: {report['symbol_count']}",
        f"symbols: {', '.join(report['symbols'])}",
        f"first_timestamp: {report['first_timestamp']}",
        f"last_timestamp: {report['last_timestamp']}",
        f"gap_filled_count: {report.get('gap_filled_count', 0)}",
    ]
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": json_path, "text": text_path}


def write_market_data_csv(bars: list[MinuteBar], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "market-data-bars.csv"
    fieldnames = [
        "symbol",
        "timestamp",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "quote_volume",
        "source",
        "ingested_at",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(bar.as_dict() for bar in bars)
    return csv_path


def write_jsonl(rows: list[dict[str, object]], output_dir: Path, filename: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / filename
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
            handle.write("\n")
    return path


def write_json_document(document: object, output_dir: Path, filename: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / filename
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _scalar_report_fields(report: dict[str, object]) -> list[str]:
    fields = [field for field in REPORT_FIELDS if field in report]
    extras = [
        field
        for field, value in report.items()
        if field not in fields and isinstance(value, str | int | float | bool)
    ]
    return [*fields, *sorted(extras)]


def _write_csv_rows(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = sorted({field for row in rows for field in row})
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
