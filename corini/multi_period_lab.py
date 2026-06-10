from __future__ import annotations

import csv
import json
from pathlib import Path

from corini.backtest import BacktestConfig
from corini.strategy_lab import LabCandidate, _folds, default_lab_candidates, run_lab_candidate
from corini.strategy_lab_charts import _merge_csv_group


PERIOD_DAYS = (30, 90, 180, 365)


def run_multi_period_lab_from_catalog(
    catalog: dict[str, object],
    *,
    config: BacktestConfig,
    target_paper: int = 3,
    target_research: int = 10,
    max_symbols: int | None = None,
    symbol_offset: int = 0,
    folds: int = 4,
    dry_run_bars: int = 96,
    max_drawdown: float = 0.15,
    min_trades_365: int = 20,
    candidate_ids: set[str] | None = None,
) -> dict[str, object]:
    candidates = [
        candidate
        for candidate in default_lab_candidates()
        if candidate_ids is None or candidate.candidate_id in candidate_ids
    ]
    rows = _catalog_rows(catalog, max_symbols=max_symbols, symbol_offset=symbol_offset)
    matrix: list[dict[str, object]] = []
    review_queue: list[dict[str, object]] = []

    for symbol_row in rows:
        symbol = str(symbol_row["symbol"])
        csv_path = Path(str(symbol_row["market_data_csv"]))
        candidates_by_timeframe: dict[int, list[LabCandidate]] = {}
        for candidate in candidates:
            candidates_by_timeframe.setdefault(candidate.timeframe_minutes, []).append(candidate)
        bars_by_timeframe = load_resampled_csv_bars_multi(
            csv_path,
            symbol=symbol,
            timeframe_minutes=tuple(sorted(candidates_by_timeframe)),
        )
        for timeframe, timeframe_candidates in candidates_by_timeframe.items():
            bars = bars_by_timeframe[timeframe]
            for candidate in timeframe_candidates:
                row = _evaluate_candidate_symbol(
                    candidate,
                    symbol=symbol,
                    bars=bars,
                    config=config,
                    folds=folds,
                    dry_run_bars=dry_run_bars,
                    max_drawdown=max_drawdown,
                    min_trades_365=min_trades_365,
                    history_limited=bool(symbol_row.get("history_limited", False)),
                    available_bar_count=int(symbol_row.get("bar_count", 0)),
                )
                matrix.append(row)
                if not bool(row["passes_paper_gate"]):
                    review_queue.append(_review_row(row))

    ranked = sorted(matrix, key=lambda row: float(row["score"]), reverse=True)
    paper = [row for row in ranked if bool(row["passes_paper_gate"])][:target_paper]
    rejected = [row for row in ranked if not bool(row["passes_paper_gate"])]
    research = rejected[:target_research]
    decision = "promote_to_parallel_paper_dry_run" if len(paper) >= target_paper else "fallback_to_strategy_review"
    return {
        "mode": "analysis_only",
        "warning": "multi-period lab only; not live readiness or order execution",
        "decision": decision,
        "target_paper": target_paper,
        "target_research": target_research,
        "symbol_offset": symbol_offset,
        "symbol_count": len(rows),
        "candidate_count": len(candidates),
        "matrix_count": len(matrix),
        "fee_bps": config.fee_bps,
        "slippage_bps": config.slippage_bps,
        "period_days": list(PERIOD_DAYS),
        "paper_candidates": paper,
        "research_candidates": research,
        "rejected_candidates": rejected,
        "strategy_review_queue": sorted(review_queue, key=lambda row: float(row["score"]), reverse=True)[: max(target_research, 20)],
        "matrix": ranked,
}


def load_resampled_csv_bars_multi(path: Path, *, symbol: str, timeframe_minutes: tuple[int, ...]) -> dict[int, list[object]]:
    groups: dict[int, list[dict[str, str]]] = {timeframe: [] for timeframe in timeframe_minutes}
    bars_by_timeframe: dict[int, list[object]] = {timeframe: [] for timeframe in timeframe_minutes}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            for timeframe in timeframe_minutes:
                groups[timeframe].append(row)
                if len(groups[timeframe]) == timeframe:
                    bars_by_timeframe[timeframe].append(_merge_csv_group(groups[timeframe], symbol=symbol))
                    groups[timeframe] = []
    return bars_by_timeframe


