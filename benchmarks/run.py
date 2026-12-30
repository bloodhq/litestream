#!/usr/bin/env python3
"""Compares Blitestream with Litestream and writes results.csv. Takes about 10 minutes, or longer on a busy disk.
usage: python3 benchmarks/run.py [--rounds N] [--alone] [TEST ...]    Needs what the tests need, and litestream 0.5 on the PATH.

Every run is added to out/bench.jsonl, and results.csv is made from that file; delete it to start over. TEST is a name from
WRITERS, "idle", "big" (215 MB) or "huge" (3 GB, needs 20 GB of disk). Without one, all but "huge" run. --rounds sets the
rounds of every test but "huge", which has 5. --alone runs one test at a time instead of two.

Both tools copy to a folder with their default settings. They take turns in every round, so that other load on the machine
affects both alike, and each ratio is the median of the ratios within the rounds."""
import argparse, collections, concurrent.futures, csv, filecmp, json, os, random, re, shutil, sqlite3, statistics, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = f"{ROOT}/out"
WORK = os.environ.get("BLITESTREAM_TEST_DIR", OUT)
SQLITE = "/usr/bin/sqlite3"
TOOLS = ("blitestream", "litestream")
RUNS = f"{OUT}/bench.jsonl"
WRITERS = {  # name: program, commits, microseconds between commits
    "bsqlite, no pause": ("bwriter", 1500, 0),
    "bsqlite, 4 ms pause": ("bwriter", 600, 4000),
    "C SQLite, no pause": ("cwriter", 12000, 0),
    "C SQLite, 4 ms pause": ("cwriter", 600, 4000),
}


def save(test, tool, n, **values):
    with open(RUNS, "a") as f: f.write(json.dumps(dict(test=test, tool=tool, round=n, started=STARTED, load=os.getloadavg()[0], **values)) + "\n")
    print(f"{time.strftime('%T')} {test}, round {n + 1}, {tool}: " + ", ".join(f"{k} {v:.4g}" for k, v in values.items()), flush=True)


def fresh():
    folder = tempfile.mkdtemp(prefix="bench.", dir=WORK)
    with open(f"{ROOT}/tests/schema.sql") as f:
        subprocess.run([SQLITE, f"{folder}/a.db"], stdin=f, check=True, stdout=subprocess.DEVNULL)
    return folder


def start(tool, folder, once=False):
    if tool == "blitestream":
        args = [f"{OUT}/blitestream", "replicate", f"{folder}/a.db", f"{folder}/copy"] + ["--once"] * once
    else:
        args = ["litestream", "replicate"] + ["-once"] * once + [f"{folder}/a.db", f"file://{folder}/copy"]
    return spawn(args, folder)


def spawn(args, folder):
    with open(f"{folder}/log", "w") as log:
        return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log)


def finish(p, folder, kill=False):
    """CPU seconds and peak memory in MB of the whole run of a program."""
    if kill:
        assert p.poll() is None, open(f"{folder}/log").read()
        p.kill()
    _, status, use = os.wait4(p.pid, 0)
    p.returncode = status
    assert kill or status == 0, open(f"{folder}/log").read()
    return dict(cpu_s=use.ru_utime + use.ru_stime, peak_mb=use.ru_maxrss / (1048576 if sys.platform == "darwin" else 1024))


def rows(db, query):
    c = sqlite3.connect(db)
    try:
        return c.execute(query).fetchall()
    finally:
        c.close()


def delay(folder, times):
    """Median milliseconds from a commit until a file that holds it is in the copy."""
    level, waits = f"{folder}/copy/ltx/0", []
    for name in sorted(os.listdir(level)):
        if not name.endswith(".ltx"): continue
        subprocess.run([f"{OUT}/blitestream", "restore", f"{folder}/copy", "-o", f"{folder}/at.db", "--txid", name[17:33]], check=True, capture_output=True)
        n = rows(f"{folder}/at.db", "SELECT n FROM totals")[0][0]
        os.remove(f"{folder}/at.db")
        # A file is complete once it is renamed into place, which is its last status change.
        while len(waits) < n: waits.append((os.stat(f"{level}/{name}").st_ctime_ns - times[len(waits)]) / 1e6)
    assert len(waits) == len(times), (len(waits), len(times))
    return statistics.median(waits)


