# Market-Data Collection Schema (v1) — define BEFORE acquisition

Purpose: a single, explicit contract for the multi-year data collection that backs the
next phase (regime detection + long/flat/SHORT trend-following). Locked down BEFORE any
fetch, because the prior 1m dataset's central flaw was a policy decided implicitly at
collection time (silent forward-fill -> ~73% fabricated bars). This schema fixes that.

## 0. Scope (priority order)
1. DAILY spot klines, ~10y (Binance USDT; per symbol from listing, BTC from 2017-08). FIRST.
2. DAILY perp funding + open interest + perp klines (Binance USDT-M), from perp listing
   (~2019-2020). Needed because SHORTING is now in scope (the short leg + funding cost).
3. MINUTE (1m) spot klines, recent ~3y (2023-01..now), via bulk dumps. AFTER daily.
4. (Deployment-venue) Upbit KRW daily + recent 1m for the traded subset — for execution
   realism only, collected last.

## 1. Timezone, bar-time, look-ahead semantics (CRITICAL)
- All timestamps UTC, ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`). KST offset applied only in
  analysis when session effects matter.
- The stored `timestamp_utc` is the bar's OPEN time (Binance kline[0]). `close_time_utc`
  is the bar end.
- LOOK-AHEAD RULE: a bar is usable only AFTER `close_time_utc`. `available_after_utc =
  close_time_utc`. Any signal at bar t executes at t+1 open. Validators must enforce this.

## 2. Gap policy (THE fix — no silent fabrication)
- DEFAULT: store REAL bars only. A no-trade slot is ABSENT, not fabricated. Files are
  allowed to be sparse (esp. 1m on illiquid coins).
- `is_real` (bool) on every stored row: true = genuine traded bar (volume>0, trades>0).
- If a regular grid is ever needed, fill at READ time with `is_real=false`; NEVER bake a
  forward-filled bar into the stored file. (Daily: a no-trade day is rare; still flag it.)
- Downstream intraday studies MUST filter `is_real=true` by default (lesson learned).

## 3. Record schema — klines (spot and perp share this)
CSV columns (csv.gz), one row per bar:
| column | type | notes |
|---|---|---|
| `symbol` | str | e.g. `BTCUSDT` (Binance) / `KRW-BTC` (Upbit) |
| `venue` | str | `binance` \| `upbit` |
| `instrument` | str | `spot` \| `perp` |
| `interval` | str | `1d` \| `1m` |
| `timestamp_utc` | str | bar OPEN time, ISO-8601 |
| `close_time_utc` | str | bar END time |
| `open` `high` `low` `close` | float | quote-currency price (USDT or KRW) |
| `volume` | float | base-asset volume |
| `quote_volume` | float | quote-asset volume (turnover) |
| `trades` | int | number of trades in the bar |
| `taker_buy_base` | float | taker-buy base volume (order-flow; free in Binance klines) |
| `taker_buy_quote` | float | taker-buy quote volume |
| `is_real` | bool | true = genuine traded bar |
| `source` | str | API endpoint or dump file id |
| `fetched_at_utc` | str | provenance timestamp |

OHLC integrity invariants (validator, fail-closed): `high >= max(open,close,low)`,
`low <= min(open,close,high)`, all prices > 0 on real bars, `volume>=0`, timestamps
strictly increasing, no duplicate `timestamp_utc`, interval spacing consistent.

## 4. Perp-only auxiliary files (instrument=perp)
### 4a. funding history — `funding/{symbol}.csv.gz`
`symbol, venue, funding_time_utc, funding_rate, mark_price, source, fetched_at_utc`
(Binance funding interval = 8h; also derive a daily funding sum for daily backtests.)
### 4b. open-interest history — `open_interest/{symbol}.csv.gz`
`symbol, venue, timestamp_utc, open_interest_base, open_interest_value, source, fetched_at_utc`
- LIMITATION: Binance OI REST history is ~30 days only; longer history needs the
  data.binance.vision futures metrics dumps. Flag coverage gaps explicitly; do not
  fabricate. OI is secondary (signal enrichment), not blocking.

## 5. Universe spec — `universe/{universe_id}.json` (point-in-time, anti-survivorship)
```
{ "universe_id": "...", "as_of_utc": "...", "selection_rule": "topN_quote_volume + always(BTC,ETH)",
  "n": 50,
  "symbols": [ { "base":"BTC","quote":"USDT","binance_spot":"BTCUSDT","binance_perp":"BTCUSDT",
                 "upbit_krw":"KRW-BTC","listing_date_utc":"2017-08-17","delisting_date_utc":null,
                 "included_reason":"major" }, ... ] }
