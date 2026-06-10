from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone
from typing import Iterable

from corini.data import MinuteBar


def generate_dummy_1m_bars(
    *,
    seed: int = 100,
    symbol: str = "BTC-KRW",
    start: datetime | None = None,
    periods: int = 240,
) -> list[MinuteBar]:
    if periods <= 0:
        raise ValueError("periods must be positive")

    start_at = start or datetime(2026, 1, 1, tzinfo=timezone.utc)
    if start_at.tzinfo is None or start_at.utcoffset() is None:
        raise ValueError("start must be timezone-aware")

    rng = random.Random(seed)
    bars: list[MinuteBar] = []
    previous_close = 100.0

    for index in range(periods):
        ts = start_at + timedelta(minutes=index)
        trend = index * 0.012
        wave = math.sin(index / 8.0) * 1.35
        noise = rng.uniform(-0.18, 0.18)
        close = max(1.0, 100.0 + trend + wave + noise)
        open_price = previous_close
        spread = 0.08 + abs(rng.uniform(-0.03, 0.07))
        high = max(open_price, close) + spread
        low = min(open_price, close) - spread
        volume = 1.0 + (index % 17) * 0.07 + rng.uniform(0.0, 0.04)
        quote_volume = volume * close

        bars.append(
            MinuteBar(
                symbol=symbol,
                timestamp=ts,
                open=round(open_price, 8),
                high=round(high, 8),
                low=round(low, 8),
                close=round(close, 8),
                volume=round(volume, 8),
                quote_volume=round(quote_volume, 8),
                source=f"dummy-seed-{seed}",
                ingested_at=ts + timedelta(seconds=5),
            )
        )
        previous_close = close

    return bars


def bars_to_rows(bars: Iterable[MinuteBar]) -> list[dict[str, object]]:
    return [bar.as_dict() for bar in bars]
