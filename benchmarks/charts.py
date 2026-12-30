#!/usr/bin/env python3
"""Draws speed-*.svg from results.csv and memory-*.svg from memory.csv.
usage: python3 benchmarks/charts.py"""
import csv, math, pathlib

here = pathlib.Path(__file__).resolve().parent
read = lambda name: list(csv.DictReader(open(here / name)))
THEMES = {
    "light": dict(bg="#ffffff", ink="#1f2328", muted="#59636e", line="#d8dee4", better="#257de0", worse="#d85a30"),
    "dark": dict(bg="#0d1117", ink="#f0f6fc", muted="#9198a1", line="#30363d", better="#338ced", worse="#e76624"),
}
WIDTH, LEFT, RIGHT, TOP, ROW = 760, 250, 660, 88, 30
TICKS = [0.25, 0.5, 1, 2, 4, 8, 16, 32]


def speed():
    found = {(r["test"], r["measure"]): float(r["ratio"]) for r in read("results.csv") if r["tool"] == "blitestream" and r["baseline"] == "litestream" and r["ratio"]}
    times = [("First full copy, 215 MB", "First full copy"), ("First full copy, 3 GB", "First full copy, 3 GB"), ("Restore, 215 MB", "Restore"), ("Restore, 3 GB", "Restore, 3 GB")]
    writers = ["bsqlite, no pause", "bsqlite, 4 ms pause", "C SQLite, no pause", "C SQLite, 4 ms pause"]
    return [(name, 1 / found[test, "seconds"]) for name, test in times] + [(f"Writer: {test}", found[test, "rate"]) for test in writers]


def memory():
    found = {(r["test"], r["mb"], r["step"], r["tool"]): float(r["footprint_mb"]) for r in read("memory.csv")}
    rows = [(f"Transaction, {mb} MB", ("transaction", mb, "copy")) for mb in ("1", "50", "200", "800")]
    rows += [(f"{name}, {size}", ("database", mb, step)) for name, step in (("First full copy", "copy"), ("Restore", "restore")) for size, mb in (("200 MB", "200"), ("3 GB", "3000"))]
    return [(name, found[*key, "litestream"] / found[*key, "blitestream"]) for name, key in rows]


def show(ratio):
    return f"{ratio:.1f}x" if ratio >= 1.95 else f"{ratio:.2f}x"


def x(ratio):
    low, high = math.log2(TICKS[0]), math.log2(TICKS[-1])
    return LEFT + (math.log2(ratio) - low) / (high - low) * (RIGHT - LEFT)


def dot(at, y, ratio, c):
    if ratio >= 1: return f'<circle cx="{at:.1f}" cy="{y}" r="6" fill="{c["better"]}"/>'
    return f'<path d="M{at:.1f} {y - 7}l7 7l-7 7l-7 -7Z" fill="{c["worse"]}"/>'


for name, title, rows in (("speed", "Speed compared with Litestream (higher is better)", speed()),
                          ("memory", "Peak memory: times less than Litestream (higher is better)", memory())):
    print(name, *(f"{test}: {show(ratio)}" for test, ratio in rows), sep="\n  ")
    bottom = TOP + len(rows) * ROW
    height = bottom + 32
    for theme, c in THEMES.items():
        out = [f'<text x="12" y="26" font-size="15" font-weight="600" fill="{c["ink"]}">{title}</text>',
               dot(18, 50, 2, c), f'<text x="31" y="54.5" fill="{c["muted"]}">Blitestream better</text>',
               dot(168, 50, 0.5, c), f'<text x="181" y="54.5" fill="{c["muted"]}">Litestream better</text>',
               f'<path d="M306 50h24" stroke="{c["muted"]}" stroke-width="1.5" stroke-dasharray="6 4"/><text x="337" y="54.5" fill="{c["muted"]}">Litestream (1x)</text>']
        for tick in TICKS:
            style = f'stroke="{c["muted"]}" stroke-width="1.5" stroke-dasharray="6 4"' if tick == 1 else f'stroke="{c["line"]}"'
            out += [f'<path d="M{x(tick):.1f} {TOP - 8}V{bottom}" {style}/>',
                    f'<text x="{x(tick):.1f}" y="{bottom + 18}" font-size="12" text-anchor="middle" fill="{c["muted"]}">{tick:g}x</text>']
        for i, (test, ratio) in enumerate(rows):
            y = TOP + i * ROW + ROW // 2 - 4
            out += [f'<text x="12" y="{y + 4.5}" fill="{c["ink"]}">{test}</text>', dot(x(ratio), y, ratio, c),
                    f'<text x="{WIDTH - 12}" y="{y + 4.5}" font-weight="600" text-anchor="end" fill="{c["ink"]}">{show(ratio)}</text>']
        head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" height="{height}" role="img" aria-label="{title}"'
                ' font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif" font-size="13">'
                f'\n<rect width="{WIDTH}" height="{height}" fill="{c["bg"]}"/>')
        (here / f"{name}-{theme}.svg").write_text("\n".join([head, *out, "</svg>"]) + "\n")
