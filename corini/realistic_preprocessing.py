from __future__ import annotations

import csv
import gc
import gzip
import io
import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from corini.common_filters import CommonFilterThresholds, common_block_reasons, session_window, spread_proxy_score
from corini.realistic_artifacts import (
    CODE_VERSION,
    HASH_ALGORITHM,
    SCHEMA_VERSION,
    VALIDATOR_VERSION,
    build_required_hashes,
    ensure_default_policy_files,
    parse_utc_datetime,
    sha256_file,
    utc_now_iso,
    validate_artifact_manifest,
    write_json,
)


FEATURE_TIMEFRAMES = (1, 5, 15, 30, 60)
AGGREGATE_TIMEFRAMES = (5, 15, 30, 60)
# Level 1 keeps compression CPU-bound time roughly half of level 9 while the
# decompressed CSV content stays byte-identical, so determinism is preserved.
GZIP_COMPRESSLEVEL = 1


@dataclass(frozen=True)
class PreprocessConfig:
    run_id: str
    catalog_path: Path
    topn_plan_path: Path
    output_root: Path = Path("data") / "runtime" / "preprocessed" / "realistic-intraday-v1"
    max_symbols: int | None = None
    symbol_offset: int = 0
    max_bars_per_symbol: int | None = None
    resume: bool = True


@dataclass(frozen=True, slots=True)
class RawBar:
    symbol: str
    timestamp: datetime
    timestamp_raw: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float
    source: str


