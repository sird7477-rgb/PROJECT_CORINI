from __future__ import annotations

import csv
import html
import json
from collections import Counter
from pathlib import Path


PALETTE = ["#0b5cab", "#147d64", "#b4690e", "#7b3fb4", "#b42318", "#0f7b8a", "#5f6b73", "#9a6700"]


def generate_realistic_intraday_charts(report_path: Path, output_dir: Path, *, display_seed_krw: float = 1_000_000.0, top_n: int = 10) -> dict[str, Path]:
    """Build the human-facing graphical report for a realistic-intraday lab run.

    All money is shown on a 1,000,000 KRW seed scale (the backtest itself uses a
    seed of 100 in seed-currency units; equity is scaled for display only)."""
    report = json.loads(report_path.read_text(encoding="utf-8"))
    output_dir.mkdir(parents=True, exist_ok=True)
    matrix = [row for row in report.get("matrix", []) if isinstance(row, dict)]
    ranked = sorted(matrix, key=lambda row: _f(row.get("score")), reverse=True)
    top_rows = ranked[:top_n]
    start_equity = float(report.get("start_equity") or 100.0)
    replay_rows = _read_replay_rows(report_path.parent / "candidate-replay-log.csv")
    equity_series = _equity_series_by_candidate(replay_rows, start_equity, display_seed_krw)

    paths = {
        "seed_equity_svg": output_dir / "시드변화_100만원.svg",
        "cumulative_return_svg": output_dir / "누적수익률.svg",
        "drawdown_svg": output_dir / "낙폭_MDD.svg",
        "trade_count_svg": output_dir / "매매횟수.svg",
        "win_rate_svg": output_dir / "승률.svg",
        "position_changes_svg": output_dir / "보유종목변화.svg",
        "rejection_svg": output_dir / "탈락사유.svg",
        "index_html": output_dir / "index.html",
    }

    paths["seed_equity_svg"].write_text(
        _multi_line_svg("시드 변화 (100만원 시작)", equity_series, y_suffix="원"),
        encoding="utf-8",
    )
    paths["cumulative_return_svg"].write_text(
        _bar_svg("누적수익률 (365일, 시드 대비)", _return_rows(top_rows, start_equity), suffix="%"),
        encoding="utf-8",
    )
    paths["drawdown_svg"].write_text(
        _bar_svg("최대 낙폭 (MDD)", [( _label(r), _f(r.get("worst_max_drawdown")) * 100) for r in top_rows], suffix="%", positive_is_good=False),
        encoding="utf-8",
    )
    paths["trade_count_svg"].write_text(
        _bar_svg("매매횟수 (365일 라운드트립)", [(_label(r), _f(r.get("round_trip_count_365d") or r.get("trade_count_365d"))) for r in top_rows], suffix="회"),
        encoding="utf-8",
    )
    paths["win_rate_svg"].write_text(
        _bar_svg("승률 (완료 라운드트립)", [(_label(r), _f(r.get("win_rate_365d")) * 100) for r in top_rows], suffix="%"),
        encoding="utf-8",
    )
    paths["position_changes_svg"].write_text(
        _position_count_svg("보유 포지션 변화 (상위 후보)", replay_rows),
        encoding="utf-8",
    )
    paths["rejection_svg"].write_text(
        _bar_svg("탈락 사유 빈도", _rejection_rows(matrix), suffix="건", positive_is_good=False),
        encoding="utf-8",
    )
    paths["index_html"].write_text(_index_html(report, paths, top_rows), encoding="utf-8")
    return paths


