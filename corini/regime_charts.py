from __future__ import annotations

import csv
import html
import json
from dataclasses import dataclass
from pathlib import Path

from corini.backtest import BacktestConfig
from corini.data import MinuteBar
from corini.regime_lab import classify_regimes, _regime_allows
from corini.strategy_lab import LabCandidate, _entry_signal, _exit_signal, default_lab_candidates
from corini.strategy_lab_charts import load_resampled_csv_bars


@dataclass(frozen=True)
class EquityPoint:
    timestamp: str
    baseline: float
    adaptive: float
    price: float


def generate_regime_adaptive_charts(
    *,
    catalog_path: Path,
    candidate_report_path: Path,
    regime_report_path: Path,
    output_dir: Path,
    config: BacktestConfig,
) -> dict[str, object]:
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    candidate_report = json.loads(candidate_report_path.read_text(encoding="utf-8"))
    regime_report = json.loads(regime_report_path.read_text(encoding="utf-8"))
    output_dir.mkdir(parents=True, exist_ok=True)

    symbol_paths = {
        str(row["symbol"]): Path(str(row["market_data_csv"]))
        for row in catalog.get("symbols", [])
        if isinstance(row, dict)
    }
    candidates = {candidate.candidate_id: candidate for candidate in default_lab_candidates()}
    comparison = {str(row["candidate_id"]): row for row in regime_report.get("comparison_rows", []) if isinstance(row, dict)}
    chart_rows: list[dict[str, object]] = []

    for row in candidate_report.get("paper_candidates", []):
        if not isinstance(row, dict):
            continue
        candidate_id = str(row["candidate_id"])
        base_id = str(row["base_candidate_id"])
        symbol = str(row["symbol"])
        candidate = candidates[base_id]
        bars = load_resampled_csv_bars(
            symbol_paths[symbol],
            symbol=symbol,
            timeframe_minutes=candidate.timeframe_minutes,
        )
        labels = classify_regimes(bars)
        curve, blocked_count = _baseline_adaptive_curve(candidate, bars, labels, config=config)
        comparison_row = comparison.get(candidate_id, {})
        svg_path = output_dir / f"{_slug(candidate_id)}-regime-adaptive.svg"
        svg_path.write_text(
            _svg(
                title=f"{symbol} {base_id} regime-adaptive 비교",
                subtitle=f"4시간봉 | 수수료 {config.fee_bps}bps + 슬리피지 {config.slippage_bps}bps",
                curve=curve,
                comparison=comparison_row,
                blocked_count=blocked_count,
            ),
            encoding="utf-8",
        )
        chart_rows.append(
            {
                "candidate_id": candidate_id,
                "symbol": symbol,
                "baseline_net_pnl": comparison_row.get("baseline_net_pnl", ""),
                "adaptive_net_pnl": comparison_row.get("adaptive_net_pnl", ""),
                "baseline_max_drawdown": comparison_row.get("baseline_max_drawdown", ""),
                "adaptive_max_drawdown": comparison_row.get("adaptive_max_drawdown", ""),
                "blocked_entry_count": comparison_row.get("blocked_entry_count", blocked_count),
                "loss_avoidance_ratio": comparison_row.get("loss_avoidance_ratio", ""),
                "svg_path": str(svg_path),
            }
        )

    summary_path = output_dir / "regime-adaptive-chart-summary.csv"
    _write_csv(summary_path, chart_rows)
    index_path = _write_index(output_dir, chart_rows)
    return {
        "mode": "analysis_only",
        "chart_count": len(chart_rows),
        "summary_csv": str(summary_path),
        "index_html": str(index_path),
        "charts": [str(row["svg_path"]) for row in chart_rows],
    }


