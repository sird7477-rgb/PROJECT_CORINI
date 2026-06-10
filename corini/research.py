from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from corini.backtest import BacktestConfig
from corini.csv_data import load_csv_1m_bars, load_csv_1m_bars_tail
from corini.data import MinuteBar
from corini.dca import DcaConfig, run_dca_backtest
from corini.grid import GridConfig, run_grid_backtest
from corini.risk import RiskConfig
from corini.swing import SwingConfig, run_swing_backtest
from corini.validator import validate_1m_bars


@dataclass(frozen=True)
class StrategyCandidate:
    candidate_id: str
    strategy: str
    hypothesis: str
    config: dict[str, float | int | str]


def load_market_data_dir(data_dir: Path) -> dict[str, list[MinuteBar]]:
    if not data_dir.exists() or not data_dir.is_dir():
        raise ValueError(f"research data dir does not exist: {data_dir}")

    grouped: dict[str, list[MinuteBar]] = {}
    for path in sorted(data_dir.glob("*/market-data-bars.csv")):
        bars = load_csv_1m_bars(path, source=f"research-csv:{path.parent.name}")
        if not bars:
            continue
        symbol = bars[0].symbol
        grouped[symbol] = bars
    if not grouped:
        raise ValueError(f"no market-data-bars.csv files found under {data_dir}")
    return grouped


def load_market_data_paths(paths: list[Path], *, max_bars_per_symbol: int | None = None) -> dict[str, list[MinuteBar]]:
    if not paths:
        raise ValueError("paths must not be empty")
    grouped: dict[str, list[MinuteBar]] = {}
    for path in paths:
        if max_bars_per_symbol is None:
            bars = load_csv_1m_bars(path, source=f"research-csv:{path.parent.name}")
        else:
            bars = load_csv_1m_bars_tail(
                path,
                max_rows=max_bars_per_symbol,
                source=f"research-csv:{path.parent.name}",
            )
        if not bars:
            continue
        grouped[bars[0].symbol] = bars
    if not grouped:
        raise ValueError("no market data bars loaded from paths")
    return grouped


def analyze_market_patterns(bars: list[MinuteBar]) -> dict[str, object]:
    validated = sorted(validate_1m_bars(bars), key=lambda bar: bar.timestamp)
    if len(validated) < 3:
        raise ValueError("at least 3 bars are required for pattern analysis")

    first = validated[0]
    last = validated[-1]
    returns = [
        (validated[index].close / validated[index - 1].close) - 1
        for index in range(1, len(validated))
        if validated[index - 1].close > 0
    ]
    abs_returns = [abs(value) for value in returns]
    avg_abs_return = sum(abs_returns) / len(abs_returns) if abs_returns else 0.0
    total_return = (last.close / first.close) - 1 if first.close > 0 else 0.0
    high = max(bar.high for bar in validated)
    low = min(bar.low for bar in validated)
    range_pct = (high / low) - 1 if low > 0 else 0.0
    quote_volumes = [bar.quote_volume for bar in validated]
    avg_quote_volume = sum(quote_volumes) / len(quote_volumes)
    max_quote_volume = max(quote_volumes)
    volume_spike_ratio = max_quote_volume / avg_quote_volume if avg_quote_volume > 0 else 0.0

    regime = "range"
    if total_return >= 0.08:
        regime = "uptrend"
    elif total_return <= -0.08:
        regime = "downtrend"
    elif avg_abs_return >= 0.0015:
        regime = "volatile_range"

    return {
        "symbol": first.symbol,
        "bar_count": len(validated),
        "first_timestamp": first.timestamp.isoformat(),
        "last_timestamp": last.timestamp.isoformat(),
        "total_return_pct": round(total_return * 100, 6),
        "avg_abs_1m_return_pct": round(avg_abs_return * 100, 6),
        "range_pct": round(range_pct * 100, 6),
        "volume_spike_ratio": round(volume_spike_ratio, 6),
        "regime": regime,
        "hypothesis_inputs": {
            "trend_strength_abs_pct": round(abs(total_return) * 100, 6),
            "range_width_pct": round(range_pct * 100, 6),
            "turnover_proxy": round(avg_quote_volume, 6),
        },
    }


