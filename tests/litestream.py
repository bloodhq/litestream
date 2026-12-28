#!/usr/bin/env python3
"""Checks Blitestream against the real Litestream, in both directions.

litestream.py [case ...]    default: all. Needs litestream 0.5 on the PATH and what check.py needs.

ours-*    Blitestream copies a live database; Litestream restores it. With "merge" it also merges and deletes every few seconds.
theirs-*  Litestream copies a live database, merging files and taking full copies often; Blitestream restores it.

Both tools restore the same points of every copy: the latest, chosen transactions and chosen times. Each restored
database must pass integrity_check and hold transactions 1..n once each, and both tools must give the same contents.
"""
import datetime, os, random, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

import check

# name: writer, commits, pause (us), busy timeout (ms), forced checkpoint every n, its mode, kills of the copier
CASES = {
    "ours-bsqlite":        ("bwriter", 3000, 2000, 0, 0, "PASSIVE", 0),
    "ours-bsqlite-kill":   ("bwriter", 2000, 2000, 2000, 60, "TRUNCATE", 10),
    "ours-bsqlite-page-512": ("bwriter", 1200, 2000, 0, 0, "PASSIVE", 3),
    "ours-c":              ("cwriter", 3000, 2000, 0, 0, "PASSIVE", 5),
    "ours-c-page-65536":   ("cwriter", 1200, 2000, 0, 0, "PASSIVE", 3),
    "ours-merge":          ("bwriter", 4000, 3000, 0, 0, "PASSIVE", 0),
    "ours-merge-kill":     ("bwriter", 4000, 3000, 2000, 60, "TRUNCATE", 6),
    "ours-merge-c-page-65536": ("cwriter", 3000, 3000, 0, 0, "PASSIVE", 3),
    "theirs-bsqlite":      ("bwriter", 3000, 3000, 5000, 0, "PASSIVE", 0),
    "theirs-bsqlite-kill": ("bwriter", 3000, 3000, 5000, 0, "PASSIVE", 5),
    "theirs-c":            ("cwriter", 3000, 3000, 5000, 0, "PASSIVE", 0),
    "theirs-c-page-65536": ("cwriter", 1200, 5000, 5000, 0, "PASSIVE", 0),
}


def start(name, folder):
    if name.startswith("ours"):
        return check.start(folder, ["--merge-every", "1s", "--full-copy-every", "3s", "--keep", "8s"] if "merge" in name else [])
    log = open(f"{folder}/copier.log", "a")
    return subprocess.Popen(["litestream", "replicate", "-config", f"{folder}/litestream.yml"],
                            stdin=subprocess.DEVNULL, stdout=log, stderr=log)


def ours(folder, out, *args):
    return subprocess.run([check.TOOL, "restore", check.place(folder), "-o", out, *(f"-{a}" if a[0] == "-" else a for a in args)],
                          capture_output=True, text=True, timeout=60)


def theirs(folder, out, *args):
    return subprocess.run(["litestream", "restore", "-o", out, *args, check.place(folder) if check.BUCKET else f"file://{folder}/copy"],
                          capture_output=True, text=True, timeout=60)


def run(name):
    writer, commits, pause, busy, every, mode, kills = CASES[name]
    seed = random.randrange(1 << 32)
    rng = random.Random(seed)
    folder = tempfile.mkdtemp(prefix=f"{name}.", dir=check.WORK)
    db = f"{folder}/a.db"
    size = f"PRAGMA page_size={name.rsplit('-', 1)[1]};" if "-page-" in name else ""
    with open(f"{check.ROOT}/tests/schema.sql") as f:
        subprocess.run([check.SQLITE, db], input=size + f.read(), text=True, check=True, stdout=subprocess.DEVNULL)
    replica = f"path: {folder}/copy"
    if check.BUCKET:
        replica = f"""type: s3
      bucket: {os.path.basename(check.BUCKET)}
      path: {os.path.basename(folder)}
      endpoint: {os.environ["AWS_ENDPOINT_URL_S3"]}
      force-path-style: true"""
    with open(f"{folder}/litestream.yml", "w") as f:
        f.write(f"""levels:
  - interval: 2s
  - interval: 6s
snapshot:
  interval: 5s
dbs:
  - path: {db}
    replica:
      {replica}
      sync-interval: 200ms
""")
    copier, w = start(name, folder), None
    try:
        time.sleep(1)
        w = subprocess.Popen([f"{check.OUT}/{writer}", db, *map(str, (commits, pause, busy, every, mode))],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        done = 0
        while w.poll() is None:
            if done < kills:
                time.sleep(rng.uniform(0.3, 1.5))
                copier.kill()
                copier.wait()
                copier = start(name, folder)
                done += 1
            else:
                time.sleep(0.05)
        report = w.stdout.read().strip()
        assert w.returncode == 0, f"writer: {report}"
        time.sleep(3)
        assert copier.poll() is None, "copier stopped: " + open(f"{folder}/copier.log").read()[-400:]
        copier.terminate()
        copier.wait(20)
    finally:
        for p in (copier, w):
            if p and p.poll() is None:
                p.kill()
                p.wait()

    levels = {l: check.files(folder, l) for l in range(10)}
    first = min(levels[9])  # nothing before the oldest full copy can be restored
    ends = check.points_left(folder)
    times = sorted(os.stat(f"{check.level_folder(folder, l)}/{f}").st_mtime for l, fs in levels.items() for f in fs)
    times = [t for t in times if t >= os.stat(f"{check.level_folder(folder, 9)}/{first}").st_mtime]
    points = [()]
    points += [("-txid", f"{t:016x}") for t in sorted({ends[0], ends[-1], *rng.sample(ends, min(6, len(ends)))})]
    # Litestream refuses a time after the newest file.
    for _ in range(5):
        at = datetime.datetime.fromtimestamp(rng.uniform(times[0] + 0.01, times[-1]), datetime.timezone.utc)
        points.append(("-timestamp", at.isoformat(timespec="milliseconds").replace("+00:00", "Z")))
    same = 0
    for i, args in enumerate(points):
        a, b = f"{folder}/ours-{i}.db", f"{folder}/theirs-{i}.db"
        ra, rb = ours(folder, a, *args), theirs(folder, b, *args)
        assert ra.returncode == 0 and rb.returncode == 0, \
            f"{folder} {args}: ours: {ra.returncode} {ra.stderr.strip()[-300:]} | theirs: {rb.returncode} {rb.stderr.strip()[-300:]}"
        n = check.check_point(a)
        assert n == check.check_point(b), f"{folder} {args}: ours has {n} transactions, theirs {check.check_point(b)}"
        assert check.dump(a) == check.dump(b), f"{folder} {args}: contents differ"
        same += open(a, "rb").read() == open(b, "rb").read()
        if not args:
            assert n == commits, f"{folder}: latest has {n} of {commits} transactions"
            tables = "SELECT * FROM ledger; SELECT * FROM totals; SELECT * FROM churn ORDER BY k;"
            assert check.sql(a, tables) == check.sql(db, tables), f"{folder}: latest differs from the source"
    counts = " ".join(f"L{l}={len(fs)}" for l, fs in levels.items() if fs)
    return f"{report} | {counts} kills={done} seed={seed} points={len(points)} identical_files={same}"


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