def build_realistic_preprocessing_artifacts(config: PreprocessConfig) -> dict[str, object]:
    catalog = json.loads(config.catalog_path.read_text(encoding="utf-8"))
    topn_plan = json.loads(config.topn_plan_path.read_text(encoding="utf-8"))
    root = config.output_root / config.run_id
    thresholds = CommonFilterThresholds()
    root.mkdir(parents=True, exist_ok=True)
    policy_paths = ensure_default_policy_files(root / "policies")
    entry_universes = _entry_universes(topn_plan)
    _write_daily_entry_universe(root / "universe" / "daily-entry-universe.csv", entry_universes, top_n=int(topn_plan["top_n"]), lookback_days=int(topn_plan["lookback_days"]))
    _write_symbol_entry_windows(root / "universe" / "symbol-entry-windows.csv", entry_universes)
    rows = _catalog_rows(catalog, max_symbols=config.max_symbols, symbol_offset=config.symbol_offset)
    symbol_summaries: list[dict[str, object]] = []
    btc_rows: list[dict[str, object]] = []
    market_accumulator: dict[str, dict[str, float]] = {}
    reused_count = 0
    for row in rows:
        symbol = str(row["symbol"])
        shard_1m = root / "features" / "1m" / f"{symbol}.csv.gz"
        aggregate_shards = [root / "features" / f"{timeframe}m" / f"{symbol}.csv.gz" for timeframe in AGGREGATE_TIMEFRAMES]
        # Resume: a symbol is only trusted when all five shards already exist.
        # Atomic writes guarantee a shard file appears only once fully written,
        # so existence implies completeness. The 1m shard is read back to rebuild
        # the global market/BTC state; recompute/rewrite is skipped.
        reused = False
        if config.resume and shard_1m.exists() and all(path.exists() for path in aggregate_shards):
            try:
                cached_rows = _read_gzip_csv_rows(shard_1m)
                if not cached_rows:
                    raise ValueError("empty cached 1m shard")
                _accumulate_market_state(market_accumulator, cached_rows)
                if symbol == "BTC-KRW":
                    btc_rows = _btc_state_rows(cached_rows)
                symbol_summaries.append(
                    {
                        "symbol": symbol,
                        "bar_count": len(cached_rows),
                        "first_timestamp_utc": str(cached_rows[0]["timestamp_utc"]),
                        "last_timestamp_utc": str(cached_rows[-1]["timestamp_utc"]),
                        "history_limited": bool(row.get("history_limited", False)),
                        "gap_filled_count": int(row.get("gap_filled_count", 0)),
                    }
                )
                reused = True
                reused_count += 1
            except Exception:  # noqa: BLE001 - any read failure falls back to a clean rebuild.
                reused = False
            finally:
                cached_rows = None
        if reused:
            gc.collect()
            continue
        bars = _load_catalog_bars(Path(str(row["market_data_csv"])), symbol=symbol, max_bars=config.max_bars_per_symbol)
        feature_rows = _build_1m_feature_rows(bars, entry_universes=entry_universes, thresholds=thresholds)
        bar_count = len(bars)
        first_timestamp = bars[0].timestamp_raw if bars else ""
        last_timestamp = bars[-1].timestamp_raw if bars else ""
        del bars  # release the raw bars before the compression-heavy write phase.
        _accumulate_market_state(market_accumulator, feature_rows)
        _write_gzip_csv(shard_1m, feature_rows)
        for timeframe in AGGREGATE_TIMEFRAMES:
            _write_gzip_csv(root / "features" / f"{timeframe}m" / f"{symbol}.csv.gz", _aggregate_feature_rows(feature_rows, timeframe))
        if symbol == "BTC-KRW":
            btc_rows = _btc_state_rows(feature_rows)
        symbol_summaries.append(
            {
                "symbol": symbol,
                "bar_count": bar_count,
                "first_timestamp_utc": first_timestamp,
                "last_timestamp_utc": last_timestamp,
                "history_limited": bool(row.get("history_limited", False)),
                "gap_filled_count": int(row.get("gap_filled_count", 0)),
            }
        )
        # Drop this symbol's working set before the next one allocates ~1GB again.
        del feature_rows
        gc.collect()
    if not btc_rows:
            btc_rows = [{"timestamp_utc": "", "btc_trend_state": "missing", "btc_volatility_state": "missing", "btc_return_60m": 0.0, "btc_return_240m": 0.0, "btc_realized_volatility_60m": 0.0}]
    _write_gzip_csv(root / "market" / "btc-state-1m.csv.gz", btc_rows)
    _write_gzip_csv(root / "market" / "market-state-1m.csv.gz", _market_state_rows(market_accumulator, btc_rows))
    _write_csv(root / "quality" / "data-quality-summary.csv", symbol_summaries)
    required_files = [
        "universe/daily-entry-universe.csv",
        "universe/symbol-entry-windows.csv",
        "market/market-state-1m.csv.gz",
        "market/btc-state-1m.csv.gz",
        "quality/data-quality-summary.csv",
    ]
    for summary in symbol_summaries:
        symbol = str(summary["symbol"])
        required_files.append(f"features/1m/{symbol}.csv.gz")
        for timeframe in (5, 15, 30, 60):
            required_files.append(f"features/{timeframe}m/{symbol}.csv.gz")
    required_files.extend([str(path.relative_to(root)) for path in policy_paths.values()])
    now = utc_now_iso()
    input_hashes = build_required_hashes(root, required_files)
    input_hashes[str(config.catalog_path)] = sha256_file(config.catalog_path)
    input_hashes[str(config.topn_plan_path)] = sha256_file(config.topn_plan_path)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "status": "ready",
        "run_id": config.run_id,
        "created_at": now,
        "validated_at": now,
        "validator_version": VALIDATOR_VERSION,
        "code_version": CODE_VERSION,
        "git_commit": "unknown",
        "dirty_worktree": True,
        "hash_algorithm": HASH_ALGORITHM,
        "source_catalog_path": str(config.catalog_path),
        "topn_plan_path": str(config.topn_plan_path),
        "blacklist_policy_path": str(policy_paths["blacklist"].relative_to(root)),
        "news_risk_policy_path": str(policy_paths["news_risk"].relative_to(root)),
        "risk_defense_policy_path": str(policy_paths["risk_defense"].relative_to(root)),
        "readiness_signal_path": str(policy_paths["readiness"].relative_to(root)),
        "symbol_count": len(symbol_summaries),
        "full_history_symbol_count": sum(1 for row in symbol_summaries if not bool(row["history_limited"])),
        "history_limited_symbol_count": sum(1 for row in symbol_summaries if bool(row["history_limited"])),
        "start_timestamp_utc": min((str(row["first_timestamp_utc"]) for row in symbol_summaries), default=""),
        "end_timestamp_utc": max((str(row["last_timestamp_utc"]) for row in symbol_summaries), default=""),
        "rebalance_time_kst": "09:00",
        "top_n": int(topn_plan["top_n"]),
        "lookback_days": int(topn_plan["lookback_days"]),
        "fee_bps": 10,
        "slippage_bps": 10,
        "feature_timeframes": list(FEATURE_TIMEFRAMES),
        "common_filter_thresholds": thresholds.as_dict(),
        "required_files": required_files,
        "input_hashes": input_hashes,
    }
    write_json(root / "manifest.json", manifest)
    validation = validate_artifact_manifest(root / "manifest.json")
    write_json(root / "validation-result.json", validation.as_dict())
    return {
        "root": str(root),
        "manifest_path": str(root / "manifest.json"),
        "validation": validation.as_dict(),
        "symbol_count": len(symbol_summaries),
        "reused_symbol_count": reused_count,
        "processed_symbol_count": len(symbol_summaries) - reused_count,
    }