def combine_multi_period_lab_reports(
    reports: list[dict[str, object]],
    *,
    target_paper: int = 3,
    target_research: int = 10,
) -> dict[str, object]:
    matrix: list[dict[str, object]] = []
    for report in reports:
        matrix.extend([row for row in report.get("matrix", []) if isinstance(row, dict)])
    ranked = sorted(matrix, key=lambda row: float(row["score"]), reverse=True)
    paper = [row for row in ranked if bool(row["passes_paper_gate"])][:target_paper]
    rejected = [row for row in ranked if not bool(row["passes_paper_gate"])]
    research = rejected[:target_research]
    review_queue = [_review_row(row) for row in rejected[: max(target_research, 20)]]
    return {
        "mode": "analysis_only",
        "warning": "combined multi-period lab only; not live readiness or order execution",
        "decision": "promote_to_parallel_paper_dry_run" if len(paper) >= target_paper else "fallback_to_strategy_review",
        "target_paper": target_paper,
        "target_research": target_research,
        "symbol_count": sum(int(report.get("symbol_count", 0)) for report in reports),
        "candidate_count": max((int(report.get("candidate_count", 0)) for report in reports), default=0),
        "matrix_count": len(ranked),
        "fee_bps": reports[0].get("fee_bps", 0) if reports else 0,
        "slippage_bps": reports[0].get("slippage_bps", 0) if reports else 0,
        "period_days": list(PERIOD_DAYS),
        "paper_candidates": paper,
        "research_candidates": research,
        "rejected_candidates": rejected,
        "strategy_review_queue": review_queue,
        "matrix": ranked,
    }


