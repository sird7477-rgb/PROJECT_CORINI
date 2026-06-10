from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class CommonFilterThresholds:
    rolling_quote_volume_5m_min: float = 5_000_000.0
    rolling_quote_volume_15m_min: float = 15_000_000.0
    spread_proxy_score_max: float = 0.020
    return_1m_abs_max: float = 0.035
    return_5m_abs_max: float = 0.080
    spike_return_1m_abs: float = 0.030
    spike_return_5m_abs: float = 0.060
    cooldown_minutes_after_spike: int = 10
    market_breadth_min: float = 0.35
    market_avg_abs_return_60m_high: float = 0.040

    def as_dict(self) -> dict[str, object]:
        return self.__dict__.copy()


BLOCKED_REASONS = (
    "not_in_entry_universe",
    "not_tradable_bar",
    "gap_filled_entry_block",
    "liquidity_blocked",
    "spread_proxy_blocked",
    "volatility_halt_blocked",
    "cooldown_after_spike_blocked",
    "btc_trend_blocked",
    "btc_volatility_blocked",
    "market_breadth_blocked",
    "market_volatility_blocked",
    "market_regime_blocked",
    "session_window_blocked",
    "position_limit_blocked",
    "cash_limit_blocked",
    "same_symbol_reentry_cooldown_blocked",
    "strategy_filter_blocked",
    "blacklist_blocked",
    "news_risk_blocked",
    "risk_defense_blocked",
    "readiness_blocked",
    "btc_self_risk_blocked",
    "btc_alt_risk_blocked",
)


def session_window(timestamp_utc: datetime) -> str:
    kst = timestamp_utc.astimezone(timezone(timedelta(hours=9)))
    hour = kst.hour
    minute = kst.minute
    if hour == 9 and minute <= 29:
        return "rebalance_open"
    if 9 <= hour <= 11:
        return "morning"
    if 12 <= hour <= 14:
        return "midday"
    if 15 <= hour <= 17:
        return "afternoon"
    if 18 <= hour <= 23:
        return "evening"
    if 0 <= hour <= 5:
        return "overnight"
    return "pre_rebalance"


def session_blocks_entry(timestamp_utc: datetime) -> bool:
    kst = timestamp_utc.astimezone(timezone(timedelta(hours=9)))
    return kst.hour == 9 and 0 <= kst.minute <= 4


def spread_proxy_score(*, high: float, low: float, close: float, rolling_quote_volume_5m: float) -> float:
    if close <= 0:
        return 999.0
    range_pct = (high - low) / close
    liquidity_scale = max(rolling_quote_volume_5m / 100_000_000.0, 0.1)
    return range_pct / liquidity_scale


def common_block_reasons(
    *,
    entry_universe_eligible: bool,
    tradable_bar: bool,
    gap_filled_bar: bool,
    rolling_quote_volume_5m: float,
    rolling_quote_volume_15m: float,
    spread_score: float,
    return_1m: float,
    return_5m: float,
    cooldown_after_spike: bool,
    timestamp_utc: datetime,
    thresholds: CommonFilterThresholds | None = None,
) -> list[str]:
    t = thresholds or CommonFilterThresholds()
    reasons: list[str] = []
    if not entry_universe_eligible:
        reasons.append("not_in_entry_universe")
    if not tradable_bar:
        reasons.append("not_tradable_bar")
    if gap_filled_bar:
        reasons.append("gap_filled_entry_block")
    if rolling_quote_volume_5m < t.rolling_quote_volume_5m_min or rolling_quote_volume_15m < t.rolling_quote_volume_15m_min:
        reasons.append("liquidity_blocked")
    if spread_score > t.spread_proxy_score_max:
        reasons.append("spread_proxy_blocked")
    if abs(return_1m) > t.return_1m_abs_max or abs(return_5m) > t.return_5m_abs_max:
        reasons.append("volatility_halt_blocked")
    if cooldown_after_spike:
        reasons.append("cooldown_after_spike_blocked")
    if session_blocks_entry(timestamp_utc):
        reasons.append("session_window_blocked")
    return reasons
