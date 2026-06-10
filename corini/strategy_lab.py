from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from corini.backtest import BacktestConfig, Trade
from corini.catalog import select_research_symbol_paths
from corini.data import MinuteBar
from corini.research import load_market_data_paths
from corini.validator import validate_1m_bars


@dataclass(frozen=True)
class LabCandidate:
    candidate_id: str
    family: str
    hypothesis: str
    timeframe_minutes: int
    params: dict[str, float | int | str]


def default_lab_candidates() -> list[LabCandidate]:
    return [
        LabCandidate("mom-15m-fast", "momentum", "Short horizon continuation after positive drift.", 15, {"lookback": 12, "entry_pct": 0.012, "exit_pct": -0.004, "max_hold": 24}),
        LabCandidate("mom-1h-slow", "momentum", "Slower continuation with fewer trades after costs.", 60, {"lookback": 12, "entry_pct": 0.025, "exit_pct": -0.008, "max_hold": 18}),
        LabCandidate("pullback-15m-trend", "pullback", "Buy pullbacks only when medium trend remains positive.", 15, {"trend": 48, "pullback_pct": -0.01, "take_profit": 0.018, "stop_loss": -0.012, "max_hold": 30}),
        LabCandidate("pullback-1h-trend", "pullback", "Lower turnover pullback in hourly uptrends.", 60, {"trend": 24, "pullback_pct": -0.018, "take_profit": 0.035, "stop_loss": -0.018, "max_hold": 18}),
        LabCandidate("revert-15m-wide", "mean_reversion", "Fade unusually wide short-term drops in range regimes.", 15, {"lookback": 24, "entry_pct": -0.025, "take_profit": 0.012, "stop_loss": -0.018, "max_hold": 20}),
        LabCandidate("revert-1h-wide", "mean_reversion", "Hourly oversold reversal with low turnover.", 60, {"lookback": 18, "entry_pct": -0.045, "take_profit": 0.025, "stop_loss": -0.025, "max_hold": 14}),
        LabCandidate("breakout-15m-volume", "breakout", "Trade range breakouts confirmed by turnover expansion.", 15, {"lookback": 48, "volume_mult": 2.0, "take_profit": 0.025, "stop_loss": -0.012, "max_hold": 24}),
        LabCandidate("breakout-1h-volume", "breakout", "Lower frequency volume-confirmed breakouts.", 60, {"lookback": 36, "volume_mult": 1.8, "take_profit": 0.045, "stop_loss": -0.02, "max_hold": 16}),
        LabCandidate("volspike-15m-follow", "volume_spike", "Follow large turnover spike when close is strong.", 15, {"volume_mult": 3.0, "min_return": 0.006, "take_profit": 0.018, "stop_loss": -0.012, "max_hold": 12}),
        LabCandidate("volspike-15m-fade", "volume_spike_reversal", "Fade exhaustion spikes when price closes weak.", 15, {"volume_mult": 3.5, "max_return": -0.006, "take_profit": 0.014, "stop_loss": -0.014, "max_hold": 12}),
        LabCandidate("breakout-4h-volume", "breakout", "Very low turnover breakout to reduce fee drag.", 240, {"lookback": 18, "volume_mult": 1.6, "take_profit": 0.07, "stop_loss": -0.03, "max_hold": 10}),
        LabCandidate("breakout-4h-tight-risk", "breakout", "4h breakout with faster failure exit.", 240, {"lookback": 12, "volume_mult": 1.4, "take_profit": 0.05, "stop_loss": -0.018, "max_hold": 8}),
        LabCandidate("pullback-4h-trend", "pullback", "4h trend pullback with low turnover and wider profit target.", 240, {"trend": 18, "pullback_pct": -0.025, "take_profit": 0.055, "stop_loss": -0.025, "max_hold": 10}),
        LabCandidate("pullback-4h-deep", "pullback", "Deeper pullback only after stronger trend context.", 240, {"trend": 24, "pullback_pct": -0.04, "take_profit": 0.075, "stop_loss": -0.035, "max_hold": 12}),
        LabCandidate("revert-4h-capitulation", "mean_reversion", "Low-frequency capitulation bounce candidate.", 240, {"lookback": 10, "entry_pct": -0.09, "take_profit": 0.045, "stop_loss": -0.035, "max_hold": 8}),
        LabCandidate("revert-1h-tight", "mean_reversion", "Tighter hourly mean reversion with faster stop.", 60, {"lookback": 12, "entry_pct": -0.035, "take_profit": 0.018, "stop_loss": -0.016, "max_hold": 8}),
        LabCandidate("mom-4h-regime", "momentum", "4h momentum tries to avoid 1m/15m fee churn.", 240, {"lookback": 8, "entry_pct": 0.045, "exit_pct": -0.018, "max_hold": 8}),
        LabCandidate("mom-1h-tight-exit", "momentum", "Hourly momentum with stricter adverse exit.", 60, {"lookback": 8, "entry_pct": 0.018, "exit_pct": -0.006, "max_hold": 10}),
        LabCandidate("volspike-1h-follow", "volume_spike", "Hourly volume-spike follow-through with lower churn.", 60, {"volume_mult": 2.4, "min_return": 0.012, "take_profit": 0.035, "stop_loss": -0.018, "max_hold": 8}),
        LabCandidate("volspike-1h-fade", "volume_spike_reversal", "Hourly exhaustion fade after large negative candle.", 60, {"volume_mult": 2.8, "max_return": -0.012, "take_profit": 0.025, "stop_loss": -0.02, "max_hold": 8}),
    ]


