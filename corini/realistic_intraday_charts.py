from __future__ import annotations

import csv
import html
import json
from pathlib import Path


def generate_realistic_intraday_charts(report_path: Path, output_dir: Path, *, display_seed_krw: float = 1_000_000.0, top_n: int = 10) -> dict[str, Path]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    output_dir.mkdir(parents=True, exist_ok=True)
    matrix = [row for row in report.get("matrix", []) if isinstance(row, dict)]
    matrix = matrix[:top_n]
    start_equity = float(report.get("start_equity") or 100.0)
    replay_rows = _read_replay_rows(report_path.parent / "candidate-replay-log.csv")
    paths = {
        "cumulative_return_svg": output_dir / "누적수익률.svg",
        "seed_equity_svg": output_dir / "시드변화_100만원.svg",
        "trade_count_svg": output_dir / "매매횟수.svg",
        "position_changes_svg": output_dir / "보유종목변화.svg",
        "index_html": output_dir / "index.html",
    }
    paths["cumulative_return_svg"].write_text(_bar_svg("누적수익률", _return_rows(matrix, start_equity), suffix="%"), encoding="utf-8")
    paths["trade_count_svg"].write_text(_bar_svg("매매횟수", _trade_rows(matrix), suffix="회"), encoding="utf-8")
    paths["seed_equity_svg"].write_text(_line_svg("시드 변화(100만원 기준)", _equity_rows(replay_rows, start_equity, display_seed_krw), y_suffix="원"), encoding="utf-8")
    paths["position_changes_svg"].write_text(_position_svg("보유종목 변화", replay_rows), encoding="utf-8")
    paths["index_html"].write_text(_index_html(report, paths), encoding="utf-8")
    return paths


def _read_replay_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with path.open("r", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _return_rows(matrix: list[dict[str, object]], start_equity: float) -> list[tuple[str, float]]:
    rows: list[tuple[str, float]] = []
    for row in matrix:
        label = f"{row.get('base_candidate_id')} {row.get('symbol')}"
        value = float(row.get("net_pnl_365d") or 0.0) / start_equity * 100 if start_equity else 0.0
        rows.append((label, value))
    return rows


def _trade_rows(matrix: list[dict[str, object]]) -> list[tuple[str, float]]:
    return [(f"{row.get('base_candidate_id')} {row.get('symbol')}", float(row.get("trade_count_365d") or 0.0)) for row in matrix]


def _equity_rows(replay_rows: list[dict[str, str]], start_equity: float, display_seed_krw: float) -> list[tuple[str, float]]:
    if not replay_rows:
        return [("시작", display_seed_krw)]
    rows: list[tuple[str, float]] = [("시작", display_seed_krw)]
    for index, row in enumerate(replay_rows, start=1):
        equity = float(row.get("equity") or start_equity)
        rows.append((str(index), equity / start_equity * display_seed_krw if start_equity else equity))
    return rows


def _bar_svg(title: str, rows: list[tuple[str, float]], *, suffix: str) -> str:
    width = 980
    height = 420
    left = 230
    top = 56
    bar_h = 24
    gap = 12
    if not rows:
        return _empty_svg(title)
    max_abs = max(abs(value) for _, value in rows) or 1.0
    baseline = left + 330
    scale = 300 / max_abs
    body: list[str] = [_svg_header(width, height, title)]
    for index, (label, value) in enumerate(rows):
        y = top + index * (bar_h + gap)
        bar_w = abs(value) * scale
        x = baseline if value >= 0 else baseline - bar_w
        color = "#147d64" if value >= 0 else "#b42318"
        body.append(f'<text x="20" y="{y + 17}" font-size="13" fill="#263238">{html.escape(label[:32])}</text>')
        body.append(f'<rect x="{x:.2f}" y="{y}" width="{bar_w:.2f}" height="{bar_h}" fill="{color}" rx="3"/>')
        body.append(f'<text x="{baseline + 320}" y="{y + 17}" font-size="13" fill="#263238">{value:.2f}{suffix}</text>')
    body.append(f'<line x1="{baseline}" y1="{top - 10}" x2="{baseline}" y2="{height - 24}" stroke="#5f6b73" stroke-width="1"/>')
    body.append("</svg>")
    return "\n".join(body)


def _line_svg(title: str, rows: list[tuple[str, float]], *, y_suffix: str) -> str:
    width = 980
    height = 420
    if len(rows) <= 1:
        return _empty_svg(title, note="replay 거래 이벤트가 없어 시작 시드만 표시됩니다.")
    values = [value for _, value in rows]
    min_v = min(values)
    max_v = max(values)
    span = max(max_v - min_v, 1.0)
    left = 70
    top = 64
    plot_w = 840
    plot_h = 280
    points = []
    for index, (_, value) in enumerate(rows):
        x = left + (plot_w * index / max(1, len(rows) - 1))
        y = top + plot_h - ((value - min_v) / span * plot_h)
        points.append(f"{x:.2f},{y:.2f}")
    body = [_svg_header(width, height, title)]
    body.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="#0b5cab" stroke-width="3"/>')
    body.append(f'<text x="{left}" y="{height - 44}" font-size="13" fill="#263238">min {min_v:,.0f}{y_suffix} / max {max_v:,.0f}{y_suffix}</text>')
    body.append("</svg>")
    return "\n".join(body)


def _position_svg(title: str, replay_rows: list[dict[str, str]]) -> str:
    rows = [(f"{row.get('symbol')} {row.get('side')}", 1.0 if str(row.get("held_position_active")).lower() == "true" else 0.0) for row in replay_rows[:80]]
    if not rows:
        return _empty_svg(title, note="replay 거래 이벤트가 없어 보유종목 변화가 없습니다.")
    return _bar_svg(title, rows, suffix="")


def _empty_svg(title: str, note: str = "표시할 데이터가 없습니다.") -> str:
    return "\n".join(
        [
            _svg_header(980, 420, title),
            f'<text x="40" y="120" font-size="18" fill="#5f6b73">{html.escape(note)}</text>',
            "</svg>",
        ]
    )


def _svg_header(width: int, height: int, title: str) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="#f8faf9"/><text x="32" y="34" font-size="22" font-weight="700" fill="#172026">{html.escape(title)}</text>'


def _index_html(report: dict[str, object], paths: dict[str, Path]) -> str:
    imgs = "\n".join(f'<section><h2>{html.escape(path.stem)}</h2><img src="{html.escape(path.name)}" alt="{html.escape(path.stem)}"/></section>' for key, path in paths.items() if key.endswith("_svg"))
    return f"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<title>realistic intraday report</title>
<style>body{{font-family:Arial, sans-serif;margin:32px;color:#172026;background:#fff}}section{{margin:24px 0}}img{{max-width:100%;border:1px solid #d9e1e5}}</style>
<h1>realistic-intraday-v1 그래프 리포트</h1>
<p>decision={html.escape(str(report.get("decision", "")))} / matrix_count={html.escape(str(report.get("matrix_count", "")))} / paper_candidates={len(report.get("paper_candidates", []))}</p>
{imgs}
</html>
"""
