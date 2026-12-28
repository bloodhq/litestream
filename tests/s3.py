#!/usr/bin/env python3
"""Runs the other tests with copies in a bucket, on a MinIO server started for it on 127.0.0.1 with made-up keys.

s3.py check [--merge] [scenario ...]  check.py, copying to the bucket
s3.py history [case ...]         history.py, copying to the bucket
s3.py litestream [case ...]      litestream.py: each tool restores what the other copied to the bucket
s3.py faults [cuts|outage|once]  dropped connections; a stopped server; one-shot copies and refusals

Needs minio and mc, and what the other tests need.
"""
import os, random, secrets, signal, socket, sqlite3, subprocess, sys, tempfile, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.environ.get("BLITESTREAM_TEST_DIR", os.path.join(os.path.dirname(HERE), "out"))
BUCKET = "blitestream-test"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self):
        self.folder = tempfile.mkdtemp(prefix="minio.", dir=WORK)
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        key, secret = "test" + secrets.token_hex(8), secrets.token_hex(20)
        self.env = {**os.environ, "MINIO_ROOT_USER": key, "MINIO_ROOT_PASSWORD": secret, "MINIO_BROWSER": "off", "MINIO_UPDATE": "off"}
        self.start()
        mc = ["mc", "--config-dir", f"{self.folder}/mc", "--quiet"]
        for args in (["alias", "set", "t", self.url, key, secret], ["mb", f"t/{BUCKET}"]):
            # MinIO says it is ready a little before it takes logins.
            for left in range(20, -1, -1):
                r = subprocess.run([*mc, *args], capture_output=True, text=True, timeout=30)
                if r.returncode == 0:
                    break
                if not left:
                    raise SystemExit(f"mc {args[0]}: {r.stderr.strip()}")
                time.sleep(0.5)
        for name in [n for n in os.environ if n.startswith(("AWS_", "LITESTREAM_"))]:
            del os.environ[name]
        os.environ.update(AWS_ACCESS_KEY_ID=key, AWS_SECRET_ACCESS_KEY=secret, AWS_ENDPOINT_URL_S3=self.url, AWS_REGION="us-east-1",
                          LITESTREAM_S3_ENDPOINT=self.url, BLITESTREAM_S3_DATA=f"{self.folder}/data/{BUCKET}")

    def start(self):
        log = open(f"{self.folder}/log", "a")
        self.process = subprocess.Popen(["minio", "server", f"{self.folder}/data", "--address", f"127.0.0.1:{self.port}"],
                                        env=self.env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"{self.url}/minio/health/ready", timeout=1)
                return
            except OSError:
                time.sleep(0.1)
        raise SystemExit("MinIO did not start: " + self.folder)

    def stop(self):
        self.process.terminate()
        self.process.wait(20)


class Proxy:
    """Passes connections on, and cuts some: before the request, inside it, or after it but before the answer."""

    def __init__(self, port, rate):
        self.to, self.rate, self.cut = port, rate, [0, 0, 0]
        self.listener = socket.create_server(("127.0.0.1", 0), backlog=128)
        self.url = f"http://127.0.0.1:{self.listener.getsockname()[1]}"
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            c, _ = self.listener.accept()
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        how = random.randrange(3) if random.random() < self.rate else None
        try:
            with c, socket.create_connection(("127.0.0.1", self.to)) as s:
                if how == 0:
                    self.cut[0] += 1
                    return
                left = random.randrange(100, 3000) if how == 1 else None

                def up():
                    nonlocal left
                    try:
                        while data := c.recv(65536):
                            if left is not None:
                                data, left = data[:left], left - len(data)
                            s.sendall(data)
                            if left is not None and left <= 0:
                                self.cut[1] += 1
                                c.shutdown(socket.SHUT_RDWR)
                                s.shutdown(socket.SHUT_RDWR)
                                return
                    except OSError:
                        pass

                threading.Thread(target=up, daemon=True).start()
                while data := s.recv(65536):
                    if how == 2:
                        self.cut[2] += 1
                        return
                    c.sendall(data)
        except OSError:
            pass


