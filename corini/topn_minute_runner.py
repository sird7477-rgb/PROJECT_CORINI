from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from corini.collection import collect_public_history_for_symbols


@dataclass(frozen=True)
class MinuteBatchRunnerConfig:
    output_root: Path
    start_equity: float = 100.0
    request_delay_seconds: float = 0.12
    fill_missing_candles: bool = True
    write_raw_payloads: bool = False
    run_symbol_backtests: bool = False
    max_batches: int | None = None
    lane_count: int = 1
    lane_index: int = 0

    def __post_init__(self) -> None:
        if self.start_equity <= 0:
            raise ValueError("start_equity must be positive")
        if self.request_delay_seconds < 0:
            raise ValueError("request_delay_seconds must be non-negative")
        if self.max_batches is not None and self.max_batches <= 0:
            raise ValueError("max_batches must be positive when set")
        if self.lane_count <= 0:
            raise ValueError("lane_count must be positive")
        if self.lane_index < 0 or self.lane_index >= self.lane_count:
            raise ValueError("lane_index must be between 0 and lane_count - 1")


def run_minute_collection_batches(
    *,
    topn_plan_path: Path,
    config: MinuteBatchRunnerConfig,
) -> dict[str, object]:
    plan = _load_topn_plan(topn_plan_path)
    batches = list(plan.get("minute_collection_batches", []))
    batches = [
        batch
        for batch in batches
        if (int(batch["batch_index"]) - 1) % config.lane_count == config.lane_index
    ]
    if config.max_batches is not None:
        batches = batches[: config.max_batches]
    if not batches:
        raise ValueError("topn plan has no minute_collection_batches")

    config.output_root.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, object]] = []
    for batch in batches:
        batch_index = int(batch["batch_index"])
        symbols = [str(symbol) for symbol in batch["symbols"]]
        history_days = float(batch["history_days"])
        output_dir = config.output_root / f"batch-{batch_index:03d}"
        existing = _load_existing_manifest(output_dir)
        completed_symbols = _run_symbols(existing) if existing is not None else set()
        pending_symbols = [symbol for symbol in symbols if symbol not in completed_symbols]
        if existing is not None and not pending_symbols:
            results.append(_batch_result(batch_index, output_dir, existing, skipped=True))
            continue
        manifest = collect_public_history_for_symbols(
            data_source="upbit-public",
            symbols=pending_symbols or symbols,
            history_days=history_days,
            output_dir=output_dir,
            start_equity=config.start_equity,
            request_delay_seconds=config.request_delay_seconds,
            fill_missing_candles=config.fill_missing_candles,
            write_raw_payloads=config.write_raw_payloads,
            run_symbol_backtests=config.run_symbol_backtests,
        )
        if existing is not None:
            manifest = _merge_manifests(existing, manifest, output_dir=output_dir)
        results.append(_batch_result(batch_index, output_dir, manifest, skipped=False))

    summary = {
        "mode": "analysis_only",
        "source_topn_plan": str(topn_plan_path),
        "output_root": str(config.output_root),
        "lane_count": config.lane_count,
        "lane_index": config.lane_index,
        "requested_batch_count": len(batches),
        "completed_batch_count": sum(1 for result in results if result["status"] in {"completed", "skipped_completed"}),
        "failed_symbol_count": sum(int(result["failure_count"]) for result in results),
        "results": results,
        "warning": "read-only public minute collection only; not paper/live readiness evidence",
    }
    summary_path = config.output_root / (
        f"minute-batch-runner-summary-lane-{config.lane_index}-of-{config.lane_count}.json"
    )
    summary_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (config.output_root / "minute-batch-runner-summary-latest.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return summary


def _load_topn_plan(path: Path) -> dict[str, object]:
    if not path.exists():
        raise ValueError(f"topn plan does not exist: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("topn plan must be a JSON object")
    return value


def _load_existing_manifest(output_dir: Path) -> dict[str, object] | None:
    path = output_dir / "collection-manifest.json"
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        return None
    return value


def _run_symbols(manifest: dict[str, object]) -> set[str]:
    return {str(row["symbol"]) for row in manifest.get("runs", []) if isinstance(row, dict)}


def _merge_manifests(
    existing: dict[str, object],
    new: dict[str, object],
    *,
    output_dir: Path,
) -> dict[str, object]:
    runs_by_symbol = {
        str(row["symbol"]): row
        for row in existing.get("runs", [])
        if isinstance(row, dict)
    }
    for row in new.get("runs", []):
        if isinstance(row, dict):
            runs_by_symbol[str(row["symbol"])] = row
    completed = set(runs_by_symbol)
    failures_by_symbol: dict[str, dict[str, object]] = {}
    for row in [*existing.get("failures", []), *new.get("failures", [])]:
        if isinstance(row, dict):
            symbol = str(row.get("symbol"))
            if symbol not in completed:
                failures_by_symbol[symbol] = row
    merged = dict(new)
    merged["runs"] = [runs_by_symbol[symbol] for symbol in sorted(runs_by_symbol)]
    merged["failures"] = [failures_by_symbol[symbol] for symbol in sorted(failures_by_symbol)]
    merged["manifest_path"] = str(output_dir / "collection-manifest.json")
    (output_dir / "collection-manifest.json").write_text(
        json.dumps(merged, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return merged


def _batch_result(
    batch_index: int,
    output_dir: Path,
    manifest: dict[str, object],
    *,
    skipped: bool,
) -> dict[str, object]:
    return {
        "batch_index": batch_index,
        "status": "skipped_completed" if skipped else "completed",
        "output_dir": str(output_dir),
        "run_count": len(manifest.get("runs", [])),
        "failure_count": len(manifest.get("failures", [])),
        "manifest_path": str(output_dir / "collection-manifest.json"),
    }