def generate_strategy_candidates(bars_by_symbol: dict[str, list[MinuteBar]]) -> list[StrategyCandidate]:
    candidates: list[StrategyCandidate] = []
    regimes = {symbol: analyze_market_patterns(bars)["regime"] for symbol, bars in bars_by_symbol.items()}
    any_range = any(regime in {"range", "volatile_range"} for regime in regimes.values())
    any_downtrend = any(regime == "downtrend" for regime in regimes.values())

    if any_range:
        candidates.extend(
            [
                StrategyCandidate(
                    candidate_id="grid-wide-low-turnover",
                    strategy="grid",
                    hypothesis="Wide grid may survive range-bound or noisy markets by limiting turnover.",
                    config={"grid_count": 7, "order_notional": 10.0, "max_inventory_notional": 40.0, "band_padding_pct": 0.02},
                ),
                StrategyCandidate(
                    candidate_id="grid-tight-small-inventory",
                    strategy="grid",
                    hypothesis="Tighter grid with smaller inventory tests whether recent ranges can harvest noise after costs.",
                    config={"grid_count": 9, "order_notional": 5.0, "max_inventory_notional": 25.0, "band_padding_pct": 0.01},
                ),
            ]
        )

    candidates.append(
        StrategyCandidate(
            candidate_id="dca-slow-defensive",
            strategy="dca",
            hypothesis="Slow DCA is a defensive benchmark for adverse trend periods.",
            config={"interval_minutes": 240, "order_notional": 5.0},
        )
    )

    if not any_downtrend:
        candidates.append(
            StrategyCandidate(
                candidate_id="swing-trend-filtered",
                strategy="swing",
                hypothesis="Trend-following swing is only worth testing when the universe is not broadly downtrending.",
                config={
                    "trend_window": 60,
                    "risk_fraction_per_trade": 0.01,
                    "max_position_notional": 25.0,
                    "stop_loss_pct": 0.015,
                    "take_profit_pct": 0.03,
                    "max_hold_bars": 240,
                },
            )
        )

    return candidates


def run_research_cycle(
    bars_by_symbol: dict[str, list[MinuteBar]],
    *,
    config: BacktestConfig,
    folds: int = 3,
    dry_run_bars: int = 1440,
) -> dict[str, object]:
    if folds < 2:
        raise ValueError("folds must be at least 2")
    if dry_run_bars <= 0:
        raise ValueError("dry_run_bars must be positive")

    patterns = {symbol: analyze_market_patterns(bars) for symbol, bars in sorted(bars_by_symbol.items())}
    candidates = generate_strategy_candidates(bars_by_symbol)
    rows: list[dict[str, object]] = []
    dry_runs: list[dict[str, object]] = []

    for candidate in candidates:
        fold_results: list[dict[str, object]] = []
        for symbol, bars in sorted(bars_by_symbol.items()):
            validated = sorted(validate_1m_bars(bars), key=lambda bar: bar.timestamp)
            for fold_index, test_bars in enumerate(_walk_forward_test_slices(validated, folds=folds)):
                report = _run_candidate(candidate, test_bars, config=config)
                fold_results.append(_candidate_row(candidate, symbol, fold_index, report, mode="walk_forward"))

            dry_slice = validated[-min(dry_run_bars, len(validated)) :]
            dry_report = _run_candidate(candidate, dry_slice, config=config)
            dry_runs.append(_candidate_row(candidate, symbol, 0, dry_report, mode="paper_simulated"))

        rows.append(_summarize_candidate(candidate, fold_results))

    passed = [
        row
        for row in rows
        if float(row["avg_net_pnl"]) > 0
        and float(row["worst_max_drawdown"]) <= 0.15
        and float(row["positive_fold_ratio"]) >= 0.6
    ]
    decision = "promote_to_parallel_dry_run" if passed else "fallback_to_strategy_review"

    return {
        "mode": "analysis_only",
        "warning": "research cycle only; not live readiness, not paper/live order execution",
        "fee_bps": config.fee_bps,
        "slippage_bps": config.slippage_bps,
        "folds": folds,
        "dry_run_bars": dry_run_bars,
        "patterns": patterns,
        "candidate_count": len(candidates),
        "candidates": [candidate.__dict__ for candidate in candidates],
        "matrix": rows,
        "walk_forward_rows": [
            result
            for candidate in candidates
            for symbol, bars in sorted(bars_by_symbol.items())
            for result in _walk_rows_for_candidate(candidate, symbol, bars, config=config, folds=folds)
        ],
        "dry_run_rows": dry_runs,
        "passed_candidates": passed,
        "decision": decision,
    }


