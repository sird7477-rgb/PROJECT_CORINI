from __future__ import annotations

import csv
import html
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from corini.backtest import BacktestConfig, Trade
from corini.catalog import select_research_symbol_paths
from corini.data import MinuteBar
from corini.strategy_lab import LabCandidate, _entry_signal, _exit_signal, default_lab_candidates


@dataclass(frozen=True)
class CurvePoint:
    timestamp: str
    equity: float
    price: float


@dataclass(frozen=True)
class CandidateChartResult:
    candidate_id: str
    group: str
    scope: str
    symbol: str
    svg_path: Path
    trade_count: int
    start_equity: float
    end_equity: float
    net_pnl: float
    max_drawdown: float
    fee_bps: float
    slippage_bps: float


def generate_strategy_lab_charts(
    *,
    report_path: Path,
    catalog_path: Path,
    output_dir: Path,
    config: BacktestConfig,
    max_universe_symbols: int = 20,
) -> dict[str, object]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    output_dir.mkdir(parents=True, exist_ok=True)
    symbol_paths = _catalog_symbol_paths(catalog)
    candidates = {candidate.candidate_id: candidate for candidate in default_lab_candidates()}
    universe_symbols = _universe_symbols(report, catalog, max_symbols=max_universe_symbols)
    resampled_cache: dict[tuple[str, int], list[MinuteBar]] = {}

    def get_resampled(symbol: str, timeframe_minutes: int) -> list[MinuteBar]:
        key = (symbol, timeframe_minutes)
        if key not in resampled_cache:
            resampled_cache[key] = load_resampled_csv_bars(
                symbol_paths[symbol],
                symbol=symbol,
                timeframe_minutes=timeframe_minutes,
            )
        return resampled_cache[key]

    results: list[CandidateChartResult] = []

    candidate_groups = (
        ("paper", report.get("paper_candidates", [])),
        ("valid", report.get("valid_candidates", [])),
        ("research", report.get("research_candidates", [])),
    )
    for group_name, rows in candidate_groups:
        for row in rows:
            if not isinstance(row, dict):
                continue
            candidate_id = str(row["candidate_id"])
            base_id = candidate_id.split("::", 1)[0]
            candidate = candidates[base_id]
            symbol = str(row.get("symbol", ""))
            if symbol:
                bars = get_resampled(symbol, candidate.timeframe_minutes)
                curve, trades, max_drawdown = run_candidate_curve(candidate, bars, config=config, already_resampled=True)
                result = _write_single_symbol_svg(
                    candidate_id=candidate_id,
                    group=group_name,
                    candidate=candidate,
                    symbol=symbol,
                    curve=curve,
                    trades=trades,
                    max_drawdown=max_drawdown,
                    config=config,
                    output_dir=output_dir,
                )
            else:
                symbol_bars = {
                    selected_symbol: get_resampled(selected_symbol, candidate.timeframe_minutes)
                    for selected_symbol in universe_symbols
                    if selected_symbol in symbol_paths
                }
                result = _write_universe_svg(
                    candidate_id=candidate_id,
                    group=group_name,
                    candidate=candidate,
                    symbol_bars=symbol_bars,
                    config=config,
                    output_dir=output_dir,
                )
            results.append(result)

    summary_path = output_dir / "candidate-backtest-summary.csv"
    with summary_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(_result_row(results[0]).keys()) if results else ["candidate_id"])
        writer.writeheader()
        for result in results:
            writer.writerow(_result_row(result))
    index_path = _write_index_html(output_dir, results)
    return {
        "mode": "analysis_only",
        "warning": "charting only; not live readiness or order execution",
        "report_path": str(report_path),
        "catalog_path": str(catalog_path),
        "chart_count": len(results),
        "summary_csv": str(summary_path),
        "index_html": str(index_path),
        "charts": [str(result.svg_path) for result in results],
    }