def run_strategy_lab_from_catalog(
    catalog: dict[str, object],
    *,
    config: BacktestConfig,
    max_symbols: int = 20,
    max_bars_per_symbol: int = 43_200,
    target_valid: int = 5,
    target_research: int = 5,
    folds: int = 3,
    dry_run_bars: int = 96,
) -> dict[str, object]:
    paths = select_research_symbol_paths(catalog, max_symbols=max_symbols)
    bars_by_symbol = load_market_data_paths(paths, max_bars_per_symbol=max_bars_per_symbol)
    candidates = default_lab_candidates()
    matrix: list[dict[str, object]] = []
    symbol_matrix: list[dict[str, object]] = []
    fold_rows: list[dict[str, object]] = []
    dry_rows: list[dict[str, object]] = []

    for candidate in candidates:
        candidate_rows: list[dict[str, object]] = []
        for symbol, bars in sorted(bars_by_symbol.items()):
            symbol_rows: list[dict[str, object]] = []
            sampled = resample_bars(bars, candidate.timeframe_minutes)
            for fold_index, fold_bars in enumerate(_folds(sampled, folds=folds)):
                report = run_lab_candidate(candidate, fold_bars, config=config)
                row = _candidate_row(candidate, symbol, fold_index, report, mode="walk_forward")
                fold_rows.append(row)
                candidate_rows.append(row)
                symbol_rows.append(row)
            dry_slice = sampled[-min(dry_run_bars, len(sampled)) :]
            dry_report = run_lab_candidate(candidate, dry_slice, config=config)
            dry_rows.append(_candidate_row(candidate, symbol, 0, dry_report, mode="paper_simulated"))
            symbol_matrix.append(_summarize_candidate(candidate, symbol_rows, symbol=symbol))
        matrix.append(_summarize_candidate(candidate, candidate_rows))

    ranked = sorted(matrix, key=lambda row: float(row["score"]), reverse=True)
    ranked_symbols = sorted(symbol_matrix, key=lambda row: float(row["score"]), reverse=True)
    selection = select_strategy_lab_candidates(
        ranked,
        ranked_symbols,
        dry_rows,
        target_valid=target_valid,
        target_research=target_research,
    )
    decision = "promote_to_parallel_dry_run" if len(selection["valid_candidates"]) >= target_valid else "fallback_to_strategy_review"
    return {
        "mode": "analysis_only",
        "warning": "strategy lab only; not live readiness or paper/live order execution",
        "research_symbol_count": len(bars_by_symbol),
        "candidate_count": len(candidates),
        "target_valid": target_valid,
        "target_research": target_research,
        "fee_bps": config.fee_bps,
        "slippage_bps": config.slippage_bps,
        "matrix": ranked,
        "symbol_matrix": ranked_symbols,
        "walk_forward_rows": fold_rows,
        "dry_run_rows": dry_rows,
        "dry_run_readiness": selection["dry_run_readiness"],
        "dry_run_ready_candidate_count": selection["dry_run_ready_candidate_count"],
        "valid_candidates": selection["valid_candidates"],
        "research_candidates": selection["research_candidates"],
        "decision": decision,
    }