def _baseline_adaptive_curve(
    candidate: LabCandidate,
    bars: list[MinuteBar],
    labels: list[str],
    *,
    config: BacktestConfig,
) -> tuple[list[EquityPoint], int]:
    baseline_state = _State(config.start_equity)
    adaptive_state = _State(config.start_equity)
    baseline_entry_index = 0
    adaptive_entry_index = 0
    blocked_count = 0
    points: list[EquityPoint] = []

    for index, bar in enumerate(bars):
        if baseline_state.quantity == 0.0 and _entry_signal(candidate, bars, index):
            baseline_entry_index = index
            baseline_state.buy(bar, config)
        elif baseline_state.quantity > 0.0 and _exit_signal(candidate, bars, index, baseline_entry_index):
            baseline_state.sell(bar, config)

        if adaptive_state.quantity == 0.0 and _entry_signal(candidate, bars, index):
            if _regime_allows(candidate, labels[index]):
                adaptive_entry_index = index
                adaptive_state.buy(bar, config)
            else:
                blocked_count += 1
        elif adaptive_state.quantity > 0.0 and _exit_signal(candidate, bars, index, adaptive_entry_index):
            adaptive_state.sell(bar, config)

        points.append(
            EquityPoint(
                timestamp=bar.timestamp.isoformat(),
                baseline=round(baseline_state.equity(bar), 8),
                adaptive=round(adaptive_state.equity(bar), 8),
                price=bar.close,
            )
        )

    if bars:
        last = bars[-1]
        if baseline_state.quantity > 0.0:
            baseline_state.sell(last, config)
        if adaptive_state.quantity > 0.0:
            adaptive_state.sell(last, config)
        points[-1] = EquityPoint(points[-1].timestamp, round(baseline_state.cash, 8), round(adaptive_state.cash, 8), points[-1].price)
    return points, blocked_count


class _State:
    def __init__(self, cash: float) -> None:
        self.cash = cash
        self.quantity = 0.0

    def buy(self, bar: MinuteBar, config: BacktestConfig) -> None:
        fee_rate = config.fee_bps / 10_000
        slippage_rate = config.slippage_bps / 10_000
        order_notional = min(self.cash, 25.0)
        if order_notional <= 0:
            return
        price = bar.close * (1 + slippage_rate)
        acquired = order_notional / (price * (1 + fee_rate))
        notional = acquired * price
        fee = notional * fee_rate
        self.cash -= notional + fee
        self.quantity = acquired

    def sell(self, bar: MinuteBar, config: BacktestConfig) -> None:
        fee_rate = config.fee_bps / 10_000
        slippage_rate = config.slippage_bps / 10_000
        price = bar.close * (1 - slippage_rate)
        notional = self.quantity * price
        fee = notional * fee_rate
        self.cash += notional - fee
        self.quantity = 0.0

    def equity(self, bar: MinuteBar) -> float:
        return self.cash + self.quantity * bar.close


