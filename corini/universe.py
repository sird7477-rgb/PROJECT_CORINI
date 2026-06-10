from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from corini.data import MinuteBar


@dataclass(frozen=True)
class UniverseSelectionConfig:
    top_n: int = 50
    lookback_days: int = 7

    def __post_init__(self) -> None:
        if self.top_n <= 0:
            raise ValueError("top_n must be positive")
        if self.lookback_days <= 0:
            raise ValueError("lookback_days must be positive")


@dataclass(frozen=True)
class UniverseSelection:
    mode: str
    as_of: str
    lookback_days: int
    top_n: int
    symbols: tuple[str, ...]
    volume_by_symbol: dict[str, float]
    warning: str

    def as_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "as_of": self.as_of,
            "lookback_days": self.lookback_days,
            "top_n": self.top_n,
            "symbols": list(self.symbols),
            "volume_by_symbol": self.volume_by_symbol,
            "warning": self.warning,
        }


@dataclass(frozen=True)
class RollingUniverseSelection:
    mode: str
    start: str
    end: str
    rebalance_count: int
    lookback_days: int
    top_n: int
    entry_universes: dict[str, tuple[str, ...]]
    tracking_universe: tuple[str, ...]
    warning: str

    def as_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "start": self.start,
            "end": self.end,
            "rebalance_count": self.rebalance_count,
            "lookback_days": self.lookback_days,
            "top_n": self.top_n,
            "entry_universes": {
                timestamp: list(symbols)
                for timestamp, symbols in self.entry_universes.items()
            },
            "tracking_universe": list(self.tracking_universe),
            "warning": self.warning,
        }


def select_top_quote_volume_universe(
    bars: list[MinuteBar],
    *,
    as_of: datetime,
    config: UniverseSelectionConfig,
) -> UniverseSelection:
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")

    start = as_of - timedelta(days=config.lookback_days)
    volume_by_symbol: dict[str, float] = {}
    for bar in bars:
        if bar.timestamp >= as_of:
            continue
        if bar.timestamp < start:
            continue
        volume_by_symbol[bar.symbol] = volume_by_symbol.get(bar.symbol, 0.0) + bar.quote_volume

    ranked = sorted(volume_by_symbol.items(), key=lambda item: (-item[1], item[0]))
    selected = ranked[: config.top_n]
    return UniverseSelection(
        mode="point_in_time_quote_volume",
        as_of=as_of.isoformat(),
        lookback_days=config.lookback_days,
        top_n=config.top_n,
        symbols=tuple(symbol for symbol, _volume in selected),
        volume_by_symbol={symbol: round(volume, 8) for symbol, volume in selected},
        warning="selection uses only bars before as_of; do not use future full-period volume for historical backtests",
    )


def build_tracking_union_from_rebalances(
    bars: list[MinuteBar],
    *,
    rebalance_times: list[datetime],
    config: UniverseSelectionConfig,
) -> RollingUniverseSelection:
    if not rebalance_times:
        raise ValueError("rebalance_times must not be empty")

    sorted_rebalance_times = sorted(rebalance_times)
    entry_universes: dict[str, tuple[str, ...]] = {}
    tracking_symbols: set[str] = set()
    for as_of in sorted_rebalance_times:
        selection = select_top_quote_volume_universe(bars, as_of=as_of, config=config)
        entry_universes[selection.as_of] = selection.symbols
        tracking_symbols.update(selection.symbols)

    return RollingUniverseSelection(
        mode="point_in_time_quote_volume_with_tracking_union",
        start=sorted_rebalance_times[0].isoformat(),
        end=sorted_rebalance_times[-1].isoformat(),
        rebalance_count=len(sorted_rebalance_times),
        lookback_days=config.lookback_days,
        top_n=config.top_n,
        entry_universes=entry_universes,
        tracking_universe=tuple(sorted(tracking_symbols)),
        warning=(
            "entry universes control new buys only; tracking_universe is the union "
            "of all point-in-time memberships and must be retained for exits"
        ),
    )