def _entry_universes(topn_plan: dict[str, object]) -> dict[str, list[str]]:
    raw = topn_plan.get("entry_universes", {})
    if not isinstance(raw, dict):
        raise ValueError("entry_universes must be a JSON object")
    return {str(day): [str(symbol) for symbol in symbols] for day, symbols in raw.items() if isinstance(symbols, list)}


def _catalog_rows(catalog: dict[str, object], *, max_symbols: int | None, symbol_offset: int) -> list[dict[str, object]]:
    rows = [row for row in catalog.get("symbols", []) if isinstance(row, dict)]
    ranked = sorted(rows, key=lambda row: (bool(row.get("history_limited", False)), float(row.get("gap_ratio", 1.0)), -int(row.get("bar_count", 0)), str(row.get("symbol", ""))))
    sliced = ranked[symbol_offset:]
    return sliced[:max_symbols] if max_symbols is not None else sliced


def _load_catalog_bars(path: Path, *, symbol: str, max_bars: int | None = None) -> list[RawBar]:
    # Manual split parsing instead of csv.DictReader: the catalog CSVs are simple
    # comma-separated numeric rows with no quoted fields, so this is materially
    # faster on 500k-row shards while producing identical values.
    bars: list[RawBar] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        header = handle.readline().rstrip("\n\r").split(",")
        index = {name: position for position, name in enumerate(header)}
        for name in ("timestamp", "open", "high", "low", "close", "volume"):
            if name not in index:
                raise ValueError(f"missing CSV field in {path}: {name}")
        ts_i = index["timestamp"]
        open_i, high_i, low_i, close_i, volume_i = index["open"], index["high"], index["low"], index["close"], index["volume"]
        symbol_i = index.get("symbol")
        quote_i = index.get("quote_volume")
        source_i = index.get("source")
        for line in handle:
            if max_bars is not None and len(bars) >= max_bars:
                break
            if not line.strip():
                continue
            values = line.rstrip("\n\r").split(",")
            timestamp = parse_utc_datetime(values[ts_i], field_name="timestamp")
            close = float(values[close_i])
            volume = float(values[volume_i])
            row_symbol = values[symbol_i] if symbol_i is not None and values[symbol_i] else symbol
            quote_raw = values[quote_i] if quote_i is not None and quote_i < len(values) else ""
            source_raw = values[source_i] if source_i is not None and source_i < len(values) else ""
            bars.append(
                RawBar(
                    symbol=row_symbol,
                    timestamp=timestamp,
                    timestamp_raw=timestamp.isoformat(),
                    open=float(values[open_i]),
                    high=float(values[high_i]),
                    low=float(values[low_i]),
                    close=close,
                    volume=volume,
                    quote_volume=float(quote_raw) if quote_raw else close * volume,
                    source=source_raw,
                )
            )
    return bars


