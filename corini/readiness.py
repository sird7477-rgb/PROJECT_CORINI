from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PreLiveReadinessConfig:
    min_history_days: int = 365
    min_tracking_symbols: int = 10
    min_passed_candidates: int = 1
    min_positive_dry_run_ratio: float = 0.6
    max_worst_drawdown: float = 0.15

    def __post_init__(self) -> None:
        if self.min_history_days <= 0:
            raise ValueError("min_history_days must be positive")
        if self.min_tracking_symbols <= 0:
            raise ValueError("min_tracking_symbols must be positive")
        if self.min_passed_candidates <= 0:
            raise ValueError("min_passed_candidates must be positive")
        if not 0 <= self.min_positive_dry_run_ratio <= 1:
            raise ValueError("min_positive_dry_run_ratio must be between 0 and 1")
        if self.max_worst_drawdown <= 0:
            raise ValueError("max_worst_drawdown must be positive")


def evaluate_prelive_readiness(
    *,
    research_report: dict[str, object],
    topn_manifest: dict[str, object] | None,
    config: PreLiveReadinessConfig = PreLiveReadinessConfig(),
) -> dict[str, object]:
    reasons: list[str] = []
    passed_candidates = list(research_report.get("passed_candidates", []))
    dry_run_rows = list(research_report.get("dry_run_rows", []))
    matrix_rows = list(research_report.get("matrix", []))

    if research_report.get("mode") != "analysis_only":
        reasons.append("research report mode must remain analysis_only before explicit paper/live approval")
    if len(passed_candidates) < config.min_passed_candidates:
        reasons.append("no strategy candidate passed walk-forward research gate")
    if topn_manifest is None:
        reasons.append("missing point-in-time Top-N tracking universe manifest")
    else:
        actual_history_days = float(topn_manifest.get("actual_history_days", 0))
        if actual_history_days < config.min_history_days:
            reasons.append("history_days is below prelive minimum")
        if int(topn_manifest.get("tracking_symbol_count", 0)) < config.min_tracking_symbols:
            reasons.append("tracking universe is too small for prelive evidence")
        if topn_manifest.get("universe_policy") != "point_in_time_topn_entry_tracking_union":
            reasons.append("universe policy is not the approved point-in-time Top-N tracking union")

    positive_dry_rows = [
        row
        for row in dry_run_rows
        if row.get("mode") == "paper_simulated" and float(row.get("net_pnl", 0)) > 0
    ]
    dry_run_ratio = len(positive_dry_rows) / len(dry_run_rows) if dry_run_rows else 0.0
    if dry_run_ratio < config.min_positive_dry_run_ratio:
        reasons.append("simulated dry-run positive ratio is below threshold")

    worst_drawdown = max((float(row.get("worst_max_drawdown", 1.0)) for row in matrix_rows), default=1.0)
    if worst_drawdown > config.max_worst_drawdown:
        reasons.append("worst candidate drawdown exceeds threshold")

    ready = not reasons
    return {
        "mode": "prelive_readiness_check",
        "ready": ready,
        "decision": "prelive_ready_requires_user_approval" if ready else "fail_closed_strategy_review",
        "reasons": reasons,
        "passed_candidate_count": len(passed_candidates),
        "dry_run_positive_ratio": round(dry_run_ratio, 6),
        "worst_candidate_drawdown": round(worst_drawdown, 8),
        "warning": "This gate never authorizes live orders; live mode needs separate explicit approval and secrets boundary.",
    }