def _svg(*, title: str, subtitle: str, curve: list[EquityPoint], comparison: dict[str, object], blocked_count: int) -> str:
    width = 1120
    height = 680
    left = 70
    top = 110
    chart_width = 980
    chart_height = 450
    sampled = _downsample(curve, max_points=900)
    baseline_path = _polyline(sampled, lambda point: point.baseline, left, top, chart_width, chart_height)
    adaptive_path = _polyline(sampled, lambda point: point.adaptive, left, top, chart_width, chart_height)
    price_path = _polyline(sampled, lambda point: point.price, left, top, chart_width, chart_height)
    y_values = [point.baseline for point in curve] + [point.adaptive for point in curve]
    y_min = min(y_values) if y_values else 100
    y_max = max(y_values) if y_values else 100
    first_ts = curve[0].timestamp[:10] if curve else ""
    last_ts = curve[-1].timestamp[:10] if curve else ""
    baseline_net = comparison.get("baseline_net_pnl", "")
    adaptive_net = comparison.get("adaptive_net_pnl", "")
    baseline_dd = comparison.get("baseline_max_drawdown", "")
    adaptive_dd = comparison.get("adaptive_max_drawdown", "")
    avoidance = comparison.get("loss_avoidance_ratio", "")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <rect width="100%" height="100%" fill="#f8fafc"/>
  <text x="56" y="48" font-family="Arial, sans-serif" font-size="25" font-weight="700" fill="#111827">{html.escape(title)}</text>
  <text x="56" y="78" font-family="Arial, sans-serif" font-size="14" fill="#475569">{html.escape(subtitle)}</text>
  <rect x="{left}" y="{top}" width="{chart_width}" height="{chart_height}" fill="#ffffff" stroke="#cbd5e1"/>
  <line x1="{left}" y1="{top + chart_height}" x2="{left + chart_width}" y2="{top + chart_height}" stroke="#94a3b8"/>
  <line x1="{left}" y1="{top}" x2="{left}" y2="{top + chart_height}" stroke="#94a3b8"/>
  <text x="{left}" y="{top + chart_height + 30}" font-family="Arial, sans-serif" font-size="12" fill="#64748b">{html.escape(first_ts)}</text>
  <text x="{left + chart_width - 75}" y="{top + chart_height + 30}" font-family="Arial, sans-serif" font-size="12" fill="#64748b">{html.escape(last_ts)}</text>
  <text x="16" y="{top + 8}" font-family="Arial, sans-serif" font-size="12" fill="#64748b">{y_max:.2f}</text>
  <text x="16" y="{top + chart_height}" font-family="Arial, sans-serif" font-size="12" fill="#64748b">{y_min:.2f}</text>
  <path d="{price_path}" fill="none" stroke="#94a3b8" stroke-width="1.2" opacity="0.45"/>
  <path d="{baseline_path}" fill="none" stroke="#2563eb" stroke-width="2.3"/>
  <path d="{adaptive_path}" fill="none" stroke="#dc2626" stroke-width="2.3"/>
  <rect x="70" y="600" width="980" height="1" fill="#cbd5e1"/>
  <text x="70" y="625" font-family="Arial, sans-serif" font-size="14" fill="#111827">baseline 순손익 {baseline_net} / MDD {baseline_dd} | adaptive 순손익 {adaptive_net} / MDD {adaptive_dd}</text>
  <text x="70" y="650" font-family="Arial, sans-serif" font-size="12" fill="#64748b">파란색: 기존 전략. 빨간색: regime-adaptive. 회색: 정규화 가격. 차단 진입 {blocked_count}회, 손실 회피율 {avoidance}</text>
</svg>
"""


def _polyline(points: list[EquityPoint], value_fn, left: int, top: int, width: int, height: int) -> str:
    if not points:
        return ""
    values = [float(value_fn(point)) for point in points]
    low = min(values)
    high = max(values)
    span = high - low or 1.0
    coords: list[str] = []
    for index, point in enumerate(points):
        x = left + (width * index / max(1, len(points) - 1))
        y = top + height - ((float(value_fn(point)) - low) / span * height)
        coords.append(("M" if index == 0 else "L") + f"{x:.2f},{y:.2f}")
    return " ".join(coords)


def _downsample(points: list[EquityPoint], *, max_points: int) -> list[EquityPoint]:
    if len(points) <= max_points:
        return points
    step = len(points) / max_points
    sampled = [points[int(index * step)] for index in range(max_points)]
    if sampled[-1] != points[-1]:
        sampled.append(points[-1])
    return sampled


def _write_index(output_dir: Path, rows: list[dict[str, object]]) -> Path:
    path = output_dir / "index.html"
    sections = []
    for row in rows:
        src = html.escape(Path(str(row["svg_path"])).name)
        title = html.escape(str(row["candidate_id"]))
        sections.append(f"<section><h2>{title}</h2><img src=\"{src}\" alt=\"{title}\" /></section>")
    path.write_text(
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>Regime Adaptive Charts</title>"
        "<style>body{font-family:Arial,sans-serif;background:#f8fafc;color:#111827;margin:24px}"
        "section{margin:0 0 32px 0}img{max-width:100%;border:1px solid #cbd5e1;background:white}</style>"
        "</head><body><h1>Regime Adaptive Charts</h1>"
        + "\n".join(sections)
        + "</body></html>",
        encoding="utf-8",
    )
    return path


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _slug(value: str) -> str:
    return "".join(char.lower() if char.isalnum() else "-" for char in value).strip("-")
