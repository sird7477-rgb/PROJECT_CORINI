from __future__ import annotations

from dataclasses import dataclass

from corini.backtest import BacktestConfig, Trade
from corini.data import MinuteBar
from corini.validator import validate_1m_bars


@dataclass(frozen=True)
class GridConfig:
    lower_price: float = 98.0
    upper_price: float = 104.0
    grid_count: int = 7
    order_notional: float = 10.0
    max_inventory_notional: float = 50.0

    def __post_init__(self) -> None:
        if self.lower_price <= 0:
            raise ValueError("lower_price must be positive")
        if self.upper_price <= self.lower_price:
            raise ValueError("upper_price must be greater than lower_price")
        if self.grid_count < 2:
            raise ValueError("grid_count must be at least 2")
        if self.order_notional <= 0:
            raise ValueError("order_notional must be positive")
        if self.max_inventory_notional <= 0:
            raise ValueError("max_inventory_notional must be positive")


@dataclass
class GridSlot:
    quantity: float
    cost_notional: float
    buy_price: float


def run_grid_backtest(
    bars: list[MinuteBar],
    *,
    config: BacktestConfig | None = None,
    grid_config: GridConfig | None = None,
) -> dict[str, object]:
    validated = sorted(validate_1m_bars(bars), key=lambda bar: (bar.symbol, bar.timestamp))
    if not validated:
        raise ValueError("bars must not be empty")

    active_config = config or BacktestConfig()
    active_grid_config = grid_config or GridConfig()
    fee_rate = active_config.fee_bps / 10_000
    slippage_rate = active_config.slippage_bps / 10_000
    grid_prices = _grid_prices(active_grid_config)

    cash = active_config.start_equity
    realized_gross_pnl = 0.0
    fees_paid = 0.0
    peak_equity = active_config.start_equity
    max_drawdown = 0.0
    slots: dict[int, GridSlot] = {}
    trades: list[Trade] = []
    skipped_buys = 0

    for bar in validated:
        for index, buy_level in enumerate(grid_prices[:-1]):
            sell_level = grid_prices[index + 1]
            slot = slots.get(index)
            if slot is None and bar.low <= buy_level:
                if _inventory_notional(slots) + active_grid_config.order_notional > active_grid_config.max_inventory_notional:
                    skipped_buys += 1
                    continue
                cash_to_spend = min(active_grid_config.order_notional, cash)
                if cash_to_spend <= 0:
                    skipped_buys += 1
                    continue
                execution_price = buy_level * (1 + slippage_rate)
                quantity = cash_to_spend / (execution_price * (1 + fee_rate))
                notional = quantity * execution_price
                fee = notional * fee_rate
                cash -= notional + fee
                fees_paid += fee
                slots[index] = GridSlot(quantity=quantity, cost_notional=notional, buy_price=execution_price)
                trades.append(_trade("buy", bar, execution_price, quantity, fee))
            elif slot is not None and bar.high >= sell_level:
                execution_price = sell_level * (1 - slippage_rate)
                notional = slot.quantity * execution_price
                fee = notional * fee_rate
                cash += notional - fee
                realized_gross_pnl += notional - slot.cost_notional
                fees_paid += fee
                trades.append(_trade("sell", bar, execution_price, slot.quantity, fee))
                del slots[index]

        market_value = sum(slot.quantity * bar.close for slot in slots.values())
        equity = cash + market_value
        peak_equity = max(peak_equity, equity)
        if peak_equity > 0:
            max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)

    last_close = validated[-1].close
    ending_inventory_value = sum(slot.quantity * last_close for slot in slots.values())
    end_equity = cash + ending_inventory_value
    gross_pnl = realized_gross_pnl + ending_inventory_value - _inventory_cost(slots)
    return {
        "strategy": "grid",
        "trade_count": len(trades),
        "gross_pnl": round(gross_pnl, 8),
        "net_pnl": round(end_equity - active_config.start_equity, 8),
        "max_drawdown": round(max_drawdown, 8),
        "start_equity": round(active_config.start_equity, 8),
        "end_equity": round(end_equity, 8),
        "fee_bps": active_config.fee_bps,
        "slippage_bps": active_config.slippage_bps,
        "fees_paid": round(fees_paid, 8),
        "lower_price": active_grid_config.lower_price,
        "upper_price": active_grid_config.upper_price,
        "grid_count": active_grid_config.grid_count,
        "grid_order_notional": active_grid_config.order_notional,
        "max_inventory_notional": active_grid_config.max_inventory_notional,
        "open_grid_slots": len(slots),
        "ending_inventory_value": round(ending_inventory_value, 8),
        "remaining_cash": round(cash, 8),
        "skipped_buys": skipped_buys,
        "trades": [trade.__dict__ for trade in trades],
    }


def _grid_prices(config: GridConfig) -> list[float]:
    step = (config.upper_price - config.lower_price) / (config.grid_count - 1)
    return [config.lower_price + step * index for index in range(config.grid_count)]


def _inventory_notional(slots: dict[int, GridSlot]) -> float:
    return sum(slot.cost_notional for slot in slots.values())


def _inventory_cost(slots: dict[int, GridSlot]) -> float:
    return sum(slot.cost_notional for slot in slots.values())


def _trade(side: str, bar: MinuteBar, price: float, quantity: float, fee: float) -> Trade:
    return Trade(
        side=side,
        symbol=bar.symbol,
        timestamp=bar.timestamp.isoformat(),
        price=round(price, 8),
        quantity=round(quantity, 8),
        fee=round(fee, 8),
    )
