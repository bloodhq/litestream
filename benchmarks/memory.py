#!/usr/bin/env python3
"""Measures how the peak memory of Blitestream and Litestream grows with the work.
usage: python3 benchmarks/memory.py transaction|steady|database MB [ROUNDS]    Needs what run.py needs. macOS only.

transaction  one transaction that writes MB megabytes to a followed database, then a restore
steady       MB megabytes in transactions of 1 MB, then a restore
database     a first full copy of a database of MB megabytes, then a restore
Every run is added to out/memory.jsonl. rss_mb is the largest resident set. footprint_mb is the largest memory footprint,
which leaves out pages of files, such as the program itself."""
import json, os, re, shutil, sqlite3, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = f"{ROOT}/out"
what, size, rounds = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]) if sys.argv[3:] else 1
FILL = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < {}) INSERT INTO t(b) SELECT randomblob(4000) FROM n"


def command(tool, *args):
    return [f"{OUT}/blitestream" if tool == "blitestream" else "litestream", *args]


def start(folder, args):
    log = open(f"{folder}/log", "w")
    return subprocess.Popen(["/usr/bin/time", "-l", *args], stdin=subprocess.DEVNULL, stdout=log, stderr=log)


def finish(p, folder, stop=False):
    if stop:
        child = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True, check=True).stdout.split()
        assert len(child) == 1, child
        os.kill(int(child[0]), 9)
    code, text = p.wait(300), open(f"{folder}/log").read()
    assert stop or code == 0, text
    find = lambda name: int(re.search(rf"(\d+)\s+{name}", text)[1]) / 1048576
    return dict(rss_mb=find("maximum resident set size"), footprint_mb=find("peak memory footprint"))


def copied(folder):
    files = [f"{a}/{f}" for a, _, fs in os.walk(f"{folder}/copy") for f in fs]
    return sum(os.path.getsize(f) for f in files if os.path.exists(f))


def connect(folder):
    c = sqlite3.connect(f"{folder}/a.db", timeout=60, isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS t(id INTEGER PRIMARY KEY, b BLOB)")
    return c


def save(step, tool, n, use):
    with open(f"{OUT}/memory.jsonl", "a") as f: f.write(json.dumps(dict(test=what, mb=size, step=step, tool=tool, round=n, **use)) + "\n")
    print(f"{time.strftime('%T')} {what} {size} MB, {step}, {tool}: " + ", ".join(f"{k} {v:.1f}" for k, v in use.items()), flush=True)


def one(tool, n):
    folder = tempfile.mkdtemp(prefix="memory.", dir=OUT)
    url = f"{folder}/copy" if tool == "blitestream" else f"file://{folder}/copy"
    c = connect(folder)
    if what == "database":
        c.execute(FILL.format(size * 256))
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        once = ["--once", f"{folder}/a.db", url] if tool == "blitestream" else ["-once", f"{folder}/a.db", url]
        save("copy", tool, n, finish(start(folder, command(tool, "replicate", *once)), folder))
    else:
        p = start(folder, command(tool, "replicate", f"{folder}/a.db", url))
        time.sleep(2)
        for part in [size] if what == "transaction" else [1] * size:
            c.execute(FILL.format(part * 256))
            if what == "steady": time.sleep(0.02)
        last, still, began = -1, 0, time.time()
        while still < 8:
            assert p.poll() is None and time.time() - began < 200, open(f"{folder}/log").read()[-2000:]
            time.sleep(0.5)
            now = copied(folder)
            still = still + 1 if now == last and now > size * 1e6 * 0.9 else 0
            last = now
        save("copy", tool, n, finish(p, folder, stop=True))
    rows = c.execute("SELECT count(*) FROM t").fetchone()
    c.close()
    save("restore", tool, n, finish(start(folder, command(tool, "restore", "-o", f"{folder}/r.db", url)), folder))
    r = sqlite3.connect(f"{folder}/r.db")
    assert r.execute("SELECT count(*) FROM t").fetchone() == rows, f"{folder}: rows are missing from the copy"
    r.close()
    shutil.rmtree(folder)


# The two tools run side by side: load on the computer affects both alike, and memory depends little on it.
with ThreadPoolExecutor(2) as pool:
    for n in range(rounds): list(pool.map(lambda tool: one(tool, n), ("blitestream", "litestream")))