def select_strategy_lab_candidates(
    ranked: list[dict[str, object]],
    ranked_symbols: list[dict[str, object]],
    dry_rows: list[dict[str, object]],
    *,
    target_valid: int = 5,
    target_research: int = 5,
) -> dict[str, object]:
    readiness_pool = [_dry_run_readiness_row(row, dry_rows, group="candidate_pool") for row in [*ranked, *ranked_symbols]]
    ready_keys = {row["candidate_id"] for row in readiness_pool if bool(row["dry_run_ready"])}

    valid = [row for row in ranked if bool(row["passes_gate"]) and _summary_key(row) in ready_keys]
    if len(valid) < target_valid:
        used = {_summary_key(row) for row in valid}
        for row in ranked_symbols:
            key = f"{row['candidate_id']}::{row['symbol']}"
            if bool(row["passes_gate"]) and key in ready_keys and key not in used:
                scoped = dict(row)
                scoped["scope"] = "symbol"
                scoped["candidate_id"] = key
                valid.append(scoped)
                used.add(key)
            if len(valid) >= target_valid:
                break
    if len(valid) < target_valid:
        used = {_summary_key(row) for row in valid}
        for row in ranked:
            if bool(row["passes_gate"]) and _summary_key(row) not in used:
                valid.append(row)
                used.add(_summary_key(row))
            if len(valid) >= target_valid:
                break
    if len(valid) < target_valid:
        used = {_summary_key(row) for row in valid}
        for row in ranked_symbols:
            key = f"{row['candidate_id']}::{row['symbol']}"
            if bool(row["passes_gate"]) and key not in used:
                scoped = dict(row)
                scoped["scope"] = "symbol"
                scoped["candidate_id"] = key
                valid.append(scoped)
                used.add(key)
            if len(valid) >= target_valid:
                break
    valid = valid[:target_valid]
    research = [row for row in ranked if row not in valid][:target_research]
    dry_run_readiness = [
        *[_dry_run_readiness_row(row, dry_rows, group="valid") for row in valid],
        *[_dry_run_readiness_row(row, dry_rows, group="research") for row in research],
    ]
    return {
        "dry_run_readiness": dry_run_readiness,
        "dry_run_ready_candidate_count": sum(1 for row in dry_run_readiness if bool(row["dry_run_ready"])),
        "valid_candidates": valid,
        "research_candidates": research,
    }


def resample_bars(bars: list[MinuteBar], timeframe_minutes: int) -> list[MinuteBar]:
    if timeframe_minutes <= 0:
        raise ValueError("timeframe_minutes must be positive")
    validated = sorted(validate_1m_bars(bars), key=lambda bar: bar.timestamp)
    groups: list[list[MinuteBar]] = []
    current: list[MinuteBar] = []
    for bar in validated:
        current.append(bar)
        if len(current) == timeframe_minutes:
            groups.append(current)
            current = []
    return [_merge_group(group) for group in groups]


