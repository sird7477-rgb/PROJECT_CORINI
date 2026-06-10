from __future__ import annotations

from dataclasses import dataclass

from corini.data import MinuteBar
from corini.strategy import Signal, SmaCrossStrategy
from corini.validator import validate_1m_bars


CONSERVATIVE_FEE_BPS = 10.0
CONSERVATIVE_SLIPPAGE_BPS = 10.0


@dataclass(frozen=True)
class BacktestConfig:
    start_equity: float = 100.0
    fee_bps: float = CONSERVATIVE_FEE_BPS
    slippage_bps: float = CONSERVATIVE_SLIPPAGE_BPS

    def __post_init__(self) -> None:
        if self.start_equity <= 0:
            raise ValueError("start_equity must be positive")
        if self.fee_bps < 0 or self.slippage_bps < 0:
            raise ValueError("fee_bps and slippage_bps must be non-negative")


@dataclass(frozen=True)
class Trade:
    side: str
    symbol: str
    timestamp: str
    price: float
    quantity: float
    fee: float


def run_backtest(
    bars: list[MinuteBar],
    *,
    strategy: SmaCrossStrategy | None = None,
    config: BacktestConfig | None = None,
) -> dict[str, object]:
    validated = sorted(validate_1m_bars(bars), key=lambda bar: (bar.symbol, bar.timestamp))
    active_strategy = strategy or SmaCrossStrategy()
    active_config = config or BacktestConfig()
    fee_rate = active_config.fee_bps / 10_000
    slippage_rate = active_config.slippage_bps / 10_000

    cash = active_config.start_equity
    quantity = 0.0
    cost_basis = 0.0
    realized_gross_pnl = 0.0
    fees_paid = 0.0
    peak_equity = active_config.start_equity
    max_drawdown = 0.0
    trades: list[Trade] = []

    for bar in validated:
        signal = active_strategy.on_bar(bar)
        if signal == Signal.BUY and quantity == 0.0:
            execution_price = bar.close * (1 + slippage_rate)
            quantity = cash / (execution_price * (1 + fee_rate))
            notional = quantity * execution_price
            fee = notional * fee_rate
            cash -= notional + fee
            cost_basis = notional
            fees_paid += fee
            trades.append(_trade("buy", bar, execution_price, quantity, fee))
        elif signal == Signal.SELL and quantity > 0.0:
            execution_price = bar.close * (1 - slippage_rate)
            notional = quantity * execution_price
            fee = notional * fee_rate
            cash += notional - fee
            realized_gross_pnl += notional - cost_basis
            fees_paid += fee
            trades.append(_trade("sell", bar, execution_price, quantity, fee))
            quantity = 0.0
            cost_basis = 0.0

        market_value = quantity * bar.close
        equity = cash + market_value
        peak_equity = max(peak_equity, equity)
        if peak_equity > 0:
            max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)

    if quantity > 0.0:
        last_bar = validated[-1]
        execution_price = last_bar.close * (1 - slippage_rate)
        notional = quantity * execution_price
        fee = notional * fee_rate
        cash += notional - fee
        realized_gross_pnl += notional - cost_basis
        fees_paid += fee
        trades.append(_trade("sell", last_bar, execution_price, quantity, fee))
        quantity = 0.0

    end_equity = cash
    return {
        "trade_count": len(trades),
        "gross_pnl": round(realized_gross_pnl, 8),
        "net_pnl": round(end_equity - active_config.start_equity, 8),
        "max_drawdown": round(max_drawdown, 8),
        "start_equity": round(active_config.start_equity, 8),
        "end_equity": round(end_equity, 8),
        "fee_bps": active_config.fee_bps,
        "slippage_bps": active_config.slippage_bps,
        "fees_paid": round(fees_paid, 8),
        "trades": [trade.__dict__ for trade in trades],
    }


def _trade(side: str, bar: MinuteBar, price: float, quantity: float, fee: float) -> Trade:
    return Trade(
        side=side,
        symbol=bar.symbol,
        timestamp=bar.timestamp.isoformat(),
        price=round(price, 8),
        quantity=round(quantity, 8),
        fee=round(fee, 8),
    )
