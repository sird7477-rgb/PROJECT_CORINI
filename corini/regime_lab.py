from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from corini.backtest import BacktestConfig
from corini.data import MinuteBar
from corini.strategy_lab import LabCandidate, _entry_signal, _exit_signal, default_lab_candidates, run_lab_candidate
from corini.strategy_lab_charts import load_resampled_csv_bars


REGIMES = ("trend_up", "trend_down", "range", "high_volatility", "capitulation", "breakout", "dead_market")


def run_regime_adaptive_lab(
    *,
    catalog: dict[str, object],
    candidate_report: dict[str, object],
    config: BacktestConfig,
    output_dir: Path,
    catalog_symbol_offset: int = 0,
    catalog_max_symbols: int | None = None,
) -> dict[str, object]:
    output_dir.mkdir(parents=True, exist_ok=True)
    symbol_paths = _catalog_symbol_paths(catalog)
    candidates = {candidate.candidate_id: candidate for candidate in default_lab_candidates()}
    paper_rows = [row for row in candidate_report.get("paper_candidates", []) if isinstance(row, dict)]
    regime_summary = _classify_catalog_regimes(catalog, symbol_offset=catalog_symbol_offset, max_symbols=catalog_max_symbols)
    comparison_rows: list[dict[str, object]] = []
    regime_rows: list[dict[str, object]] = []
    blocked_rows: list[dict[str, object]] = []

    for row in paper_rows:
        candidate_id = str(row["candidate_id"])
        base_id = str(row["base_candidate_id"])
        symbol = str(row["symbol"])
        candidate = candidates[base_id]
        bars = load_resampled_csv_bars(
            symbol_paths[symbol],
            symbol=symbol,
            timeframe_minutes=candidate.timeframe_minutes,
        )
        labels = classify_regimes(bars)
        baseline = run_lab_candidate(candidate, bars, config=config)
        adaptive, blocked = run_regime_adaptive_candidate(candidate, bars, labels, config=config)
        comparison_rows.append(_comparison_row(candidate_id, symbol, candidate, baseline, adaptive, blocked))
        regime_rows.extend(_candidate_regime_rows(candidate_id, labels, baseline, adaptive))
        blocked_rows.extend(blocked)

    report = {
        "mode": "analysis_only",
        "warning": "regime-adaptive analysis only; not live readiness or order execution",
        "catalog_symbol_count": int(catalog.get("collected_symbol_count", 0)),
        "catalog_symbol_offset": catalog_symbol_offset,
        "catalog_classified_symbol_count": sum(1 for row in regime_summary if row.get("symbol") != "__ALL__"),
        "paper_candidate_count": len(paper_rows),
        "maintained_candidate_count": sum(1 for row in comparison_rows if bool(row["maintained_paper_candidate"])),
        "decision": "maintain_parallel_paper_dry_run" if sum(1 for row in comparison_rows if bool(row["maintained_paper_candidate"])) >= len(paper_rows) else "fallback_to_strategy_review",
        "comparison_rows": comparison_rows,
        "candidate_regime_rows": regime_rows,
        "blocked_rows": blocked_rows,
        "catalog_regime_summary": regime_summary,
    }
    write_regime_adaptive_reports(report, output_dir)
    return report


