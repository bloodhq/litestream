#!/usr/bin/env python3
"""Runs Blitestream against live writers and checks what it restores.

check.py [--merge] [scenario ...]    default: all, side by side. Needs out/blitestream, out/bwriter, out/cwriter.
With --merge the copier merges, makes full copies and deletes every few seconds.
Databases go under $BLITESTREAM_TEST_DIR, or out/ when it is not set.

Each scenario checks: the restored latest copy has the same contents as the source, PRAGMA integrity_check says ok
for every restored point, and every restored point holds transactions 1..n with matching totals and nothing repeated.
"""
import hashlib, os, random, signal, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out")
WORK = os.environ.get("BLITESTREAM_TEST_DIR", OUT)
TOOL = os.path.join(OUT, "blitestream")
SQLITE = "/usr/bin/sqlite3"
BUCKET = os.environ.get("BLITESTREAM_S3_DATA")  # set by s3.py: MinIO's folder for the bucket; copies go there then

MERGE = ["--merge-every", "1s", "--full-copy-every", "2s", "--keep", "3s"]

# name: writer, commits, pause between commits (us), busy timeout (ms), forced checkpoint every n, its mode, kills
SCENARIOS = {
    "bsqlite-auto":       ("bwriter", 2500, 3000, 0, 0, "PASSIVE", 0),
    "bsqlite-flat-out":   ("bwriter", 8000, 0, 0, 0, "PASSIVE", 0),
    "bsqlite-passive":    ("bwriter", 2000, 3000, 0, 50, "PASSIVE", 0),
    "bsqlite-full":       ("bwriter", 1500, 3000, 2000, 60, "FULL", 0),
    "bsqlite-restart":    ("bwriter", 1500, 3000, 2000, 60, "RESTART", 0),
    "bsqlite-truncate":   ("bwriter", 1500, 3000, 2000, 60, "TRUNCATE", 0),
    "bsqlite-kill":       ("bwriter", 3000, 3000, 0, 0, "PASSIVE", 25),
    "bsqlite-kill-trunc": ("bwriter", 1500, 3000, 2000, 60, "TRUNCATE", 25),
    "bsqlite-readers":    ("bwriter", 2000, 3000, 2000, 0, "PASSIVE", 0),
    "bsqlite-crash":      ("bwriter", 4000, 2000, 0, 0, "PASSIVE", 0),
    "bsqlite-crash-both": ("bwriter", 4000, 2000, 0, 0, "PASSIVE", 12),
    "c-crash-both":       ("cwriter", 4000, 2000, 0, 0, "PASSIVE", 12),
    "bsqlite-page-512":   ("bwriter", 1500, 2000, 0, 0, "PASSIVE", 5),
    "c-page-65536":       ("cwriter", 1500, 2000, 0, 0, "PASSIVE", 5),
    "c-auto":             ("cwriter", 2500, 3000, 0, 0, "PASSIVE", 0),
    "c-flat-out":         ("cwriter", 20000, 0, 0, 0, "PASSIVE", 0),
    "c-restart":          ("cwriter", 1500, 3000, 2000, 60, "RESTART", 0),
    "c-truncate":         ("cwriter", 1500, 3000, 2000, 60, "TRUNCATE", 0),
    "c-kill":             ("cwriter", 3000, 3000, 0, 0, "PASSIVE", 25),
}