def run_candidate_curve(
    candidate: LabCandidate,
    bars: list[MinuteBar],
    *,
    config: BacktestConfig,
    already_resampled: bool = False,
) -> tuple[list[CurvePoint], list[Trade], float]:
    sampled = bars if already_resampled else _resample_loaded_bars(bars, candidate.timeframe_minutes)
    fee_rate = config.fee_bps / 10_000
    slippage_rate = config.slippage_bps / 10_000
    cash = config.start_equity
    quantity = 0.0
    entry_notional = 0.0
    entry_index = 0
    peak_equity = config.start_equity
    max_drawdown = 0.0
    curve: list[CurvePoint] = []
    trades: list[Trade] = []

    for index, bar in enumerate(sampled):
        if quantity == 0.0 and _entry_signal(candidate, sampled, index):
            order_notional = min(cash, float(candidate.params.get("order_notional", 25.0)))
            if order_notional > 0:
                price = bar.close * (1 + slippage_rate)
                acquired = order_notional / (price * (1 + fee_rate))
                notional = acquired * price
                fee = notional * fee_rate
                cash -= notional + fee
                quantity = acquired
                entry_notional = notional
                entry_index = index
                trades.append(_trade("buy", bar, price, acquired, fee))
        elif quantity > 0.0 and _exit_signal(candidate, sampled, index, entry_index):
            price = bar.close * (1 - slippage_rate)
            notional = quantity * price
            fee = notional * fee_rate
            cash += notional - fee
            sold_quantity = quantity
            quantity = 0.0
            entry_notional = 0.0
            trades.append(_trade("sell", bar, price, sold_quantity, fee))

        equity = cash + quantity * bar.close
        peak_equity = max(peak_equity, equity)
        if peak_equity > 0:
            max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)
        curve.append(CurvePoint(timestamp=bar.timestamp.isoformat(), equity=round(equity, 8), price=bar.close))

    if quantity > 0.0 and sampled:
        last = sampled[-1]
        price = last.close * (1 - slippage_rate)
        notional = quantity * price
        fee = notional * fee_rate
        cash += notional - fee
        trades.append(_trade("sell", last, price, quantity, fee))
        curve[-1] = CurvePoint(timestamp=curve[-1].timestamp, equity=round(cash, 8), price=curve[-1].price)
    return curve, trades, round(max_drawdown, 8)


def load_resampled_csv_bars(path: Path, *, symbol: str, timeframe_minutes: int) -> list[MinuteBar]:
    if timeframe_minutes <= 0:
        raise ValueError("timeframe_minutes must be positive")
    bars: list[MinuteBar] = []
    group: list[dict[str, str]] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            group.append(row)
            if len(group) == timeframe_minutes:
                bars.append(_merge_csv_group(group, symbol=symbol))
                group = []
    return bars


def _resample_loaded_bars(bars: list[MinuteBar], timeframe_minutes: int) -> list[MinuteBar]:
    groups: list[list[MinuteBar]] = []
    current: list[MinuteBar] = []
    for bar in sorted(bars, key=lambda item: item.timestamp):
        current.append(bar)
        if len(current) == timeframe_minutes:
            groups.append(current)
            current = []
    return [_merge_loaded_group(group) for group in groups]


def _write_single_symbol_svg(
    *,
    candidate_id: str,
    group: str,
    candidate: LabCandidate,
    symbol: str,
    curve: list[CurvePoint],
    trades: list[Trade],
    max_drawdown: float,
    config: BacktestConfig,
    output_dir: Path,
) -> CandidateChartResult:
    slug = _slug(candidate_id)
    path = output_dir / f"{group}-{slug}.svg"
    title = f"{_group_label(group)} {candidate_id} 1년 백테스트"
    subtitle = f"{symbol} | 전략군 {candidate.family} | {candidate.timeframe_minutes}분봉 | 수수료 {config.fee_bps}bps + 슬리피지 {config.slippage_bps}bps"
    svg = _svg_document(
        title=title,
        subtitle=subtitle,
        curve=curve,
        trades=trades,
        max_drawdown=max_drawdown,
        start_equity=config.start_equity,
        show_trade_markers=True,
        trade_count=len(trades),
    )
    path.write_text(svg, encoding="utf-8")
    return CandidateChartResult(
        candidate_id=candidate_id,
        group=group,
        scope="symbol",
        symbol=symbol,
        svg_path=path,
        trade_count=len(trades),
        start_equity=config.start_equity,
        end_equity=curve[-1].equity if curve else config.start_equity,
        net_pnl=round((curve[-1].equity if curve else config.start_equity) - config.start_equity, 8),
        max_drawdown=max_drawdown,
        fee_bps=config.fee_bps,
        slippage_bps=config.slippage_bps,
    )