def faults(server, part):
    import check
    bad, running = [], []

    def expect(name, ok, detail=""):
        print(f"{'ok  ' if ok else 'FAIL'} {name}{'' if ok else ': ' + str(detail)}", flush=True)
        if not ok:
            bad.append(name)

    def copy(folder):
        running.append(check.start(folder, ["--merge-every", "1s"]))
        return running[-1]

    def tool(*args, **env):
        return subprocess.run([check.TOOL, *args], capture_output=True, text=True, timeout=60, env={**os.environ, **env})

    def new(name):
        folder = tempfile.mkdtemp(prefix=f"{name}.", dir=WORK)
        with open(f"{HERE}/schema.sql") as f:
            check.sql(f"{folder}/a.db", f.read())
        return folder

    def queue(folder):
        """Changes and first full copies on disk: those not uploaded, and those not merged yet."""
        root = f"{folder}/.a.db-blitestream"
        return sorted(f for d, _, fs in os.walk(root) for f in fs if f.endswith(".ltx") and "/made/" not in d)

    def add(db, first, last):
        for i in range(first, last + 1):
            db.executescript(f"BEGIN; INSERT INTO ledger VALUES({i}, {i}, 'x'); UPDATE totals SET n = n + 1, total = total + {i}; COMMIT;")

    def writer(folder, commits, pause):
        running.append(subprocess.Popen([f"{check.OUT}/bwriter", f"{folder}/a.db", str(commits), str(pause), "0", "0", "PASSIVE"],
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
        return running[-1]

    def caught_up(folder, commits):
        for i in range(60):
            out = f"{folder}/try{i}.db"
            if tool("restore", check.place(folder), "-o", out).returncode == 0 and check.check_point(out) == commits:
                return check.dump(out) == check.dump(f"{folder}/a.db")
            time.sleep(0.5)
        return False

    def cuts():
        # A bad network, with the copier killed at times.
        folder = new("cuts")
        proxy = Proxy(server.port, 0.3)
        os.environ["AWS_ENDPOINT_URL_S3"] = proxy.url
        copier = copy(folder)
        w = writer(folder, 3000, 5000)
        for _ in range(4):
            time.sleep(random.uniform(1, 3))
            copier.kill()
            copier.wait()
            copier = copy(folder)
        w.wait()
        expect("the writer is not disturbed by a bad network", w.returncode == 0, w.stdout.read())
        expect("everything arrives through a bad network", caught_up(folder, 3000), folder)
        copier.terminate()
        copier.wait()
        expect(f"connections were cut {proxy.cut} times", min(proxy.cut) > 0)
        expect("files are merged through a bad network", len(check.files(folder, 1)) > 2, check.files(folder, 1))
        left = check.points_left(folder)
        tops = sorted({left[0], *random.sample(left, 8), left[-1]})
        seen = [check.check_point(check.restore(folder, f"at-{t}.db", "--txid", f"{t:x}")) for t in tops]
        expect("earlier points restore through a bad network", seen == sorted(seen), seen)
        os.environ["AWS_ENDPOINT_URL_S3"] = server.url

    def outage():
        # The server stops while the database is written, and the copier restarts meanwhile.
        folder = new("outage")
        copier = copy(folder)
        w = writer(folder, 3000, 5000)
        time.sleep(3)
        server.stop()
        time.sleep(4)
        waiting = queue(folder)
        expect("files queue up while the server is away", len(waiting) > 5, waiting)
        copier.kill()
        copier.wait()
        copier = copy(folder)
        time.sleep(3)
        server.start()
        w.wait()
        expect("the writer is not disturbed by an outage", w.returncode == 0, w.stdout.read())
        expect("the copy catches up after an outage", caught_up(folder, 3000), folder)
        for _ in range(40):
            if len(queue(folder)) == 1:
                break
            time.sleep(0.5)
        expect("the queue keeps one file once the rest is uploaded and merged", len(queue(folder)) == 1, queue(folder))
        copier.terminate()
        copier.wait()

    def once():
        # One-shot copies, and a bucket that is not as the copier left it.
        folder = new("once")
        where = check.place(folder)
        # Left open: the log would be removed when the last connection closes.
        db = sqlite3.connect(f"{folder}/a.db")
        add(db, 1, 1)
        r = tool("replicate", f"{folder}/a.db", where, "--once")
        expect("one-shot copy", r.returncode == 0 and "full copy" in r.stderr, r.stderr)
        add(db, 2, 2)
        r = tool("replicate", f"{folder}/a.db", where, "--once")
        expect("the second continues", r.returncode == 0 and "continuing" in r.stderr, r.stderr)
        listed = tool("list", where).stdout.split("\n")
        expect("list", len(listed) == 3 and "level 9" in listed[0] and "level 0" in listed[1], listed)
        r = tool("restore", where, "-o", f"{folder}/t.db", "--timestamp", listed[0].split()[-1].replace("Z", "9Z"))
        expect("restore to a time", r.returncode == 0 and check.check_point(f"{folder}/t.db") == 1, r.stderr)
        server.stop()
        add(db, 3, 3)
        r = tool("replicate", f"{folder}/a.db", where, "--once")
        expect("one-shot copy fails without a server", r.returncode == 1 and where in r.stderr, r.stderr)
        server.start()
        data = check.BUCKET + "/" + os.path.basename(folder)
        last = sorted(os.listdir(f"{data}/0000"))[-1]
        os.rename(f"{data}/0000/{last}", f"{folder}/taken-away")
        r = tool("replicate", f"{folder}/a.db", where, "--once")
        expect("a file missing from the bucket leads to a full copy", r.returncode == 0 and "is not what this copier left" in r.stderr, r.stderr)
        expect("and that restores", caught_up(folder, 3), folder)
        other = new("other")
        add(sqlite3.connect(f"{other}/a.db"), 1, 5)
        r = tool("replicate", f"{other}/a.db", where, "--once")
        expect("another database starts with a full copy above what is there", r.returncode == 0 and "0000000000000004" in r.stderr, r.stderr)
        r = tool("replicate", f"{folder}/a.db", where, "--once")
        expect("the first notices", r.returncode == 0 and "is not what this copier left" in r.stderr, r.stderr)

        # Refusals. None of them may show the secret.
        said = [tool("list", where, AWS_SECRET_ACCESS_KEY="wrong-secret-value"), tool("replicate", f"{other}/a.db", where, AWS_SECRET_ACCESS_KEY="wrong-secret-value"),
                tool("list", "s3://no-such-bucket/a"), tool("list", f"s3://{BUCKET}"), tool("list", where, AWS_ACCESS_KEY_ID=""),
                tool("restore", f"s3://{BUCKET}/nothing", "-o", f"{folder}/n.db")]
        for r, want in zip(said, ["SignatureDoesNotMatch", "SignatureDoesNotMatch", "NoSuchBucket", "a path in it", "AWS_ACCESS_KEY_ID is not set", "no LTX files"]):
            expect(f"refusal: {want}", r.returncode == 1 and want in r.stderr, r.stderr)
        secret = os.environ["AWS_SECRET_ACCESS_KEY"]
        expect("no secret is printed", not any(s in r.stderr + r.stdout for r in said for s in (secret, "wrong-secret-value")))

    try:
        {"cuts": cuts, "outage": outage, "once": once}[part]()
    finally:
        for p in running:
            if p.poll() is None:
                p.kill()
    print(f"{len(bad)} checks failed")
    return len(bad) > 0


def main():
    what, names = sys.argv[1], sys.argv[2:]
    for s in (signal.SIGTERM, signal.SIGALRM):
        signal.signal(s, lambda *_: sys.exit(1))  # so that everything started here is stopped
    if what == "faults" and len(names) != 1:
        parts = [subprocess.Popen([sys.executable, __file__, "faults", n]) for n in names or ("cuts", "outage", "once")]
        try:
            return max([p.wait() for p in parts])
        finally:
            for p in parts:
                p.terminate()
    server = Server()
    try:
        if what == "faults":
            return faults(server, names[0])
        return subprocess.run([sys.executable, f"{HERE}/{what}.py", *names]).returncode
    finally:
        server.stop()


if __name__ == "__main__":
    sys.exit(main())