def _build_1m_feature_rows(bars: list[RawBar], *, entry_universes: dict[str, list[str]], thresholds: CommonFilterThresholds) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    qv_window_5: list[float] = []
    qv_window_15: list[float] = []
    cooldown_until: datetime | None = None
    for index, bar in enumerate(bars):
        qv_window_5.append(bar.quote_volume)
        qv_window_15.append(bar.quote_volume)
        if len(qv_window_5) > 5:
            qv_window_5.pop(0)
        if len(qv_window_15) > 15:
            qv_window_15.pop(0)
        rolling_qv_5 = sum(qv_window_5)
        rolling_qv_15 = sum(qv_window_15)
        prev_close = bars[index - 1].close if index > 0 else bar.close
        close_5m = bars[index - 5].close if index >= 5 else bar.close
        close_60m = bars[index - 60].close if index >= 60 else bar.close
        return_1m = (bar.close / prev_close - 1) if prev_close else 0.0
        return_5m = (bar.close / close_5m - 1) if close_5m else 0.0
        return_60m = (bar.close / close_60m - 1) if close_60m else 0.0
        spike = abs(return_1m) >= thresholds.spike_return_1m_abs or abs(return_5m) >= thresholds.spike_return_5m_abs
        if spike:
            cooldown_until = bar.timestamp + timedelta(minutes=thresholds.cooldown_minutes_after_spike)
        cooldown = cooldown_until is not None and bar.timestamp < cooldown_until
        gap_filled = "gap-filled" in bar.source
        eligible_symbols = set(entry_universes.get(bar.timestamp.date().isoformat(), []))
        entry_eligible = bar.symbol in eligible_symbols
        spread_score = spread_proxy_score(high=bar.high, low=bar.low, close=bar.close, rolling_quote_volume_5m=rolling_qv_5)
        tradable = bar.high >= bar.low and bar.low <= bar.open <= bar.high and bar.low <= bar.close <= bar.high and bar.volume >= 0 and bar.quote_volume >= 0
        reasons = common_block_reasons(
            entry_universe_eligible=entry_eligible,
            tradable_bar=tradable,
            gap_filled_bar=gap_filled,
            rolling_quote_volume_5m=rolling_qv_5,
            rolling_quote_volume_15m=rolling_qv_15,
            spread_score=spread_score,
            return_1m=return_1m,
            return_5m=return_5m,
            cooldown_after_spike=cooldown,
            timestamp_utc=bar.timestamp,
            thresholds=thresholds,
        )
        rows.append(
            {
                "timestamp_utc": bar.timestamp_raw,
                "symbol": bar.symbol,
                "open": round(bar.open, 8),
                "high": round(bar.high, 8),
                "low": round(bar.low, 8),
                "close": round(bar.close, 8),
                "volume": round(bar.volume, 8),
                "quote_volume": round(bar.quote_volume, 8),
                "source": bar.source,
                "entry_universe_eligible": entry_eligible,
                "universe_rank": _rank(entry_universes, bar.timestamp.date().isoformat(), bar.symbol),
                "universe_quote_volume_7d": "",
                "tradable_bar": tradable,
                "gap_filled_bar": gap_filled,
                "liquidity_ok": "liquidity_blocked" not in reasons,
                "spread_proxy_ok": "spread_proxy_blocked" not in reasons,
                "volatility_halt_proxy": "volatility_halt_blocked" in reasons,
                "cooldown_after_spike": cooldown,
                "session_window": session_window(bar.timestamp),
                "common_entry_allowed": not reasons,
                "common_block_reasons": ";".join(reasons),
                "blacklist_blocked": False,
                "news_risk_blocked": False,
                "risk_defense_blocked": False,
                "readiness_blocked": False,
                "rolling_quote_volume_5m": round(rolling_qv_5, 8),
                "rolling_quote_volume_15m": round(rolling_qv_15, 8),
                "return_1m": round(return_1m, 8),
                "return_5m": round(return_5m, 8),
                "return_60m": round(return_60m, 8),
                "range_pct_1m": round((bar.high - bar.low) / bar.close if bar.close else 0.0, 8),
                "spread_proxy_score": round(spread_score, 8),
                "realized_volatility_15m": round(_avg_abs_return(rows[-14:], "return_1m", abs(return_1m)), 8),
            }
        )
    return rows


