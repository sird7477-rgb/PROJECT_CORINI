# Market Data Schema

This document is the schema authority for Phase 1 market data collection and
backtesting. It does not approve private account access, credentials, order
execution, paper trading, or live trading.

## Normalized Schema: `minute_bars.v1`

All strategies and backtests must consume only normalized `minute_bars.v1`
records.

| Field | Type | Required | Description |
|---|---|---:|---|
| `symbol` | string | yes | Internal market symbol, e.g. `BTC-KRW`. |
| `timestamp` | ISO-8601 UTC datetime | yes | Candle open timestamp. Must be timezone-aware. |
| `open` | float | yes | Open price in quote currency. |
| `high` | float | yes | High price in quote currency. |
| `low` | float | yes | Low price in quote currency. |
| `close` | float | yes | Close/trade price in quote currency. |
| `volume` | float | yes | Base asset volume. |
| `quote_volume` | float | yes | Quote currency traded value. |
| `source` | string | yes | Data source identifier, e.g. `bithumb-public-readonly`. |
| `ingested_at` | ISO-8601 UTC datetime | yes | Source ingestion/trade timestamp when available, otherwise local collection time. |

Validation rules:

- timeframe is 1 minute only in Phase 1
- timestamps must be continuous per symbol after approved normalization
- duplicate `symbol + timestamp` is rejected
- `timestamp` and `ingested_at` must be timezone-aware
- `volume` and `quote_volume` must be non-negative
- `high >= open`, `high >= close`, `high >= low`
- `low <= open`, `low <= close`
- missing no-trade candles may be filled only by the explicit gap-fill policy

## Gap-Fill Policy

Gap fill is allowed only for public historical candle data when the source omits
no-trade minutes.

Filled candles use:

- `open = previous.close`
- `high = previous.close`
- `low = previous.close`
- `close = previous.close`
- `volume = 0`
- `quote_volume = 0`
- `source = <previous source>:gap-filled`

Reports must record `gap_filled_count`. Gap-filled output remains
`analysis_only` until a later promotion gate explicitly accepts the data policy.

## Bithumb Public Raw Mapping

The current read-only Bithumb adapter uses public minute candles only.

Reference:

- `GET https://api.bithumb.com/v1/candles/minutes/1`
- docs: `https://apidocs.bithumb.com/reference/%EB%B6%84minute-%EC%BA%94%EB%93%A4-%EC%A1%B0%ED%9A%8C`

Mapping:

| Bithumb raw field | Normalized field |
|---|---|
| `market` | converted to internal `symbol` |
| `candle_date_time_utc` | `timestamp` |
| `opening_price` | `open` |
| `high_price` | `high` |
| `low_price` | `low` |
| `trade_price` | `close` |
| `candle_acc_trade_volume` | `volume` |
| `candle_acc_trade_price` | `quote_volume` |
| `timestamp` | `ingested_at` |
| `unit` | validated by endpoint selection; not stored in normalized rows |

Raw preservation:

- Bithumb public candle payloads are stored as `raw-bithumb-candles.jsonl`.
- Bithumb public market payloads are stored as `raw-bithumb-markets.json`.
- Raw files are collection evidence and reprocessing input, not direct strategy
  input.
- Backtests must continue to consume normalized `minute_bars.v1`.

Fields intentionally not used by the Phase 1 normalized schema:

- localized market names
- account or balance payloads
- order payloads
- private identifiers
- authentication metadata

## Upbit Public Raw Mapping

The primary Phase 1 read-only adapter uses Upbit public minute candles.

Reference:

- `GET https://api.upbit.com/v1/candles/minutes/1`
- docs: `https://docs-e.upbit.com/reference/minutes`

Mapping:

| Upbit raw field | Normalized field |
|---|---|
| `market` | converted to internal `symbol` |
| `candle_date_time_utc` | `timestamp` |
| `opening_price` | `open` |
| `high_price` | `high` |
| `low_price` | `low` |
| `trade_price` | `close` |
| `candle_acc_trade_volume` | `volume` |
| `candle_acc_trade_price` | `quote_volume` |
| `timestamp` | `ingested_at` |
| `unit` | validated by endpoint selection; not stored in normalized rows |
| `candle_date_time_kst` | preserved in raw payload; not stored in normalized rows |

Raw preservation:

- Upbit public candle payloads are stored as `raw-upbit-public-candles.jsonl`.
- Upbit public market payloads are stored as `raw-upbit-public-markets.json`.
- Raw files are collection evidence and reprocessing input, not direct strategy
  input.

## Report Schema

Every market-data-backed run should emit:

- `market-data-bars.csv`: normalized `minute_bars.v1`
- `raw-bithumb-candles.jsonl` when Bithumb public candles are collected
- `raw-bithumb-markets.json` when Bithumb public metadata is collected
- `data-quality-report.json`
- `data-quality-report.txt`
- strategy report JSON/CSV/text

The data quality report must include:

- `ready`
- `reason`
- `source`
- `bar_count`
- `symbol_count`
- `symbols`
- `first_timestamp`
- `last_timestamp`
- `gap_filled_count`