def settle():
    """Lets the disk finish what earlier runs wrote."""
    os.sync()
    time.sleep(1)


def live(test):
    writer, commits, pause = WRITERS[test]
    for n in range(ASKED.rounds or 7):
        order = ["no copier", *TOOLS]
        for tool in order[n % 3:] + order[:n % 3]:
            folder = fresh()
            settle()
            p = None if tool == "no copier" else start(tool, folder)
            if p: time.sleep(1.5)
            timed = test == "bsqlite, 4 ms pause"
            args = [f"{OUT}/{writer}", f"{folder}/a.db", str(commits), str(pause), "5000", "0", "PASSIVE"] + [f"{folder}/times"] * timed
            text = subprocess.run(args, capture_output=True, text=True, timeout=300, check=True).stdout
            r = dict(rate=1000 * commits / int(re.search(r"ms=(\d+)", text)[1]))
            if p:
                time.sleep(2.5)
                r.update(finish(p, folder, kill=True))
                if timed: r["delay_ms"] = delay(folder, [int(l.split()[1]) for l in open(f"{folder}/times")])
                subprocess.run(["litestream", "restore", "-o", f"{folder}/end.db", f"file://{folder}/copy"], check=True, capture_output=True)
                assert rows(f"{folder}/end.db", "SELECT n FROM totals") == [(commits,)], f"{folder}: commits are missing from the copy"
            save(test, tool, n, **r)
            shutil.rmtree(folder)


def idle():
    def cpu(p):
        text = subprocess.run(["ps", "-o", "time=", "-p", str(p.pid)], capture_output=True, text=True, check=True).stdout.strip()
        return sum(float(x) * 60 ** i for i, x in enumerate(reversed(text.split(":"))))
    started = []
    for n in range(min(ASKED.rounds or 3, 6)):
        for tool in TOOLS:
            folder = fresh()
            c = sqlite3.connect(f"{folder}/a.db")
            c.execute("INSERT INTO ledger VALUES(1, 1, 'x')")
            c.commit()
            started.append([n, tool, folder, c, start(tool, folder)])
    time.sleep(5)
    before = [cpu(s[4]) for s in started]
    time.sleep(120)
    after = [cpu(s[4]) for s in started]
    for (n, tool, folder, c, p), a, b in zip(started, before, after):
        save("Idle database", tool, n, cpu_s=b - a, peak_mb=finish(p, folder, kill=True)["peak_mb"])
        c.close()
        shutil.rmtree(folder)


