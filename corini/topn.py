from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from corini.data import MinuteBar
from corini.universe import (
    RollingUniverseSelection,
    UniverseSelectionConfig,
    build_tracking_union_from_rebalances,
)


@dataclass(frozen=True)
class TopNExperimentConfig:
    top_n: int = 50
    history_days: int = 365
    lookback_days: int = 7
    rebalance_days: int = 1
    min_history_days_for_prelive: int = 365

    def __post_init__(self) -> None:
        if self.top_n <= 0:
            raise ValueError("top_n must be positive")
        if self.history_days <= 0:
            raise ValueError("history_days must be positive")
        if self.lookback_days <= 0:
            raise ValueError("lookback_days must be positive")
        if self.rebalance_days <= 0:
            raise ValueError("rebalance_days must be positive")
        if self.min_history_days_for_prelive <= 0:
            raise ValueError("min_history_days_for_prelive must be positive")


def upbit_krw_symbols_from_markets(markets: list[dict[str, object]]) -> list[str]:
    symbols: list[str] = []
    for market in markets:
        value = market.get("market")
        if not isinstance(value, str):
            continue
        if not value.startswith("KRW-"):
            continue
        base = value.removeprefix("KRW-")
        if not base:
            continue
        symbols.append(f"{base}-KRW")
    return sorted(set(symbols))


def build_rebalance_times(*, start: datetime, end: datetime, rebalance_days: int) -> list[datetime]:
    if start.tzinfo is None or start.utcoffset() is None:
        raise ValueError("start must be timezone-aware")
    if end.tzinfo is None or end.utcoffset() is None:
        raise ValueError("end must be timezone-aware")
    if end <= start:
        raise ValueError("end must be after start")
    if rebalance_days <= 0:
        raise ValueError("rebalance_days must be positive")

    times: list[datetime] = []
    current = start + timedelta(days=rebalance_days)
    while current <= end:
        times.append(current)
        current += timedelta(days=rebalance_days)
    if not times:
        times.append(end)
    return times


def build_topn_tracking_manifest(
    bars: list[MinuteBar],
    *,
    config: TopNExperimentConfig,
) -> dict[str, object]:
    if not bars:
        raise ValueError("bars must not be empty")
    start = min(bar.timestamp for bar in bars)
    end = max(bar.timestamp for bar in bars)
    rebalance_times = build_rebalance_times(
        start=start,
        end=end + timedelta(minutes=1),
        rebalance_days=config.rebalance_days,
    )
    rolling = build_tracking_union_from_rebalances(
        bars,
        rebalance_times=rebalance_times,
        config=UniverseSelectionConfig(top_n=config.top_n, lookback_days=config.lookback_days),
    )
    return topn_manifest_from_selection(rolling, config=config, source_bar_count=len(bars))


def topn_manifest_from_selection(
    selection: RollingUniverseSelection,
    *,
    config: TopNExperimentConfig,
    source_bar_count: int,
) -> dict[str, object]:
    start = datetime.fromisoformat(selection.start)
    end = datetime.fromisoformat(selection.end)
    actual_history_days = max((end - start).total_seconds() / 86400, 0)
    return {
        "mode": "analysis_only",
        "universe_policy": "point_in_time_topn_entry_tracking_union",
        "top_n": config.top_n,
        "history_days": config.history_days,
        "actual_history_days": round(actual_history_days, 6),
        "lookback_days": config.lookback_days,
        "rebalance_days": config.rebalance_days,
        "source_bar_count": source_bar_count,
        "entry_universe_count": selection.rebalance_count,
        "tracking_symbol_count": len(selection.tracking_universe),
        "tracking_universe": list(selection.tracking_universe),
        "entry_universes": selection.as_dict()["entry_universes"],
        "warning": (
            "Top-N membership is point-in-time for new entries only; symbols that "
            "entered Top-N remain in tracking_universe for exits and dry-run state."
        ),
    }


def estimate_minute_storage(
    *,
    symbol_count: int,
    history_days: int,
    bytes_per_bar: int = 180,
    raw_payload_multiplier: float = 2.5,
) -> dict[str, object]:
    if symbol_count <= 0:
        raise ValueError("symbol_count must be positive")
    if history_days <= 0:
        raise ValueError("history_days must be positive")
    if bytes_per_bar <= 0:
        raise ValueError("bytes_per_bar must be positive")
    if raw_payload_multiplier < 1:
        raise ValueError("raw_payload_multiplier must be at least 1")

    minute_bars = symbol_count * history_days * 24 * 60
    normalized_bytes = minute_bars * bytes_per_bar
    raw_bytes = int(normalized_bytes * raw_payload_multiplier)
    total_bytes = normalized_bytes + raw_bytes
    return {
        "symbol_count": symbol_count,
        "history_days": history_days,
        "minute_bars": minute_bars,
        "normalized_bytes_estimate": normalized_bytes,
        "raw_bytes_estimate": raw_bytes,
        "total_bytes_estimate": total_bytes,
        "total_gib_estimate": round(total_bytes / (1024**3), 4),
        "warning": "storage estimate only; actual JSONL payload size depends on exchange response fields",
    }