def _write_universe_svg(
    *,
    candidate_id: str,
    group: str,
    candidate: LabCandidate,
    symbol_bars: dict[str, list[MinuteBar]],
    config: BacktestConfig,
    output_dir: Path,
) -> CandidateChartResult:
    curves: list[list[CurvePoint]] = []
    trade_count = 0
    for bars in symbol_bars.values():
        curve, trades, _max_drawdown = run_candidate_curve(candidate, bars, config=config)
        if curve:
            curves.append(curve)
            trade_count += len(trades)
    aggregate = _aggregate_curves(curves)
    max_drawdown = _curve_drawdown(aggregate)
    slug = _slug(candidate_id)
    path = output_dir / f"{group}-{slug}.svg"
    title = f"{_group_label(group)} {candidate_id} 1년 유니버스 백테스트"
    subtitle = f"{len(curves)}개 종목 동일금액 포트폴리오 | 전략군 {candidate.family} | {candidate.timeframe_minutes}분봉"
    svg = _svg_document(
        title=title,
        subtitle=subtitle,
        curve=aggregate,
        trades=[],
        max_drawdown=max_drawdown,
        start_equity=config.start_equity * len(curves),
        show_trade_markers=False,
        trade_count=trade_count,
    )
    path.write_text(svg, encoding="utf-8")
    start_equity = config.start_equity * len(curves)
    end_equity = aggregate[-1].equity if aggregate else start_equity
    return CandidateChartResult(
        candidate_id=candidate_id,
        group=group,
        scope="universe",
        symbol=f"{len(curves)} symbols",
        svg_path=path,
        trade_count=trade_count,
        start_equity=start_equity,
        end_equity=end_equity,
        net_pnl=round(end_equity - start_equity, 8),
        max_drawdown=max_drawdown,
        fee_bps=config.fee_bps,
        slippage_bps=config.slippage_bps,
    )


def _svg_document(
    *,
    title: str,
    subtitle: str,
    curve: list[CurvePoint],
    trades: list[Trade],
    max_drawdown: float,
    start_equity: float,
    show_trade_markers: bool,
    trade_count: int,
) -> str:
    width = 1120
    height = 680
    left = 70
    top = 110
    chart_width = 980
    chart_height = 450
    end_equity = curve[-1].equity if curve else start_equity
    net = end_equity - start_equity
    equity_points = _downsample(curve, max_points=900)
    equity_line = _polyline(equity_points, lambda point: point.equity, left, top, chart_width, chart_height)
    price_line = _polyline(equity_points, lambda point: point.price, left, top, chart_width, chart_height)
    markers = _trade_markers(trades, equity_points, left, top, chart_width, chart_height) if show_trade_markers else ""
    y_min = min((point.equity for point in curve), default=start_equity)
    y_max = max((point.equity for point in curve), default=start_equity)
    escaped_title = html.escape(title)
    escaped_subtitle = html.escape(subtitle)
    first_ts = curve[0].timestamp[:10] if curve else ""
    last_ts = curve[-1].timestamp[:10] if curve else ""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <rect width="100%" height="100%" fill="#f8fafc"/>
  <text x="56" y="48" font-family="Arial, sans-serif" font-size="26" font-weight="700" fill="#111827">{escaped_title}</text>
  <text x="56" y="78" font-family="Arial, sans-serif" font-size="14" fill="#475569">{escaped_subtitle}</text>
  <rect x="{left}" y="{top}" width="{chart_width}" height="{chart_height}" fill="#ffffff" stroke="#cbd5e1"/>
  <line x1="{left}" y1="{top + chart_height}" x2="{left + chart_width}" y2="{top + chart_height}" stroke="#94a3b8"/>
  <line x1="{left}" y1="{top}" x2="{left}" y2="{top + chart_height}" stroke="#94a3b8"/>
  <text x="{left}" y="{top + chart_height + 30}" font-family="Arial, sans-serif" font-size="12" fill="#64748b">{html.escape(first_ts)}</text>
  <text x="{left + chart_width - 75}" y="{top + chart_height + 30}" font-family="Arial, sans-serif" font-size="12" fill="#64748b">{html.escape(last_ts)}</text>
  <text x="16" y="{top + 8}" font-family="Arial, sans-serif" font-size="12" fill="#64748b">{y_max:.2f}</text>
  <text x="16" y="{top + chart_height}" font-family="Arial, sans-serif" font-size="12" fill="#64748b">{y_min:.2f}</text>
  <path d="{price_line}" fill="none" stroke="#94a3b8" stroke-width="1.25" opacity="0.55"/>
  <path d="{equity_line}" fill="none" stroke="#2563eb" stroke-width="2.5"/>
  {markers}
  <rect x="70" y="600" width="980" height="1" fill="#cbd5e1"/>
  <text x="70" y="628" font-family="Arial, sans-serif" font-size="14" fill="#111827">시작 {start_equity:.4f} | 종료 {end_equity:.4f} | 순손익 {net:.4f} | 최대낙폭 {max_drawdown:.4%} | 거래 {trade_count}회</text>
  <text x="70" y="653" font-family="Arial, sans-serif" font-size="12" fill="#64748b">파란색: 자산 곡선. 회색: 정규화 가격 곡선. 초록/빨강: 매수/매도 지점.</text>
