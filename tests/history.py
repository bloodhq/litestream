#!/usr/bin/env python3
"""Checks merging, full copies on schedule and deleting, with short times: every moment that should be kept restores.

history.py [case ...]    default: all, side by side. Needs what check.py needs.

A writer notes when it committed each transaction. While it runs, the latest copy is restored again and again, which races
with deleting. Afterwards each case checks:
- restores to many times in the kept period hold what was committed by then, less at most the span of one merged file
- a chain of files leads to every transaction that a file ends at, some of them restore, and the latest copy equals the source
- what is no longer needed is gone, and changes were copied without a pause while full copies were written
"""
import bisect, datetime, os, random, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

import check

MERGE, FULL, KEEP = 1, 4, 20  # seconds
ARGS = ["--merge-every", f"{MERGE}s", "--full-copy-every", f"{FULL}s", "--keep", f"{KEEP}s"]
SLACK = 3  # seconds: for a busy machine

# name: commits, pause between commits (us), busy timeout (ms), forced checkpoint every n, its mode, kills, MB there at the start
CASES = {
    "plain":        (4000, 5000, 0, 0, "PASSIVE", 0, 0),
    "kill":         (4000, 5000, 0, 0, "PASSIVE", 12, 0),
    "truncate":     (4000, 5000, 2000, 60, "TRUNCATE", 0, 0),
    "big":          (4000, 5000, 2000, 0, "PASSIVE", 0, 100),
    "big-restart":  (4000, 5000, 2000, 60, "RESTART", 3, 100),
}


def stored(folder, level):
    """(first, last, time) of each file. A bucket's files get their time from `list`, which shows when they were uploaded."""
    d = check.level_folder(folder, level)
    return [(int(f[:16], 16), int(f[17:33], 16), os.stat(f"{d}/{f}").st_mtime) for f in check.files(folder, level)]


def drop(path):
    for end in ("", "-wal", "-shm"):
        if os.path.exists(path + end):
            os.remove(path + end)