def combine_regime_adaptive_reports(reports: list[dict[str, object]], output_dir: Path) -> dict[str, object]:
    output_dir.mkdir(parents=True, exist_ok=True)
    first = reports[0]
    regime_rows: list[dict[str, object]] = []
    for report in reports:
        regime_rows.extend([row for row in report.get("catalog_regime_summary", []) if isinstance(row, dict) and row.get("symbol") != "__ALL__"])
    totals: Counter[str] = Counter()
    for row in regime_rows:
        for regime in REGIMES:
            totals[regime] += int(row.get(regime, 0))
    regime_rows.append({"symbol": "__ALL__", "bar_count_4h": sum(totals.values()), **{regime: totals.get(regime, 0) for regime in REGIMES}, "dominant_regime": totals.most_common(1)[0][0] if totals else ""})
    combined = {
        "mode": "analysis_only",
        "warning": "combined regime-adaptive analysis only; not live readiness or order execution",
        "catalog_symbol_count": first.get("catalog_symbol_count", len(regime_rows) - 1),
        "catalog_symbol_offset": 0,
        "catalog_classified_symbol_count": len(regime_rows) - 1,
        "paper_candidate_count": first.get("paper_candidate_count", 0),
        "maintained_candidate_count": first.get("maintained_candidate_count", 0),
        "decision": first.get("decision", "fallback_to_strategy_review"),
        "comparison_rows": first.get("comparison_rows", []),
        "candidate_regime_rows": first.get("candidate_regime_rows", []),
        "blocked_rows": first.get("blocked_rows", []),
        "catalog_regime_summary": regime_rows,
    }
    write_regime_adaptive_reports(combined, output_dir)
    return combined


def classify_regimes(bars: list[MinuteBar]) -> list[str]:
    labels: list[str] = []
    for index, bar in enumerate(bars):
        if index < 36:
            labels.append("dead_market")
            continue
        prev = bars[index - 1]
        ret_1 = bar.close / prev.close - 1
        ret_6 = bar.close / bars[index - 6].close - 1
        ret_12 = bar.close / bars[index - 12].close - 1
        ret_36 = bar.close / bars[index - 36].close - 1
        avg_volume = sum(item.quote_volume for item in bars[index - 24 : index]) / 24
        avg_abs_ret = sum(abs(bars[i].close / bars[i - 1].close - 1) for i in range(index - 23, index + 1)) / 24
        high_24 = max(item.high for item in bars[index - 24 : index])

        if avg_volume > 0 and bar.quote_volume < avg_volume * 0.18 and avg_abs_ret < 0.004:
            labels.append("dead_market")
        elif ret_6 <= -0.09 or ret_12 <= -0.12:
            labels.append("capitulation")
        elif avg_volume > 0 and bar.close > high_24 and bar.quote_volume >= avg_volume * 1.6:
            labels.append("breakout")
        elif avg_abs_ret >= 0.035:
            labels.append("high_volatility")
        elif ret_12 > 0.06 and ret_36 > 0.04:
            labels.append("trend_up")
        elif ret_12 < -0.06 and ret_36 < -0.04:
            labels.append("trend_down")
        else:
            labels.append("range")
    return labels


def run_regime_adaptive_candidate(
    candidate: LabCandidate,
    bars: list[MinuteBar],
    labels: list[str],
    *,
    config: BacktestConfig,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    fee_rate = config.fee_bps / 10_000
    slippage_rate = config.slippage_bps / 10_000
    cash = config.start_equity
    quantity = 0.0
    entry_notional = 0.0
    entry_index = 0
    fees_paid = 0.0
    peak_equity = config.start_equity
    max_drawdown = 0.0
    trades: list[dict[str, object]] = []
    blocked: list[dict[str, object]] = []

    for index, bar in enumerate(bars):
        if quantity == 0.0 and _entry_signal(candidate, bars, index):
            regime = labels[index]
            if _regime_allows(candidate, regime):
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
                    trades.append({"side": "buy", "timestamp": bar.timestamp.isoformat(), "price": round(price, 8), "regime": regime})
            else:
                proxy = _blocked_trade_proxy(candidate, bars, index, config=config)
                blocked.append(
                    {
                        "candidate_id": candidate.candidate_id,
                        "symbol": bar.symbol,
                        "timestamp": bar.timestamp.isoformat(),
                        "blocked_regime": regime,
                        "proxy_net_pnl": proxy["net_pnl"],
                        "proxy_exit_index": proxy["exit_index"],
                        "avoided_loss": float(proxy["net_pnl"]) < 0,
                    }
                )
        elif quantity > 0.0 and _exit_signal(candidate, bars, index, entry_index):
            price = bar.close * (1 - slippage_rate)
            notional = quantity * price
            fee = notional * fee_rate
            cash += notional - fee
            fees_paid += fee
            trades.append({"side": "sell", "timestamp": bar.timestamp.isoformat(), "price": round(price, 8), "regime": labels[index]})
            quantity = 0.0
            entry_notional = 0.0

        equity = cash + quantity * bar.close
        peak_equity = max(peak_equity, equity)
        if peak_equity > 0:
            max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)

    if quantity > 0.0 and bars:
        last = bars[-1]
        price = last.close * (1 - slippage_rate)
        notional = quantity * price
        fee = notional * fee_rate
        cash += notional - fee
        fees_paid += fee
        trades.append({"side": "sell", "timestamp": last.timestamp.isoformat(), "price": round(price, 8), "regime": labels[-1]})

    return (
        {
            "strategy": candidate.family,
            "trade_count": len(trades),
            "net_pnl": round(cash - config.start_equity, 8),
            "max_drawdown": round(max_drawdown, 8),
            "start_equity": config.start_equity,
            "end_equity": round(cash, 8),
            "fee_bps": config.fee_bps,
            "slippage_bps": config.slippage_bps,
            "fees_paid": round(fees_paid, 8),
            "trades": trades,
        },
        blocked,
    )


