"""A minimal SVG line chart, written with the standard library only.

Enough to look at equity curves in a browser or a Markdown viewer without adding a
plotting dependency.
"""

from pathlib import Path
from xml.sax.saxutils import escape

COLOURS = ("#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2",
           "#7f7f7f", "#bcbd22", "#17becf")
WIDTH, HEIGHT, MARGIN = 900, 420, 60


def write_line_chart(path: Path, title: str, x_labels: list[str],
                     series: dict[str, list[float]]) -> None:
    """One polyline per series, sharing a y axis. Floats are fine here: this is a
    picture, not accounting."""
    values = [v for line in series.values() for v in line]
    low, high = min(values), max(values)
    span = (high - low) or 1.0
    n = max(len(x_labels) - 1, 1)

    def x(i: int) -> float:
        return MARGIN + i * (WIDTH - 2 * MARGIN) / n

    def y(v: float) -> float:
        return HEIGHT - MARGIN - (v - low) * (HEIGHT - 2 * MARGIN) / span

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'font-family="sans-serif" font-size="12">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<text x="{WIDTH / 2}" y="24" text-anchor="middle" font-size="15">{escape(title)}</text>',
        f'<line x1="{MARGIN}" y1="{HEIGHT - MARGIN}" x2="{WIDTH - MARGIN}" '
        f'y2="{HEIGHT - MARGIN}" stroke="black"/>',
        f'<line x1="{MARGIN}" y1="{MARGIN}" x2="{MARGIN}" y2="{HEIGHT - MARGIN}" stroke="black"/>',
        f'<text x="{MARGIN - 6}" y="{y(high) + 4:.1f}" text-anchor="end">{high:,.0f}</text>',
        f'<text x="{MARGIN - 6}" y="{y(low) + 4:.1f}" text-anchor="end">{low:,.0f}</text>',
        f'<text x="{MARGIN}" y="{HEIGHT - MARGIN + 18}">{escape(x_labels[0])}</text>',
        f'<text x="{WIDTH - MARGIN}" y="{HEIGHT - MARGIN + 18}" text-anchor="end">'
        f'{escape(x_labels[-1])}</text>',
    ]
    for k, (label, line) in enumerate(series.items()):
        colour = COLOURS[k % len(COLOURS)]
        points = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(line))
        parts.append(f'<polyline fill="none" stroke="{colour}" stroke-width="1.5" '
                     f'points="{points}"/>')
        parts.append(f'<text x="{WIDTH - MARGIN + 4}" y="{MARGIN + 16 * k}" fill="{colour}">'
                     f'{escape(label)}</text>')
    parts.append("</svg>")
    path.write_text("\n".join(parts) + "\n", encoding="utf-8", newline="\n")
