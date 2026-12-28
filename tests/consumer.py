#!/usr/bin/env python3
"""Builds tests/consumer as a separate project that uses the last commit of this package, and runs it. The program writes a
database with bsqlite while another of its tasks copies it, tells the copier to stop right after the last commit, and
restores the copy. The restored rows must be the written ones.

consumer.py [--url URL]    Needs minio and mc. Uncommitted changes are not tested.
"""
import concurrent.futures, os, shutil, sqlite3, subprocess, sys, tempfile, threading, time
import s3

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
BLOOD = os.environ.get("BLOOD") or os.path.expanduser("~/.blood/bin/blood")
ROWS = 400


def build(folder, url):
    commit = subprocess.run(["git", "-C", REPO, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    shutil.copytree(f"{HERE}/consumer", folder)
    manifest = open(f"{folder}/package.blood").read().replace('"URL"', f'"{url}"').replace("COMMIT", commit)
    open(f"{folder}/package.blood", "w").write(manifest)
    # `ltx` and `s3` are still used by a local address.
    env = {**os.environ, "BLOOD_PKG_ALLOW_LOCAL": "1"}
    for args in (["pkg", "lock"], ["build", "-o", "consumer"]):
        r = subprocess.run([BLOOD, *args], cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
        if r.returncode: raise SystemExit(f"blood {' '.join(args)} failed:\n{r.stdout}{r.stderr}")
    return f"{folder}/consumer"


def run(tool, name, to, works=True, during=None):
    folder = tempfile.mkdtemp(prefix=f"consumer-{name}.", dir=s3.WORK)
    db = f"{folder}/a.db"
    c = sqlite3.connect(db)
    c.executescript("PRAGMA journal_mode=WAL; CREATE TABLE t(id INTEGER PRIMARY KEY, body TEXT)")
    c.close()
    began = time.time()
    if during: threading.Timer(0.5, during).start()
    r = subprocess.run([tool, db, str(ROWS), *[w.replace("FOLDER", folder) for w in to]], capture_output=True, text=True, timeout=90)
    took = f"{time.time() - began:.1f} s"
    rows = lambda path: sqlite3.connect(path).execute("SELECT * FROM t ORDER BY id").fetchall()
    written = rows(db)
    if works:
        ok = r.returncode == 0 and len(written) == ROWS and rows(f"{db}.restored") == written
    else:
        ok = r.returncode == 1 and len(written) == ROWS and not os.path.exists(f"{db}.restored") and "copying: " in r.stderr
    print(f"{'ok  ' if ok else 'FAIL'} {name}, {took}: {r.stderr.strip().splitlines()[-1]}" + ("" if ok else f"\n{folder}\n{r.stderr}"), flush=True)
    return ok


def main():
    url = sys.argv[2] if sys.argv[1:2] == ["--url"] else f"file://{REPO}"
    tool = build(tempfile.mkdtemp(prefix="consumer.", dir=s3.WORK) + "/project", url)
    dying = s3.Server()
    dying_keys = [dying.url, s3.BUCKET, os.environ["AWS_ACCESS_KEY_ID"], os.environ["AWS_SECRET_ACCESS_KEY"]]
    server = s3.Server()
    try:
        keys = [s3.BUCKET, os.environ["AWS_ACCESS_KEY_ID"], os.environ["AWS_SECRET_ACCESS_KEY"]]
        nowhere = f"http://127.0.0.1:{s3.free_port()}"
        cases = [("folder", ["FOLDER/copy"], True), ("bucket", ["a", server.url, *keys], True),
                 ("no-service", ["a", nowhere, *keys], False),
                 ("service-stops", ["a", *dying_keys], False, dying.stop)]
        with concurrent.futures.ThreadPoolExecutor() as pool:
            done = list(pool.map(lambda c: run(tool, *c), cases))
    finally:
        server.stop()
    print(f"{sum(done)} of {len(done)} pass")
    return 0 if all(done) else 1


if __name__ == "__main__":
    sys.exit(main())
