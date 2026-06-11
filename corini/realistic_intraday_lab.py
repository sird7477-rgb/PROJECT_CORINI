from __future__ import annotations

import csv
import gzip
import json
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path

from corini.backtest import BacktestConfig, Trade
from corini.csv_data import load_csv_1m_bars
from corini.data import MinuteBar
from corini.realistic_artifacts import validate_artifact_manifest


PERIOD_DAYS = (30, 90, 180, 365)
ALLOWED_SIGNAL_TIMEFRAMES = (1, 5, 15, 30, 60)
PROFIT_FACTOR_CAP = 1000.0


@dataclass(frozen=True)
class PaperGateThresholds:
    """v1 paper-candidate promotion gate, per
    docs/specs/realistic-intraday-preprocessing-and-gates-spec.md."""

    min_net_pnl_365: float = 15.0
    min_return_on_seed_365: float = 0.15
    max_worst_drawdown: float = 0.15
    min_round_trips_365: int = 50
    min_walk_forward_positive_ratio: float = 0.60
    min_walk_forward_min_net_pnl: float = -3.0
    min_profit_factor: float = 1.20
    min_win_rate: float = 0.42
    max_single_trade_net_pnl_share: float = 0.35


DEFAULT_PAPER_GATE = PaperGateThresholds()


@dataclass(frozen=True)
class IntradayCandidate:
    candidate_id: str
    family: str
    hypothesis: str
    signal_timeframe_minutes: int
    params: dict[str, float | int | str]
    strategy_filter: dict[str, object] | None = None

    def __post_init__(self) -> None:
        if self.signal_timeframe_minutes not in ALLOWED_SIGNAL_TIMEFRAMES:
            raise ValueError("signal_timeframe_minutes must be 1, 5, 15, 30, or 60")


# Per-family strategy-specific filter layer. These only add restrictions on top
# of the common filters (they never relax them), so a candidate can declare the
# market regimes it is allowed to enter and the report can record
# strategy_filter_applied=true. Allowed regimes are a subset of the regimes the
# common gate already permits (bull/range); bear and high_volatility stay blocked.
_FAMILY_STRATEGY_FILTERS: dict[str, dict[str, object]] = {
    "breakout": {"allowed_market_regimes": ["bull", "range"]},
    "momentum": {"allowed_market_regimes": ["bull"]},
    "pullback": {"allowed_market_regimes": ["bull", "range"]},
    "mean_reversion": {"allowed_market_regimes": ["range"]},
    "volume_spike": {"allowed_market_regimes": ["bull", "range"]},
    "volume_spike_reversal": {"allowed_market_regimes": ["range"]},
}


def _strategy_filter_for_family(family: str) -> dict[str, object]:
    allowed = list(_FAMILY_STRATEGY_FILTERS.get(family, {}).get("allowed_market_regimes", ["bull", "range"]))
    return {
        "strategy_filter_applied": True,
        "allowed_market_regimes": allowed,
        "blocked_market_regimes": ["bear", "high_volatility", "low_liquidity", "missing"],
        "required_btc_trend_state": "ok",
        "max_btc_volatility_state": "ok",
        "min_market_breadth_state": "ok",
    }


@dataclass(frozen=True, slots=True)
class AggregatedBar:
    start_index: int
    end_index: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float


@dataclass(frozen=True, slots=True)
class FastMinuteBar:
    symbol: str
    timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float


@dataclass(frozen=True)
class EventBacktestResult:
    report: dict[str, object]
    signal_count: int
    skipped_signal_count: int


def default_realistic_intraday_candidates() -> list[IntradayCandidate]:
    candidates = _default_realistic_intraday_candidates_unfiltered()
    return [replace(candidate, strategy_filter=_strategy_filter_for_family(candidate.family)) for candidate in candidates]


def _default_realistic_intraday_candidates_unfiltered() -> list[IntradayCandidate]:
    return [
        IntradayCandidate("bo-5m-volume-follow", "breakout", "5m range breakout with quote-volume confirmation.", 5, {"lookback": 36, "volume_mult": 2.2, "take_profit": 0.011, "stop_loss": -0.007, "max_hold_minutes": 90, "order_notional": 25}),
        IntradayCandidate("bo-15m-volume-follow", "breakout", "15m range breakout with wider target and bounded hold.", 15, {"lookback": 32, "volume_mult": 1.9, "take_profit": 0.018, "stop_loss": -0.010, "max_hold_minutes": 180, "order_notional": 25}),
        IntradayCandidate("bo-30m-volume-follow", "breakout", "30m breakout used only as intraday signal, not swing timing.", 30, {"lookback": 24, "volume_mult": 1.7, "take_profit": 0.026, "stop_loss": -0.014, "max_hold_minutes": 300, "order_notional": 25}),
        IntradayCandidate("mom-15m-confirmed", "momentum", "15m continuation after closed-bar drift confirmation.", 15, {"lookback": 10, "entry_pct": 0.018, "take_profit": 0.016, "stop_loss": -0.010, "max_hold_minutes": 150, "order_notional": 25}),
        IntradayCandidate("mom-60m-tight", "momentum", "60m intraday continuation with tight invalidation.", 60, {"lookback": 8, "entry_pct": 0.030, "take_profit": 0.032, "stop_loss": -0.016, "max_hold_minutes": 480, "order_notional": 25}),
        IntradayCandidate("pullback-15m-trend", "pullback", "15m pullback after closed-bar trend remains positive.", 15, {"trend": 24, "pullback_pct": -0.008, "take_profit": 0.014, "stop_loss": -0.009, "max_hold_minutes": 180, "order_notional": 25}),
        IntradayCandidate("pullback-60m-trend", "pullback", "60m pullback under a positive intraday trend context.", 60, {"trend": 12, "pullback_pct": -0.020, "take_profit": 0.030, "stop_loss": -0.016, "max_hold_minutes": 600, "order_notional": 25}),
        IntradayCandidate("revert-5m-drop", "mean_reversion", "5m sharp-drop reversal with fast stop.", 5, {"lookback": 18, "entry_pct": -0.020, "take_profit": 0.009, "stop_loss": -0.010, "max_hold_minutes": 75, "order_notional": 25}),
        IntradayCandidate("revert-15m-capitulation", "mean_reversion", "15m capitulation bounce without 4h timing.", 15, {"lookback": 16, "entry_pct": -0.035, "take_profit": 0.016, "stop_loss": -0.015, "max_hold_minutes": 180, "order_notional": 25}),
        IntradayCandidate("volspike-1m-follow", "volume_spike", "1m quote-volume spike follow-through.", 1, {"lookback": 60, "volume_mult": 5.0, "min_return": 0.004, "take_profit": 0.006, "stop_loss": -0.006, "max_hold_minutes": 30, "order_notional": 25}),
        IntradayCandidate("volspike-1m-fade", "volume_spike_reversal", "1m exhaustion fade after weak high-volume close.", 1, {"lookback": 60, "volume_mult": 5.0, "max_return": -0.004, "take_profit": 0.006, "stop_loss": -0.007, "max_hold_minutes": 30, "order_notional": 25}),
        IntradayCandidate("volspike-5m-follow", "volume_spike", "5m high-turnover follow-through with bounded holding.", 5, {"lookback": 36, "volume_mult": 3.0, "min_return": 0.006, "take_profit": 0.010, "stop_loss": -0.008, "max_hold_minutes": 75, "order_notional": 25}),
    ]


def _range_only_filter() -> dict[str, object]:
    return {
        "strategy_filter_applied": True,
        "allowed_market_regimes": ["range"],
        "blocked_market_regimes": ["bull", "bear", "high_volatility", "low_liquidity", "missing"],
        "required_btc_trend_state": "ok",
        "max_btc_volatility_state": "ok",
        "min_market_breadth_state": "ok",
    }


