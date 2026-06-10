from __future__ import annotations

import csv
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from corini.data import MinuteBar
from corini.validator import DataValidationError, validate_1m_bars


class CsvDataError(ValueError):
    pass


@dataclass(frozen=True)
class DataQualityReport:
    ready: bool
    reason: str
    bar_count: int
    symbol_count: int
    symbols: tuple[str, ...]
    first_timestamp: str | None
    last_timestamp: str | None
    source: str
    gap_filled_count: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "ready": self.ready,
            "reason": self.reason,
            "bar_count": self.bar_count,
            "symbol_count": self.symbol_count,
            "symbols": list(self.symbols),
            "first_timestamp": self.first_timestamp,
            "last_timestamp": self.last_timestamp,
            "source": self.source,
            "gap_filled_count": self.gap_filled_count,
        }


def load_csv_1m_bars(
    path: Path,
    *,
    symbol: str | None = None,
    source: str = "csv-readonly",
    naive_timezone: str = "reject",
) -> list[MinuteBar]:
    if not path.exists():
        raise CsvDataError(f"CSV path does not exist: {path}")
    if not path.is_file():
        raise CsvDataError(f"CSV path is not a file: {path}")

    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise CsvDataError("CSV header is required")
        rows = list(reader)

    bars = [
        _row_to_bar(row, index=index, symbol=symbol, source=source, naive_timezone=naive_timezone)
        for index, row in enumerate(rows)
    ]
    try:
        return validate_1m_bars(sorted(bars, key=lambda bar: (bar.symbol, bar.timestamp)))
    except DataValidationError as exc:
        raise CsvDataError(f"contract-invalid: {exc}") from exc


def load_csv_1m_bars_tail(
    path: Path,
    *,
    max_rows: int,
    symbol: str | None = None,
    source: str = "csv-readonly",
    naive_timezone: str = "reject",
) -> list[MinuteBar]:
    if max_rows <= 0:
        raise CsvDataError("max_rows must be positive")
    if not path.exists():
        raise CsvDataError(f"CSV path does not exist: {path}")
    if not path.is_file():
        raise CsvDataError(f"CSV path is not a file: {path}")

    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise CsvDataError("CSV header is required")
        rows = deque(reader, maxlen=max_rows)

    bars = [
        _row_to_bar(row, index=index, symbol=symbol, source=source, naive_timezone=naive_timezone)
        for index, row in enumerate(rows)
    ]
    try:
        return validate_1m_bars(sorted(bars, key=lambda bar: (bar.symbol, bar.timestamp)))
    except DataValidationError as exc:
        raise CsvDataError(f"contract-invalid: {exc}") from exc


def build_data_quality_report(
    bars: Iterable[MinuteBar],
    *,
    source: str,
    gap_filled_count: int = 0,
) -> DataQualityReport:
    materialized = list(bars)
    symbols = tuple(sorted({bar.symbol for bar in materialized}))
    first_timestamp = min((bar.timestamp for bar in materialized), default=None)
    last_timestamp = max((bar.timestamp for bar in materialized), default=None)
    try:
        validate_1m_bars(sorted(materialized, key=lambda bar: (bar.symbol, bar.timestamp)))
    except DataValidationError as exc:
        return DataQualityReport(
            ready=False,
            reason=f"contract-invalid: {exc}",
            bar_count=len(materialized),
            symbol_count=len(symbols),
            symbols=symbols,
            first_timestamp=first_timestamp.isoformat() if first_timestamp else None,
            last_timestamp=last_timestamp.isoformat() if last_timestamp else None,
            source=source,
            gap_filled_count=gap_filled_count,
        )

    return DataQualityReport(
        ready=True,
        reason="ready",
        bar_count=len(materialized),
        symbol_count=len(symbols),
        symbols=symbols,
        first_timestamp=first_timestamp.isoformat() if first_timestamp else None,
        last_timestamp=last_timestamp.isoformat() if last_timestamp else None,
        source=source,
        gap_filled_count=gap_filled_count,
    )


def _row_to_bar(
    row: dict[str, str],
    *,
    index: int,
    symbol: str | None,
    source: str,
    naive_timezone: str,
) -> MinuteBar:
    row_symbol = symbol or _required(row, "symbol", index)
    timestamp = _parse_datetime(_required(row, "timestamp", index), index=index, field_name="timestamp", naive_timezone=naive_timezone)
    ingested_at_raw = _optional(row, "ingested_at")
    ingested_at = (
        _parse_datetime(ingested_at_raw, index=index, field_name="ingested_at", naive_timezone=naive_timezone)
        if ingested_at_raw
        else datetime.now(timezone.utc)
    )
    open_price = _parse_float(_required(row, "open", index), index=index, field_name="open")
    high = _parse_float(_required(row, "high", index), index=index, field_name="high")
    low = _parse_float(_required(row, "low", index), index=index, field_name="low")
    close = _parse_float(_required(row, "close", index), index=index, field_name="close")
    volume = _parse_float(_required(row, "volume", index), index=index, field_name="volume")
    quote_volume_raw = _optional(row, "quote_volume")
    quote_volume = (
        _parse_float(quote_volume_raw, index=index, field_name="quote_volume")
        if quote_volume_raw
        else close * volume
    )

    return MinuteBar(
        symbol=row_symbol,
        timestamp=timestamp,
        open=open_price,
        high=high,
        low=low,
        close=close,
        volume=volume,
        quote_volume=quote_volume,
        source=_optional(row, "source") or source,
        ingested_at=ingested_at,
    )


def _required(row: dict[str, str], field_name: str, index: int) -> str:
    value = _optional(row, field_name)
    if not value:
        raise CsvDataError(f"missing required CSV field {field_name!r} at row {index}")
    return value


def _optional(row: dict[str, str], field_name: str) -> str | None:
    value = row.get(field_name)
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _parse_datetime(value: str, *, index: int, field_name: str, naive_timezone: str) -> datetime:
    normalized = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise CsvDataError(f"invalid datetime {field_name!r} at row {index}") from exc

    if parsed.tzinfo is not None and parsed.utcoffset() is not None:
        return parsed.astimezone(timezone.utc)
    if naive_timezone == "UTC":
        return parsed.replace(tzinfo=timezone.utc)
    if naive_timezone == "KST":
        return parsed.replace(tzinfo=timezone(timedelta(hours=9))).astimezone(timezone.utc)
    raise CsvDataError(f"naive datetime {field_name!r} at row {index}; set CSV timezone explicitly")


def _parse_float(value: str, *, index: int, field_name: str) -> float:
    try:
        return float(value)
    except ValueError as exc:
        raise CsvDataError(f"invalid float {field_name!r} at row {index}") from exc