```
- Record `listing_date` / `delisting_date` per symbol; `history_limited=true` if data
  starts after the global range start.
- SURVIVORSHIP CAVEAT (documented, not silently ignored): the Binance REST API returns
  only currently-listed symbols, so a snapshot universe is survivor-biased. Mitigations:
  (a) prefer data.binance.vision archives, which retain dumps for some DELISTED symbols;
  (b) keep an explicit `delisted_known` list from exchange announcements; (c) report all
  backtests with a survivorship caveat and, where possible, a delisting-inclusive variant.

## 6. File layout (under `data/runtime/market-data/`, git-ignored)
```
market-data/
  universe/{universe_id}.json
  binance/spot/1d/{symbol}.csv.gz                      # one file per symbol (10y, small)
  binance/spot/1m/{symbol}/{symbol}-1m-{YYYY-MM}.csv.gz # monthly shards (resumable)
  binance/perp/1d/{symbol}.csv.gz
  binance/perp/1m/{symbol}/{symbol}-1m-{YYYY-MM}.csv.gz
  binance/funding/{symbol}.csv.gz
  binance/open_interest/{symbol}.csv.gz
  upbit/spot/1d/{symbol}.csv.gz
  upbit/spot/1m/{symbol}/{symbol}-1m-{YYYY-MM}.csv.gz
  manifest.json
  quality/data-quality-summary.csv
```
- Format: csv.gz (repo convention; gzip compresslevel=1, deterministic mtime=0). Daily is
  tiny; 1m monthly shards keep memory/resume manageable. (Parquet deferred unless needed.)
- Resumable: skip a shard/symbol-range if its file exists and passes integrity; atomic
  writes (temp + os.replace).

## 7. Acquisition methods (per source)
- Binance DAILY: REST `/api/v3/klines` (limit 1000, startTime pagination). ~9y ≈ 4 calls/sym.
- Binance 1m (3y): primary = data.binance.vision monthly zips (no rate limit); fallback =
  REST pagination for the current partial month.
- Binance perp klines/funding: `/fapi/v1/klines`, `/fapi/v1/fundingRate` (pagination);
  OI from data.vision futures metrics (REST hist too short).
- Upbit: REST `/v1/candles/{unit}` with `to` pagination (200/call), traded subset only.
- Rate-limit aware (sleep/backoff); cache; log dropped/failed symbols (no silent skips).

## 8. Manifest + validation (fail-closed) — `manifest.json`, `quality/...`
- manifest: schema_version, universe_id, sources, ranges, fetched_at, per-symbol
  {first/last timestamp, total bars, real bars, gap count, integrity_pass}.
- validator: enforces section-3 invariants + look-ahead field presence; marks
  `ready=false` on any violation. Mirrors the existing realistic_artifacts validator.
- quality summary: per-symbol coverage %, real-bar %, max gap run, listing/delisting.

## 9. Decisions — RESOLVED (2026-06-12)
1. Universe N = 50, top quote-volume @ as_of + always-include majors (BTC, ETH).
2. Perp (funding/OI) collected NOW (short leg is in scope).
3. Daily from each symbol's listing (BTC 2017-08); full history.
4. Collection ORDER (revised 2026-06-12): SPOT first, SHORT (perp) last.
   (1) Binance daily SPOT ~10y;  (2) Binance 1m SPOT ~3y;
   (3) Upbit KRW daily + 1m ~3y (long-leg deployment venue);
   (4) SHORT data = Binance perp daily + funding + OI + perp 1m ~3y (separate, last).
   Rationale: regime criterion + long/flat backtest need only spot; validate those
   first, then add the perp short leg.

## 10. Venue / leg architecture (because Upbit has NO futures)
- SHORT leg + funding: Binance USDT-M perp (Upbit has no derivatives).
- LONG leg (deployment): Upbit KRW spot (KR user) or Binance spot.
- REGIME signal: BTC daily (venue-agnostic; use Binance for the long history).
- Upbit data is for LONG-leg execution realism only; never for the short leg.
