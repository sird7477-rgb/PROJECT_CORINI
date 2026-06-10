from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from corini.data import MinuteBar
from corini.validator import validate_1m_bars


@dataclass(frozen=True)
class GapFillResult:
    bars: list[MinuteBar]
    filled_count: int


def fill_missing_1m_bars_with_previous_close(bars: list[MinuteBar]) -> GapFillResult:
    if not bars:
        return GapFillResult(bars=[], filled_count=0)

    sorted_bars = sorted(bars, key=lambda bar: (bar.symbol, bar.timestamp))
    filled: list[MinuteBar] = []
    filled_count = 0
    previous: MinuteBar | None = None

    for bar in sorted_bars:
        if previous is not None and bar.symbol == previous.symbol:
            next_timestamp = previous.timestamp + timedelta(minutes=1)
            while next_timestamp < bar.timestamp:
                filled.append(
                    MinuteBar(
                        symbol=previous.symbol,
                        timestamp=next_timestamp,
                        open=previous.close,
                        high=previous.close,
                        low=previous.close,
                        close=previous.close,
                        volume=0.0,
                        quote_volume=0.0,
                        source=f"{previous.source}:gap-filled",
                        ingested_at=bar.ingested_at,
                    )
                )
                filled_count += 1
                next_timestamp += timedelta(minutes=1)
        filled.append(bar)
        previous = bar

    return GapFillResult(bars=validate_1m_bars(filled), filled_count=filled_count)
