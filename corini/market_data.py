from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from corini.data import MinuteBar
from corini.dummy_data import generate_dummy_1m_bars
from corini.validator import DataValidationError, validate_1m_bars


class MarketDataError(ValueError):
    pass


@dataclass(frozen=True)
class MarketDataRequest:
    symbol: str
    timeframe: str = "1m"
    limit: int = 240

    def __post_init__(self) -> None:
        if not self.symbol:
            raise ValueError("symbol must not be empty")
        if self.timeframe != "1m":
            raise ValueError("only 1m timeframe is supported in Phase 1")
        if self.limit <= 0:
            raise ValueError("limit must be positive")


@dataclass(frozen=True)
class MarketDataBatch:
    request: MarketDataRequest
    bars: list[MinuteBar]
    fetched_at: datetime
    source: str
    degraded: bool = False
    rate_limited: bool = False
    raw_payloads: list[dict[str, object]] | None = None


@dataclass(frozen=True)
class MarketDataReadiness:
    ready: bool
    reason: str
    bar_count: int
    source: str
    fetched_at: str


class ReadOnlyMarketDataAdapter(Protocol):
    source: str

    def fetch_1m_bars(self, request: MarketDataRequest) -> MarketDataBatch:
        ...


class DeterministicMarketDataAdapter:
    source = "deterministic-dummy-readonly"

    def __init__(self, *, seed: int = 100, fetched_at: datetime | None = None) -> None:
        self.seed = seed
        self.fetched_at = fetched_at

    def fetch_1m_bars(self, request: MarketDataRequest) -> MarketDataBatch:
        bars = generate_dummy_1m_bars(seed=self.seed, symbol=request.symbol, periods=request.limit)
        fetched_at = self.fetched_at or bars[-1].ingested_at
        return MarketDataBatch(
            request=request,
            bars=bars,
            fetched_at=fetched_at,
            source=self.source,
        )


def require_ready_market_data(
    batch: MarketDataBatch,
    *,
    now: datetime,
    max_age: timedelta = timedelta(minutes=2),
) -> tuple[list[MinuteBar], MarketDataReadiness]:
    try:
        bars = validate_1m_bars(batch.bars)
    except DataValidationError as exc:
        raise MarketDataError(f"contract-invalid: {exc}") from exc

    if batch.degraded:
        raise MarketDataError("degraded market data")
    if batch.rate_limited:
        raise MarketDataError("rate-limited market data")
    if len(bars) != batch.request.limit:
        raise MarketDataError("incomplete market data")
    if batch.fetched_at.tzinfo is None or batch.fetched_at.utcoffset() is None:
        raise MarketDataError("fetched_at must be timezone-aware")
    if now.tzinfo is None or now.utcoffset() is None:
        raise MarketDataError("now must be timezone-aware")
    if now < batch.fetched_at:
        raise MarketDataError("clock drift: fetched_at is in the future")
    if now - batch.fetched_at > max_age:
        raise MarketDataError("stale market data")

    return bars, MarketDataReadiness(
        ready=True,
        reason="ready",
        bar_count=len(bars),
        source=batch.source,
        fetched_at=batch.fetched_at.isoformat(),
    )
