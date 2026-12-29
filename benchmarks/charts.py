#!/usr/bin/env python3
"""Draws comparison-*.svg from results.csv.
usage: python3 benchmarks/charts.py"""
import csv, pathlib

here = pathlib.Path(__file__).resolve().parent
rows = list(csv.DictReader(open(here / "results.csv")))
THEMES = {
    "light": dict(bg="#ffffff", ink="#1f2328", muted="#59636e", line="#d8dee4", ours="#00a888", theirs="#afb8c1"),
    "dark": dict(bg="#0d1117", ink="#f0f6fc", muted="#9198a1", line="#30363d", ours="#00b894", theirs="#6e7681"),
}
WIDTH, LEFT, RIGHT, BAR, ROW = 760, 230, 680, 12, 42


def measured(measure):
    """(test, Blitestream's value, Litestream's value), the lowest value of Blitestream first."""
    found = []
    for r in rows:
        if r["measure"] != measure or r["tool"] != "blitestream" or r["baseline"] != "litestream": continue
        test = r["test"].replace("bsqlite,", "bsqlite writer,").replace("C SQLite,", "C SQLite writer,")
        found.append((test, float(r["value"]), float(r["baseline_value"])))
    return sorted(found, key=lambda p: p[1])


def bar(y, width, color, label, muted):
    end, bottom = LEFT + width, y + BAR
    return (f'<path d="M{LEFT} {y}H{end - 3:.1f}a3 3 0 0 1 3 3V{bottom - 3}a3 3 0 0 1 -3 3H{LEFT}Z" fill="{color}"/>'
            f'<text x="{end + 8:.1f}" y="{y + 10}" font-size="12" fill="{muted}">{label}</text>')


groups = [("Time taken", measured("seconds"), lambda v: f"{v:.2f} s"), ("Peak memory", measured("peak_mb"), lambda v: f"{v:.0f} MB")]
title = "Time and peak memory of Blitestream and Litestream (shorter is better)"
for theme, c in THEMES.items():
    out = [f'<text x="12" y="24" font-size="15" font-weight="600" fill="{c["ink"]}">{title}</text>',
           f'<rect x="12" y="39" width="11" height="11" rx="2" fill="{c["ours"]}"/><text x="29" y="49" fill="{c["muted"]}">Blitestream</text>',
           f'<rect x="120" y="39" width="11" height="11" rx="2" fill="{c["theirs"]}"/><text x="137" y="49" fill="{c["muted"]}">Litestream</text>']
    y = 62
    for name, found, show in groups:
        out.append(f'<text x="12" y="{y + 24}" font-size="14" font-weight="600" fill="{c["ink"]}">{name}</text>')
        y += 36
        scale = (RIGHT - LEFT) / max(max(ours, theirs) for _, ours, theirs in found)
        for test, ours, theirs in found:
            out += [f'<path d="M12 {y}H{WIDTH - 12}" stroke="{c["line"]}"/>',
                    f'<text x="12" y="{y + ROW / 2 + 4.5}" fill="{c["ink"]}">{test}</text>',
                    bar(y + 8, ours * scale, c["ours"], show(ours), c["muted"]),
                    bar(y + 8 + BAR + 2, theirs * scale, c["theirs"], show(theirs), c["muted"])]
            y += ROW
        y += 8
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {y}" width="{WIDTH}" height="{y}" role="img" aria-label="{title}"'
            ' font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif" font-size="13">'
            f'\n<rect width="{WIDTH}" height="{y}" fill="{c["bg"]}"/>')
    (here / f"comparison-{theme}.svg").write_text("\n".join([head, *out, "</svg>"]) + "\n")
