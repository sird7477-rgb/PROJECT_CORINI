from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from corini.backtest import CONSERVATIVE_FEE_BPS, CONSERVATIVE_SLIPPAGE_BPS, BacktestConfig
from corini.bithumb import BithumbPublicCandleAdapter
from corini.compare import compare_phase1_strategies
from corini.csv_data import build_data_quality_report
from corini.dca import DcaConfig
from corini.grid import GridConfig
from corini.market_data import MarketDataRequest, require_ready_market_data
from corini.normalization import fill_missing_1m_bars_with_previous_close
from corini.reports import (
    write_comparison_reports,
    write_data_quality_report,
    write_json_document,
    write_jsonl,
    write_market_data_csv,
)
from corini.risk import RiskConfig
from corini.swing import SwingConfig
from corini.upbit import UpbitPublicCandleAdapter


def collect_public_history_for_symbols(
    *,
    data_source: str,
    symbols: list[str],
    history_days: float,
    output_dir: Path,
    start_equity: float = 100.0,
    fee_bps: float = CONSERVATIVE_FEE_BPS,
    slippage_bps: float = CONSERVATIVE_SLIPPAGE_BPS,
    request_delay_seconds: float = 0.12,
    fill_missing_candles: bool = True,
    write_raw_payloads: bool = True,
    run_symbol_backtests: bool = True,
) -> dict[str, object]:
    if data_source not in {"bithumb-public", "upbit-public"}:
        raise ValueError("data_source must be bithumb-public or upbit-public")
    if not symbols:
        raise ValueError("symbols must not be empty")
    if history_days <= 0:
        raise ValueError("history_days must be positive")

    adapter = BithumbPublicCandleAdapter() if data_source == "bithumb-public" else UpbitPublicCandleAdapter()
    limit = int(history_days * 24 * 60)
    manifest: dict[str, object] = {
        "data_source": data_source,
        "history_days": history_days,
        "fee_bps": fee_bps,
        "slippage_bps": slippage_bps,
        "symbols": symbols,
        "limit_per_symbol": limit,
        "mode": "analysis_only",
        "warning": "read-only public market data collection; not paper/live readiness evidence",
        "write_raw_payloads": write_raw_payloads,
        "run_symbol_backtests": run_symbol_backtests,
        "runs": [],
        "failures": [],
    }

    try:
        market_metadata_path = write_json_document(
            adapter.fetch_markets(details=False),
            output_dir,
            f"raw-{data_source}-markets.json",
        )
        manifest["market_metadata"] = str(market_metadata_path)
    except Exception as exc:  # noqa: BLE001 - metadata failure is degraded but symbol candles can continue.
        manifest["market_metadata"] = None
        manifest["market_metadata_warning"] = str(exc)

    for symbol in symbols:
        try:
            symbol_dir = output_dir / symbol.replace("-", "_")
            request = MarketDataRequest(symbol=symbol, limit=limit)
            batch = adapter.fetch_recent_1m_bars(
                request,
                request_delay_seconds=request_delay_seconds,
                validate_continuity=not fill_missing_candles,
            )
            bars = batch.bars
            gap_filled_count = 0
            if fill_missing_candles:
                fill_result = fill_missing_1m_bars_with_previous_close(bars)
                bars = fill_result.bars[-request.limit:]
                gap_filled_count = sum(1 for bar in bars if "gap-filled" in bar.source)
                if len(bars) == request.limit:
                    require_ready_market_data(replace(batch, bars=bars), now=batch.fetched_at)
            else:
                require_ready_market_data(batch, now=batch.fetched_at)

            market_data_csv = write_market_data_csv(bars, symbol_dir)
            raw_candles_jsonl = None
            if write_raw_payloads and batch.raw_payloads is not None:
                raw_candles_jsonl = write_jsonl(batch.raw_payloads, symbol_dir, f"raw-{data_source}-candles.jsonl")
            quality_report = build_data_quality_report(
                bars,
                source=data_source,
                gap_filled_count=gap_filled_count,
            ).as_dict()
            quality_paths = write_data_quality_report(quality_report, symbol_dir)
            comparison: dict[str, object] | None = None
            comparison_paths: dict[str, Path] = {}
            if run_symbol_backtests:
                comparison = compare_phase1_strategies(
                    bars,
                    config=BacktestConfig(start_equity=start_equity, fee_bps=fee_bps, slippage_bps=slippage_bps),
                    dca_config=DcaConfig(),
                    swing_config=SwingConfig(),
                    risk_config=RiskConfig(),
                    grid_config=GridConfig(
                        lower_price=min(bar.low for bar in bars) * 0.98,
                        upper_price=max(bar.high for bar in bars) * 1.02,
                        grid_count=7,
                        order_notional=10.0,
                        max_inventory_notional=50.0,
                    ),
                )
                comparison_paths = write_comparison_reports(comparison, symbol_dir)
            manifest["runs"].append(
                {
                    "symbol": symbol,
                    "bar_count": quality_report["bar_count"],
                    "first_timestamp": quality_report["first_timestamp"],
                    "last_timestamp": quality_report["last_timestamp"],
                    "gap_filled_count": quality_report["gap_filled_count"],
                    "history_limited": len(bars) < request.limit,
                    "requested_bar_count": request.limit,
                    "market_data_csv": str(market_data_csv),
                    "raw_candles_jsonl": str(raw_candles_jsonl) if raw_candles_jsonl else None,
                    "data_quality_json": str(quality_paths["json"]),
                    "strategy_comparison_json": str(comparison_paths["json"]) if comparison_paths else None,
                    "best_by_net_pnl": comparison["best_by_net_pnl"] if comparison else None,
                    "lowest_drawdown": comparison["lowest_drawdown"] if comparison else None,
                }
            )
        except Exception as exc:  # noqa: BLE001 - symbol-level failure is persisted and the batch continues.
            manifest["failures"].append(
                {
                    "symbol": symbol,
                    "reason": str(exc),
                    "mode": "fail_closed_symbol_skipped",
                }
            )

    manifest_path = write_json_document(manifest, output_dir, "collection-manifest.json")
    manifest["manifest_path"] = str(manifest_path)
    write_json_document(manifest, output_dir, "collection-manifest.json")
    return manifest
