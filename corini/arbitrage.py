from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from corini.data import MinuteBar
from corini.validator import validate_1m_bars


@dataclass(frozen=True)
class CrossVenueBar:
    symbol: str
    timestamp: datetime
    domestic_price: float
    foreign_price: float
    fx_rate: float
    premium_pct: float
    source: str
    ingested_at: datetime


@dataclass(frozen=True)
class ArbitrageScanConfig:
    entry_threshold_pct: float = 1.0
    exit_threshold_pct: float = 0.2

    def __post_init__(self) -> None:
        if self.entry_threshold_pct <= 0:
            raise ValueError("entry_threshold_pct must be positive")
        if self.exit_threshold_pct < 0:
            raise ValueError("exit_threshold_pct must be non-negative")
        if self.exit_threshold_pct >= self.entry_threshold_pct:
            raise ValueError("exit_threshold_pct must be lower than entry_threshold_pct")


def generate_synthetic_cross_venue_bars(
    bars: list[MinuteBar],
    *,
    fx_rate: float = 1300.0,
    base_premium_pct: float = 0.4,
    premium_amplitude_pct: float = 1.2,
) -> list[CrossVenueBar]:
    if fx_rate <= 0:
        raise ValueError("fx_rate must be positive")

    validated = validate_1m_bars(bars)
    cross_venue_bars: list[CrossVenueBar] = []
    for index, bar in enumerate(validated):
        premium_pct = base_premium_pct + math.sin(index / 11.0) * premium_amplitude_pct
        foreign_price = bar.close
        domestic_price = foreign_price * fx_rate * (1 + premium_pct / 100)
        cross_venue_bars.append(
            CrossVenueBar(
                symbol=bar.symbol,
                timestamp=bar.timestamp,
                domestic_price=round(domestic_price, 8),
                foreign_price=round(foreign_price, 8),
                fx_rate=round(fx_rate, 8),
                premium_pct=round(premium_pct, 8),
                source="synthetic-cross-venue",
                ingested_at=bar.ingested_at,
            )
        )
    return cross_venue_bars


def scan_arbitrage_premium(
    cross_venue_bars: list[CrossVenueBar],
    *,
    config: ArbitrageScanConfig | None = None,
) -> dict[str, object]:
    if not cross_venue_bars:
        raise ValueError("cross_venue_bars must not be empty")

    active_config = config or ArbitrageScanConfig()
    premiums = [bar.premium_pct for bar in cross_venue_bars]
    entry_candidates = [bar for bar in cross_venue_bars if bar.premium_pct >= active_config.entry_threshold_pct]
    exit_candidates = [bar for bar in cross_venue_bars if abs(bar.premium_pct) <= active_config.exit_threshold_pct]
    return {
        "mode": "analysis_only",
        "strategy": "arbitrage-scan",
        "warning": "synthetic premium scan only; not executable arbitrage or live readiness evidence",
        "bar_count": len(cross_venue_bars),
        "entry_threshold_pct": active_config.entry_threshold_pct,
        "exit_threshold_pct": active_config.exit_threshold_pct,
        "entry_candidate_count": len(entry_candidates),
        "exit_candidate_count": len(exit_candidates),
        "min_premium_pct": round(min(premiums), 8),
        "max_premium_pct": round(max(premiums), 8),
        "mean_premium_pct": round(sum(premiums) / len(premiums), 8),
        "first_entry_timestamp": entry_candidates[0].timestamp.isoformat() if entry_candidates else "",
        "last_entry_timestamp": entry_candidates[-1].timestamp.isoformat() if entry_candidates else "",
    }