def big(count=220_000, rounds=None, size=""):
    base, rng = fresh(), random.Random(7)
    words = [f"{rng.getrandbits(40):x}" for _ in range(5000)]
    c = sqlite3.connect(f"{base}/a.db")
    c.execute("CREATE TABLE big(id INTEGER PRIMARY KEY, a TEXT, b BLOB)")
    c.executemany("INSERT INTO big(a, b) VALUES(?, ?)", ((" ".join(rng.choices(words, k=40)), rng.randbytes(400)) for _ in range(count)))
    c.commit()
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    copied = None
    for n in range(rounds or ASKED.rounds or 5):
        for tool in TOOLS[::-1] if n % 2 else TOOLS:
            folder = tempfile.mkdtemp(prefix="bench.", dir=WORK)
            shutil.copy(f"{base}/a.db", f"{folder}/a.db")
            settle()
            began = time.time()
            p = start(tool, folder, once=True)
            use = finish(p, folder)
            seconds = time.time() - began
            own = [f"{folder}/{x}" for x in os.listdir(folder) if x.endswith(("-blitestream", "-litestream")) and x.startswith((".", "a"))]
            disk = sum(os.path.getsize(f"{a}/{f}") for x in own for a, _, fs in os.walk(x) for f in fs)
            save("First full copy" + size, tool, n, seconds=seconds, disk_mb=disk / 1048576, **use)
            if tool == "blitestream" or copied:
                shutil.rmtree(folder)
                continue
            # Litestream's copy with 25 changes of about 200 rows is what both restore.
            copied, p = folder, start(tool, folder)
            time.sleep(3)
            c = sqlite3.connect(f"{folder}/a.db", timeout=10)
            for _ in range(25):
                c.executemany("UPDATE big SET b = ? WHERE id = ?", [(rng.randbytes(400), rng.randrange(1, count)) for _ in range(200)])
                c.commit()
                time.sleep(1)
            time.sleep(3)
            finish(p, folder, kill=True)
            c.close()
    for n in range(rounds or ASKED.rounds or 5):
        for tool in TOOLS[::-1] if n % 2 else TOOLS:
            to = f"{copied}/{tool}.db"
            args = [f"{OUT}/blitestream", "restore", f"{copied}/copy", "-o", to] if tool == "blitestream" else ["litestream", "restore", "-o", to, f"file://{copied}/copy"]
            settle()
            began = time.time()
            use = finish(spawn(args, copied), copied)
            save("Restore" + size, tool, n, seconds=time.time() - began, **use)
        assert filecmp.cmp(f"{copied}/blitestream.db", f"{copied}/litestream.db", shallow=False), "the restored files differ"
        for tool in TOOLS: os.remove(f"{copied}/{tool}.db")
    shutil.rmtree(copied)
    shutil.rmtree(base)


def write_results():
    runs = [json.loads(line) for line in open(RUNS)]
    by = collections.defaultdict(dict)
    for r in runs: by[r["test"], (r["started"], r["round"])][r["tool"]] = r
    # A round that was cut short is left out.
    by = {k: v for k, v in by.items() if len(v) == (3 if k[0] in WRITERS else 2)}
    table = []
    for test in [t for t in (*WRITERS, "Idle database", "First full copy", "Restore", "First full copy, 3 GB", "Restore, 3 GB") if any(k[0] == t for k in by)]:
        rounds = [v for (t, _), v in by.items() if t == test]
        for measure in ("cpu_s", "peak_mb", "seconds", "disk_mb", "delay_ms", "rate"):
            if measure not in rounds[0]["blitestream"]: continue
            pairs = [("blitestream", "litestream"), ("blitestream", "no copier"), ("litestream", "no copier")] if measure == "rate" else [("blitestream", "litestream")]
            for tool, base in pairs:
                ratios = [r[tool][measure] / r[base][measure] for r in rounds if r[base][measure]]
                if not ratios or min(ratios) == 0 or measure == "disk_mb": ratios = []
                mid = lambda who: f"{statistics.median(r[who][measure] for r in rounds):.4g}"
                table.append(dict(test=test, measure=measure, tool=tool, value=mid(tool), baseline=base, baseline_value=mid(base), rounds=len(rounds),
                                  **{k: f"{f(ratios):.3g}" if ratios else "" for k, f in (("ratio", statistics.median), ("lowest", min), ("highest", max))}))
    with open(f"{HERE}/results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, table[0], lineterminator="\n")
        w.writeheader()
        w.writerows(table)


STARTED = int(time.time())
options = argparse.ArgumentParser()
options.add_argument("--rounds", type=int)
options.add_argument("--alone", action="store_true")
options.add_argument("tests", nargs="*")
ASKED = options.parse_args()
tests = ASKED.tests or ["idle", "big", *WRITERS]
print(f"load average {os.getloadavg()[0]:.0f} on {os.cpu_count()} cores", flush=True)
# Two at a time: the tests of a writer that pauses mostly wait.
with concurrent.futures.ThreadPoolExecutor(1 if ASKED.alone else 2) as pool:
    for done in [pool.submit({"idle": idle, "big": big, "huge": lambda: big(3_100_000, 5, ", 3 GB")}.get(t) or (lambda t=t: live(t))) for t in tests]: done.result()
write_results()
print(f"load average {os.getloadavg()[0]:.0f}; wrote results.csv")