def hypothesis_candidates_v2() -> list[IntradayCandidate]:
    """Data-driven v2 hypotheses from the v1 full-run trade-level analysis:
    v1 lost because reward<=risk+cost (needed ~58% wins, got ~33%) and entries had
    no directional edge. The only relative edge was contrarian / range / buy-weakness
    / longer holds. v2 therefore uses asymmetric reward:risk (take >= ~2.5x stop),
    contrarian entries, range-regime-only, 15-60m triggers, and longer max-hold."""
    rng = _range_only_filter()
    return [
        # Mean-reversion: buy deep drops, let the bounce run, wide asymmetric R/R.
        IntradayCandidate("revert-15m-deep-v2", "mean_reversion", "15m deep-drop reversion, take >> stop.", 15, {"lookback": 16, "entry_pct": -0.035, "take_profit": 0.030, "stop_loss": -0.012, "max_hold_minutes": 360, "order_notional": 25}, strategy_filter=rng),
        IntradayCandidate("revert-30m-deep-v2", "mean_reversion", "30m deeper-drop reversion with wider target.", 30, {"lookback": 12, "entry_pct": -0.045, "take_profit": 0.040, "stop_loss": -0.015, "max_hold_minutes": 600, "order_notional": 25}, strategy_filter=rng),
        IntradayCandidate("revert-60m-capitulation-v2", "mean_reversion", "60m capitulation reversion, long hold.", 60, {"lookback": 8, "entry_pct": -0.060, "take_profit": 0.050, "stop_loss": -0.020, "max_hold_minutes": 720, "order_notional": 25}),
        # Exhaustion fade (volume_spike_reversal won relatively in v1): fade weak high-volume drops.
        IntradayCandidate("fade-5m-drop-v2", "volume_spike_reversal", "5m high-volume drop fade, asymmetric R/R.", 5, {"lookback": 36, "volume_mult": 4.0, "max_return": -0.012, "take_profit": 0.018, "stop_loss": -0.009, "max_hold_minutes": 120, "order_notional": 25}, strategy_filter=rng),
        IntradayCandidate("fade-15m-exhaustion-v2", "volume_spike_reversal", "15m exhaustion fade, wide target.", 15, {"lookback": 24, "volume_mult": 3.0, "max_return": -0.010, "take_profit": 0.025, "stop_loss": -0.012, "max_hold_minutes": 240, "order_notional": 25}, strategy_filter=rng),
        # New mechanic worth examining: buy near the rolling low inside a range.
        IntradayCandidate("range-fade-30m-v2", "range_fade", "30m buy near rolling low in range regime.", 30, {"lookback": 24, "low_pct": 0.010, "take_profit": 0.030, "stop_loss": -0.015, "max_hold_minutes": 480, "order_notional": 25}, strategy_filter=rng),
        IntradayCandidate("range-fade-60m-v2", "range_fade", "60m buy near rolling low, long hold.", 60, {"lookback": 18, "low_pct": 0.015, "take_profit": 0.045, "stop_loss": -0.018, "max_hold_minutes": 720, "order_notional": 25}, strategy_filter=rng),
        # Control: pullback (least-bad trend family in v1) but with R/R fixed, to test
        # whether asymmetric reward alone rescues a trend-following entry.
        IntradayCandidate("pullback-60m-wideRR-v2", "pullback", "60m pullback with take>>stop (R/R fix test).", 60, {"trend": 12, "pullback_pct": -0.020, "take_profit": 0.045, "stop_loss": -0.015, "max_hold_minutes": 720, "order_notional": 25}),
    ]


def resolve_candidate_set(name: str) -> list[IntradayCandidate]:
    name = (name or "v1").strip().lower()
    if name == "v1":
        return default_realistic_intraday_candidates()
    if name == "v2":
        return hypothesis_candidates_v2()
    if name == "all":
        return [*default_realistic_intraday_candidates(), *hypothesis_candidates_v2()]
    raise ValueError(f"unknown candidate set: {name}")


def run_realistic_intraday_lab_from_catalog(
    catalog: dict[str, object],
    *,
    config: BacktestConfig,
    target_paper: int = 3,
    target_research: int = 10,
    max_symbols: int | None = None,
    symbol_offset: int = 0,
    folds: int = 4,
    dry_run_bars: int = 1440,
    gate: PaperGateThresholds = DEFAULT_PAPER_GATE,
    candidate_ids: set[str] | None = None,
) -> dict[str, object]:
    candidates = [
        candidate
        for candidate in default_realistic_intraday_candidates()
        if candidate_ids is None or candidate.candidate_id in candidate_ids
    ]
    _assert_intraday_candidates(candidates)
    rows = _catalog_rows(catalog, max_symbols=max_symbols, symbol_offset=symbol_offset)
    matrix: list[dict[str, object]] = []
    review_queue: list[dict[str, object]] = []
    for symbol_row in rows:
        symbol = str(symbol_row["symbol"])
        csv_path = Path(str(symbol_row["market_data_csv"]))
        bars = _load_fast_catalog_bars(csv_path, symbol=symbol)
        grouped = {timeframe: aggregate_1m_bars(bars, timeframe) for timeframe in sorted({candidate.signal_timeframe_minutes for candidate in candidates})}
        for candidate in candidates:
            signal_exec_indices = _signal_execution_indices(candidate, grouped[candidate.signal_timeframe_minutes], len(bars))
            row = _evaluate_candidate_symbol(
                candidate,
                symbol=symbol,
                bars=bars,
                signal_exec_indices=signal_exec_indices,
                config=config,
                folds=folds,
                dry_run_bars=dry_run_bars,
                history_limited=bool(symbol_row.get("history_limited", False)),
                available_bar_count=int(symbol_row.get("bar_count", len(bars))),
                gate=gate,
                # Legacy catalog-direct path is research-only: common/market-state
                # gating and strategy filters are not applied, so no paper claim.
                strategy_filter_applied=False,
            )
            matrix.append(row)
            if not bool(row["passes_paper_gate"]):
                review_queue.append(_review_row(row))
    ranked = sorted(matrix, key=lambda row: float(row["score"]), reverse=True)
    paper = [row for row in ranked if bool(row["passes_paper_gate"])][:target_paper]
    rejected = [row for row in ranked if not bool(row["passes_paper_gate"])]
    research = rejected[:target_research]
    return {
        "mode": "analysis_only",
        "warning": "legacy catalog-direct realistic intraday lab is research-only; paper evidence requires validated realistic-intraday-v1 artifacts",
        "input_path": "catalog_direct_legacy_research_only",
        "run_classification": "research_only",
        "decision": "promote_to_parallel_paper_dry_run" if len(paper) >= target_paper else "fallback_to_strategy_review",
        "backtest_standard": "1m source, closed-bar signal, next-1m open execution, conservative fee/slippage, stop/take checked on 1m path, no 4h signal candidates",
        "target_paper": target_paper,
        "target_research": target_research,
        "symbol_offset": symbol_offset,
        "symbol_count": len(rows),
        "candidate_count": len(candidates),
        "matrix_count": len(ranked),
        "start_equity": config.start_equity,
        "fee_bps": config.fee_bps,
        "slippage_bps": config.slippage_bps,
        "period_days": list(PERIOD_DAYS),
        "allowed_signal_timeframes": list(ALLOWED_SIGNAL_TIMEFRAMES),
        "paper_candidates": paper,
        "research_candidates": research,
        "rejected_candidates": rejected,
        "strategy_review_queue": sorted(review_queue, key=lambda row: float(row["score"]), reverse=True)[: max(target_research, 20)],
        "replay_logs": [],
        "matrix": ranked,
    }