def run_lab_candidate(candidate: LabCandidate, bars: list[MinuteBar], *, config: BacktestConfig) -> dict[str, object]:
    validated = _validate_ordered_bars(bars)
    fee_rate = config.fee_bps / 10_000
    slippage_rate = config.slippage_bps / 10_000
    cash = config.start_equity
    quantity = 0.0
    entry_notional = 0.0
    entry_index = 0
    fees_paid = 0.0
    gross_pnl = 0.0
    peak_equity = config.start_equity
    max_drawdown = 0.0
    trades: list[Trade] = []

    for index, bar in enumerate(validated):
        if quantity == 0.0 and _entry_signal(candidate, validated, index):
            order_notional = min(cash, float(candidate.params.get("order_notional", 25.0)))
            if order_notional > 0:
                price = bar.close * (1 + slippage_rate)
                acquired = order_notional / (price * (1 + fee_rate))
                notional = acquired * price
                fee = notional * fee_rate
                cash -= notional + fee
                quantity = acquired
                entry_notional = notional
                entry_index = index
                fees_paid += fee
                trades.append(_trade("buy", bar, price, acquired, fee))
        elif quantity > 0.0 and _exit_signal(candidate, validated, index, entry_index):
            price = bar.close * (1 - slippage_rate)
            notional = quantity * price
            fee = notional * fee_rate
            cash += notional - fee
            gross_pnl += notional - entry_notional
            fees_paid += fee
            trades.append(_trade("sell", bar, price, quantity, fee))
            quantity = 0.0
            entry_notional = 0.0
        equity = cash + quantity * bar.close
        peak_equity = max(peak_equity, equity)
        if peak_equity > 0:
            max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)

    if quantity > 0.0:
        last = validated[-1]
        price = last.close * (1 - slippage_rate)
        notional = quantity * price
        fee = notional * fee_rate
        cash += notional - fee
        gross_pnl += notional - entry_notional
        fees_paid += fee
        trades.append(_trade("sell", last, price, quantity, fee))
    return {
        "strategy": candidate.family,
        "trade_count": len(trades),
        "gross_pnl": round(gross_pnl, 8),
        "net_pnl": round(cash - config.start_equity, 8),
        "max_drawdown": round(max_drawdown, 8),
        "start_equity": config.start_equity,
        "end_equity": round(cash, 8),
        "fee_bps": config.fee_bps,
        "slippage_bps": config.slippage_bps,
        "fees_paid": round(fees_paid, 8),
        "trades": [trade.__dict__ for trade in trades],
    }


