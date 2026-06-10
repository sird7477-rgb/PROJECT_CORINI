from __future__ import annotations

from dataclasses import dataclass

from corini.backtest import BacktestConfig, Trade
from corini.data import MinuteBar
from corini.risk import RiskConfig, position_notional_for_risk
from corini.validator import validate_1m_bars


@dataclass(frozen=True)
class SwingConfig:
    trend_window: int = 20

    def __post_init__(self) -> None:
        if self.trend_window <= 1:
            raise ValueError("trend_window must be greater than 1")


def run_swing_backtest(
    bars: list[MinuteBar],
    *,
    config: BacktestConfig | None = None,
    swing_config: SwingConfig | None = None,
    risk_config: RiskConfig | None = None,
) -> dict[str, object]:
    validated = sorted(validate_1m_bars(bars), key=lambda bar: (bar.symbol, bar.timestamp))
    if not validated:
        raise ValueError("bars must not be empty")

    active_config = config or BacktestConfig()
    active_swing_config = swing_config or SwingConfig()
    active_risk_config = risk_config or RiskConfig()
    fee_rate = active_config.fee_bps / 10_000
    slippage_rate = active_config.slippage_bps / 10_000

    cash = active_config.start_equity
    quantity = 0.0
    entry_notional = 0.0
    entry_index = 0
    stop_price = 0.0
    take_profit_price = 0.0
    realized_gross_pnl = 0.0
    fees_paid = 0.0
    peak_equity = active_config.start_equity
    max_drawdown = 0.0
    closes: list[float] = []
    trades: list[Trade] = []
    exit_reasons: list[str] = []

    for index, bar in enumerate(validated):
        signal_entry = _crossed_above_trend(closes, bar.close, active_swing_config.trend_window)
        closes.append(bar.close)

        if quantity == 0.0 and signal_entry:
            equity = cash
            order_notional = position_notional_for_risk(
                equity=equity,
                cash=cash,
                risk_config=active_risk_config,
            )
            if order_notional > 0:
                execution_price = bar.close * (1 + slippage_rate)
                acquired_quantity = order_notional / (execution_price * (1 + fee_rate))
                notional = acquired_quantity * execution_price
                fee = notional * fee_rate
                cash -= notional + fee
                quantity = acquired_quantity
                entry_notional = notional
                entry_index = index
                stop_price = execution_price * (1 - active_risk_config.stop_loss_pct)
                take_profit_price = execution_price * (1 + active_risk_config.take_profit_pct)
                fees_paid += fee
                trades.append(_trade("buy", bar, execution_price, quantity, fee))
        elif quantity > 0.0:
            exit_reason = _exit_reason(
                bar=bar,
                index=index,
                entry_index=entry_index,
                stop_price=stop_price,
                take_profit_price=take_profit_price,
                max_hold_bars=active_risk_config.max_hold_bars,
            )
            if exit_reason is not None:
                execution_price = bar.close * (1 - slippage_rate)
                notional = quantity * execution_price
                fee = notional * fee_rate
                cash += notional - fee
                realized_gross_pnl += notional - entry_notional
                fees_paid += fee
                trades.append(_trade("sell", bar, execution_price, quantity, fee))
                exit_reasons.append(exit_reason)
                quantity = 0.0
                entry_notional = 0.0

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
        realized_gross_pnl += notional - entry_notional
        fees_paid += fee
        trades.append(_trade("sell", last_bar, execution_price, quantity, fee))
        exit_reasons.append("end_of_data")

    end_equity = cash
    return {
        "strategy": "swing",
        "trade_count": len(trades),
        "gross_pnl": round(realized_gross_pnl, 8),
        "net_pnl": round(end_equity - active_config.start_equity, 8),
        "max_drawdown": round(max_drawdown, 8),
        "start_equity": round(active_config.start_equity, 8),
        "end_equity": round(end_equity, 8),
        "fee_bps": active_config.fee_bps,
        "slippage_bps": active_config.slippage_bps,
        "fees_paid": round(fees_paid, 8),
        "trend_window": active_swing_config.trend_window,
        "risk_fraction_per_trade": active_risk_config.risk_fraction_per_trade,
        "max_position_notional": active_risk_config.max_position_notional,
        "stop_loss_pct": active_risk_config.stop_loss_pct,
        "take_profit_pct": active_risk_config.take_profit_pct,
        "max_hold_bars": active_risk_config.max_hold_bars,
        "exit_reasons": exit_reasons,
        "trades": [trade.__dict__ for trade in trades],
    }


def _crossed_above_trend(previous_closes: list[float], close: float, trend_window: int) -> bool:
    if len(previous_closes) < trend_window:
        return False

    previous_trend = sum(previous_closes[-trend_window:]) / trend_window
    current_window = [*previous_closes[-(trend_window - 1) :], close]
    current_trend = sum(current_window) / trend_window
    previous_close = previous_closes[-1]
    return previous_close <= previous_trend and close > current_trend


def _exit_reason(
    *,
    bar: MinuteBar,
    index: int,
    entry_index: int,
    stop_price: float,
    take_profit_price: float,
    max_hold_bars: int,
) -> str | None:
    if bar.low <= stop_price:
        return "stop_loss"
    if bar.high >= take_profit_price:
        return "take_profit"
    if index - entry_index >= max_hold_bars:
        return "max_hold"
    return None


def _trade(side: str, bar: MinuteBar, price: float, quantity: float, fee: float) -> Trade:
    return Trade(
        side=side,
        symbol=bar.symbol,
        timestamp=bar.timestamp.isoformat(),
        price=round(price, 8),
        quantity=round(quantity, 8),
        fee=round(fee, 8),
    )
