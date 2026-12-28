#!/usr/bin/env python3
"""Draws cpu-*.svg and memory-*.svg from results.csv.
usage: python3 benchmarks/charts.py"""
import csv, math, pathlib

here = pathlib.Path(__file__).resolve().parent
rows = list(csv.DictReader(open(here / "results.csv")))
THEMES = {
    "light": dict(bg="#ffffff", ink="#1f2328", muted="#59636e", line="#d8dee4", better="#00a888", worse="#ee6c2b", same="#818b98"),
    "dark": dict(bg="#0d1117", ink="#f0f6fc", muted="#9198a1", line="#30363d", better="#00b894", worse="#f47230", same="#818b98"),
}
WIDTH, LEFT, RIGHT, TOP, ROW = 760, 250, 690, 84, 26


def chart(name, title, keys, points, low, high, ticks):
    """`points`: (label, ratio to the baseline, color name, tooltip), drawn from top to bottom on a log scale."""
    height = TOP + ROW * len(points) + 12
    x = lambda v: LEFT + (RIGHT - LEFT) * math.log(v / low) / math.log(high / low)
    one = x(1)
    for theme, c in THEMES.items():
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" height="{height}" role="img" aria-label="{title}"'
               ' font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif" font-size="13">',
               f'<rect width="{WIDTH}" height="{height}" fill="{c["bg"]}"/>',
               f'<text x="12" y="24" font-size="15" font-weight="600" fill="{c["ink"]}">{title}</text>']
        at = 12
        for color, label in keys:
            if color == "line":
                out.append(f'<path d="M{at + 5} 37v14" stroke="{c["muted"]}" stroke-width="2" stroke-dasharray="4 3"/>')
            else:
                out.append(f'<circle cx="{at + 6}" cy="44" r="5.5" fill="{c[color]}"/>')
            out.append(f'<text x="{at + 17}" y="48.5" fill="{c["muted"]}">{label}</text>')
            at += 17 + 7 * len(label) + 20
        for t in ticks:
            out.append(f'<text x="{x(t):.1f}" y="{TOP - 9}" text-anchor="middle" font-size="12" fill="{c["muted"]}">{t}x</text>')
        for i, (row, value, color, tip) in enumerate(points):
            y = TOP + ROW * i
            mid, dot = y + ROW / 2, x(value)
            out += [f'<g><title>{tip}</title>',
                    f'<path d="M12 {y}H{WIDTH - 12}" stroke="{c["line"]}"/>',
                    f'<text x="12" y="{mid + 4.5}" font-weight="600" fill="{c["ink"]}">{row}</text>',
                    f'<path d="M{one:.1f} {mid}H{dot:.1f}" stroke="{c[color]}" stroke-width="3" stroke-opacity="0.4"/>',
                    f'<circle cx="{dot:.1f}" cy="{mid}" r="7" fill="{c[color]}"/>',
                    f'<text x="{WIDTH - 12}" y="{mid + 4.5}" text-anchor="end" fill="{c["muted"]}">{value:.2f}x</text></g>']
        out.append(f'<path d="M{one:.1f} {TOP}V{height - 12}" stroke="{c["muted"]}" stroke-width="2" stroke-dasharray="5 4"/>')
        out.append("</svg>")
        (here / f"{name}-{theme}.svg").write_text("\n".join(out) + "\n")


def points(measure, unit):
    found = []
    for r in rows:
        if r["measure"] != measure: continue
        ratio = float(r["ratio"])
        color = "better" if ratio < 1 else "worse" if ratio > 1 else "same"
        test = r["test"].replace("bsqlite,", "bsqlite writer,").replace("C SQLite,", "C SQLite writer,")
        found.append((test, ratio, color, f'{test}: Blitestream {r["value"]} {unit}, Litestream {r["baseline_value"]} {unit}'))
    return sorted(found, key=lambda p: p[1])


chart("cpu", "CPU time of Blitestream compared with Litestream (less is better)",
      [("better", "Less than Litestream"), ("worse", "More than Litestream"), ("line", "Litestream")], points("cpu_s", "s"), 0.08, 4, [0.1, 0.25, 0.5, 1, 2])
chart("memory", "Peak memory of Blitestream compared with Litestream (less is better)",
      [("better", "Less than Litestream"), ("line", "Litestream")], points("peak_mb", "MB"), 0.05, 1.5, [0.1, 0.25, 0.5, 1])
