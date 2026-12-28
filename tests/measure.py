#!/usr/bin/env python3
"""Measures copying delay, the copier's CPU and memory, and what it costs the writer.

Runs with and without the copier alternate, so other load on the machine affects both alike.
"""
import os, re, resource, statistics, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out")
WORK = os.environ.get("BLITESTREAM_TEST_DIR", OUT)
TOOL = f"{OUT}/blitestream"


def fresh():
    folder = tempfile.mkdtemp(prefix="measure.", dir=WORK)
    with open(f"{ROOT}/tests/schema.sql") as f:
        subprocess.run(["/usr/bin/sqlite3", f"{folder}/a.db"], stdin=f, check=True, stdout=subprocess.DEVNULL)
    return folder


def trial(writer, commits, pause, copier, interval=1000, times=False):
    folder = fresh()
    c = None
    if copier:
        c = subprocess.Popen([TOOL, "replicate", f"{folder}/a.db", f"{folder}/copy", "--interval-ms", str(interval)],
                             stdin=subprocess.DEVNULL, stderr=open(f"{folder}/log", "w"))
        time.sleep(0.5)
    args = [f"{OUT}/{writer}", f"{folder}/a.db", str(commits), str(pause), "0", "0", "PASSIVE"]
    if times:
        args.append(f"{folder}/times")
    began = time.time()
    text = subprocess.run(args, capture_output=True, text=True, timeout=110, check=True).stdout
    r = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", text)}
    r["folder"], r["log"] = folder, os.path.getsize(f"{folder}/a.db-wal") if os.path.exists(f"{folder}/a.db-wal") else 0
    if c:
        time.sleep(interval / 1000 + 0.6)
        seconds = time.time() - began
        c.kill()
        _, _, use = os.wait4(c.pid, 0)
        r["cpu"] = 100 * (use.ru_utime + use.ru_stime) / seconds
        r["rss"] = use.ru_maxrss / 1048576
    return r


def pairs(label, writer, commits, pause, n):
    got = {False: [], True: []}
    for i in range(n):
        for copier in ((False, True) if i % 2 else (True, False)):
            got[copier].append(trial(writer, commits, pause, copier))
    mid = lambda on, k: statistics.median(r[k] for r in got[on])
    rate = lambda on: statistics.median(1000 * r["commits"] / max(r["ms"], 1) for r in got[on])
    print(f"{label}: {n} pairs of {commits} commits")
    for on in (False, True):
        print(f"  {'with   ' if on else 'without'} copier: {rate(on):.0f} commits/s, p50 {mid(on, 'p50_us'):.0f} us, "
              f"p99 {mid(on, 'p99_us'):.0f} us, busy errors {sum(r['busy'] for r in got[on])}")
    print(f"  copier: CPU {mid(True, 'cpu'):.1f}% of one core, peak memory {max(r['rss'] for r in got[True]):.1f} MB, "
          f"log left at the end up to {max(r['log'] for r in got[True]) / 1048576:.1f} MB", flush=True)


def delay(interval):
    r = trial("bwriter", 1500, 5000, True, interval, times=True)
    folder = r["folder"]
    done = [tuple(map(int, l.split())) for l in open(f"{folder}/times")]
    level = f"{folder}/copy/ltx/0"
    # Each file is complete once renamed into place, which is its last status change.
    arrived = sorted((int(f[:16], 16), os.stat(f"{level}/{f}").st_ctime_ns) for f in os.listdir(level))
    waits, at = [], 0
    for txid, when in arrived:
        out = f"{folder}/at-{txid}.db"
        subprocess.run([TOOL, "restore", f"{folder}/copy", "-o", out, "--txid", f"{txid:x}"], check=True, capture_output=True)
        n = int(subprocess.run(["/usr/bin/sqlite3", out, "SELECT n FROM totals"], capture_output=True, text=True).stdout)
        while at < n:
            waits.append((when - done[at][1]) / 1e6)
            at += 1
    assert at == len(done), (at, len(done))
    waits.sort()
    print(f"delay with --interval-ms {interval}: median {waits[len(waits) // 2]:.0f} ms, "
          f"p99 {waits[len(waits) * 99 // 100]:.0f} ms, largest {waits[-1]:.0f} ms, over {len(waits)} commits", flush=True)


if __name__ != "__main__":
    raise SystemExit
print(f"load average at start: {os.getloadavg()[0]:.0f} on {os.cpu_count()} cores", flush=True)
what = sys.argv[1:] or ["delay", "bsqlite", "c", "idle"]
if "delay" in what:
    delay(1000)
    delay(100)
if "bsqlite" in what:
    pairs("bsqlite, no pause", "bwriter", 2000, 0, 5)
    pairs("bsqlite, 5 ms pause", "bwriter", 400, 5000, 3)
if "c" in what:
    pairs("C SQLite, no pause", "cwriter", 5000, 0, 5)
if "idle" in what:
    f = trial("bwriter", 1, 0, True, 10000)
    print(f"idle database: CPU {f['cpu']:.2f}% of one core over 10 s, peak memory {f['rss']:.1f} MB")
print(f"load average at end: {os.getloadavg()[0]:.0f}")