def _aggregate_feature_rows(rows: list[dict[str, object]], timeframe: int) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for start in range(0, len(rows) - timeframe + 1, timeframe):
        group = rows[start : start + timeframe]
        first = group[0]
        last = group[-1]
        closes = [float(row["close"]) for row in group]
        highs = [float(row["high"]) for row in group]
        lows = [float(row["low"]) for row in group]
        quote_volume = sum(float(row["quote_volume"]) for row in group)
        close = closes[-1]
        rolling_high = max(highs)
        rolling_low = min(lows)
        range_position = (close - rolling_low) / (rolling_high - rolling_low) if rolling_high > rolling_low else 0.5
        timestamp = parse_utc_datetime(str(last["timestamp_utc"]), field_name="timestamp_utc")
        out.append(
            {
                "timestamp_utc": last["timestamp_utc"],
                "bar_start_utc": first["timestamp_utc"],
                "bar_end_utc": last["timestamp_utc"],
                "available_after_utc": (timestamp + timedelta(minutes=1)).isoformat(),
                "symbol": last["symbol"],
                "timeframe_minutes": timeframe,
                "open": first["open"],
                "high": max(highs),
                "low": min(lows),
                "close": close,
                "volume": round(sum(float(row["volume"]) for row in group), 8),
                "quote_volume": round(quote_volume, 8),
                "entry_universe_eligible": any(str(row["entry_universe_eligible"]) == "True" for row in group),
                "common_entry_allowed": any(str(row["common_entry_allowed"]) == "True" for row in group),
                "session_window": last["session_window"],
                "return_1": round(close / float(first["open"]) - 1 if float(first["open"]) else 0.0, 8),
                "return_3": 0.0,
                "return_6": 0.0,
                "rolling_quote_volume_12": round(quote_volume, 8),
                "rolling_quote_volume_24": round(quote_volume, 8),
                "rolling_high_12": rolling_high,
                "rolling_low_12": rolling_low,
                "atr_proxy_12": round((rolling_high - rolling_low) / close if close else 0.0, 8),
                "realized_volatility_12": round(sum(abs(float(row["return_1m"])) for row in group) / len(group), 8),
                "volume_zscore_24": 0.0,
                "range_position_24": round(range_position, 8),
                "drawdown_from_recent_high_24": round(close / rolling_high - 1 if rolling_high else 0.0, 8),
                "bounce_from_recent_low_24": round(close / rolling_low - 1 if rolling_low else 0.0, 8),
                "market_regime": "range",
                "btc_trend_state": "unknown",
                "btc_volatility_state": "unknown",
                "market_breadth_state": "unknown",
                "market_volatility_state": "unknown",
            }
        )
    return out


def _btc_state_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for index, row in enumerate(rows):
        close = float(row["close"])
        close_60 = float(rows[index - 60]["close"]) if index >= 60 else close
        close_240 = float(rows[index - 240]["close"]) if index >= 240 else close
        ret_60 = close / close_60 - 1 if close_60 else 0.0
        ret_240 = close / close_240 - 1 if close_240 else 0.0
        vol_60 = sum(abs(float(item["return_1m"])) for item in rows[max(0, index - 59) : index + 1]) / min(60, index + 1)
        out.append(
            {
                "timestamp_utc": row["timestamp_utc"],
                "btc_trend_state": "danger" if ret_60 <= -0.015 or ret_240 <= -0.030 else "ok",
                "btc_volatility_state": "high" if vol_60 >= 0.030 else "ok",
                "btc_return_60m": round(ret_60, 8),
                "btc_return_240m": round(ret_240, 8),
                "btc_realized_volatility_60m": round(vol_60, 8),
            }
        )
    return out


def _accumulate_market_state(accumulator: dict[str, dict[str, float]], rows: list[dict[str, object]]) -> None:
    for row in rows:
        if str(row["entry_universe_eligible"]) != "True":
            continue
        timestamp = str(row["timestamp_utc"])
        bucket = accumulator.setdefault(timestamp, {"count": 0.0, "positive_60m": 0.0, "abs_return_60m": 0.0})
        return_60m = float(row["return_60m"])
        bucket["count"] += 1.0
        bucket["positive_60m"] += 1.0 if return_60m > 0 else 0.0
        bucket["abs_return_60m"] += abs(return_60m)


