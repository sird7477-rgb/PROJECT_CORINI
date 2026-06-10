from __future__ import annotations

from dataclasses import fields
from datetime import datetime, timedelta
from typing import Iterable

from corini.data import MinuteBar


class DataValidationError(ValueError):
    pass


REQUIRED_BAR_FIELDS = {field.name for field in fields(MinuteBar)}


def validate_1m_bars(bars: Iterable[MinuteBar]) -> list[MinuteBar]:
    validated = list(bars)
    seen: set[tuple[str, datetime]] = set()
    last_timestamp_by_symbol: dict[str, datetime] = {}

    for index, bar in enumerate(validated):
        _validate_required_fields(bar, index)
        _validate_timezone(bar, index)
        _validate_ohlcv(bar, index)

        key = (bar.symbol, bar.timestamp)
        if key in seen:
            raise DataValidationError(f"duplicate symbol+timestamp at index {index}: {key}")
        seen.add(key)

        previous_timestamp = last_timestamp_by_symbol.get(bar.symbol)
        if previous_timestamp is not None:
            if bar.timestamp <= previous_timestamp:
                raise DataValidationError(f"out-of-order timestamp at index {index}")
            if bar.timestamp - previous_timestamp != timedelta(minutes=1):
                raise DataValidationError(f"non-continuous 1m timestamp at index {index}")
        last_timestamp_by_symbol[bar.symbol] = bar.timestamp

    return validated


def _validate_required_fields(bar: MinuteBar, index: int) -> None:
    missing = [
        name
        for name in REQUIRED_BAR_FIELDS
        if not hasattr(bar, name) or getattr(bar, name) is None or getattr(bar, name) == ""
    ]
    if missing:
        raise DataValidationError(f"missing required fields at index {index}: {', '.join(missing)}")


def _validate_timezone(bar: MinuteBar, index: int) -> None:
    for field_name in ("timestamp", "ingested_at"):
        value = getattr(bar, field_name)
        if not isinstance(value, datetime):
            raise DataValidationError(f"{field_name} must be datetime at index {index}")
        if value.tzinfo is None or value.utcoffset() is None:
            raise DataValidationError(f"{field_name} must be timezone-aware at index {index}")


def _validate_ohlcv(bar: MinuteBar, index: int) -> None:
    if bar.volume < 0:
        raise DataValidationError(f"negative volume at index {index}")
    if bar.quote_volume < 0:
        raise DataValidationError(f"negative quote_volume at index {index}")
    if bar.high < bar.low:
        raise DataValidationError(f"high below low at index {index}")
    if bar.high < bar.open:
        raise DataValidationError(f"high below open at index {index}")
    if bar.high < bar.close:
        raise DataValidationError(f"high below close at index {index}")
    if bar.low > bar.open:
        raise DataValidationError(f"low above open at index {index}")
    if bar.low > bar.close:
        raise DataValidationError(f"low above close at index {index}")