def write_regime_adaptive_reports(report: dict[str, object], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": output_dir / "regime-adaptive-report.json",
        "comparison_csv": output_dir / "regime-adaptive-comparison.csv",
        "candidate_regime_csv": output_dir / "candidate-regime-performance.csv",
        "blocked_csv": output_dir / "blocked-entry-analysis.csv",
        "catalog_regime_csv": output_dir / "catalog-regime-summary.csv",
        "summary": output_dir / "regime-adaptive-summary.txt",
    }
    paths["json"].write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    _write_csv(paths["comparison_csv"], list(report["comparison_rows"]))
    _write_csv(paths["candidate_regime_csv"], list(report["candidate_regime_rows"]))
    _write_csv(paths["blocked_csv"], list(report["blocked_rows"]))
    _write_csv(paths["catalog_regime_csv"], list(report["catalog_regime_summary"]))
    paths["summary"].write_text(
        "\n".join(
            [
                f"mode: {report['mode']}",
                f"decision: {report['decision']}",
                f"catalog_symbol_count: {report['catalog_symbol_count']}",
                f"paper_candidate_count: {report['paper_candidate_count']}",
                f"maintained_candidate_count: {report['maintained_candidate_count']}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return paths


def _regime_allows(candidate: LabCandidate, regime: str) -> bool:
    if candidate.family == "mean_reversion":
        return regime in {"capitulation", "high_volatility", "range", "trend_down"}
    if candidate.family == "breakout":
        return regime in {"breakout", "trend_up"}
    if candidate.family == "momentum":
        return regime in {"trend_up", "breakout"}
    if candidate.family == "pullback":
        return regime in {"trend_up", "range"}
    return regime not in {"trend_down", "dead_market"}


def _blocked_trade_proxy(candidate: LabCandidate, bars: list[MinuteBar], entry_index: int, *, config: BacktestConfig) -> dict[str, object]:
    fee_rate = config.fee_bps / 10_000
    slippage_rate = config.slippage_bps / 10_000
    entry = bars[entry_index]
    buy_price = entry.close * (1 + slippage_rate)
    acquired = 25.0 / (buy_price * (1 + fee_rate))
    buy_notional = acquired * buy_price
    buy_fee = buy_notional * fee_rate
    exit_index = entry_index
    for index in range(entry_index + 1, len(bars)):
        exit_index = index
        if _exit_signal(candidate, bars, index, entry_index):
            break
    sell_price = bars[exit_index].close * (1 - slippage_rate)
    sell_notional = acquired * sell_price
    sell_fee = sell_notional * fee_rate
    return {
        "net_pnl": round(sell_notional - sell_fee - buy_notional - buy_fee, 8),
        "exit_index": exit_index,
    }


def _classify_catalog_regimes(catalog: dict[str, object], *, symbol_offset: int = 0, max_symbols: int | None = None) -> list[dict[str, object]]:
    rows = [row for row in catalog.get("symbols", []) if isinstance(row, dict)]
    rows = rows[symbol_offset:]
    if max_symbols is not None:
        rows = rows[:max_symbols]
    output: list[dict[str, object]] = []
    total_counts: Counter[str] = Counter()
    for row in rows:
        symbol = str(row["symbol"])
        bars = load_resampled_csv_bars(Path(str(row["market_data_csv"])), symbol=symbol, timeframe_minutes=240)
        counts = Counter(classify_regimes(bars))
        total_counts.update(counts)
        output.append(
            {
                "symbol": symbol,
                "bar_count_4h": len(bars),
                **{regime: counts.get(regime, 0) for regime in REGIMES},
                "dominant_regime": counts.most_common(1)[0][0] if counts else "",
            }
        )
    output.append({"symbol": "__ALL__", "bar_count_4h": sum(total_counts.values()), **{regime: total_counts.get(regime, 0) for regime in REGIMES}, "dominant_regime": total_counts.most_common(1)[0][0] if total_counts else ""})
    return output


def _comparison_row(
    candidate_id: str,
    symbol: str,
    candidate: LabCandidate,
    baseline: dict[str, object],
    adaptive: dict[str, object],
    blocked: list[dict[str, object]],
) -> dict[str, object]:
    blocked_count = len(blocked)
    avoided_loss_count = sum(1 for row in blocked if bool(row["avoided_loss"]))
    blocked_proxy_pnl = sum(float(row["proxy_net_pnl"]) for row in blocked)
    return {
        "candidate_id": candidate_id,
        "base_candidate_id": candidate.candidate_id,
        "family": candidate.family,
        "symbol": symbol,
        "baseline_net_pnl": baseline["net_pnl"],
        "adaptive_net_pnl": adaptive["net_pnl"],
        "net_pnl_delta": round(float(adaptive["net_pnl"]) - float(baseline["net_pnl"]), 8),
        "baseline_trade_count": baseline["trade_count"],
        "adaptive_trade_count": adaptive["trade_count"],
        "blocked_entry_count": blocked_count,
        "avoided_loss_count": avoided_loss_count,
        "loss_avoidance_ratio": round(avoided_loss_count / blocked_count, 6) if blocked_count else 0,
        "blocked_proxy_net_pnl": round(blocked_proxy_pnl, 8),
        "baseline_max_drawdown": baseline["max_drawdown"],
        "adaptive_max_drawdown": adaptive["max_drawdown"],
        "drawdown_delta": round(float(adaptive["max_drawdown"]) - float(baseline["max_drawdown"]), 8),
        "maintained_paper_candidate": float(adaptive["net_pnl"]) > 0 and float(adaptive["max_drawdown"]) <= 0.15 and int(adaptive["trade_count"]) >= 10,
    }


def _candidate_regime_rows(candidate_id: str, labels: list[str], baseline: dict[str, object], adaptive: dict[str, object]) -> list[dict[str, object]]:
    label_counts = Counter(labels)
    baseline_trades = Counter(trade.get("regime", "") for trade in baseline.get("trades", []) if isinstance(trade, dict))
    adaptive_trades = Counter(trade.get("regime", "") for trade in adaptive.get("trades", []) if isinstance(trade, dict))
    return [
        {
            "candidate_id": candidate_id,
            "regime": regime,
            "bar_count": label_counts.get(regime, 0),
            "baseline_trade_events": baseline_trades.get(regime, 0),
            "adaptive_trade_events": adaptive_trades.get(regime, 0),
        }
        for regime in REGIMES
    ]


def _catalog_symbol_paths(catalog: dict[str, object]) -> dict[str, Path]:
    return {str(row["symbol"]): Path(str(row["market_data_csv"])) for row in catalog.get("symbols", []) if isinstance(row, dict)}


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