def write_multi_period_lab_reports(report: dict[str, object], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "multi-period-lab-report.json"
    matrix_path = output_dir / "multi-period-candidate-matrix.csv"
    paper_path = output_dir / "paper-candidates.csv"
    research_path = output_dir / "research-candidates.csv"
    rejected_path = output_dir / "rejected-candidates.csv"
    review_path = output_dir / "strategy-review-queue.csv"
    summary_path = output_dir / "multi-period-summary.txt"
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    _write_csv(matrix_path, list(report["matrix"]))
    _write_csv(paper_path, list(report["paper_candidates"]))
    _write_csv(research_path, list(report["research_candidates"]))
    _write_csv(rejected_path, list(report["rejected_candidates"]))
    _write_csv(review_path, list(report["strategy_review_queue"]))
    summary_path.write_text(
        "\n".join(
            [
                f"mode: {report['mode']}",
                f"decision: {report['decision']}",
                f"symbol_count: {report['symbol_count']}",
                f"candidate_count: {report['candidate_count']}",
                f"matrix_count: {report['matrix_count']}",
                f"paper_candidate_count: {len(report['paper_candidates'])}",
                f"research_candidate_count: {len(report['research_candidates'])}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return {
        "json": json_path,
        "matrix_csv": matrix_path,
        "paper_csv": paper_path,
        "research_csv": research_path,
        "rejected_csv": rejected_path,
        "review_queue_csv": review_path,
        "summary": summary_path,
    }


def _evaluate_candidate_symbol(
    candidate: LabCandidate,
    *,
    symbol: str,
    bars: list[object],
    config: BacktestConfig,
    folds: int,
    dry_run_bars: int,
    max_drawdown: float,
    min_trades_365: int,
    history_limited: bool,
    available_bar_count: int,
) -> dict[str, object]:
    bars_per_day = max(1, 1440 // candidate.timeframe_minutes)
    period_reports: dict[int, dict[str, object] | None] = {}
    reasons: list[str] = []
    for days in PERIOD_DAYS:
        needed = bars_per_day * days
        if len(bars) < needed:
            period_reports[days] = None
            reasons.append(f"insufficient_{days}d_history")
            continue
        period_reports[days] = run_lab_candidate(candidate, bars[-needed:], config=config)

    fold_reports: list[dict[str, object]] = []
    try:
        for fold_bars in _folds(list(bars), folds=folds):
            fold_reports.append(run_lab_candidate(candidate, fold_bars, config=config))
    except ValueError:
        reasons.append("insufficient_walk_forward_history")

    dry_slice = list(bars)[-min(dry_run_bars, len(bars)) :]
    dry_report = run_lab_candidate(candidate, dry_slice, config=config) if dry_slice else None
    report_365 = period_reports[365]
    positive_short_periods = sum(1 for days in (30, 90, 180) if period_reports[days] and float(period_reports[days]["net_pnl"]) > 0)
    period_drawdowns = [float(report["max_drawdown"]) for report in period_reports.values() if report]
    fold_positive_ratio = sum(1 for report in fold_reports if float(report["net_pnl"]) > 0) / len(fold_reports) if fold_reports else 0.0
    fold_min_net = min((float(report["net_pnl"]) for report in fold_reports), default=0.0)
    worst_drawdown = max(period_drawdowns + [float(report["max_drawdown"]) for report in fold_reports], default=1.0)

    if report_365 is None or float(report_365["net_pnl"]) <= 0:
        reasons.append("365d_net_pnl_not_positive")
    if positive_short_periods < 2:
        reasons.append("short_period_positive_count_below_2")
    if worst_drawdown > max_drawdown:
        reasons.append("max_drawdown_above_limit")
    if report_365 is None or int(report_365["trade_count"]) < min_trades_365:
        reasons.append("365d_trade_count_below_minimum")
    if fold_positive_ratio < 0.60:
        reasons.append("walk_forward_positive_ratio_below_0_60")
    if dry_report is None or float(dry_report["net_pnl"]) <= 0 or int(dry_report["trade_count"]) < 1:
        reasons.append("dry_run_not_positive_or_no_trade")
    if history_limited:
        reasons.append("history_limited_symbol")

    passes = not reasons
    score = _score(period_reports, fold_positive_ratio, worst_drawdown, dry_report)
    return {
        "candidate_id": f"{candidate.candidate_id}::{symbol}",
        "base_candidate_id": candidate.candidate_id,
        "family": candidate.family,
        "symbol": symbol,
        "timeframe_minutes": candidate.timeframe_minutes,
        "history_limited": history_limited,
        "available_1m_bar_count": available_bar_count,
        "net_pnl_30d": _metric(period_reports[30], "net_pnl"),
        "net_pnl_90d": _metric(period_reports[90], "net_pnl"),
        "net_pnl_180d": _metric(period_reports[180], "net_pnl"),
        "net_pnl_365d": _metric(period_reports[365], "net_pnl"),
        "trade_count_365d": int(_metric(period_reports[365], "trade_count")),
        "positive_short_period_count": positive_short_periods,
        "walk_forward_positive_ratio": round(fold_positive_ratio, 6),
        "walk_forward_min_net_pnl": round(fold_min_net, 8),
        "dry_run_net_pnl": _metric(dry_report, "net_pnl"),
        "dry_run_trade_count": int(_metric(dry_report, "trade_count")),
        "worst_max_drawdown": round(worst_drawdown, 8),
        "score": round(score, 8),
        "passes_paper_gate": passes,
        "rejection_reasons": ";".join(dict.fromkeys(reasons)),
    }


def _score(
    period_reports: dict[int, dict[str, object] | None],
    fold_positive_ratio: float,
    worst_drawdown: float,
    dry_report: dict[str, object] | None,
) -> float:
    net_365 = _metric(period_reports[365], "net_pnl")
    short_net = sum(_metric(period_reports[days], "net_pnl") for days in (30, 90, 180))
    dry_net = _metric(dry_report, "net_pnl")
    return net_365 + (short_net * 0.3) + (fold_positive_ratio * 5) + dry_net - (worst_drawdown * 20)


def _metric(report: dict[str, object] | None, key: str) -> float:
    if report is None:
        return 0.0
    return round(float(report.get(key, 0.0)), 8)


def _review_row(row: dict[str, object]) -> dict[str, object]:
    return {
        "candidate_id": row["candidate_id"],
        "base_candidate_id": row["base_candidate_id"],
        "family": row["family"],
        "symbol": row["symbol"],
        "score": row["score"],
        "net_pnl_365d": row["net_pnl_365d"],
        "positive_short_period_count": row["positive_short_period_count"],
        "walk_forward_positive_ratio": row["walk_forward_positive_ratio"],
        "dry_run_net_pnl": row["dry_run_net_pnl"],
        "rejection_reasons": row["rejection_reasons"],
        "next_action": _next_action(str(row["rejection_reasons"])),
    }


def _next_action(reasons: str) -> str:
    if "365d_net_pnl_not_positive" in reasons:
        return "regime_filter_or_exit_rule_review"
    if "dry_run_not_positive_or_no_trade" in reasons:
        return "recent_signal_threshold_review"
    if "365d_trade_count_below_minimum" in reasons:
        return "loosen_entry_or_lower_timeframe_review"
    if "max_drawdown_above_limit" in reasons:
        return "risk_limit_stop_loss_review"
    return "parameter_expansion_review"


def _catalog_rows(catalog: dict[str, object], *, max_symbols: int | None, symbol_offset: int = 0) -> list[dict[str, object]]:
    rows = [row for row in catalog.get("symbols", []) if isinstance(row, dict)]
    ranked = sorted(
        rows,
        key=lambda row: (
            bool(row.get("history_limited", False)),
            float(row.get("gap_ratio", 1.0)),
            -int(row.get("bar_count", 0)),
            str(row.get("symbol", "")),
        ),
    )
    sliced = ranked[symbol_offset:]
    return sliced[:max_symbols] if max_symbols is not None else sliced


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
