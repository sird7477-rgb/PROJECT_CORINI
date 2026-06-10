from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from corini.market_data import MarketDataError
from corini.topn import TopNExperimentConfig, estimate_minute_storage, upbit_krw_symbols_from_markets
from corini.upbit import UpbitPublicCandleAdapter


@dataclass(frozen=True)
class DailyQuoteVolume:
    symbol: str
    day: str
    quote_volume: float


def build_upbit_topn_daily_universe(
    *,
    adapter: UpbitPublicCandleAdapter,
    config: TopNExperimentConfig,
    max_symbols: int | None = None,
    minute_batch_size: int = 10,
    request_delay_seconds: float = 0.12,
) -> dict[str, object]:
    if minute_batch_size <= 0:
        raise ValueError("minute_batch_size must be positive")
    markets = adapter.fetch_markets(details=False)
    symbols = upbit_krw_symbols_from_markets(markets)
    if max_symbols is not None:
        if max_symbols <= 0:
            raise ValueError("max_symbols must be positive")
        symbols = symbols[:max_symbols]
    if not symbols:
        raise MarketDataError("no Upbit KRW symbols available")

    rows: list[DailyQuoteVolume] = []
    failures: list[dict[str, str]] = []
    for symbol in symbols:
        try:
            payload = adapter.fetch_recent_daily_candles(
                symbol,
                days=config.history_days,
                request_delay_seconds=request_delay_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - recorded as degraded input, never promoted.
            failures.append({"symbol": symbol, "reason": str(exc)})
            continue
        for item in payload:
            day = _day_key(item)
            rows.append(
                DailyQuoteVolume(
                    symbol=symbol,
                    day=day,
                    quote_volume=float(_required(item, "candle_acc_trade_price")),
                )
            )

    if failures:
        mode = "analysis_only_degraded"
    else:
        mode = "analysis_only"
    entry_universes = _select_daily_entry_universes(rows, config=config)
    tracking_universe = sorted({symbol for symbols_for_day in entry_universes.values() for symbol in symbols_for_day})
    minute_batches = build_minute_collection_batches(
        tracking_universe,
        history_days=config.history_days,
        batch_size=minute_batch_size,
    )
    return {
        "mode": mode,
        "universe_policy": "daily_quote_volume_topn_entry_tracking_union",
        "top_n": config.top_n,
        "history_days": config.history_days,
        "lookback_days": config.lookback_days,
        "rebalance_days": config.rebalance_days,
        "market_symbol_count": len(symbols),
        "daily_row_count": len(rows),
        "failure_count": len(failures),
        "failures": failures,
        "entry_universe_count": len(entry_universes),
        "entry_universes": entry_universes,
        "tracking_symbol_count": len(tracking_universe),
        "tracking_universe": tracking_universe,
        "minute_collection_batches": minute_batches,
        "storage_estimate": estimate_minute_storage(
            symbol_count=max(1, len(tracking_universe)),
            history_days=config.history_days,
        ),
        "warning": (
            "Daily Top-N universe is for collection planning only. Prelive research "
            "still requires normalized 1-minute bars for every tracking symbol."
        ),
    }


def build_minute_collection_batches(
    symbols: list[str],
    *,
    history_days: int,
    batch_size: int,
) -> list[dict[str, object]]:
    if history_days <= 0:
        raise ValueError("history_days must be positive")
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    batches: list[dict[str, object]] = []
    for index in range(0, len(symbols), batch_size):
        batch_symbols = symbols[index : index + batch_size]
        command = (
            "python -m corini.cli --data-source upbit-public "
            f"--symbols {','.join(batch_symbols)} --history-days {history_days} "
            "--strategy all --start-equity 100 --request-delay-seconds 0.12 "
            "--fill-missing-candles "
            f"--output-dir reports/upbit-topn-minute-batch-{len(batches) + 1:03d}"
        )
        batches.append(
            {
                "batch_index": len(batches) + 1,
                "symbol_count": len(batch_symbols),
                "symbols": batch_symbols,
                "history_days": history_days,
                "command": command,
            }
        )
    return batches


def _select_daily_entry_universes(
    rows: list[DailyQuoteVolume],
    *,
    config: TopNExperimentConfig,
) -> dict[str, list[str]]:
    by_day: dict[str, list[DailyQuoteVolume]] = {}
    for row in rows:
        by_day.setdefault(row.day, []).append(row)
    days = sorted(by_day)
    entry_universes: dict[str, list[str]] = {}
    for index, day in enumerate(days):
        if index % config.rebalance_days != 0:
            continue
        lookback_days = days[max(0, index - config.lookback_days) : index]
        if not lookback_days:
            continue
        volume_by_symbol: dict[str, float] = {}
        for lookback_day in lookback_days:
            for row in by_day[lookback_day]:
                volume_by_symbol[row.symbol] = volume_by_symbol.get(row.symbol, 0.0) + row.quote_volume
        ranked = sorted(volume_by_symbol.items(), key=lambda item: (-item[1], item[0]))
        entry_universes[day] = [symbol for symbol, _volume in ranked[: config.top_n]]
    return entry_universes


def _day_key(item: dict[str, object]) -> str:
    candle_date = _required(item, "candle_date_time_utc")
    if not isinstance(candle_date, str):
        raise MarketDataError("candle_date_time_utc must be a string")
    return datetime.fromisoformat(candle_date).date().isoformat()


def _required(item: dict[str, object], key: str) -> object:
    value = item.get(key)
    if value in (None, ""):
        raise MarketDataError(f"Upbit daily candle missing field: {key}")
    return value