</svg>
"""


def _polyline(points: list[CurvePoint], value_fn, left: int, top: int, width: int, height: int) -> str:
    if not points:
        return ""
    values = [float(value_fn(point)) for point in points]
    low = min(values)
    high = max(values)
    span = high - low or 1.0
    coords: list[str] = []
    count = len(points)
    for index, point in enumerate(points):
        x = left + (width * index / max(1, count - 1))
        y = top + height - ((float(value_fn(point)) - low) / span * height)
        coords.append(("M" if index == 0 else "L") + f"{x:.2f},{y:.2f}")
    return " ".join(coords)


def _trade_markers(trades: list[Trade], points: list[CurvePoint], left: int, top: int, width: int, height: int) -> str:
    if not trades or not points:
        return ""
    timestamps = [point.timestamp for point in points]
    prices = [point.price for point in points]
    low = min(prices)
    high = max(prices)
    span = high - low or 1.0
    circles: list[str] = []
    for trade in trades[:400]:
        index = _nearest_index(timestamps, trade.timestamp)
        x = left + (width * index / max(1, len(points) - 1))
        y = top + height - ((trade.price - low) / span * height)
        fill = "#16a34a" if trade.side == "buy" else "#dc2626"
        circles.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3.5" fill="{fill}" opacity="0.85"/>')
    return "\n  ".join(circles)


def _aggregate_curves(curves: list[list[CurvePoint]]) -> list[CurvePoint]:
    if not curves:
        return []
    length = max(len(curve) for curve in curves)
    aggregate: list[CurvePoint] = []
    for index in range(length):
        active = [curve[index] for curve in curves if index < len(curve)]
        if not active:
            continue
        equity = sum(point.equity for point in active)
        price = sum(point.price for point in active) / len(active)
        aggregate.append(CurvePoint(timestamp=active[0].timestamp, equity=round(equity, 8), price=price))
    return aggregate


def _merge_csv_group(group: list[dict[str, str]], *, symbol: str) -> MinuteBar:
    first = group[0]
    last = group[-1]
    timestamp = datetime.fromisoformat(first["timestamp"].replace("Z", "+00:00")).astimezone(timezone.utc)
    ingested_raw = last.get("ingested_at") or first["timestamp"]
    ingested_at = datetime.fromisoformat(ingested_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    return MinuteBar(
        symbol=symbol,
        timestamp=timestamp,
        open=float(first["open"]),
        high=max(float(row["high"]) for row in group),
        low=min(float(row["low"]) for row in group),
        close=float(last["close"]),
        volume=sum(float(row["volume"]) for row in group),
        quote_volume=sum(float(row["quote_volume"]) for row in group),
        source="catalog-chart:resampled",
        ingested_at=ingested_at,
    )


def _merge_loaded_group(group: list[MinuteBar]) -> MinuteBar:
    first = group[0]
    last = group[-1]
    return MinuteBar(
        symbol=first.symbol,
        timestamp=first.timestamp,
        open=first.open,
        high=max(bar.high for bar in group),
        low=min(bar.low for bar in group),
        close=last.close,
        volume=sum(bar.volume for bar in group),
        quote_volume=sum(bar.quote_volume for bar in group),
        source="catalog-chart:resampled",
        ingested_at=last.ingested_at,
    )


def _curve_drawdown(curve: list[CurvePoint]) -> float:
    peak = 0.0
    max_drawdown = 0.0
    for point in curve:
        peak = max(peak, point.equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - point.equity) / peak)
    return round(max_drawdown, 8)


def _downsample(points: list[CurvePoint], *, max_points: int) -> list[CurvePoint]:
    if len(points) <= max_points:
        return points
    step = len(points) / max_points
    sampled = [points[int(index * step)] for index in range(max_points)]
    if sampled[-1] != points[-1]:
        sampled.append(points[-1])
    return sampled


def _catalog_symbol_paths(catalog: dict[str, object]) -> dict[str, Path]:
    return {
        str(row["symbol"]): Path(str(row["market_data_csv"]))
        for row in catalog.get("symbols", [])
        if isinstance(row, dict) and "symbol" in row and "market_data_csv" in row
    }


def _universe_symbols(report: dict[str, object], catalog: dict[str, object], *, max_symbols: int) -> list[str]:
    paths = select_research_symbol_paths(catalog, max_symbols=max_symbols)
    by_path = {str(row["market_data_csv"]): str(row["symbol"]) for row in catalog.get("symbols", []) if isinstance(row, dict)}
    return [by_path.get(str(path), path.parent.name.replace("_", "-")) for path in paths]


def _nearest_index(values: list[str], target: str) -> int:
    for index, value in enumerate(values):
        if value >= target:
            return index
    return len(values) - 1


def _trade(side: str, bar: MinuteBar, price: float, quantity: float, fee: float) -> Trade:
    return Trade(side=side, symbol=bar.symbol, timestamp=bar.timestamp.isoformat(), price=round(price, 8), quantity=round(quantity, 8), fee=round(fee, 8))


def _result_row(result: CandidateChartResult) -> dict[str, object]:
    return {
        "candidate_id": result.candidate_id,
        "group": result.group,
        "scope": result.scope,
        "symbol": result.symbol,
        "trade_count": result.trade_count,
        "start_equity": round(result.start_equity, 8),
        "end_equity": round(result.end_equity, 8),
        "net_pnl": round(result.net_pnl, 8),
        "max_drawdown": round(result.max_drawdown, 8),
        "fee_bps": result.fee_bps,
        "slippage_bps": result.slippage_bps,
        "svg_path": str(result.svg_path),
    }


def _write_index_html(output_dir: Path, results: list[CandidateChartResult]) -> Path:
    path = output_dir / "index.html"
    sections = []
    for result in results:
        src = html.escape(result.svg_path.name)
        title = html.escape(f"{_group_label(result.group)} | {result.candidate_id}")
        sections.append(f"<section><h2>{title}</h2><img src=\"{src}\" alt=\"{title}\" /></section>")
    path.write_text(
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>전략 후보 1년 백테스트</title>"
        "<style>body{font-family:Arial,sans-serif;background:#f8fafc;color:#111827;margin:24px}"
        "section{margin:0 0 32px 0}img{max-width:100%;border:1px solid #cbd5e1;background:white}</style>"
        "</head><body><h1>전략 후보 1년 백테스트</h1>"
        + "\n".join(sections)
        + "</body></html>",
        encoding="utf-8",
    )
    return path


def _slug(value: str) -> str:
    return "".join(char.lower() if char.isalnum() else "-" for char in value).strip("-")


def _group_label(group: str) -> str:
    return {"paper": "페이퍼후보", "valid": "통과후보", "research": "연구후보"}.get(group, group)
