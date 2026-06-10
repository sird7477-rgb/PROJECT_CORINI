from __future__ import annotations

from dataclasses import dataclass

from corini.backtest import BacktestConfig, Trade
from corini.data import MinuteBar
from corini.validator import validate_1m_bars


@dataclass(frozen=True)
class DcaConfig:
    interval_minutes: int = 30
    order_notional: float = 10.0

    def __post_init__(self) -> None:
        if self.interval_minutes <= 0:
            raise ValueError("interval_minutes must be positive")
        if self.order_notional <= 0:
            raise ValueError("order_notional must be positive")


def run_dca_backtest(
    bars: list[MinuteBar],
    *,
    config: BacktestConfig | None = None,
    dca_config: DcaConfig | None = None,
) -> dict[str, object]:
    validated = sorted(validate_1m_bars(bars), key=lambda bar: (bar.symbol, bar.timestamp))
    if not validated:
        raise ValueError("bars must not be empty")

    active_config = config or BacktestConfig()
    active_dca_config = dca_config or DcaConfig()
    fee_rate = active_config.fee_bps / 10_000
    slippage_rate = active_config.slippage_bps / 10_000

    cash = active_config.start_equity
    quantity = 0.0
    cost_basis = 0.0
    fees_paid = 0.0
    peak_equity = active_config.start_equity
    max_drawdown = 0.0
    trades: list[Trade] = []

    for index, bar in enumerate(validated):
        if index % active_dca_config.interval_minutes == 0 and cash > 0:
            cash_to_spend = min(active_dca_config.order_notional, cash)
            execution_price = bar.close * (1 + slippage_rate)
            acquired_quantity = cash_to_spend / (execution_price * (1 + fee_rate))
            notional = acquired_quantity * execution_price
            fee = notional * fee_rate
            cash -= notional + fee
            quantity += acquired_quantity
            cost_basis += notional
            fees_paid += fee
            trades.append(
                Trade(
                    side="buy",
                    symbol=bar.symbol,
                    timestamp=bar.timestamp.isoformat(),
                    price=round(execution_price, 8),
                    quantity=round(acquired_quantity, 8),
                    fee=round(fee, 8),
                )
            )

        equity = cash + quantity * bar.close
        peak_equity = max(peak_equity, equity)
        if peak_equity > 0:
            max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)

    last_close = validated[-1].close
    market_value = quantity * last_close
    gross_pnl = market_value - cost_basis
    end_equity = cash + market_value
    return {
        "strategy": "dca",
        "trade_count": len(trades),
        "gross_pnl": round(gross_pnl, 8),
        "net_pnl": round(end_equity - active_config.start_equity, 8),
        "max_drawdown": round(max_drawdown, 8),
        "start_equity": round(active_config.start_equity, 8),
        "end_equity": round(end_equity, 8),
        "fee_bps": active_config.fee_bps,
        "slippage_bps": active_config.slippage_bps,
        "fees_paid": round(fees_paid, 8),
        "dca_interval_minutes": active_dca_config.interval_minutes,
        "dca_order_notional": active_dca_config.order_notional,
        "remaining_cash": round(cash, 8),
        "ending_quantity": round(quantity, 8),
        "trades": [trade.__dict__ for trade in trades],
    }