def run_realistic_intraday_lab_from_artifacts(
    manifest_path: Path,
    *,
    config: BacktestConfig,
    target_paper: int = 3,
    target_research: int = 10,
    max_symbols: int | None = None,
    symbol_offset: int = 0,
    folds: int = 4,
    dry_run_bars: int = 1440,
    gate: PaperGateThresholds = DEFAULT_PAPER_GATE,
    candidate_ids: set[str] | None = None,
    candidate_set: list[IntradayCandidate] | None = None,
) -> dict[str, object]:
    validation = validate_artifact_manifest(manifest_path)
    if not validation.ready:
        return _artifact_fail_closed_report(
            manifest_path,
            validation=validation.as_dict(),
            config=config,
            target_paper=target_paper,
            target_research=target_research,
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    root = manifest_path.parent
    base_candidates = candidate_set if candidate_set is not None else default_realistic_intraday_candidates()
    candidates = [
        candidate
        for candidate in base_candidates
        if candidate_ids is None or candidate.candidate_id in candidate_ids
    ]
    _assert_intraday_candidates(candidates)
    feature_files = _artifact_feature_files(root, manifest)
    selected_files = feature_files[symbol_offset:]
    if max_symbols is not None:
        selected_files = selected_files[:max_symbols]
    history_limited = _artifact_history_limited_by_symbol(root / "quality" / "data-quality-summary.csv")
    # Single lean pass over BTC/market state: builds both the common-allowed
    # timestamp set and the per-timestamp regime map without materializing full
    # CSV row dicts, keeping per-chunk memory low on the RAM-constrained host.
    state_allowed_timestamps, regime_by_timestamp = _artifact_state_and_regime(root)
    matrix: list[dict[str, object]] = []
    review_queue: list[dict[str, object]] = []
    for symbol, feature_path in selected_files:
        bars, common_allowed_indices = _load_fast_feature_bars(feature_path, symbol=symbol)
        grouped = {timeframe: aggregate_1m_bars(bars, timeframe) for timeframe in sorted({candidate.signal_timeframe_minutes for candidate in candidates})}
        common_and_state_allowed = {index for index in common_allowed_indices if bars[index].timestamp in state_allowed_timestamps}
        for candidate in candidates:
            signal_exec_indices = _signal_execution_indices(candidate, grouped[candidate.signal_timeframe_minutes], len(bars))
            strategy_allowed = _strategy_filter_allowed_indices(candidate, common_and_state_allowed, bars, regime_by_timestamp)
            gated_indices = signal_exec_indices.intersection(strategy_allowed)
            row = _evaluate_candidate_symbol(
                candidate,
                symbol=symbol,
                bars=bars,
                signal_exec_indices=gated_indices,
                config=config,
                folds=folds,
                dry_run_bars=dry_run_bars,
                history_limited=history_limited.get(symbol, False),
                available_bar_count=len(bars),
                gate=gate,
                strategy_filter_applied=candidate.strategy_filter is not None,
            )
            row["artifact_feature_path"] = str(feature_path)
            row["common_filter_gated_signal_count"] = len(signal_exec_indices) - len(signal_exec_indices.intersection(common_and_state_allowed))
            row["strategy_filter_gated_signal_count"] = len(signal_exec_indices.intersection(common_and_state_allowed)) - len(gated_indices)
            row["state_allowed_timestamp_count"] = len(state_allowed_timestamps)
            matrix.append(row)
            if not bool(row["passes_paper_gate"]):
                review_queue.append(_review_row(row))
    ranked = sorted(matrix, key=lambda row: float(row["score"]), reverse=True)
    paper = [row for row in ranked if bool(row["passes_paper_gate"])][:target_paper]
    rejected = [row for row in ranked if not bool(row["passes_paper_gate"])]
    research = rejected[:target_research]
    replay_logs = _build_artifact_replay_logs(
        root,
        rows=[*paper, *research],
        candidates=candidates,
        config=config,
        state_allowed_timestamps=state_allowed_timestamps,
        regime_by_timestamp=regime_by_timestamp,
    )
    return {
        "mode": "analysis_only",
        "warning": "validated artifact realistic intraday lab only; paper candidate evidence is not live readiness or order execution",
        "input_path": "validated_realistic_intraday_v1_artifact",
        "run_classification": validation.run_classification,
        "artifact_manifest_path": str(manifest_path),
        "artifact_validation": validation.as_dict(),
        "artifact_run_id": manifest.get("run_id", ""),
        "decision": "promote_to_parallel_paper_dry_run" if len(paper) >= target_paper else "fallback_to_strategy_review",
        "backtest_standard": "validated feature artifact, 1m source, common filter gated closed-bar signal, next-1m open execution, conservative fee/slippage, stop/take checked on 1m path, no 4h signal candidates",
        "target_paper": target_paper,
        "target_research": target_research,
        "symbol_offset": symbol_offset,
        "symbol_count": len(selected_files),
        "candidate_count": len(candidates),
        "matrix_count": len(ranked),
        "start_equity": config.start_equity,
        "fee_bps": config.fee_bps,
        "slippage_bps": config.slippage_bps,
        "period_days": list(PERIOD_DAYS),
        "allowed_signal_timeframes": list(ALLOWED_SIGNAL_TIMEFRAMES),
        "paper_candidates": paper,
        "research_candidates": research,
        "rejected_candidates": rejected,
        "strategy_review_queue": sorted(review_queue, key=lambda row: float(row["score"]), reverse=True)[: max(target_research, 20)],
        "replay_logs": replay_logs,
        "matrix": ranked,
    }


def combine_realistic_intraday_reports(
    reports: list[dict[str, object]],
    *,
    target_paper: int = 3,
    target_research: int = 10,
) -> dict[str, object]:
    # Deterministic combine: dedup by (candidate_id) which already encodes
    # base::symbol, reject duplicate candidate/symbol rows, and sort by score
    # desc then candidate_id so chunk ordering cannot change the result.
    matrix: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    duplicate_count = 0
    for report in reports:
        for row in report.get("matrix", []):
            if not isinstance(row, dict):
                continue
            candidate_id = str(row.get("candidate_id", ""))
            if candidate_id in seen_ids:
                duplicate_count += 1
                continue
            seen_ids.add(candidate_id)
            matrix.append(row)
    ranked = sorted(matrix, key=lambda row: (-float(row["score"]), str(row.get("candidate_id", ""))))
    paper = [row for row in ranked if bool(row["passes_paper_gate"])][:target_paper]
    rejected = [row for row in ranked if not bool(row["passes_paper_gate"])]
    research = rejected[:target_research]
    # Carry replay logs for the final paper+research candidates so the combined
    # graphical report can draw their equity curves.
    selected_ids = {str(row.get("candidate_id", "")) for row in (*paper, *research)}
    replay_logs: list[dict[str, object]] = []
    for report in reports:
        for event in report.get("replay_logs", []):
            if isinstance(event, dict) and str(event.get("candidate_id", "")) in selected_ids:
                replay_logs.append(event)
    failed_chunks = [report for report in reports if str(report.get("decision", "")) == "" or report.get("matrix") is None]
    return {
        "mode": "analysis_only",
        "warning": "combined realistic intraday event-driven lab only; not live readiness or order execution",
        "decision": "promote_to_parallel_paper_dry_run" if len(paper) >= target_paper else "fallback_to_strategy_review",
        "backtest_standard": "1m source, closed-bar signal, next-1m open execution, conservative fee/slippage, stop/take checked on 1m path, no 4h signal candidates",
        "target_paper": target_paper,
        "target_research": target_research,
        "chunk_count": len(reports),
        "duplicate_candidate_row_count": duplicate_count,
        "failed_chunk_count": len(failed_chunks),
        "symbol_count": sum(int(report.get("symbol_count", 0)) for report in reports),
        "candidate_count": max((int(report.get("candidate_count", 0)) for report in reports), default=0),
        "matrix_count": len(ranked),
        "start_equity": reports[0].get("start_equity", 0) if reports else 0,
        "fee_bps": reports[0].get("fee_bps", 0) if reports else 0,
        "slippage_bps": reports[0].get("slippage_bps", 0) if reports else 0,
        "period_days": list(PERIOD_DAYS),
        "allowed_signal_timeframes": list(ALLOWED_SIGNAL_TIMEFRAMES),
        "paper_candidates": paper,
        "research_candidates": research,
        "rejected_candidates": rejected,
        "strategy_review_queue": [_review_row(row) for row in rejected[: max(target_research, 20)]],
        "replay_logs": replay_logs,
        "matrix": ranked,
    }


def write_realistic_intraday_lab_reports(report: dict[str, object], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "realistic-intraday-lab-report.json"
    matrix_path = output_dir / "realistic-intraday-candidate-matrix.csv"
    paper_path = output_dir / "paper-candidates.csv"
    research_path = output_dir / "research-candidates.csv"
    rejected_path = output_dir / "rejected-candidates.csv"
    review_path = output_dir / "strategy-review-queue.csv"
    replay_path = output_dir / "candidate-replay-log.csv"
    summary_path = output_dir / "realistic-intraday-summary.txt"
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    _write_csv(matrix_path, list(report["matrix"]))
    _write_csv(paper_path, list(report["paper_candidates"]))
    _write_csv(research_path, list(report["research_candidates"]))
    _write_csv(rejected_path, list(report["rejected_candidates"]))
    _write_csv(review_path, list(report["strategy_review_queue"]))
    _write_csv(replay_path, list(report.get("replay_logs", [])))
    summary_path.write_text(
        "\n".join(
            [
                f"mode: {report['mode']}",
                f"decision: {report['decision']}",
                f"backtest_standard: {report['backtest_standard']}",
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
        "replay_log_csv": replay_path,
        "summary": summary_path,
    }


def aggregate_1m_bars(bars: list[MinuteBar], timeframe_minutes: int) -> list[AggregatedBar]:
    if timeframe_minutes not in ALLOWED_SIGNAL_TIMEFRAMES:
        raise ValueError("timeframe_minutes must be an allowed intraday signal timeframe")
    groups: list[AggregatedBar] = []
    last_start = len(bars) - timeframe_minutes + 1
    for start in range(0, last_start, timeframe_minutes):
        first = bars[start]
        high = first.high
        low = first.low
        volume = 0.0
        quote_volume = 0.0
        end = start + timeframe_minutes - 1
        for index in range(start, end + 1):
            bar = bars[index]
            if bar.high > high:
                high = bar.high
            if bar.low < low:
                low = bar.low
            volume += bar.volume
            quote_volume += bar.quote_volume
        last = bars[end]
        groups.append(
            AggregatedBar(
                start_index=start,
                end_index=end,
                open=first.open,
                high=high,
                low=low,
                close=last.close,
                volume=volume,
                quote_volume=quote_volume,
            )
        )
    return groups


def run_event_driven_intraday_candidate(
    candidate: IntradayCandidate,
    bars: list[MinuteBar],
    *,
    config: BacktestConfig,
) -> EventBacktestResult:
    _assert_intraday_candidates([candidate])
    if not bars:
        raise ValueError("bars must not be empty")
    signal_bars = aggregate_1m_bars(bars, candidate.signal_timeframe_minutes)
    signal_exec_indices = _signal_execution_indices(candidate, signal_bars, len(bars))
    return _simulate_candidate(candidate, bars, signal_exec_indices, config=config, include_trades=True)


def _evaluate_candidate_symbol(
    candidate: IntradayCandidate,
    *,
    symbol: str,
    bars: list[MinuteBar],
    signal_exec_indices: set[int],
    config: BacktestConfig,
    folds: int,
    dry_run_bars: int,
    history_limited: bool,
    available_bar_count: int,
    gate: PaperGateThresholds = DEFAULT_PAPER_GATE,
    strategy_filter_applied: bool = False,
) -> dict[str, object]:
    period_reports: dict[int, dict[str, object] | None] = {}
    signal_counts: dict[int, int] = {}
    skipped_signal_counts: dict[int, int] = {}
    reasons: list[str] = []
    for days in PERIOD_DAYS:
        needed = days * 1440
        if len(bars) < needed:
            period_reports[days] = None
            signal_counts[days] = 0
            skipped_signal_counts[days] = 0
            reasons.append(f"insufficient_{days}d_history")
            continue
        sliced = bars[-needed:]
        start_index = len(bars) - needed
        result = _simulate_candidate(
            candidate,
            sliced,
            _slice_signal_indices(signal_exec_indices, start_index=start_index, end_index=len(bars)),
            config=config,
            include_trades=False,
        )
        period_reports[days] = result.report
        signal_counts[days] = result.signal_count
        skipped_signal_counts[days] = result.skipped_signal_count

    fold_reports: list[dict[str, object]] = []
    try:
        for fold_bars in _folds(bars, folds=folds):
            start_index = _fold_start_index(bars, fold_bars)
            fold_reports.append(
                _simulate_candidate(
                    candidate,
                    fold_bars,
                    _slice_signal_indices(signal_exec_indices, start_index=start_index, end_index=start_index + len(fold_bars)),
                    config=config,
                    include_trades=False,
                ).report
            )
    except ValueError:
        reasons.append("insufficient_walk_forward_history")

    dry_slice = bars[-min(dry_run_bars, len(bars)) :]
    dry_start = len(bars) - len(dry_slice)
    dry_result = (
        _simulate_candidate(
            candidate,
            dry_slice,
            _slice_signal_indices(signal_exec_indices, start_index=dry_start, end_index=len(bars)),
            config=config,
            include_trades=False,
        )
        if dry_slice
        else None
    )
    dry_report = dry_result.report if dry_result else None
    report_365 = period_reports[365]
    positive_short_periods = sum(1 for days in (30, 90, 180) if period_reports[days] and float(period_reports[days]["net_pnl"]) > 0)
    period_drawdowns = [float(report["max_drawdown"]) for report in period_reports.values() if report]
    fold_positive_ratio = sum(1 for report in fold_reports if float(report["net_pnl"]) > 0) / len(fold_reports) if fold_reports else 0.0
    fold_min_net = min((float(report["net_pnl"]) for report in fold_reports), default=0.0)
    worst_drawdown = max(period_drawdowns + [float(report["max_drawdown"]) for report in fold_reports], default=1.0)
    net_365 = float(report_365["net_pnl"]) if report_365 else 0.0
    trade_count_365 = int(report_365["trade_count"]) if report_365 else 0
    round_trip_count_365 = int(report_365["round_trip_count"]) if report_365 else 0
    win_rate_365 = float(report_365["win_rate"]) if report_365 else 0.0
    profit_factor_365 = float(report_365["profit_factor"]) if report_365 else 0.0
    single_trade_share_365 = float(report_365["single_trade_net_pnl_share"]) if report_365 else 1.0
    return_on_seed_365 = (net_365 / config.start_equity) if config.start_equity else 0.0

    # Full v1 paper-candidate promotion gate.
    if report_365 is None or net_365 < gate.min_net_pnl_365:
        reasons.append("365d_net_pnl_below_minimum")
    if return_on_seed_365 < gate.min_return_on_seed_365:
        reasons.append("365d_return_on_seed_below_minimum")
    if positive_short_periods < 3:
        reasons.append("short_period_net_pnl_not_all_positive")
    if worst_drawdown > gate.max_worst_drawdown:
        reasons.append("max_drawdown_above_limit")
    if round_trip_count_365 < gate.min_round_trips_365:
        reasons.append("365d_round_trip_count_below_minimum")
    if fold_positive_ratio < gate.min_walk_forward_positive_ratio:
        reasons.append("walk_forward_positive_ratio_below_minimum")
    if fold_min_net < gate.min_walk_forward_min_net_pnl:
        reasons.append("walk_forward_min_net_pnl_below_minimum")
    if profit_factor_365 < gate.min_profit_factor:
        reasons.append("profit_factor_below_minimum")
    if win_rate_365 < gate.min_win_rate:
        reasons.append("win_rate_below_minimum")
    if single_trade_share_365 > gate.max_single_trade_net_pnl_share:
        reasons.append("single_trade_net_pnl_share_above_maximum")
    if dry_report is None or float(dry_report["net_pnl"]) < 0 or int(dry_report["trade_count"]) < 1:
        reasons.append("dry_run_not_positive_or_no_trade")
    if history_limited:
        reasons.append("history_limited_symbol")
    if not strategy_filter_applied:
        reasons.append("missing_strategy_filter")

    return {
        "candidate_id": f"{candidate.candidate_id}::{symbol}",
        "base_candidate_id": candidate.candidate_id,
        "family": candidate.family,
        "hypothesis": candidate.hypothesis,
        "symbol": symbol,
        "signal_timeframe_minutes": candidate.signal_timeframe_minutes,
        "execution_timeframe_minutes": 1,
        "execution_model": "next_1m_open_with_fee_slippage",
        "strategy_filter_applied": strategy_filter_applied,
        "history_limited": history_limited,
        "available_1m_bar_count": available_bar_count,
        "net_pnl_30d": _metric(period_reports[30], "net_pnl"),
        "net_pnl_90d": _metric(period_reports[90], "net_pnl"),
        "net_pnl_180d": _metric(period_reports[180], "net_pnl"),
        "net_pnl_365d": _metric(period_reports[365], "net_pnl"),
        "return_on_seed_365d": round(return_on_seed_365, 8),
        "end_equity_365d": _metric(period_reports[365], "end_equity"),
        "trade_count_365d": trade_count_365,
        "round_trip_count_365d": round_trip_count_365,
        "win_rate_365d": round(win_rate_365, 8),
        "profit_factor_365d": round(profit_factor_365, 8),
        "single_trade_net_pnl_share_365d": round(single_trade_share_365, 8),
        "signal_count_365d": signal_counts[365],
        "skipped_signal_count_365d": skipped_signal_counts[365],
        "positive_short_period_count": positive_short_periods,
        "walk_forward_positive_ratio": round(fold_positive_ratio, 6),
        "walk_forward_min_net_pnl": round(fold_min_net, 8),
        "dry_run_net_pnl": _metric(dry_report, "net_pnl"),
        "dry_run_trade_count": int(_metric(dry_report, "trade_count")),
        "worst_max_drawdown": round(worst_drawdown, 8),
        "score": round(_score(period_reports, fold_positive_ratio, worst_drawdown, dry_report), 8),
        "passes_paper_gate": not reasons,
        "rejection_reasons": ";".join(dict.fromkeys(reasons)),
    }


def _simulate_candidate(
    candidate: IntradayCandidate,
    bars: list[MinuteBar],
    signal_exec_indices: set[int],
    *,
    config: BacktestConfig,
    include_trades: bool = True,
) -> EventBacktestResult:
    fee_rate = config.fee_bps / 10_000
    slippage_rate = config.slippage_bps / 10_000
    cash = config.start_equity
    fees_paid = 0.0
    gross_pnl = 0.0
    peak_equity = config.start_equity
    max_drawdown = 0.0
    trades: list[Trade] = []
    equity_events: list[dict[str, object]] = []
    round_trip_pnls: list[float] = []
    round_trips: list[dict[str, object]] = []
    trade_count = 0
    skipped_signals = 0
    params = candidate.params
    max_hold_minutes = int(params.get("max_hold_minutes", 60))
    take_profit = float(params.get("take_profit", 0.02))
    stop_loss = float(params.get("stop_loss", -0.01))
    # Optional trailing stop: when set (>0), exit when price falls trailing_pct
    # from the highest high since entry. take_profit can be disabled by setting it
    # large (>= 1.0) so winners run under the trail. Backward compatible: absent
    # trailing_stop_pct reproduces the fixed stop/take behaviour exactly.
    trailing_raw = params.get("trailing_stop_pct")
    trailing_pct = float(trailing_raw) if trailing_raw not in (None, "", 0, 0.0) else None
    take_enabled = take_profit < 1.0
    # Optional stagnation exit ("dead money" safety): if over the last
    # stagnation_window minutes the high-low range stays within
    # stagnation_range_pct of entry (no progress), close the trade to free
    # capital. This is distinct from the max_hold backstop (a dumb timer).
    stag_window = int(params.get("stagnation_window", 0) or 0)
    stag_range = float(params.get("stagnation_range_pct", 0) or 0)
    stag_enabled = stag_window > 0 and stag_range > 0
    signal_indices = sorted(index for index in signal_exec_indices if 0 <= index < len(bars))
    signal_pointer = 0

    while signal_pointer < len(signal_indices):
        entry_index = signal_indices[signal_pointer]
        signal_pointer += 1
        order_notional = min(cash, float(params.get("order_notional", 25.0)))
        if order_notional <= 0:
            continue

        entry_bar = bars[entry_index]
        entry_price = entry_bar.open * (1 + slippage_rate)
        quantity = order_notional / (entry_price * (1 + fee_rate))
        entry_notional = quantity * entry_price
        entry_fee = entry_notional * fee_rate
        cash -= entry_notional + entry_fee
        fees_paid += entry_fee
        trade_count += 1
        if include_trades:
            trades.append(_trade("buy", entry_bar, entry_price, quantity, entry_fee))
            equity_events.append(
                _equity_event(
                    event="trade",
                    side="buy",
                    bar=entry_bar,
                    equity=cash + quantity * entry_bar.close,
                    cash=cash,
                    quantity=quantity,
                    mark_price=entry_bar.close,
                    trade_count=trade_count,
                    start_equity=config.start_equity,
                )
            )

        stop_price = entry_price * (1 + stop_loss)
        take_price = entry_price * (1 + take_profit)
        last_hold_index = min(len(bars) - 1, entry_index + max_hold_minutes)
        exit_index = last_hold_index
        exit_price = bars[last_hold_index].open * (1 - slippage_rate) if last_hold_index < len(bars) - 1 else bars[last_hold_index].close * (1 - slippage_rate)
        exit_reason = "max_hold"
        price_peak = entry_price
        stag_hi: deque[float] = deque(maxlen=stag_window) if stag_enabled else deque()
        stag_lo: deque[float] = deque(maxlen=stag_window) if stag_enabled else deque()

        for index in range(entry_index, last_hold_index + 1):
            bar = bars[index]
            equity = cash + quantity * bar.close
            peak_equity = max(peak_equity, equity)
            if peak_equity > 0:
                max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)
            # Conservative same-bar priority: hard stop, then trailing, then take.
            # Trailing uses the peak through the prior bar (no intrabar lookahead).
            if bar.low <= stop_price:
                exit_index = index
                exit_price = stop_price * (1 - slippage_rate)
                exit_reason = "stop"
                break
            if trailing_pct is not None and index > entry_index:
                trail_price = price_peak * (1 - trailing_pct)
                if bar.low <= trail_price:
                    exit_index = index
                    exit_price = trail_price * (1 - slippage_rate)
                    exit_reason = "trailing"
                    break
            if take_enabled and bar.high >= take_price:
                exit_index = index
                exit_price = take_price * (1 - slippage_rate)
                exit_reason = "take"
                break
            if stag_enabled:
                stag_hi.append(bar.high)
                stag_lo.append(bar.low)
                if len(stag_hi) == stag_window and (max(stag_hi) - min(stag_lo)) <= entry_price * stag_range:
                    exit_index = index
                    exit_price = bar.close * (1 - slippage_rate)
                    exit_reason = "stagnation"
                    break
            if bar.high > price_peak:
                price_peak = bar.high

        while signal_pointer < len(signal_indices) and signal_indices[signal_pointer] <= exit_index:
            skipped_signals += 1
            signal_pointer += 1

        exit_bar = bars[exit_index]
        exit_notional = quantity * exit_price
        exit_fee = exit_notional * fee_rate
        cash += exit_notional - exit_fee
        gross_pnl += exit_notional - entry_notional
        fees_paid += exit_fee
        # Completed round-trip net PnL after fees on both legs. Promotion-gate
        # metrics (win rate, profit factor, single-trade share) use these.
        round_trip_net = (exit_notional - exit_fee) - (entry_notional + entry_fee)
        round_trip_pnls.append(round_trip_net)
        if include_trades:
            round_trips.append(
                {
                    "entry_index": entry_index,
                    "exit_index": exit_index,
                    "hold_minutes": exit_index - entry_index,
                    "exit_reason": exit_reason,
                    "net": round(round_trip_net, 8),
                }
            )
        trade_count += 1
        if include_trades:
            trades.append(_trade("sell", exit_bar, exit_price, quantity, exit_fee))
            equity_events.append(
                _equity_event(
                    event="trade",
                    side="sell",
                    bar=exit_bar,
                    equity=cash,
                    cash=cash,
                    quantity=0.0,
                    mark_price=exit_price,
                    trade_count=trade_count,
                    start_equity=config.start_equity,
                )
            )

    round_trip_count = len(round_trip_pnls)
    wins = [pnl for pnl in round_trip_pnls if pnl > 0]
    gross_profit = sum(wins)
    gross_loss = sum(pnl for pnl in round_trip_pnls if pnl < 0)
    total_round_trip_net = sum(round_trip_pnls)
    win_rate = (len(wins) / round_trip_count) if round_trip_count else 0.0
    if gross_loss < 0:
        profit_factor = min(gross_profit / abs(gross_loss), PROFIT_FACTOR_CAP)
    elif gross_profit > 0:
        # No losing round trips: cap instead of infinity so JSON/CSV stay clean.
        profit_factor = PROFIT_FACTOR_CAP
    else:
        profit_factor = 0.0
    if abs(total_round_trip_net) > 0:
        single_trade_net_pnl_share = max((abs(pnl) for pnl in round_trip_pnls), default=0.0) / abs(total_round_trip_net)
    else:
        # Spec: when total net is zero the single-trade-share gate fails.
        single_trade_net_pnl_share = 1.0
    return EventBacktestResult(
        report={
            "strategy": candidate.family,
            "candidate_id": candidate.candidate_id,
            "signal_timeframe_minutes": candidate.signal_timeframe_minutes,
            "execution_timeframe_minutes": 1,
            "trade_count": trade_count,
            "round_trip_count": round_trip_count,
            "win_rate": round(win_rate, 8),
            "gross_profit": round(gross_profit, 8),
            "gross_loss": round(gross_loss, 8),
            "single_trade_net_pnl_share": round(single_trade_net_pnl_share, 8),
            "profit_factor": round(profit_factor, 8),
            "gross_pnl": round(gross_pnl, 8),
            "net_pnl": round(cash - config.start_equity, 8),
            "max_drawdown": round(max_drawdown, 8),
            "start_equity": round(config.start_equity, 8),
            "end_equity": round(cash, 8),
            "fee_bps": config.fee_bps,
            "slippage_bps": config.slippage_bps,
            "fees_paid": round(fees_paid, 8),
            "trades": [trade.__dict__ for trade in trades] if include_trades else [],
            "equity_events": equity_events if include_trades else [],
            "round_trips": round_trips,
        },
        signal_count=len(signal_exec_indices),
        skipped_signal_count=skipped_signals,
    )


def _signal_execution_indices(candidate: IntradayCandidate, signal_bars: list[AggregatedBar], total_minute_bars: int) -> set[int]:
    if candidate.family in {"breakout", "volume_spike", "volume_spike_reversal"}:
        return _rolling_signal_execution_indices(candidate, signal_bars, total_minute_bars)
    indices: set[int] = set()
    for index in range(len(signal_bars)):
        if _entry_signal(candidate, signal_bars, index):
            exec_index = signal_bars[index].end_index + 1
            if exec_index < total_minute_bars:
                indices.add(exec_index)
    return indices


def _rolling_signal_execution_indices(candidate: IntradayCandidate, signal_bars: list[AggregatedBar], total_minute_bars: int) -> set[int]:
    p = candidate.params
    indices: set[int] = set()
    if candidate.family == "breakout":
        lookback = int(p["lookback"])
        volume_mult = float(p["volume_mult"])
        quote_sum = 0.0
        high_deque: deque[int] = deque()
        for index, bar in enumerate(signal_bars):
            if index >= lookback:
                high = signal_bars[high_deque[0]].high if high_deque else 0.0
                avg_volume = quote_sum / lookback
                if bar.close > high and avg_volume > 0 and bar.quote_volume >= avg_volume * volume_mult:
                    exec_index = bar.end_index + 1
                    if exec_index < total_minute_bars:
                        indices.add(exec_index)
                old_index = index - lookback
                quote_sum -= signal_bars[old_index].quote_volume
                if high_deque and high_deque[0] == old_index:
                    high_deque.popleft()
            quote_sum += bar.quote_volume
            while high_deque and signal_bars[high_deque[-1]].high <= bar.high:
                high_deque.pop()
            high_deque.append(index)
        return indices

    lookback = int(p.get("lookback", 24))
    volume_mult = float(p["volume_mult"])
    quote_sum = 0.0
    for index, bar in enumerate(signal_bars):
        if index >= lookback:
            avg_volume = quote_sum / lookback
            prev = signal_bars[index - 1].close
            bar_return = bar.close / prev - 1 if prev else 0.0
            if candidate.family == "volume_spike":
                passed = avg_volume > 0 and bar.quote_volume >= avg_volume * volume_mult and bar_return >= float(p["min_return"])
            else:
                passed = avg_volume > 0 and bar.quote_volume >= avg_volume * volume_mult and bar_return <= float(p["max_return"])
            if passed:
                exec_index = bar.end_index + 1
                if exec_index < total_minute_bars:
                    indices.add(exec_index)
            quote_sum -= signal_bars[index - lookback].quote_volume
        quote_sum += bar.quote_volume
    return indices


def _entry_signal(candidate: IntradayCandidate, bars: list[AggregatedBar], index: int) -> bool:
    if index < 2:
        return False
    p = candidate.params
    close = bars[index].close
    prev = bars[index - 1].close
    if candidate.family == "momentum":
        lookback = int(p["lookback"])
        return index >= lookback and close / bars[index - lookback].close - 1 >= float(p["entry_pct"])
    if candidate.family == "pullback":
        trend = int(p["trend"])
        if index < trend:
            return False
        trend_return = prev / bars[index - trend].close - 1
        pullback = close / prev - 1
        return trend_return > 0 and pullback <= float(p["pullback_pct"])
    if candidate.family == "mean_reversion":
        lookback = int(p["lookback"])
        return index >= lookback and close / bars[index - lookback].close - 1 <= float(p["entry_pct"])
    if candidate.family == "range_fade":
        lookback = int(p["lookback"])
        if index < lookback:
            return False
        prior = bars[index - lookback : index]
        low = min(bar.low for bar in prior)
        # Buy when the close sits within low_pct above the rolling low (near the
        # bottom of the recent range) — a contrarian range entry.
        return low > 0 and close <= low * (1 + float(p["low_pct"]))
    if candidate.family == "breakout":
        lookback = int(p["lookback"])
        if index < lookback:
            return False
        prior = bars[index - lookback : index]
        high = max(bar.high for bar in prior)
        avg_volume = sum(bar.quote_volume for bar in prior) / lookback
        return close > high and avg_volume > 0 and bars[index].quote_volume >= avg_volume * float(p["volume_mult"])
    if candidate.family == "volume_spike":
        lookback = min(int(p.get("lookback", 24)), index)
        prior = bars[index - lookback : index]
        avg_volume = sum(bar.quote_volume for bar in prior) / max(1, lookback)
        return avg_volume > 0 and bars[index].quote_volume >= avg_volume * float(p["volume_mult"]) and close / prev - 1 >= float(p["min_return"])
    if candidate.family == "volume_spike_reversal":
        lookback = min(int(p.get("lookback", 24)), index)
        prior = bars[index - lookback : index]
        avg_volume = sum(bar.quote_volume for bar in prior) / max(1, lookback)
        return avg_volume > 0 and bars[index].quote_volume >= avg_volume * float(p["volume_mult"]) and close / prev - 1 <= float(p["max_return"])
    return False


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
        "signal_timeframe_minutes": row["signal_timeframe_minutes"],
        "score": row["score"],
        "net_pnl_365d": row["net_pnl_365d"],
        "trade_count_365d": row["trade_count_365d"],
        "positive_short_period_count": row["positive_short_period_count"],
        "walk_forward_positive_ratio": row["walk_forward_positive_ratio"],
        "dry_run_net_pnl": row["dry_run_net_pnl"],
        "rejection_reasons": row["rejection_reasons"],
        "next_action": _next_action(str(row["rejection_reasons"])),
    }


def _next_action(reasons: str) -> str:
    if "365d_net_pnl_below_minimum" in reasons or "365d_return_on_seed_below_minimum" in reasons:
        return "rehypothesis_entry_exit_or_regime_filter"
    if "dry_run_not_positive_or_no_trade" in reasons:
        return "recent_market_threshold_review"
    if "365d_round_trip_count_below_minimum" in reasons:
        return "lower_threshold_or_faster_timeframe_review"
    if "profit_factor_below_minimum" in reasons or "win_rate_below_minimum" in reasons:
        return "entry_exit_edge_review"
    if "single_trade_net_pnl_share_above_maximum" in reasons:
        return "diversify_or_position_sizing_review"
    if "max_drawdown_above_limit" in reasons:
        return "risk_stop_position_sizing_review"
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


def _artifact_fail_closed_report(
    manifest_path: Path,
    *,
    validation: dict[str, object],
    config: BacktestConfig,
    target_paper: int,
    target_research: int,
) -> dict[str, object]:
    reasons = ";".join(str(reason) for reason in validation.get("failure_reasons", []))
    return {
        "mode": "analysis_only",
        "warning": "artifact validation failed; lab run is fail-closed and cannot produce paper candidates",
        "input_path": "validated_realistic_intraday_v1_artifact",
        "run_classification": "research_only",
        "artifact_manifest_path": str(manifest_path),
        "artifact_validation": validation,
        "decision": "fallback_to_strategy_review",
        "backtest_standard": "validated feature artifact required before realistic intraday lab execution",
        "target_paper": target_paper,
        "target_research": target_research,
        "symbol_offset": 0,
        "symbol_count": 0,
        "candidate_count": 0,
        "matrix_count": 0,
        "start_equity": config.start_equity,
        "fee_bps": config.fee_bps,
        "slippage_bps": config.slippage_bps,
        "period_days": list(PERIOD_DAYS),
        "allowed_signal_timeframes": list(ALLOWED_SIGNAL_TIMEFRAMES),
        "paper_candidates": [],
        "research_candidates": [],
        "rejected_candidates": [],
        "strategy_review_queue": [
            {
                "candidate_id": "artifact_validation",
                "base_candidate_id": "artifact_validation",
                "family": "artifact_gate",
                "symbol": "",
                "signal_timeframe_minutes": "",
                "score": 0,
                "net_pnl_365d": 0,
                "trade_count_365d": 0,
                "positive_short_period_count": 0,
                "walk_forward_positive_ratio": 0,
                "dry_run_net_pnl": 0,
                "rejection_reasons": reasons,
                "next_action": "repair_or_regenerate_preprocessing_artifact",
            }
        ],
        "replay_logs": [],
        "matrix": [],
    }


def _artifact_feature_files(root: Path, manifest: dict[str, object]) -> list[tuple[str, Path]]:
    files: list[tuple[str, Path]] = []
    for relative in manifest.get("required_files", []):
        text = str(relative)
        if text.startswith("features/1m/") and text.endswith(".csv.gz"):
            symbol = Path(text).name.removesuffix(".csv.gz")
            files.append((symbol, root / text))
    return sorted(files, key=lambda item: item[0])


def _build_artifact_replay_logs(
    root: Path,
    *,
    rows: list[dict[str, object]],
    candidates: list[IntradayCandidate],
    config: BacktestConfig,
    state_allowed_timestamps: set[str],
    regime_by_timestamp: dict[str, str] | None = None,
) -> list[dict[str, object]]:
    regime_by_timestamp = regime_by_timestamp or {}
    candidate_by_id = {candidate.candidate_id: candidate for candidate in candidates}
    replay_rows: list[dict[str, object]] = []
    seen: set[str] = set()
    for matrix_row in rows:
        candidate_id = str(matrix_row["candidate_id"])
        if candidate_id in seen:
            continue
        seen.add(candidate_id)
        base_candidate_id = str(matrix_row["base_candidate_id"])
        candidate = candidate_by_id.get(base_candidate_id)
        if candidate is None:
            continue
        feature_path = Path(str(matrix_row.get("artifact_feature_path", "")))
        if not feature_path.exists() and not feature_path.is_absolute():
            feature_path = root / feature_path
        if not feature_path.exists():
            continue
        bars, common_allowed_indices = _load_fast_feature_bars(feature_path, symbol=str(matrix_row["symbol"]))
        signal_bars = aggregate_1m_bars(bars, candidate.signal_timeframe_minutes)
        signal_exec_indices = _signal_execution_indices(candidate, signal_bars, len(bars))
        common_and_state_allowed = {index for index in common_allowed_indices if bars[index].timestamp in state_allowed_timestamps}
        strategy_allowed = _strategy_filter_allowed_indices(candidate, common_and_state_allowed, bars, regime_by_timestamp)
        result = _simulate_candidate(
            candidate,
            bars,
            signal_exec_indices.intersection(strategy_allowed),
            config=config,
            include_trades=True,
        )
        for event in result.report.get("equity_events", []):
            if not isinstance(event, dict):
                continue
            replay_rows.append(
                {
                    "candidate_id": candidate_id,
                    "base_candidate_id": base_candidate_id,
                    "family": matrix_row["family"],
                    "symbol": matrix_row["symbol"],
                    "signal_timeframe_minutes": matrix_row["signal_timeframe_minutes"],
                    "timestamp": event["timestamp"],
                    "event": event["event"],
                    "side": event["side"],
                    "equity": event["equity"],
                    "cash": event["cash"],
                    "held_position_active": event["held_position_active"],
                    "position_notional": event["position_notional"],
                    "trade_count": event["trade_count"],
                    "net_pnl": event["net_pnl"],
                }
            )
    return replay_rows


def _artifact_history_limited_by_symbol(path: Path) -> dict[str, bool]:
    if not path.exists():
        return {}
    with path.open("r", newline="", encoding="utf-8") as handle:
        return {
            row["symbol"]: str(row.get("history_limited", "")).lower() == "true"
            for row in csv.DictReader(handle)
            if row.get("symbol")
        }


def _artifact_state_allowed_timestamps(root: Path) -> set[str]:
    btc_state = _load_state_by_timestamp(root / "market" / "btc-state-1m.csv.gz")
    market_state = _load_state_by_timestamp(root / "market" / "market-state-1m.csv.gz")
    timestamps = set(btc_state).intersection(market_state)
    allowed: set[str] = set()
    for timestamp in timestamps:
        btc = btc_state[timestamp]
        market = market_state[timestamp]
        if btc.get("btc_trend_state") not in {"ok"}:
            continue
        if btc.get("btc_volatility_state") not in {"ok"}:
            continue
        if market.get("market_breadth_state") not in {"ok"}:
            continue
        if market.get("market_volatility_state") not in {"ok"}:
            continue
        if market.get("market_regime") in {"bear", "high_volatility", "missing"}:
            continue
        allowed.add(timestamp)
    return allowed


def _artifact_regime_by_timestamp(root: Path) -> dict[str, str]:
    market_state = _load_state_by_timestamp(root / "market" / "market-state-1m.csv.gz")
    return {timestamp: str(row.get("market_regime", "")) for timestamp, row in market_state.items()}


def _artifact_state_and_regime(root: Path) -> tuple[set[str], dict[str, str]]:
    """Load BTC + market state once, returning (common_allowed_timestamps,
    regime_by_timestamp) without keeping full CSV row dicts in memory."""
    btc_path = root / "market" / "btc-state-1m.csv.gz"
    market_path = root / "market" / "market-state-1m.csv.gz"
    btc_ok: dict[str, bool] = {}
    if btc_path.exists():
        with gzip.open(btc_path, "rt", newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                timestamp = row.get("timestamp_utc")
                if timestamp:
                    btc_ok[timestamp] = row.get("btc_trend_state") == "ok" and row.get("btc_volatility_state") == "ok"
    allowed: set[str] = set()
    regime: dict[str, str] = {}
    if market_path.exists():
        with gzip.open(market_path, "rt", newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                timestamp = row.get("timestamp_utc")
                if not timestamp:
                    continue
                market_regime = str(row.get("market_regime", ""))
                regime[timestamp] = market_regime
                if (
                    btc_ok.get(timestamp, False)
                    and row.get("market_breadth_state") == "ok"
                    and row.get("market_volatility_state") == "ok"
                    and market_regime not in {"bear", "high_volatility", "missing"}
                ):
                    allowed.add(timestamp)
    return allowed, regime


def _strategy_filter_allowed_indices(
    candidate: IntradayCandidate,
    base_allowed_indices: set[int],
    bars: list[FastMinuteBar],
    regime_by_timestamp: dict[str, str],
) -> set[int]:
    """Restrict already common-and-state-allowed entry indices to the candidate's
    strategy-specific allowed market regimes. Strategy filters only add
    restrictions on top of the common gate; they never relax it."""
    strategy_filter = candidate.strategy_filter
    if not strategy_filter:
        return base_allowed_indices
    allowed_regimes = strategy_filter.get("allowed_market_regimes")
    if not allowed_regimes:
        return base_allowed_indices
    allowed_set = set(allowed_regimes)
    return {index for index in base_allowed_indices if regime_by_timestamp.get(bars[index].timestamp) in allowed_set}


def _load_state_by_timestamp(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    with gzip.open(path, "rt", newline="", encoding="utf-8") as handle:
        return {
            str(row["timestamp_utc"]): dict(row)
            for row in csv.DictReader(handle)
            if row.get("timestamp_utc")
        }


def _load_fast_catalog_bars(path: Path, *, symbol: str) -> list[FastMinuteBar]:
    bars: list[FastMinuteBar] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        header = handle.readline().strip().split(",")
        indexes = {name: index for index, name in enumerate(header)}
        required = ("timestamp", "open", "high", "low", "close", "volume")
        missing = [name for name in required if name not in indexes]
        if missing:
            raise ValueError(f"missing CSV fields in {path}: {','.join(missing)}")
        symbol_index = indexes.get("symbol")
        quote_volume_index = indexes.get("quote_volume")
        for line in handle:
            if not line.strip():
                continue
            values = line.rstrip("\n\r").split(",")
            row_symbol = values[symbol_index] if symbol_index is not None and values[symbol_index] else symbol
            timestamp = values[indexes["timestamp"]]
            if not timestamp:
                raise ValueError(f"missing timestamp in {path}")
            close = float(values[indexes["close"]])
            volume = float(values[indexes["volume"]])
            bars.append(
                FastMinuteBar(
                    symbol=row_symbol,
                    timestamp=timestamp,
                    open=float(values[indexes["open"]]),
                    high=float(values[indexes["high"]]),
                    low=float(values[indexes["low"]]),
                    close=close,
                    volume=volume,
                    quote_volume=float(values[quote_volume_index]) if quote_volume_index is not None and values[quote_volume_index] else close * volume,
                )
            )
    if not bars:
        raise ValueError(f"empty market data csv: {path}")
    return bars


def _load_fast_feature_bars(path: Path, *, symbol: str) -> tuple[list[FastMinuteBar], set[int]]:
    bars: list[FastMinuteBar] = []
    common_allowed_indices: set[int] = set()
    with gzip.open(path, "rt", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for index, row in enumerate(reader):
            close = float(row["close"])
            volume = float(row["volume"])
            bars.append(
                FastMinuteBar(
                    symbol=str(row.get("symbol") or symbol),
                    timestamp=str(row["timestamp_utc"]),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=close,
                    volume=volume,
                    quote_volume=float(row.get("quote_volume") or close * volume),
                )
            )
            if _bool_field(row.get("entry_universe_eligible")) and _bool_field(row.get("common_entry_allowed")):
                common_allowed_indices.add(index)
    if not bars:
        raise ValueError(f"empty feature shard: {path}")
    return bars, common_allowed_indices


def _bool_field(value: object) -> bool:
    return str(value).strip().lower() in {"true", "1", "yes"}


def _folds(bars: list[MinuteBar], *, folds: int) -> list[list[MinuteBar]]:
    size = len(bars) // folds
    if size <= 0:
        raise ValueError("not enough bars for requested folds")
    return [bars[index * size : len(bars) if index == folds - 1 else (index + 1) * size] for index in range(folds)]


def _fold_start_index(bars: list[MinuteBar], fold_bars: list[MinuteBar]) -> int:
    if not fold_bars:
        raise ValueError("fold bars must not be empty")
    first_timestamp = fold_bars[0].timestamp
    for index, bar in enumerate(bars):
        if bar.timestamp == first_timestamp:
            return index
    raise ValueError("fold start timestamp not found")


def _slice_signal_indices(signal_exec_indices: set[int], *, start_index: int, end_index: int) -> set[int]:
    return {index - start_index for index in signal_exec_indices if start_index <= index < end_index}


def _assert_intraday_candidates(candidates: list[IntradayCandidate]) -> None:
    for candidate in candidates:
        if candidate.signal_timeframe_minutes not in ALLOWED_SIGNAL_TIMEFRAMES:
            raise ValueError(f"{candidate.candidate_id} uses disallowed signal timeframe")
        if "4h" in candidate.candidate_id or "240" in candidate.candidate_id:
            raise ValueError(f"{candidate.candidate_id} is not allowed in realistic intraday lab")


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _trade(side: str, bar: MinuteBar, price: float, quantity: float, fee: float) -> Trade:
    timestamp = bar.timestamp.isoformat() if hasattr(bar.timestamp, "isoformat") else str(bar.timestamp)
    return Trade(side=side, symbol=bar.symbol, timestamp=timestamp, price=round(price, 8), quantity=round(quantity, 8), fee=round(fee, 8))


def _equity_event(
    *,
    event: str,
    side: str,
    bar: MinuteBar,
    equity: float,
    cash: float,
    quantity: float,
    mark_price: float,
    trade_count: int,
    start_equity: float,
) -> dict[str, object]:
    timestamp = bar.timestamp.isoformat() if hasattr(bar.timestamp, "isoformat") else str(bar.timestamp)
    position_notional = quantity * mark_price
    return {
        "timestamp": timestamp,
        "event": event,
        "side": side,
        "equity": round(equity, 8),
        "cash": round(cash, 8),
        "held_position_active": quantity > 0,
        "position_notional": round(position_notional, 8),
        "trade_count": trade_count,
        "net_pnl": round(equity - start_equity, 8),
    }
