from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RiskConfig:
    risk_fraction_per_trade: float = 0.02
    max_position_notional: float = 50.0
    stop_loss_pct: float = 0.02
    take_profit_pct: float = 0.04
    max_hold_bars: int = 60

    def __post_init__(self) -> None:
        if not 0 < self.risk_fraction_per_trade <= 1:
            raise ValueError("risk_fraction_per_trade must be in (0, 1]")
        if self.max_position_notional <= 0:
            raise ValueError("max_position_notional must be positive")
        if not 0 < self.stop_loss_pct < 1:
            raise ValueError("stop_loss_pct must be in (0, 1)")
        if self.take_profit_pct <= 0:
            raise ValueError("take_profit_pct must be positive")
        if self.max_hold_bars <= 0:
            raise ValueError("max_hold_bars must be positive")


def position_notional_for_risk(*, equity: float, cash: float, risk_config: RiskConfig) -> float:
    if equity <= 0 or cash <= 0:
        return 0.0

    risk_budget = equity * risk_config.risk_fraction_per_trade
    stop_based_notional = risk_budget / risk_config.stop_loss_pct
    return max(0.0, min(cash, risk_config.max_position_notional, stop_based_notional))
