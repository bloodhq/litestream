#!/usr/bin/env python3
"""Large transactions, a full disk beside the database, a database that shrinks, and several writers.
usage: python3 tests/large.py [CASE ...]    CASE: kill, full-disk, shrink, writers. "full-disk" is for macOS only.

Every restored database has to pass integrity_check and hold the same rows as the source."""
import concurrent.futures, glob, hashlib, os, random, shutil, sqlite3, subprocess, sys, tempfile, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.environ.get("BLITESTREAM", f"{ROOT}/out/blitestream")
WORK = os.environ.get("BLITESTREAM_TEST_DIR", f"{ROOT}/out")


def connect(db):
    c = sqlite3.connect(db, isolation_level=None, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def rows(db):
    """A hash of every row, after an integrity check."""
    c = sqlite3.connect(db, timeout=30)
    try:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok", f"{db}: damaged"
        h = hashlib.sha256()
        for (t,) in c.execute("SELECT name FROM sqlite_schema WHERE type = 'table' ORDER BY name").fetchall():
            for r in c.execute(f"SELECT rowid, * FROM {t} ORDER BY rowid"):
                h.update(repr(r[:-1]).encode())
                h.update(r[-1] if isinstance(r[-1], bytes) else repr(r[-1]).encode())
        return h.hexdigest(), c.execute("PRAGMA page_count").fetchone()[0]
    finally:
        c.close()


class Copier:
    def __init__(self, folder, db, *args):
        self.folder, self.db, self.args = folder, db, args
        self.state = os.path.join(os.path.dirname(db), f".{os.path.basename(db)}-blitestream")
        self.start()

    def start(self):
        log = open(f"{self.folder}/copier.log", "a")
        self.p = subprocess.Popen([TOOL, "replicate", self.db, f"{self.folder}/copy", "--interval-ms", "200", *self.args],
                                  stdin=subprocess.DEVNULL, stdout=log, stderr=log)

    def kill(self):
        self.p.kill()
        self.p.wait()

    def writing(self):
        """Whether a file of changes is half written."""
        return bool(glob.glob(f"{self.folder}/copy/ltx/0/*.tmp"))

    def newest(self):
        return max((int(os.path.basename(f)[17:33], 16) for f in glob.glob(f"{self.folder}/copy/ltx/*/*.ltx")), default=0)

    def restore(self, *args):
        out = f"{self.folder}/restored.db"
        for f in glob.glob(out + "*"): os.remove(f)
        r = subprocess.run([TOOL, "restore", f"{self.folder}/copy", "-o", out, *args], capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, f"restore {args}: {r.stderr.strip()}"
        return rows(out)

    def matches(self, seconds=60):
        """Waits until the copy restores to what the source holds."""
        want, end = rows(self.db), time.time() + seconds
        while True:
            assert self.p.poll() is None, "the copier stopped: " + self.log()
            if self.newest():
                got = self.restore()
                if got == want: return want
            assert time.time() < end, f"the copy still differs after {seconds} s: {self.log()}"
            time.sleep(0.3)

    def log(self):
        return open(f"{self.folder}/copier.log").read()[-600:]


def fill(c, count, size=4000):
    c.execute("INSERT INTO big(b) WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ?) SELECT randomblob(?) FROM n", (count, size))


def tables(c):
    c.execute("CREATE TABLE big(id INTEGER PRIMARY KEY, b BLOB)")
    c.execute("CREATE TABLE small(id INTEGER PRIMARY KEY, a)")
    c.executemany("INSERT INTO small(a) VALUES(?)", [(i,) for i in range(50)])


def kill(folder):
    """Kills the copier while it copies a transaction of about 200 MB, several times for each transaction."""
    c = connect(f"{folder}/a.db")
    tables(c)
    copier = Copier(folder, f"{folder}/a.db")
    try:
        copier.matches()
        hits = tries = 0
        for n in range(4):
            c.execute("BEGIN IMMEDIATE")
            if n == 0: fill(c, 45_000)
            else: c.execute("UPDATE big SET b = randomblob(4000)")
            c.execute("UPDATE big SET b = randomblob(4000) WHERE id % 7 = 0")
            c.execute("COMMIT")
            for _ in range(4):
                end = time.time() + 5
                while not copier.writing() and time.time() < end: time.sleep(0.001)
                time.sleep(random.uniform(0, 0.15))
                copier.kill()
                hits += copier.writing()
                tries += 1
                copier.start()
            c.execute("INSERT INTO small(a) VALUES(?)", (f"after {n}",))
            before = copier.newest()
            copier.matches()
            if before: copier.restore("--txid", f"{before:x}")
        assert hits >= 4, f"only {hits} of {tries} kills came while a transaction was copied"
        return f"{hits} of {tries} kills came while a transaction was copied"
    finally:
        copier.kill()
        c.close()


def full_disk(folder):
    """The disk of the database has 40 MB left after a transaction of 120 MB. The copier must not take what the program needs."""
    image, disk = f"{folder}/disk.dmg", f"{folder}/disk"
    os.mkdir(disk)
    subprocess.run(["hdiutil", "create", "-size", "500m", "-fs", "APFS", "-volname", "blitestream-large", image], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["hdiutil", "attach", "-nobrowse", "-mountpoint", disk, image], check=True, stdout=subprocess.DEVNULL)
    copier = c = None
    try:
        c = connect(f"{disk}/a.db")
        c.execute("PRAGMA wal_autocheckpoint=0")
        tables(c)
        copier = Copier(folder, f"{disk}/a.db")
        copier.matches()
        c.execute("BEGIN IMMEDIATE")
        fill(c, 30_000)
        free = shutil.disk_usage(disk).free - 40_000_000
        with open(f"{disk}/filler", "wb") as f:
            while free > 0: free -= f.write(os.urandom(min(free, 1 << 20)))
            f.flush()
            os.fsync(f.fileno())
        c.execute("COMMIT")
        least, end, commits = shutil.disk_usage(disk).free, time.time() + 5, 0
        before = least
        while time.time() < end:
            c.execute("INSERT INTO small(a) VALUES('meanwhile')")
            commits += 1
            least = min(least, shutil.disk_usage(disk).free)
            time.sleep(0.005)
        copier.matches()
        os.remove(f"{disk}/filler")
        c.execute("INSERT INTO small(a) VALUES('after')")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.execute("INSERT INTO small(a) VALUES('after the checkpoint')")
        copier.matches()
        return f"{commits} commits meanwhile, {before >> 20} MB free before and at least {least >> 20} MB during the copy"
    finally:
        if copier: copier.kill()
        if c: c.close()
        subprocess.run(["hdiutil", "detach", "-force", disk], stdout=subprocess.DEVNULL)


def shrink(folder):
    """VACUUM, incremental vacuum and growing again, with the copier killed around some of them."""
    c = connect(f"{folder}/a.db")
    tables(c)
    fill(c, 20_000)
    copier = Copier(folder, f"{folder}/a.db")
    points, sizes = [], []
    def step(sql, killed=False):
        if killed: copier.kill()
        for s in sql: s(c) if callable(s) else c.execute(s).fetchall()
        if killed: copier.start()
        want = copier.matches()
        points.append((copier.newest(), want))
        sizes.append(want[1])
    try:
        step([])
        step(["DELETE FROM big WHERE id % 20", "VACUUM"])
        step([lambda c: fill(c, 5_000)])
        step(["DELETE FROM big WHERE id % 3", "VACUUM"], killed=True)
        step(["PRAGMA auto_vacuum = INCREMENTAL", "VACUUM"])
        step([lambda c: fill(c, 8_000), "PRAGMA wal_checkpoint(TRUNCATE)"])
        step(["DELETE FROM big WHERE id % 10", "PRAGMA incremental_vacuum"])
        step(["PRAGMA wal_checkpoint(TRUNCATE)", "INSERT INTO small(a) VALUES('last')"], killed=True)
        assert sizes[1] < sizes[0] / 5 and sizes[6] < sizes[5] / 2, f"the database did not shrink: {sizes}"
        for txid, want in points:
            assert copier.restore("--txid", f"{txid:x}") == want, f"transaction {txid} differs"
        return f"pages at each step: {sizes}"
    finally:
        copier.kill()
        c.close()


def writers(folder):
    """Six processes write to one database at once, and the copier is killed ten times."""
    db, each = f"{folder}/a.db", 1500
    c = connect(db)
    c.execute("CREATE TABLE log(id INTEGER PRIMARY KEY, writer, n, b)")
    c.execute("CREATE TABLE totals(writer INTEGER PRIMARY KEY, n)")
    copier = Copier(folder, db)
    ps = [subprocess.Popen([sys.executable, __file__, "--write", db, str(w), str(each)]) for w in range(6)]
    try:
        kills = 0
        while any(p.poll() is None for p in ps):
            time.sleep(random.uniform(0.1, 0.6))
            if kills < 10:
                copier.kill()
                copier.start()
                kills += 1
        assert all(p.returncode == 0 for p in ps), "a writer failed"
        copier.matches()
        top, points = copier.newest(), 0
        for t in sorted({1, *(random.randint(1, top) for _ in range(12))}):
            copier.restore("--txid", f"{t:x}")
            r = sqlite3.connect(f"{folder}/restored.db")
            if r.execute("SELECT count(*) FROM sqlite_schema WHERE name = 'totals'").fetchone()[0]:
                bad = r.execute("SELECT t.writer FROM totals t WHERE n != (SELECT count(*) FROM log WHERE writer = t.writer) "
                                "OR n != (SELECT max(n) FROM log WHERE writer = t.writer)").fetchall()
                assert not bad, f"transaction {t}: half a transaction, or a missing one, of {bad}"
                points += 1
            r.close()
        assert c.execute("SELECT count(*) FROM log").fetchone()[0] == 6 * each
        return f"{6 * each} transactions, {kills} kills, {points} points restored"
    finally:
        for p in ps:
            if p.poll() is None: p.kill()
            p.wait()
        copier.kill()
        c.close()


def write(db, writer, count):
    c = connect(db)
    for n in range(1, count + 1):
        c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT INTO log(writer, n, b) VALUES(?, ?, randomblob(200))", (writer, n))
        c.execute("INSERT INTO totals VALUES(?, ?) ON CONFLICT DO UPDATE SET n = excluded.n", (writer, n))
        c.execute("COMMIT")
        time.sleep(0.001)


CASES = {"kill": kill, "full-disk": full_disk, "shrink": shrink, "writers": writers}


def run(name):
    folder = tempfile.mkdtemp(prefix=f"large-{name}.", dir=WORK)
    began = time.time()
    try:
        said = CASES[name](folder)
    except Exception as e:
        at = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == __file__]
        print(f"FAIL {name}: {type(e).__name__}: {e} (lines {at}, {folder})", flush=True)
        return False
    shutil.rmtree(folder)
    print(f"ok   {name}: {said}, {time.time() - began:.0f} s", flush=True)
    return True


if __name__ == "__main__":
    if sys.argv[1:2] == ["--write"]:
        write(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    else:
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            done = list(pool.map(run, sys.argv[1:] or CASES))
        print(f"{sum(done)} of {len(done)} cases passed")
        sys.exit(not all(done))