def _f(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def _label(row: dict[str, object]) -> str:
    return f"{row.get('base_candidate_id')} {row.get('symbol')}"


def _read_replay_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with path.open("r", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _return_rows(matrix: list[dict[str, object]], start_equity: float) -> list[tuple[str, float]]:
    rows: list[tuple[str, float]] = []
    for row in matrix:
        value = _f(row.get("net_pnl_365d")) / start_equity * 100 if start_equity else 0.0
        rows.append((_label(row), value))
    return rows


def _rejection_rows(matrix: list[dict[str, object]]) -> list[tuple[str, float]]:
    counter: Counter[str] = Counter()
    for row in matrix:
        for reason in str(row.get("rejection_reasons", "")).split(";"):
            reason = reason.strip()
            if reason:
                counter[reason] += 1
    return [(reason, float(count)) for reason, count in counter.most_common(12)]


def _equity_series_by_candidate(replay_rows: list[dict[str, str]], start_equity: float, display_seed_krw: float, *, max_series: int = 5) -> list[tuple[str, list[float]]]:
    grouped: dict[str, list[float]] = {}
    order: list[str] = []
    for row in replay_rows:
        candidate_id = str(row.get("candidate_id", ""))
        if candidate_id not in grouped:
            grouped[candidate_id] = [display_seed_krw]
            order.append(candidate_id)
        equity = _f(row.get("equity"))
        grouped[candidate_id].append(equity / start_equity * display_seed_krw if start_equity else equity)
    return [(candidate_id, grouped[candidate_id]) for candidate_id in order[:max_series]]


def _bar_svg(title: str, rows: list[tuple[str, float]], *, suffix: str, positive_is_good: bool = True) -> str:
    width = 980
    top = 56
    bar_h = 22
    gap = 12
    if not rows:
        return _empty_svg(title)
    height = max(180, top + len(rows) * (bar_h + gap) + 40)
    max_abs = max((abs(value) for _, value in rows), default=1.0) or 1.0
    baseline = 360
    scale = 300 / max_abs
    body = [_svg_header(width, height, title)]
    for index, (label, value) in enumerate(rows):
        y = top + index * (bar_h + gap)
        bar_w = abs(value) * scale
        x = baseline if value >= 0 else baseline - bar_w
        good = (value >= 0) if positive_is_good else (value <= 0)
        color = "#147d64" if good else "#b42318"
        body.append(f'<text x="20" y="{y + 16}" font-size="13" fill="#263238">{html.escape(label[:40])}</text>')
        body.append(f'<rect x="{x:.2f}" y="{y}" width="{bar_w:.2f}" height="{bar_h}" fill="{color}" rx="3"/>')
        body.append(f'<text x="{baseline + 305}" y="{y + 16}" font-size="13" fill="#263238">{value:,.2f}{suffix}</text>')
    body.append(f'<line x1="{baseline}" y1="{top - 10}" x2="{baseline}" y2="{height - 30}" stroke="#5f6b73" stroke-width="1"/>')
    body.append("</svg>")
    return "\n".join(body)


def _multi_line_svg(title: str, series: list[tuple[str, list[float]]], *, y_suffix: str) -> str:
    width = 980
    height = 460
    left = 80
    top = 64
    plot_w = 820
    plot_h = 300
    non_trivial = [(name, values) for name, values in series if len(values) > 1]
    if not non_trivial:
        return _empty_svg(title, note="체결 이벤트가 없어 시작 시드만 표시됩니다 (fallback 시 정상).")
    all_values = [value for _, values in non_trivial for value in values]
    min_v = min(all_values)
    max_v = max(all_values)
    span = max(max_v - min_v, 1.0)
    body = [_svg_header(width, height, title)]
    # baseline (seed start)
    seed = non_trivial[0][1][0]
    seed_y = top + plot_h - ((seed - min_v) / span * plot_h)
    body.append(f'<line x1="{left}" y1="{seed_y:.1f}" x2="{left + plot_w}" y2="{seed_y:.1f}" stroke="#c2cbd1" stroke-width="1" stroke-dasharray="4 4"/>')
    for series_index, (name, values) in enumerate(non_trivial):
        color = PALETTE[series_index % len(PALETTE)]
        points = []
        for index, value in enumerate(values):
            x = left + (plot_w * index / max(1, len(values) - 1))
            y = top + plot_h - ((value - min_v) / span * plot_h)
            points.append(f"{x:.2f},{y:.2f}")
        body.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="{color}" stroke-width="2"/>')
        body.append(f'<text x="{left}" y="{top + plot_h + 24 + series_index * 18}" font-size="12" fill="{color}">{html.escape(name[:46])} → {values[-1]:,.0f}{y_suffix}</text>')
    body.append(f'<text x="{left + plot_w - 220}" y="{top - 16}" font-size="12" fill="#5f6b73">min {min_v:,.0f}{y_suffix} / max {max_v:,.0f}{y_suffix}</text>')
    body.append("</svg>")
    return "\n".join(body)


def _position_count_svg(title: str, replay_rows: list[dict[str, str]]) -> str:
    # Number of concurrently held candidate positions over the event sequence.
    if not replay_rows:
        return _empty_svg(title, note="체결 이벤트가 없어 보유 포지션 변화가 없습니다.")
    timeline: list[tuple[str, int]] = []
    held: dict[str, bool] = {}
    for row in replay_rows:
        candidate_id = str(row.get("candidate_id", ""))
        held[candidate_id] = str(row.get("held_position_active", "")).strip().lower() == "true"
        timeline.append((str(row.get("timestamp", "")), sum(1 for active in held.values() if active)))
    width = 980
    height = 320
    left = 70
    top = 60
    plot_w = 840
    plot_h = 200
    max_count = max((count for _, count in timeline), default=1) or 1
    points = []
    for index, (_, count) in enumerate(timeline):
        x = left + (plot_w * index / max(1, len(timeline) - 1))
        y = top + plot_h - (count / max_count * plot_h)
        points.append(f"{x:.2f},{y:.2f}")
    body = [_svg_header(width, height, title)]
    body.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="#0b5cab" stroke-width="2"/>')
    body.append(f'<text x="{left}" y="{top + plot_h + 30}" font-size="12" fill="#5f6b73">동시 보유 포지션 최대 {max_count}개 · 이벤트 {len(timeline)}건</text>')
    body.append("</svg>")
    return "\n".join(body)


def _empty_svg(title: str, note: str = "표시할 데이터가 없습니다.") -> str:
    return "\n".join(
        [
            _svg_header(980, 200, title),
            f'<text x="40" y="120" font-size="16" fill="#5f6b73">{html.escape(note)}</text>',
            "</svg>",
        ]
    )


def _svg_header(width: int, height: int, title: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        f'<rect width="100%" height="100%" fill="#f8faf9"/>'
        f'<text x="32" y="34" font-size="20" font-weight="700" fill="#172026">{html.escape(title)}</text>'
    )


def _metrics_table(top_rows: list[dict[str, object]]) -> str:
    if not top_rows:
        return "<p>matrix 행이 없습니다.</p>"
    columns = [
        ("후보", lambda r: _label(r)),
        ("paper", lambda r: "✅" if str(r.get("passes_paper_gate")).lower() == "true" else "—"),
        ("순수익365d", lambda r: f"{_f(r.get('net_pnl_365d')):,.2f}"),
        ("시드대비%", lambda r: f"{_f(r.get('return_on_seed_365d')) * 100:,.1f}%"),
        ("MDD%", lambda r: f"{_f(r.get('worst_max_drawdown')) * 100:,.1f}%"),
        ("라운드트립", lambda r: f"{int(_f(r.get('round_trip_count_365d') or r.get('trade_count_365d')))}"),
        ("승률%", lambda r: f"{_f(r.get('win_rate_365d')) * 100:,.1f}%"),
        ("PF", lambda r: f"{_f(r.get('profit_factor_365d')):,.2f}"),
        ("단일거래비중", lambda r: f"{_f(r.get('single_trade_net_pnl_share_365d')):,.2f}"),
        ("WF양의비율", lambda r: f"{_f(r.get('walk_forward_positive_ratio')):,.2f}"),
        ("전략필터", lambda r: "✅" if str(r.get("strategy_filter_applied")).lower() == "true" else "—"),
        ("탈락사유", lambda r: html.escape(str(r.get("rejection_reasons", ""))[:80])),
    ]
    head = "".join(f"<th>{html.escape(name)}</th>" for name, _ in columns)
    body_rows = []
    for row in top_rows:
        cells = "".join(f"<td>{getter(row)}</td>" for _, getter in columns)
        body_rows.append(f"<tr>{cells}</tr>")
    return f'<table><thead><tr>{head}</tr></thead><tbody>{"".join(body_rows)}</tbody></table>'


def _index_html(report: dict[str, object], paths: dict[str, Path], top_rows: list[dict[str, object]]) -> str:
    decision = str(report.get("decision", ""))
    decision_ko = "paper 후보 승격" if decision == "promote_to_parallel_paper_dry_run" else "전략 재검토(fallback)"
    banner_color = "#147d64" if decision == "promote_to_parallel_paper_dry_run" else "#b4690e"
    imgs = "\n".join(
        f'<section><h2>{html.escape(path.stem)}</h2><img src="{html.escape(path.name)}" alt="{html.escape(path.stem)}"/></section>'
        for key, path in paths.items()
        if key.endswith("_svg")
    )
    summary = (
        f"decision={html.escape(decision)} · run_classification={html.escape(str(report.get('run_classification', '')))} · "
        f"symbol_count={html.escape(str(report.get('symbol_count', '')))} · candidate_count={html.escape(str(report.get('candidate_count', '')))} · "
        f"matrix_count={html.escape(str(report.get('matrix_count', '')))} · paper={len(report.get('paper_candidates', []))} · "
        f"research={len(report.get('research_candidates', []))}"
    )
    return f"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<title>realistic-intraday-v1 리포트</title>
<style>
  body{{font-family:'Segoe UI',Arial,sans-serif;margin:32px;color:#172026;background:#fff}}
  h1{{margin-bottom:4px}}
  .banner{{display:inline-block;padding:6px 14px;border-radius:6px;color:#fff;font-weight:700;background:{banner_color}}}
  .meta{{color:#5f6b73;margin:12px 0 24px}}
  section{{margin:24px 0}}
  img{{max-width:100%;border:1px solid #d9e1e5;border-radius:6px}}
  table{{border-collapse:collapse;width:100%;font-size:12px;margin-top:8px}}
  th,td{{border:1px solid #d9e1e5;padding:6px 8px;text-align:right}}
  th:first-child,td:first-child,td:last-child,th:last-child{{text-align:left}}
  thead{{background:#eef3f1}}
</style>
<h1>realistic-intraday-v1 그래프 리포트</h1>
<p><span class="banner">결과: {html.escape(decision_ko)}</span></p>
<p class="meta">{summary}</p>
<p class="meta">모든 금액은 100만원 시드 기준으로 환산해 표기합니다. 백테스트 내부 시드는 100 단위이며, 수수료 10bps + 슬리피지 10bps를 적용합니다.</p>
<h2>핵심 지표 (상위 {len(top_rows)} 후보)</h2>
{_metrics_table(top_rows)}
{imgs}
</html>
"""
