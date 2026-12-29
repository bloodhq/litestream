# Benchmarks

`comparison-*.svg` shows the time and peak memory of Blitestream and Litestream. Both copy to a folder with their default settings.

| Test | What runs |
|---|---|
| Idle database | Nothing is written for 120 seconds |
| First full copy | `--once` on a database of 215 MB |
| Restore | Litestream's copy of that database with 25 later changes, restored by both tools |
| Writers | A program commits small transactions with `bsqlite` or C SQLite, with and without a pause of 4 ms between them |

`results.csv` has the measurements: v0.2.1, built with Plasma 0.0.26, and Litestream 0.5.21, measured on 2026-12-28 on
an Apple M1 Max that was also doing other work.
The tools take turns in every round. `value` and `baseline_value` are medians, `ratio` is the median of the ratios within the rounds, and
`lowest` and `highest` are the smallest and largest of them. CPU time is user and system time.

The rows with `rate` are commits per second of the writing program, compared with no copier. They vary between rounds because other
programs used the disk too.

`memory.csv` has the peak memory of v0.2.2, built with Plasma 0.0.26, and Litestream 0.5.21 as the work grows, measured on 2026-12-29 by `memory.py`.
`footprint_mb` leaves out pages of files and `rss_mb` includes them. Blitestream's `rss_mb` is sometimes much higher because it maps a copy's files
into memory while it merges them. The 3 GB database ran once and the transaction of 800 MB twice.

`python3 benchmarks/charts.py` draws the chart from `results.csv`. To measure again, build what the tests need (see the
[README](../README.md#tests)), then:

```sh
rm -f out/bench.jsonl
python3 benchmarks/run.py
python3 benchmarks/charts.py
```