def _market_state_rows(accumulator: dict[str, dict[str, float]], btc_rows: list[dict[str, object]]) -> list[dict[str, object]]:
    btc_by_timestamp = {str(row["timestamp_utc"]): row for row in btc_rows}
    rows: list[dict[str, object]] = []
    for timestamp, bucket in sorted(accumulator.items()):
        count = bucket["count"]
        breadth = bucket["positive_60m"] / count if count else 0.0
        avg_abs_return = bucket["abs_return_60m"] / count if count else 0.0
        btc_row = btc_by_timestamp.get(timestamp, {})
        btc_return_240m = float(btc_row.get("btc_return_240m", 0.0) or 0.0)
        btc_vol_60m = float(btc_row.get("btc_realized_volatility_60m", 0.0) or 0.0)
        regime = _market_regime(breadth=breadth, avg_abs_return=avg_abs_return, btc_return_240m=btc_return_240m, btc_vol_60m=btc_vol_60m)
        rows.append(
            {
                "timestamp_utc": timestamp,
                "market_breadth_60m": round(breadth, 8),
                "market_avg_abs_return_60m": round(avg_abs_return, 8),
                "market_breadth_state": "weak" if breadth < 0.35 else "ok",
                "market_volatility_state": "high" if avg_abs_return >= 0.040 else "ok",
                "market_regime": regime,
            }
        )
    if rows:
        return rows
    return [{"timestamp_utc": "", "market_breadth_60m": 0.0, "market_avg_abs_return_60m": 0.0, "market_breadth_state": "missing", "market_volatility_state": "missing", "market_regime": "missing"}]


def _market_regime(*, breadth: float, avg_abs_return: float, btc_return_240m: float, btc_vol_60m: float) -> str:
    if avg_abs_return >= 0.040 or btc_vol_60m >= 0.030:
        return "high_volatility"
    if breadth < 0.35 or btc_return_240m <= -0.030:
        return "bear"
    if breadth >= 0.60 and btc_return_240m > 0:
        return "bull"
    return "range"


def _write_daily_entry_universe(path: Path, entry_universes: dict[str, list[str]], *, top_n: int, lookback_days: int) -> None:
    rows: list[dict[str, object]] = []
    for day, symbols in sorted(entry_universes.items()):
        start = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        for rank, symbol in enumerate(symbols, start=1):
            rows.append(
                {
                    "rebalance_as_of_utc": start.isoformat(),
                    "rebalance_as_of_kst": start.astimezone(timezone(timedelta(hours=9))).isoformat(),
                    "symbol": symbol,
                    "rank": rank,
                    "quote_volume_7d": "",
                    "top_n": top_n,
                    "lookback_days": lookback_days,
                    "eligible_start_utc": start.isoformat(),
                    "eligible_end_utc": end.isoformat(),
                }
            )
    _write_csv(path, rows)


def _write_symbol_entry_windows(path: Path, entry_universes: dict[str, list[str]]) -> None:
    rows: list[dict[str, object]] = []
    for day, symbols in sorted(entry_universes.items()):
        start = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        for rank, symbol in enumerate(symbols, start=1):
            rows.append({"symbol": symbol, "eligible_start_utc": start.isoformat(), "eligible_end_utc": end.isoformat(), "entry_universe_eligible": True, "rank": rank, "quote_volume_7d": ""})
    _write_csv(path, rows)


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    if not rows:
        tmp.write_text("", encoding="utf-8")
        os.replace(tmp, path)
        return
    with tmp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)


def _write_gzip_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # Atomic write: the final path appears only after a complete flush, so a
    # crashed run never leaves a half-written shard that resume would trust.
    # mtime=0 keeps the gzip header reproducible across runs.
    with open(tmp, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=GZIP_COMPRESSLEVEL, mtime=0) as gz:
            with io.TextIOWrapper(gz, newline="", encoding="utf-8") as handle:
                if rows:
                    writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
                    writer.writeheader()
                    writer.writerows(rows)
    os.replace(tmp, path)


def _read_gzip_csv_rows(path: Path) -> list[dict[str, str]]:
    with gzip.open(path, "rt", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _rank(entry_universes: dict[str, list[str]], day: str, symbol: str) -> int | str:
    symbols = entry_universes.get(day, [])
    try:
        return symbols.index(symbol) + 1
    except ValueError:
        return ""


def _avg_abs_return(previous_rows: list[dict[str, object]], key: str, current: float) -> float:
    values = [abs(float(row[key])) for row in previous_rows]
    values.append(abs(current))
    return sum(values) / len(values)
