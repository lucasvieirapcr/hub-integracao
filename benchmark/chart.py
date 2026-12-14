"""Gráfico de barras (SVG) com a mediana mais recente de cada versão em bench_results."""

from __future__ import annotations

import math
import statistics
from html import escape
from pathlib import Path
from typing import Any

CHART_PATH = Path(__file__).resolve().parents[1] / "docs" / "benchmark" / "tempos.svg"
ORDER = ("V0", "V1", "V2", "V3", "V4", "V4b", "M1", "M2", "Q1", "Q2")

_LATEST = """
select version, description, seconds, estimated
  from bench_results r
 where run_id = (select max(run_id) keep (dense_rank last order by measured_at)
                   from bench_results x where x.version = r.version)
"""


def medians(cursor: Any) -> list[tuple[str, str, float, bool]]:
    cursor.execute(_LATEST)
    found: dict[str, tuple[str, list[float], bool]] = {}
    for version, description, seconds, estimated in cursor:
        entry = found.setdefault(version, (description, [], estimated == "S"))
        entry[1].append(float(seconds))
    return [
        (v, found[v][0], statistics.median(found[v][1]), found[v][2]) for v in ORDER if v in found
    ]


def _label(seconds: float) -> str:
    if seconds >= 3600:
        return f"{seconds / 3600:.1f} h".replace(".", ",")
    if seconds >= 60:
        return f"{seconds / 60:.0f} min"
    return f"{seconds:.2f} s".replace(".", ",")


def render(rows: list[tuple[str, str, float, bool]], path: Path = CHART_PATH) -> Path:
    width, left, right, bar, gap, top = 760, 300, 90, 18, 10, 48
    height = top + len(rows) * (bar + gap) + 40
    low = math.floor(math.log10(min(r[2] for r in rows)))
    high = math.ceil(math.log10(max(r[2] for r in rows)))
    span = width - left - right

    def x(seconds: float) -> float:
        return left + (math.log10(seconds) - low) / (high - low) * span

    ink, muted, grid, fill = "#1f2328", "#59636e", "#d1d9e0", "#2f6fb5"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'font-family="system-ui, sans-serif" font-size="12">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="16" y="24" font-size="15" font-weight="600" fill="{ink}">'
        "Mediana por versão (segundos, escala logarítmica)</text>",
    ]
    for power in range(low, high + 1):
        gx = x(10.0**power)
        parts.append(
            f'<line x1="{gx:.1f}" y1="{top - 8}" x2="{gx:.1f}" y2="{height - 32}" '
            f'stroke="{grid}" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{gx:.1f}" y="{height - 16}" text-anchor="middle" fill="{muted}">'
            f"{_label(10.0**power)}</text>"
        )
    for i, (version, description, seconds, estimated) in enumerate(rows):
        y = top + i * (bar + gap)
        name = f"{version} · {description}"
        if len(name) > 46:
            name = name[:45] + "…"
        parts.append(
            f'<text x="16" y="{y + bar - 5}" fill="{ink}"><title>{escape(description)}</title>'
            f"{escape(name)}</text>"
        )
        bar_width = max(2.0, x(seconds) - left)
        parts.append(
            f'<rect x="{left}" y="{y}" width="{bar_width:.1f}" height="{bar}" rx="3" '
            f'fill="{fill}" fill-opacity="{0.45 if estimated else 1}"/>'
        )
        suffix = " (projetada)" if estimated else ""
        parts.append(
            f'<text x="{left + bar_width + 6:.1f}" y="{y + bar - 5}" fill="{ink}">'
            f"{_label(seconds)}{suffix}</text>"
        )
    parts.append("</svg>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path
