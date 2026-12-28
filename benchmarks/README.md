# Benchmarks

`cpu-*.svg` and `memory-*.svg` compare Blitestream with Litestream. Both copy to a folder with their default settings.

| Test | What runs |
|---|---|
| Idle database | Nothing is written for 120 seconds |
| First full copy | `--once` on a database of 215 MB |
| Restore | Litestream's copy of that database with 25 later changes, restored by both tools |
| Writers | A program commits small transactions with `bsqlite` or C SQLite, with and without a pause of 4 ms between them |

`results.csv` has the measurements: v0.2.0 and Litestream 0.5.21, measured on 2026-12-28 on an Apple M1 Max
that was also doing much other work.
The tools take turns in every round. `value` and `baseline_value` are medians, `ratio` is the median of the ratios within the rounds, and
`lowest` and `highest` are the smallest and largest of them. CPU time is user and system time.

The rows with `rate` are commits per second of the writing program, compared with no copier. Other programs used the disk heavily, so for
`bsqlite` they vary too much between rounds to compare the tools.

`python3 benchmarks/charts.py` draws the charts from `results.csv`. To measure again, build what the tests need (see the
[README](../README.md#tests)), then:

```sh
rm -f out/bench.jsonl
python3 benchmarks/run.py
python3 benchmarks/charts.py
```
