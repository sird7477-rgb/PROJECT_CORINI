from __future__ import annotations

from corini.backtest import BacktestConfig, run_backtest
from corini.data import MinuteBar
from corini.dca import DcaConfig, run_dca_backtest
from corini.grid import GridConfig, run_grid_backtest
from corini.risk import RiskConfig
from corini.strategy import SmaCrossStrategy
from corini.swing import SwingConfig, run_swing_backtest


def compare_phase1_strategies(
    bars: list[MinuteBar],
    *,
    config: BacktestConfig,
    dca_config: DcaConfig,
    swing_config: SwingConfig,
    risk_config: RiskConfig,
    grid_config: GridConfig,
) -> dict[str, object]:
    reports = [
        _with_strategy("sma-cross", run_backtest(bars, strategy=SmaCrossStrategy(), config=config)),
        run_dca_backtest(bars, config=config, dca_config=dca_config),
        run_swing_backtest(bars, config=config, swing_config=swing_config, risk_config=risk_config),
        run_grid_backtest(bars, config=config, grid_config=grid_config),
    ]
    summary = [
        {
            "strategy": report["strategy"],
            "trade_count": report["trade_count"],
            "gross_pnl": report["gross_pnl"],
            "net_pnl": report["net_pnl"],
            "max_drawdown": report["max_drawdown"],
            "end_equity": report["end_equity"],
            "fees_paid": report["fees_paid"],
        }
        for report in reports
    ]
    best_by_net_pnl = max(summary, key=lambda row: float(row["net_pnl"]))
    lowest_drawdown = min(summary, key=lambda row: float(row["max_drawdown"]))
    return {
        "mode": "analysis_only",
        "warning": "local backtest comparison only; not live readiness or profitability evidence",
        "start_equity": config.start_equity,
        "fee_bps": config.fee_bps,
        "slippage_bps": config.slippage_bps,
        "strategy_count": len(summary),
        "best_by_net_pnl": best_by_net_pnl["strategy"],
        "lowest_drawdown": lowest_drawdown["strategy"],
        "strategies": summary,
        "reports": reports,
    }


def _with_strategy(strategy: str, report: dict[str, object]) -> dict[str, object]:
    return {"strategy": strategy, **report}
