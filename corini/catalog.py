from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CollectedSymbol:
    symbol: str
    batch: str
    bar_count: int
    requested_bar_count: int
    history_limited: bool
    gap_filled_count: int
    first_timestamp: str
    last_timestamp: str
    market_data_csv: str

    @property
    def gap_ratio(self) -> float:
        if self.bar_count <= 0:
            return 1.0
        return min(self.gap_filled_count, self.bar_count) / self.bar_count


def build_collection_catalog(*, collection_root: Path, topn_plan_path: Path | None = None) -> dict[str, object]:
    if not collection_root.exists() or not collection_root.is_dir():
        raise ValueError(f"collection root does not exist: {collection_root}")

    expected_symbols = _expected_symbols(topn_plan_path)
    collected = _load_collected_symbols(collection_root)
    collected_by_symbol = {row.symbol: row for row in collected}
    missing_symbols = sorted(expected_symbols - set(collected_by_symbol)) if expected_symbols else []
    duplicate_count = len(collected) - len(collected_by_symbol)
    history_limited = [row for row in collected_by_symbol.values() if row.history_limited]
    full_history = [row for row in collected_by_symbol.values() if not row.history_limited]
    rows = sorted(collected_by_symbol.values(), key=lambda row: row.symbol)

    return {
        "mode": "analysis_only",
        "collection_root": str(collection_root),
        "topn_plan_path": str(topn_plan_path) if topn_plan_path else None,
        "expected_symbol_count": len(expected_symbols) if expected_symbols else None,
        "collected_symbol_count": len(collected_by_symbol),
        "missing_symbol_count": len(missing_symbols),
        "missing_symbols": missing_symbols,
        "duplicate_symbol_count": duplicate_count,
        "history_limited_count": len(history_limited),
        "full_history_count": len(full_history),
        "avg_gap_ratio": round(sum(row.gap_ratio for row in rows) / len(rows), 8) if rows else 0,
        "max_gap_ratio": round(max((row.gap_ratio for row in rows), default=0), 8),
        "symbols": [_row_to_dict(row) for row in rows],
        "warning": "catalog only; strategy readiness requires subsequent research and paper/dry-run gates",
    }


def select_research_symbol_paths(
    catalog: dict[str, object],
    *,
    max_symbols: int = 50,
    include_history_limited: bool = False,
) -> list[Path]:
    if max_symbols <= 0:
        raise ValueError("max_symbols must be positive")
    rows = [row for row in catalog.get("symbols", []) if isinstance(row, dict)]
    if not include_history_limited:
        rows = [row for row in rows if not bool(row.get("history_limited"))]
    ranked = sorted(
        rows,
        key=lambda row: (
            float(row.get("gap_ratio", 1.0)),
            -int(row.get("bar_count", 0)),
            str(row.get("symbol", "")),
        ),
    )
    return [Path(str(row["market_data_csv"])) for row in ranked[:max_symbols]]


def write_collection_catalog(catalog: dict[str, object], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "collection-catalog.json"
    path.write_text(json.dumps(catalog, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _expected_symbols(path: Path | None) -> set[str]:
    if path is None:
        return set()
    if not path.exists():
        raise ValueError(f"topn plan does not exist: {path}")
    plan = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict):
        raise ValueError("topn plan must be a JSON object")
    return {str(symbol) for symbol in plan.get("tracking_universe", [])}


def _load_collected_symbols(collection_root: Path) -> list[CollectedSymbol]:
    rows: list[CollectedSymbol] = []
    for manifest_path in sorted(collection_root.glob("batch-*/collection-manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            continue
        for run in manifest.get("runs", []):
            if not isinstance(run, dict):
                continue
            rows.append(
                CollectedSymbol(
                    symbol=str(run["symbol"]),
                    batch=manifest_path.parent.name,
                    bar_count=int(run["bar_count"]),
                    requested_bar_count=int(run.get("requested_bar_count", run["bar_count"])),
                    history_limited=bool(run.get("history_limited", False)),
                    gap_filled_count=int(run.get("gap_filled_count", 0)),
                    first_timestamp=str(run["first_timestamp"]),
                    last_timestamp=str(run["last_timestamp"]),
                    market_data_csv=str(run["market_data_csv"]),
                )
            )
    return rows


def _row_to_dict(row: CollectedSymbol) -> dict[str, object]:
    return {
        "symbol": row.symbol,
        "batch": row.batch,
        "bar_count": row.bar_count,
        "requested_bar_count": row.requested_bar_count,
        "history_limited": row.history_limited,
        "gap_filled_count": row.gap_filled_count,
        "gap_ratio": round(row.gap_ratio, 8),
        "first_timestamp": row.first_timestamp,
        "last_timestamp": row.last_timestamp,
        "market_data_csv": row.market_data_csv,
    }
