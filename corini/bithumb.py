from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from corini.data import MinuteBar
from corini.market_data import MarketDataBatch, MarketDataError, MarketDataRequest
from corini.validator import DataValidationError, validate_1m_bars


BITHUMB_MINUTE_CANDLE_URL = "https://api.bithumb.com/v1/candles/minutes/1"
BITHUMB_MARKETS_URL = "https://api.bithumb.com/v1/market/all"


@dataclass(frozen=True)
class BithumbPublicCandleAdapter:
    get_json: Callable[[str], object] | None = None
    now: Callable[[], datetime] | None = None

    source: str = "bithumb-public-readonly"

    def fetch_1m_bars(self, request: MarketDataRequest) -> MarketDataBatch:
        if request.limit > 200:
            raise MarketDataError("Bithumb minute candle count max is 200 per request")

        url = _build_candle_url(market=_to_bithumb_market(request.symbol), count=request.limit)
        payload = self._get_json(url)
        if not isinstance(payload, list):
            raise MarketDataError("Bithumb candle payload must be a list")
        raw_payloads = _payload_list_to_dicts(payload)

        bars = [_payload_to_bar(item, symbol=request.symbol, source=self.source) for item in payload]
        bars = sorted(bars, key=lambda bar: bar.timestamp)
        try:
            bars = validate_1m_bars(bars)
        except DataValidationError as exc:
            raise MarketDataError(f"contract-invalid: {exc}") from exc

        fetched_at = self._now()
        return MarketDataBatch(
            request=request,
            bars=bars,
            fetched_at=fetched_at,
            source=self.source,
            raw_payloads=raw_payloads,
        )

    def fetch_recent_1m_bars(
        self,
        request: MarketDataRequest,
        *,
        max_request_count: int = 200,
        request_delay_seconds: float = 0.12,
        validate_continuity: bool = True,
    ) -> MarketDataBatch:
        target_count = request.limit
        if target_count <= 0:
            raise MarketDataError("target count must be positive")
        if max_request_count <= 0 or max_request_count > 200:
            raise MarketDataError("max_request_count must be between 1 and 200")
        if request_delay_seconds < 0:
            raise MarketDataError("request_delay_seconds must be non-negative")

        market = _to_bithumb_market(request.symbol)
        collected: dict[datetime, MinuteBar] = {}
        raw_by_timestamp: dict[datetime, dict[str, object]] = {}
        next_to: datetime | None = None
        previous_earliest: datetime | None = None

        while len(collected) < target_count:
            count = min(max_request_count, target_count - len(collected))
            url = _build_candle_url(market=market, count=count, to=next_to)
            payload = self._get_json(url)
            if not isinstance(payload, list):
                raise MarketDataError("Bithumb candle payload must be a list")
            if not payload:
                break
            raw_payloads = _payload_list_to_dicts(payload)

            page_bars = sorted(
                (_payload_to_bar(item, symbol=request.symbol, source=self.source) for item in payload),
                key=lambda bar: bar.timestamp,
            )
            earliest = page_bars[0].timestamp
            if previous_earliest is not None and earliest >= previous_earliest:
                raise MarketDataError("Bithumb pagination made no backward progress")
            previous_earliest = earliest

            for bar in page_bars:
                collected[bar.timestamp] = bar
            for raw in raw_payloads:
                timestamp = _parse_utc_datetime(_required(raw, "candle_date_time_utc"))
                raw_by_timestamp[timestamp] = raw
            next_to = earliest
            if len(payload) < count:
                break
            if len(collected) < target_count and request_delay_seconds:
                time.sleep(request_delay_seconds)

        bars = sorted(collected.values(), key=lambda bar: bar.timestamp)[-target_count:]
        raw_payloads = [raw_by_timestamp[bar.timestamp] for bar in bars if bar.timestamp in raw_by_timestamp]
        if validate_continuity:
            try:
                bars = validate_1m_bars(bars)
            except DataValidationError as exc:
                raise MarketDataError(f"contract-invalid: {exc}") from exc

        fetched_at = self._now()
        return MarketDataBatch(
            request=request,
            bars=bars,
            fetched_at=fetched_at,
            source=self.source,
            raw_payloads=raw_payloads,
        )

    def _get_json(self, url: str) -> object:
        if self.get_json is not None:
            return self.get_json(url)
        request = Request(url, headers={"accept": "application/json"})
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def _now(self) -> datetime:
        if self.now is not None:
            value = self.now()
        else:
            value = datetime.now(timezone.utc)
        if value.tzinfo is None or value.utcoffset() is None:
            raise MarketDataError("adapter now must be timezone-aware")
        return value.astimezone(timezone.utc)

    def fetch_markets(self, *, details: bool = False) -> list[dict[str, object]]:
        url = f"{BITHUMB_MARKETS_URL}?{urlencode({'isDetails': str(details).lower()})}"
        payload = self._get_json(url)
        if not isinstance(payload, list):
            raise MarketDataError("Bithumb market payload must be a list")
        return _payload_list_to_dicts(payload)


def _build_candle_url(*, market: str, count: int, to: datetime | None = None) -> str:
    params: dict[str, object] = {"market": market, "count": count}
    if to is not None:
        params["to"] = _format_to_parameter(to)
    return f"{BITHUMB_MINUTE_CANDLE_URL}?{urlencode(params)}"


def _format_to_parameter(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise MarketDataError("to must be timezone-aware")
    # Bithumb's public candle endpoint interprets the `to` string as KST.
    kst_value = value.astimezone(timezone(timedelta(hours=9)))
    return kst_value.strftime("%Y-%m-%d %H:%M:%S")


def _to_bithumb_market(symbol: str) -> str:
    parts = symbol.split("-")
    if len(parts) != 2:
        raise MarketDataError("symbol must use BASE-KRW or KRW-BASE format")
    first, second = parts
    if first == "KRW":
        return symbol
    if second == "KRW":
        return f"KRW-{first}"
    raise MarketDataError("Phase 1 Bithumb adapter only supports KRW markets")


def _payload_to_bar(item: object, *, symbol: str, source: str) -> MinuteBar:
    if not isinstance(item, dict):
        raise MarketDataError("Bithumb candle item must be an object")
    timestamp = _parse_utc_datetime(_required(item, "candle_date_time_utc"))
    last_trade_ms = int(_required(item, "timestamp"))
    return MinuteBar(
        symbol=symbol,
        timestamp=timestamp,
        open=float(_required(item, "opening_price")),
        high=float(_required(item, "high_price")),
        low=float(_required(item, "low_price")),
        close=float(_required(item, "trade_price")),
        volume=float(_required(item, "candle_acc_trade_volume")),
        quote_volume=float(_required(item, "candle_acc_trade_price")),
        source=source,
        ingested_at=datetime.fromtimestamp(last_trade_ms / 1000, tz=timezone.utc),
    )


def _required(item: dict[object, object], key: str) -> object:
    value = item.get(key)
    if value in (None, ""):
        raise MarketDataError(f"Bithumb candle missing field: {key}")
    return value


def _parse_utc_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise MarketDataError("candle_date_time_utc must be a string")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _payload_list_to_dicts(payload: list[object]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in payload:
        if not isinstance(item, dict):
            raise MarketDataError("Bithumb payload item must be an object")
        rows.append({str(key): value for key, value in item.items()})
    return rows