def sql(path, text, timeout=60):
    r = subprocess.run([SQLITE, path, text], capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise AssertionError(f"sqlite3 {path}: {r.stderr.strip()}")
    return r.stdout.strip()


def dump(path):
    return hashlib.sha256(sql(path, ".dump").encode()).hexdigest()


def place(folder):
    return f"s3://{os.path.basename(BUCKET)}/{os.path.basename(folder)}" if BUCKET else f"{folder}/copy"


def level_folder(folder, level):
    """MinIO keeps each object in a folder with the object's name."""
    return f"{BUCKET}/{os.path.basename(folder)}/{level:04x}" if BUCKET else f"{folder}/copy/ltx/{level}"


def start(folder, args=()):
    log = open(os.path.join(folder, "copier.log"), "a")
    return subprocess.Popen([TOOL, "replicate", f"{folder}/a.db", place(folder), "--interval-ms", "200", *args],
                            stdin=subprocess.DEVNULL, stdout=log, stderr=log)


def files(folder, level):
    d = level_folder(folder, level)
    return sorted(f for f in os.listdir(d) if f.endswith(".ltx")) if os.path.isdir(d) else []


def newest(folder):
    return max([int(f[17:33], 16) for level in (0, 9) for f in files(folder, level)], default=0)


def points_left(folder):
    """Transactions that a file ends at, from the oldest full copy on. Others cannot be restored once files are merged."""
    ends = {l: [int(f[17:33], 16) for f in files(folder, l)] for l in range(10)}
    return sorted({e for l in ends for e in ends[l] if e >= min(ends[9])})


def restore(folder, name, *args):
    out = f"{folder}/{name}"
    r = subprocess.run([TOOL, "restore", place(folder), "-o", out, *args], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise AssertionError(f"restore {args}: {r.stderr.strip()}")
    return out


def check_point(path):
    """A restored point holds transactions 1..n once each; returns n."""
    rows = sql(path, "PRAGMA integrity_check; SELECT count(*), ifnull(min(id),1), ifnull(max(id),0), ifnull(sum(amount),0), "
                     "(SELECT n FROM totals), (SELECT total FROM totals) FROM ledger;").split("\n")
    assert rows[0] == "ok", f"{path}: integrity_check: {rows[0]}"
    count, low, high, amount, n, total = map(int, rows[1].split("|"))
    assert low == 1 and count == high == n and amount == total, f"{path}: {rows[1]}"
    return n


def run(name, args=()):
    writer, commits, pause, busy, every, mode, kills = SCENARIOS[name]
    seed = random.randrange(1 << 32)
    rng = random.Random(seed)
    folder = tempfile.mkdtemp(prefix=f"{name}.", dir=WORK)
    db = f"{folder}/a.db"
    with open(os.path.join(ROOT, "tests", "schema.sql")) as f:
        size = f"PRAGMA page_size={name.rsplit('-', 1)[1]};" if "-page-" in name else ""
        subprocess.run([SQLITE, db], input=size + f.read(), text=True, check=True, stdout=subprocess.DEVNULL)
    copier = start(folder, args)
    w = None
    try:
        time.sleep(0.3)
        def write():
            return subprocess.Popen([f"{OUT}/{writer}", db, *map(str, (commits, pause, busy, every, mode))],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        w = write()
        if "crash" in name:
            # Kill the writer too, eight times; the copier has to follow whatever the next one recovers.
            for i in range(8):
                time.sleep(rng.uniform(0.3, 1.2))
                w.kill()
                w.wait()
                if kills and i % 2:
                    copier.kill()
                    copier.wait()
                    copier = start(folder, args)
                w = write()
        done = 0
        while w.poll() is None:
            if "readers" in name:
                sql(db, "SELECT count(*), sum(amount) FROM ledger")
            if done < kills:
                time.sleep(rng.uniform(0.02, 0.5))
                copier.send_signal(signal.SIGKILL)
                copier.wait()
                time.sleep(rng.choice([0, 0, 0.05, 0.4]))
                copier = start(folder, args)
                done += 1
            else:
                time.sleep(0.05)
        report = w.stdout.read().strip()
        assert w.returncode == 0, f"writer: {report}"
        log_size = os.path.getsize(db + "-wal") if os.path.exists(db + "-wal") else 0
        # Caught up: a pass with nothing left to copy leaves the newest file alone.
        last, quiet = newest(folder), 0
        while quiet < 8:
            time.sleep(0.1)
            now = newest(folder)
            last, quiet = now, quiet + 1 if now == last else 0
        assert copier.poll() is None, "copier stopped: " + open(f"{folder}/copier.log").read()[-400:]
    finally:
        for p in (copier, w):
            if p and p.poll() is None:
                p.kill()
                p.wait()
    latest = restore(folder, "latest.db")
    n = check_point(latest)
    written = int(sql(db, "SELECT n FROM totals"))
    assert n == written and (n == commits or "crash" in name), f"restored {n} of {written} transactions"
    assert dump(latest) == dump(db), "contents differ from the source"
    top = newest(folder)
    points = sorted({1, top, *(rng.randint(1, top) for _ in range(12))})
    if args:
        left = points_left(folder)
        points = sorted({left[0], left[-1], *rng.sample(left, min(12, len(left)))})
    seen = [check_point(restore(folder, f"at-{t}.db", "--txid", f"{t:x}")) for t in points]
    assert seen == sorted(seen), f"restored points go backwards: {seen}"
    return f"{report} | last={top} files={sum(len(files(folder, l)) for l in range(10))} full={len(files(folder, 9))} log={log_size >> 10}K kills={done} seed={seed} points={len(points)}"


def main():
    args = MERGE if "--merge" in sys.argv else []
    names = [n for n in sys.argv[1:] if n != "--merge"] or list(SCENARIOS)
    failed = 0
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = [(n, pool.submit(run, n, args)) for n in names]
        for n, job in jobs:
            try:
                print(f"ok   {n}: {job.result()}", flush=True)
            except Exception as e:
                failed += 1
                print(f"FAIL {n}: {type(e).__name__}: {e}", flush=True)
    print(f"{len(names) - failed} of {len(names)} scenarios passed")
    return failed != 0


if __name__ == "__main__":
    sys.exit(main())
