# Benchmarks

`speed-*.svg` and `memory-*.svg` compare Blitestream with Litestream. Both copy to a folder with their default settings.

| Test | What runs |
|---|---|
| Idle database | Nothing is written for 120 seconds |
| First full copy | `--once` on a database of 215 MB |
| Restore | Litestream's copy of that database with 25 later changes, restored by both tools |
| 3 GB | The full copy and the restore with a database of 3 GB |
| Writers | A program commits small transactions with `bsqlite` or C SQLite, with and without a pause of 4 ms between them |

`results.csv` has the measurements: v0.2.2, built with Plasma 0.0.26, and Litestream 0.5.21, measured in the night of 2026-12-30 on
an Apple M1 Max with 10 cores, at a load average of 3 to 9 with the tests included. That build was the one before commit d11d688, which
changed how transactions of more than 4 MB are read. Each test ran alone: 21 rounds, 6 for the idle database and 5 for the 3 GB database.
The tools take turns in every round. `value` and `baseline_value` are medians, `ratio` is the median of the ratios within the rounds, and
`lowest` and `highest` are the smallest and largest of them. CPU time is user and system time.

The rows with `rate` are commits per second of the writing program, compared with Litestream and with no copier. Those of writers without a
pause vary most between rounds.

`memory.csv` has the peak memory of v0.2.2, built with Plasma 0.0.26, and Litestream 0.5.21 as the work grows, measured on 2026-12-30 by `memory.py`.
`footprint_mb` leaves out pages of files and `rss_mb` includes them. Blitestream's `rss_mb` is sometimes much higher because it maps a copy's files
into memory while it merges them. The 3 GB database ran once and the transaction of 800 MB twice.

`python3 benchmarks/charts.py` draws the charts from `results.csv` and `memory.csv`. To measure again, build what the tests need (see the
[README](../README.md#tests)), then:

```sh
rm -f out/bench.jsonl
for test in "bsqlite, no pause" "bsqlite, 4 ms pause" "C SQLite, no pause" "C SQLite, 4 ms pause" idle big huge; do
  python3 benchmarks/run.py --alone --rounds 21 "$test"
done
for test in "transaction 1" "transaction 50" "transaction 200" "transaction 800" "database 200" "database 3000"; do
  python3 benchmarks/memory.py $(echo $test) 3
done
python3 benchmarks/charts.py
```

`run.py` writes `results.csv`. `memory.py` only adds its rounds to `out/memory.jsonl`; `memory.csv` has their medians and highest values.
