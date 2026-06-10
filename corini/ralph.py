from __future__ import annotations

from dataclasses import dataclass

from corini.backtest import BacktestConfig
from corini.data import MinuteBar
from corini.readiness import PreLiveReadinessConfig, evaluate_prelive_readiness
from corini.research import run_research_cycle
from corini.topn import TopNExperimentConfig, build_topn_tracking_manifest


@dataclass(frozen=True)
class RalphRunConfig:
    folds: int = 3
    dry_run_bars: int = 1440
    max_iterations: int = 3

    def __post_init__(self) -> None:
        if self.folds < 2:
            raise ValueError("folds must be at least 2")
        if self.dry_run_bars <= 0:
            raise ValueError("dry_run_bars must be positive")
        if self.max_iterations <= 0:
            raise ValueError("max_iterations must be positive")


def run_ralph_until_prelive(
    bars_by_symbol: dict[str, list[MinuteBar]],
    *,
    backtest_config: BacktestConfig,
    topn_config: TopNExperimentConfig = TopNExperimentConfig(),
    readiness_config: PreLiveReadinessConfig = PreLiveReadinessConfig(),
    run_config: RalphRunConfig = RalphRunConfig(),
) -> dict[str, object]:
    if not bars_by_symbol:
        raise ValueError("bars_by_symbol must not be empty")

    all_bars = [bar for bars in bars_by_symbol.values() for bar in bars]
    topn_manifest = build_topn_tracking_manifest(all_bars, config=topn_config)
    iterations: list[dict[str, object]] = []
    final_readiness: dict[str, object] | None = None

    for iteration in range(1, run_config.max_iterations + 1):
        research_report = run_research_cycle(
            bars_by_symbol,
            config=backtest_config,
            folds=run_config.folds,
            dry_run_bars=run_config.dry_run_bars,
        )
        readiness = evaluate_prelive_readiness(
            research_report=research_report,
            topn_manifest=topn_manifest,
            config=readiness_config,
        )
        strategy_review_queue = build_strategy_review_queue(
            research_report=research_report,
            readiness_report=readiness,
            iteration=iteration,
        )
        iterations.append(
            {
                "iteration": iteration,
                "research_decision": research_report["decision"],
                "candidate_count": research_report["candidate_count"],
                "passed_candidate_count": len(research_report["passed_candidates"]),
                "readiness": readiness,
                "strategy_review_queue": strategy_review_queue,
            }
        )
        final_readiness = readiness
        if readiness["ready"]:
            break
        if research_report["decision"] == "fallback_to_strategy_review":
            break

    assert final_readiness is not None
    return {
        "mode": "analysis_only",
        "objective": "code_based_prelive_hardening_until_gate",
        "topn_manifest": topn_manifest,
        "iterations": iterations,
        "final_decision": final_readiness["decision"],
        "ready": final_readiness["ready"],
        "warning": (
            "Ralph loop can reach prelive readiness only; live orders remain blocked "
            "without separate explicit approval, limits, kill switch, and secrets boundary."
        ),
    }


def build_strategy_review_queue(
    *,
    research_report: dict[str, object],
    readiness_report: dict[str, object],
    iteration: int,
) -> list[dict[str, object]]:
    queue: list[dict[str, object]] = []
    for row in research_report.get("matrix", []):
        if bool(row.get("passes_research_gate")):
            continue
        queue.append(
            {
                "iteration": iteration,
                "candidate_id": row["candidate_id"],
                "strategy": row["strategy"],
                "action": "revise_or_retire_candidate",
                "reason": "candidate failed walk-forward gate under conservative fee/slippage",
                "evidence": {
                    "avg_net_pnl": row["avg_net_pnl"],
                    "worst_net_pnl": row["worst_net_pnl"],
                    "worst_max_drawdown": row["worst_max_drawdown"],
                    "positive_fold_ratio": row["positive_fold_ratio"],
                },
            }
        )
    for reason in readiness_report.get("reasons", []):
        queue.append(
            {
                "iteration": iteration,
                "candidate_id": "system",
                "strategy": "prelive-readiness",
                "action": "satisfy_operating_input_before_promotion",
                "reason": reason,
                "evidence": {},
            }
        )
    return queue