def run(name):
    commits, pause, busy, every, mode, kills, megabytes = CASES[name]
    seed = random.randrange(1 << 32)
    rng = random.Random(seed)
    folder = tempfile.mkdtemp(prefix=f"history-{name}.", dir=check.WORK)
    db = f"{folder}/a.db"
    with open(f"{check.ROOT}/tests/schema.sql") as f:
        check.sql(db, f.read())
    if megabytes:
        check.sql(db, f"CREATE TABLE filler(a); WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < {megabytes}) "
                      "INSERT INTO filler SELECT randomblob(1048576) FROM n;", timeout=300)
    copier, w, during, done = check.start(folder, ARGS), None, [], 0
    try:
        time.sleep(0.3)
        w = subprocess.Popen([f"{check.OUT}/bwriter", db, *map(str, (commits, pause, busy, every, mode)), f"{folder}/times"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        while w.poll() is None:
            time.sleep(rng.uniform(0.5, 2))
            assert copier.poll() is None, "copier stopped: " + open(f"{folder}/copier.log").read()[-400:]
            if done < kills:
                copier.kill()
                copier.wait()
                copier = check.start(folder, ARGS)
                done += 1
            if check.files(folder, 9):
                out = check.restore(folder, "during.db")
                during.append(check.check_point(out))
                drop(out)
        report = w.stdout.read().strip()
        assert w.returncode == 0, f"writer: {report}"
        time.sleep(2.5)
        assert copier.poll() is None, "copier stopped: " + open(f"{folder}/copier.log").read()[-400:]
        copier.kill()
        copier.wait()
    finally:
        for p in (copier, w):
            if p and p.poll() is None:
                p.kill()
                p.wait()
    end = time.time()
    assert during == sorted(during), f"restores while copying go backwards: {during}"

    latest = check.restore(folder, "latest.db")
    assert check.check_point(latest) == commits and check.dump(latest) == check.dump(db), "latest differs from the source"
    drop(latest)

    # Every moment in the kept period.
    lines = [l.split() for l in open(f"{folder}/times")]
    at = [int(ns) / 1e9 for _, ns in lines]
    lags = []
    first = end - KEEP + 0.2  # what needs the full copy from before the kept period
    assert first > at[0] + SLACK, "the writer was too quick for this check"
    for t in [first, first + 0.5, *(rng.uniform(first, at[-1]) for _ in range(12))]:
        text = datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        out = check.restore(folder, "at.db", "--timestamp", text)
        n = check.check_point(out)
        drop(out)
        assert n <= bisect.bisect_right(at, t) + 1, f"{text}: holds {n} transactions, more than were committed"
        lags.append(t - at[n - 1])
    assert max(lags) < MERGE + SLACK, f"restores to a time are up to {max(lags):.1f} s behind it"

    # Each end of a file that is left.
    levels = {l: stored(folder, l) for l in range(10)}
    oldest = min(last for _, last, _ in levels[9])
    points = sorted({last for l in levels for _, last, _ in levels[l] if last >= oldest})
    everything = [f for fs in levels.values() for f in fs]
    for p in points:
        reached = max(last for _, last, _ in levels[9] if last <= p)
        while reached < p:
            further = max((last for first, last, _ in everything if first <= reached + 1 and last <= p), default=0)
            assert further > reached, f"transaction {p:x} cannot be reached: {reached + 1:x} is missing"
            reached = further
    seen = []
    for p in sorted({points[0], points[-1], *rng.sample(points, min(12, len(points)))}):
        out = check.restore(folder, "point.db", "--txid", f"{p:x}")
        seen.append(check.check_point(out))
        drop(out)
    assert seen == sorted(seen), f"restored points go backwards: {seen}"

    # What should be gone. The newest file of a level always stays.
    assert all(levels[l] for l in (0, 1, 2, 9)), f"a level is empty: { {l: len(f) for l, f in levels.items()} }"
    old = [f for f in levels[9] if f[2] < end - KEEP - MERGE - SLACK]
    assert len(old) <= 1, f"{len(old)} full copies are older than the kept period"
    for l in range(4):
        stale = [f for f in levels[l][:-1] if f[1] <= oldest]
        assert not stale, f"level {l} has {len(stale)} files from before the oldest full copy"
    late = [f for f in levels[0][:-1] if f[2] < end - 11 * MERGE - SLACK]
    assert not late, f"{len(late)} merged changes are still there"
    for l in (1, 2):
        for a, b in zip(levels[l], levels[l][1:]):
            assert b[0] > a[1], f"level {l} has overlapping files"
    text = open(f"{folder}/copier.log").read()
    scheduled = text.count("up to transaction")
    assert scheduled >= 3, f"only {scheduled} full copies were made on schedule"
    times = [f[2] for f in levels[0]]
    pause = max((b - a for a, b in zip(times, times[1:]) if b <= at[-1]), default=0)
    assert pause < SLACK or kills, f"no changes were copied for {pause:.1f} s"
    counts = " ".join(f"L{l}={len(fs)}" for l, fs in levels.items() if fs)
    return (f"{report} | {counts} scheduled={scheduled} restores_during={len(during)} lag={max(lags):.2f}s pause={pause:.2f}s "
            f"attached={text.count('attaching')} kills={done} seed={seed}")


def main():
    names = sys.argv[1:] or list(CASES)
    failed = 0
    with ThreadPoolExecutor(max_workers=5) as pool:
        for n, job in [(n, pool.submit(run, n)) for n in names]:
            try:
                print(f"ok   {n}: {job.result()}", flush=True)
            except Exception as e:
                failed += 1
                print(f"FAIL {n}: {type(e).__name__}: {e}", flush=True)
    print(f"{len(names) - failed} of {len(names)} cases passed")
    return failed != 0


if __name__ == "__main__":
    sys.exit(main())