def _walk_rows_for_candidate(
    candidate: StrategyCandidate,
    symbol: str,
    bars: list[MinuteBar],
    *,
    config: BacktestConfig,
    folds: int,
) -> list[dict[str, object]]:
    validated = sorted(validate_1m_bars(bars), key=lambda bar: bar.timestamp)
    return [
        _candidate_row(candidate, symbol, fold_index, _run_candidate(candidate, test_bars, config=config), mode="walk_forward")
        for fold_index, test_bars in enumerate(_walk_forward_test_slices(validated, folds=folds))
    ]


def _walk_forward_test_slices(bars: list[MinuteBar], *, folds: int) -> list[list[MinuteBar]]:
    fold_size = len(bars) // folds
    if fold_size <= 0:
        raise ValueError("not enough bars for requested folds")
    slices: list[list[MinuteBar]] = []
    for fold_index in range(folds):
        start = fold_index * fold_size
        end = len(bars) if fold_index == folds - 1 else (fold_index + 1) * fold_size
        slices.append(bars[start:end])
    return slices


def _run_candidate(candidate: StrategyCandidate, bars: list[MinuteBar], *, config: BacktestConfig) -> dict[str, object]:
    if candidate.strategy == "grid":
        padding = float(candidate.config["band_padding_pct"])
        lower = min(bar.low for bar in bars) * (1 - padding)
        upper = max(bar.high for bar in bars) * (1 + padding)
        return run_grid_backtest(
            bars,
            config=config,
            grid_config=GridConfig(
                lower_price=lower,
                upper_price=upper,
                grid_count=int(candidate.config["grid_count"]),
                order_notional=float(candidate.config["order_notional"]),
                max_inventory_notional=float(candidate.config["max_inventory_notional"]),
            ),
        )
    if candidate.strategy == "dca":
        return run_dca_backtest(
            bars,
            config=config,
            dca_config=DcaConfig(
                interval_minutes=int(candidate.config["interval_minutes"]),
                order_notional=float(candidate.config["order_notional"]),
            ),
        )
    if candidate.strategy == "swing":
        return run_swing_backtest(
            bars,
            config=config,
            swing_config=SwingConfig(trend_window=int(candidate.config["trend_window"])),
            risk_config=RiskConfig(
                risk_fraction_per_trade=float(candidate.config["risk_fraction_per_trade"]),
                max_position_notional=float(candidate.config["max_position_notional"]),
                stop_loss_pct=float(candidate.config["stop_loss_pct"]),
                take_profit_pct=float(candidate.config["take_profit_pct"]),
                max_hold_bars=int(candidate.config["max_hold_bars"]),
            ),
        )
    raise ValueError(f"unsupported candidate strategy: {candidate.strategy}")


def _candidate_row(
    candidate: StrategyCandidate,
    symbol: str,
    fold_index: int,
    report: dict[str, object],
    *,
    mode: str,
) -> dict[str, object]:
    return {
        "mode": mode,
        "candidate_id": candidate.candidate_id,
        "strategy": candidate.strategy,
        "symbol": symbol,
        "fold_index": fold_index,
        "trade_count": report["trade_count"],
        "net_pnl": report["net_pnl"],
        "max_drawdown": report["max_drawdown"],
        "end_equity": report["end_equity"],
        "fees_paid": report["fees_paid"],
    }


def _summarize_candidate(candidate: StrategyCandidate, rows: list[dict[str, object]]) -> dict[str, object]:
    net_values = [float(row["net_pnl"]) for row in rows]
    drawdowns = [float(row["max_drawdown"]) for row in rows]
    trade_counts = [int(row["trade_count"]) for row in rows]
    positive_count = sum(1 for value in net_values if value > 0)
    return {
        "candidate_id": candidate.candidate_id,
        "strategy": candidate.strategy,
        "hypothesis": candidate.hypothesis,
        "avg_net_pnl": round(sum(net_values) / len(net_values), 8),
        "worst_net_pnl": round(min(net_values), 8),
        "best_net_pnl": round(max(net_values), 8),
        "worst_max_drawdown": round(max(drawdowns), 8),
        "avg_trade_count": round(sum(trade_counts) / len(trade_counts), 4),
        "positive_fold_ratio": round(positive_count / len(net_values), 6),
        "fold_count": len(rows),
        "passes_research_gate": (
            sum(net_values) / len(net_values) > 0
            and max(drawdowns) <= 0.15
            and positive_count / len(net_values) >= 0.6
        ),
    }