def write_strategy_lab_reports(report: dict[str, object], output_dir: Path) -> dict[str, Path]:
    from corini.reports import _write_csv_rows
    import json

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "strategy-lab-report.json"
    matrix_path = output_dir / "strategy-lab-matrix.csv"
    valid_path = output_dir / "valid-candidates.csv"
    research_path = output_dir / "research-candidates.csv"
    dry_readiness_path = output_dir / "dry-run-readiness.csv"
    text_path = output_dir / "strategy-lab-summary.txt"
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    _write_csv_rows(matrix_path, list(report["matrix"]))
    symbol_matrix_path = output_dir / "strategy-symbol-matrix.csv"
    _write_csv_rows(symbol_matrix_path, list(report["symbol_matrix"]))
    _write_csv_rows(valid_path, list(report["valid_candidates"]))
    _write_csv_rows(research_path, list(report["research_candidates"]))
    _write_csv_rows(dry_readiness_path, list(report["dry_run_readiness"]))
    text_path.write_text(
        "\n".join(
            [
                f"mode: {report['mode']}",
                f"decision: {report['decision']}",
                f"candidate_count: {report['candidate_count']}",
                f"valid_candidate_count: {len(report['valid_candidates'])}",
                f"research_candidate_count: {len(report['research_candidates'])}",
                f"dry_run_ready_candidate_count: {report['dry_run_ready_candidate_count']}",
                f"research_symbol_count: {report['research_symbol_count']}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return {"json": json_path, "matrix_csv": matrix_path, "symbol_matrix_csv": symbol_matrix_path, "valid_csv": valid_path, "research_csv": research_path, "dry_run_readiness_csv": dry_readiness_path, "text": text_path}


def _entry_signal(candidate: LabCandidate, bars: list[MinuteBar], index: int) -> bool:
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
    if candidate.family == "breakout":
        lookback = int(p["lookback"])
        if index < lookback:
            return False
        high = max(bar.high for bar in bars[index - lookback : index])
        avg_volume = sum(bar.quote_volume for bar in bars[index - lookback : index]) / lookback
        return close > high and avg_volume > 0 and bars[index].quote_volume >= avg_volume * float(p["volume_mult"])
    if candidate.family == "volume_spike":
        avg_volume = sum(bar.quote_volume for bar in bars[max(0, index - 24) : index]) / max(1, min(24, index))
        return avg_volume > 0 and bars[index].quote_volume >= avg_volume * float(p["volume_mult"]) and close / prev - 1 >= float(p["min_return"])
    if candidate.family == "volume_spike_reversal":
        avg_volume = sum(bar.quote_volume for bar in bars[max(0, index - 24) : index]) / max(1, min(24, index))
        return avg_volume > 0 and bars[index].quote_volume >= avg_volume * float(p["volume_mult"]) and close / prev - 1 <= float(p["max_return"])
    return False


def _exit_signal(candidate: LabCandidate, bars: list[MinuteBar], index: int, entry_index: int) -> bool:
    p = candidate.params
    entry_close = bars[entry_index].close
    change = bars[index].close / entry_close - 1
    if index - entry_index >= int(p.get("max_hold", 12)):
        return True
    if "take_profit" in p and change >= float(p["take_profit"]):
        return True
    if "stop_loss" in p and change <= float(p["stop_loss"]):
        return True
    if "exit_pct" in p and index > entry_index and bars[index].close / bars[index - 1].close - 1 <= float(p["exit_pct"]):
        return True
    return False


def _folds(bars: list[MinuteBar], *, folds: int) -> list[list[MinuteBar]]:
    size = len(bars) // folds
    if size <= 0:
        raise ValueError("not enough bars for requested folds")
    return [bars[index * size : len(bars) if index == folds - 1 else (index + 1) * size] for index in range(folds)]


def _validate_ordered_bars(bars: list[MinuteBar]) -> list[MinuteBar]:
    if not bars:
        raise ValueError("bars must not be empty")
    ordered = sorted(bars, key=lambda bar: bar.timestamp)
    seen: set[object] = set()
    previous = None
    for bar in ordered:
        if bar.timestamp in seen:
            raise ValueError("duplicate timestamp")
        seen.add(bar.timestamp)
        if previous is not None and bar.timestamp <= previous:
            raise ValueError("timestamps must be increasing")
        if bar.high < bar.low or bar.high < bar.open or bar.high < bar.close or bar.low > bar.open or bar.low > bar.close:
            raise ValueError("invalid OHLC")
        previous = bar.timestamp
    return ordered


def _merge_group(group: list[MinuteBar]) -> MinuteBar:
    first = group[0]
    last = group[-1]
    return MinuteBar(
        symbol=first.symbol,
        timestamp=first.timestamp,
        open=first.open,
        high=max(bar.high for bar in group),
        low=min(bar.low for bar in group),
        close=last.close,
        volume=sum(bar.volume for bar in group),
        quote_volume=sum(bar.quote_volume for bar in group),
        source=f"{first.source}:resampled",
        ingested_at=last.ingested_at,
    )


def _candidate_row(candidate: LabCandidate, symbol: str, fold_index: int, report: dict[str, object], *, mode: str) -> dict[str, object]:
    return {
        "mode": mode,
        "candidate_id": candidate.candidate_id,
        "family": candidate.family,
        "symbol": symbol,
        "fold_index": fold_index,
        "trade_count": report["trade_count"],
        "net_pnl": report["net_pnl"],
        "max_drawdown": report["max_drawdown"],
        "end_equity": report["end_equity"],
        "fees_paid": report["fees_paid"],
    }


def _summarize_candidate(candidate: LabCandidate, rows: list[dict[str, object]], *, symbol: str | None = None) -> dict[str, object]:
    net = [float(row["net_pnl"]) for row in rows]
    drawdowns = [float(row["max_drawdown"]) for row in rows]
    trades = [int(row["trade_count"]) for row in rows]
    positive_ratio = sum(1 for value in net if value > 0) / len(net)
    avg_net = sum(net) / len(net)
    worst_dd = max(drawdowns)
    avg_trades = sum(trades) / len(trades)
    score = avg_net + (positive_ratio * 2) - (worst_dd * 10)
    passes = avg_net > 0 and positive_ratio >= 0.55 and worst_dd <= 0.20 and avg_trades >= 2
    return {
        "candidate_id": candidate.candidate_id,
        "scope": "symbol" if symbol else "universe",
        "symbol": symbol or "",
        "family": candidate.family,
        "hypothesis": candidate.hypothesis,
        "timeframe_minutes": candidate.timeframe_minutes,
        "avg_net_pnl": round(avg_net, 8),
        "worst_net_pnl": round(min(net), 8),
        "best_net_pnl": round(max(net), 8),
        "positive_fold_ratio": round(positive_ratio, 6),
        "worst_max_drawdown": round(worst_dd, 8),
        "avg_trade_count": round(avg_trades, 4),
        "fold_count": len(rows),
        "score": round(score, 8),
        "passes_gate": passes,
    }


def _summary_key(row: dict[str, object]) -> str:
    candidate_id = str(row["candidate_id"])
    symbol = str(row.get("symbol", ""))
    if symbol and "::" not in candidate_id:
        return f"{candidate_id}::{symbol}"
    return candidate_id


def _base_candidate_id(row: dict[str, object]) -> str:
    return str(row["candidate_id"]).split("::", 1)[0]


def _dry_run_readiness_row(summary: dict[str, object], dry_rows: list[dict[str, object]], *, group: str) -> dict[str, object]:
    base_id = _base_candidate_id(summary)
    symbol = str(summary.get("symbol", ""))
    rows = [
        row
        for row in dry_rows
        if str(row["candidate_id"]) == base_id and (not symbol or str(row["symbol"]) == symbol)
    ]
    if not rows:
        return {
            "group": group,
            "candidate_id": _summary_key(summary),
            "base_candidate_id": base_id,
            "scope": summary.get("scope", ""),
            "symbol": symbol,
            "dry_run_row_count": 0,
            "dry_positive_ratio": 0.0,
            "dry_avg_net_pnl": 0.0,
            "dry_worst_net_pnl": 0.0,
            "dry_worst_drawdown": 1.0,
            "dry_avg_trade_count": 0.0,
            "dry_run_ready": False,
            "readiness_decision": "no_dry_run_rows",
        }

    net = [float(row["net_pnl"]) for row in rows]
    drawdowns = [float(row["max_drawdown"]) for row in rows]
    trades = [int(row["trade_count"]) for row in rows]
    positive_ratio = sum(1 for value in net if value > 0) / len(net)
    avg_net = sum(net) / len(net)
    worst_net = min(net)
    worst_dd = max(drawdowns)
    avg_trades = sum(trades) / len(trades)
    ready = avg_net > 0 and positive_ratio >= 0.5 and worst_dd <= 0.10 and avg_trades >= 1
    if ready:
        decision = "ready_for_parallel_paper_dry_run"
    elif avg_trades < 1:
        decision = "strategy_review_no_recent_trades"
    elif avg_net <= 0 or positive_ratio < 0.5:
        decision = "strategy_review_negative_recent_dry_run"
    else:
        decision = "strategy_review_drawdown_limit"
    return {
        "group": group,
        "candidate_id": _summary_key(summary),
        "base_candidate_id": base_id,
        "scope": summary.get("scope", ""),
        "symbol": symbol,
        "dry_run_row_count": len(rows),
        "dry_positive_ratio": round(positive_ratio, 6),
        "dry_avg_net_pnl": round(avg_net, 8),
        "dry_worst_net_pnl": round(worst_net, 8),
        "dry_worst_drawdown": round(worst_dd, 8),
        "dry_avg_trade_count": round(avg_trades, 4),
        "dry_run_ready": ready,
        "readiness_decision": decision,
    }


def _trade(side: str, bar: MinuteBar, price: float, quantity: float, fee: float) -> Trade:
    return Trade(side=side, symbol=bar.symbol, timestamp=bar.timestamp.isoformat(), price=round(price, 8), quantity=round(quantity, 8), fee=round(fee, 8))
