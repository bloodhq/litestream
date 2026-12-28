# blood-litestream

This [Blood](https://github.com/anomalyco/blood) package copies the changes in a live SQLite database to a folder or an S3
bucket, and restores the database as it was at an earlier point. It is an independent implementation of what
[Litestream](https://litestream.io) does, and is not made by or connected to the Litestream project. Its copies have the
format and layout of Litestream 0.5, and either tool can restore the other's copy.

It is made for databases written by Blood's `bsqlite` package and also follows ones written by C SQLite. It needs Blood 0.0.25.
The package comes with a command, `blitestream`.

## Install

Blood asks you to approve what the package's own dependencies may use. Add this to your `package.blood` first:

```blood
grants: [
    Grant { via: ["litestream", "bsqlite"], caps: [.Clock, .Fs, .Stdio] }
    Grant { via: ["litestream", "http"], caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
    Grant { via: ["litestream", "ltx"], caps: [.Fs] }
    Grant { via: ["litestream", "s3"], caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
    Grant { via: ["litestream", "http", "schedule"], caps: [.Clock] }
    Grant { via: ["litestream", "http", "tls"], caps: [.Fs] }
    Grant { via: ["litestream", "http", "tls.io"], caps: [.Fs, .Net] }
]
```

Then install it from the command line or by hand.

### Command line

```bash
blood pkg add github:benallfree/blood-litestream@v0.1.0 --name litestream --caps Clock,Fs,Net,Process,Random,Scheduler,Stdio
```

This adds the package to `package.blood` and records the exact commit in `package.lock`.

### By hand

Add this to `package.blood`, next to the `grants`:

```blood
deps: [
    Dep {
        name: "litestream"
        source: .Git {
            url: "https://github.com/benallfree/blood-litestream.git"
            tag: "v0.1.0"
        }
        caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler, .Stdio]
    }
]
```

Then run `blood pkg lock`.

## Use

### The package

[tests/consumer](tests/consumer) is a whole program. Its [package.blood](tests/consumer/package.blood) has the `deps` and `grants` for a program that also uses
`bsqlite`, `ltx`, `s3` and `http` itself.

```blood
let to: litestream.Place = .Folder("/backups/app")
let stop = std.sync.Atomic.new(false)
let options = litestream.Options { interval_ms: 1_000 }

litestream.replicate("app.db", to, options, stop)?
```

`replicate` runs until another task sets `stop`. It then copies what was committed before that and returns, or fails with
the reason. With `Options { once: true }` it copies what is there now and returns. It can be killed at any time.

```blood
let last = litestream.restore(to, "restored.db", .Latest)?
```

`restore` writes a new file. The point is `.Latest`, `.Txid(n)`, or `.Before(ms)` for the last copy made before a time in
milliseconds since 1970. `Place.files` lists a copy's files.

For a bucket, use `.Bucket(litestream.Remote.new(bucket, "app")?)` with an `s3.Bucket`. Each database needs a path of its own.

The caller provides `std.tasks.PoolTasks`, an HTTP client, and a `litestream.Log` for messages: `PrintLog(name)` writes them
to standard error and `NoLog` drops them. `replicate_to_folder` needs no HTTP client or tasks.

The copier can run in the program that writes the database if that program uses `bsqlite`. It must not run in a program that
opens the same database with C SQLite: on Unix, closing a file drops the locks that SQLite holds on it in that process, which
can damage the database. Run `blitestream` as a separate process there.

### The command

```sh
blood build blitestream.main -o blitestream
blitestream replicate app.db /backups/app        # copy changes until stopped
blitestream replicate app.db /backups/app --once # copy what is there now, then exit
blitestream list /backups/app
blitestream restore /backups/app -o restored.db
blitestream restore /backups/app -o restored.db --txid 1f
blitestream restore /backups/app -o restored.db --timestamp 2026-12-28T09:30:00Z
```

It writes one file per second while there are changes; `--interval-ms` sets another interval. When it starts again it
continues from where it was, or writes a full copy if the database's log no longer reaches back that far.

#### Copying to S3

Use `s3://BUCKET/PATH` in place of a folder. Each database needs a path of its own.

```sh
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... AWS_REGION=us-east-1
blitestream replicate app.db s3://backups/app
blitestream restore s3://backups/app -o restored.db
```

`AWS_ENDPOINT_URL_S3` sets the address of another service with the same API, and `AWS_SESSION_TOKEN` goes with temporary
keys. HTTPS uses Blood's own TLS, which its authors mark as unaudited and not for production. An `http://` address sends
the data unencrypted.

`replicate` writes each file to a queue in `.<database>-blitestream/` and uploads it from there. When the service can't
be reached, the queue grows on disk and the copier keeps trying, at most 30 seconds apart. A change is safe from a lost
disk only once it is uploaded. When the copier starts, it waits for the service before it follows the database.

`list` shows upload times for a bucket. `restore --timestamp` uses the time inside each file, as it does for a folder.

## The writing program

The program that writes the database has to:

- use WAL mode (`PRAGMA journal_mode=WAL`), and not `locking_mode=EXCLUSIVE`
- leave automatic checkpoints on, because this package runs none
- try again if `bsqlite` reports "database is locked" while opening the database, because `bsqlite` does not wait then
- set a busy timeout of a few hundred milliseconds if it runs FULL, RESTART or TRUNCATE checkpoints through `bsqlite`

When no program has had the database open for a second, the copier opens it with `bsqlite` for a moment to recover the log. `bsqlite`
cannot open some schemas, such as ones with an index on an expression. The copier follows those only while another
program has them open, and says so while it waits.

## Limits

- Old files are never merged or deleted, so a copy keeps growing.
- Nothing stops two databases from being copied to the same place.
- It has run only on macOS on Apple silicon, and with MinIO over `http://`. AWS, HTTPS, Linux and a power cut are untested.

## Files

Changes are in `ltx/0` and full copies in `ltx/9`; a bucket has `PATH/0000` and `PATH/0009`. The copier keeps its position in
`.<database>-blitestream/` beside the database.

| File | Contents |
|---|---|
| `follow.blood` | Following the log, holding the right lock, publishing |
| `locks.blood` | Attaching to a database and its locks |
| `wal.blood` | Reading the `-wal` and `-shm` files |
| `store.blood` | The destination folder and the position file |
| `remote.blood` | The upload queue and reading from a bucket |
| `restore.blood` | Choosing files and rebuilding a database |
| `log.blood` | Messages |
| `cmd/` | The command `blitestream` |

## Tests

The tests need Clang, Python 3 and `/usr/bin/sqlite3`, some also Litestream 0.5, `minio` and `mc`.

```sh
mkdir -p out && blood test && blood build blitestream.main -o out/blitestream
(cd tests/bwriter && blood build -o ../../out/bwriter)
clang -O2 -o out/cwriter tests/writer.c -lsqlite3
export BLITESTREAM_TEST_DIR=$(mktemp -d) # optional: where test databases go
python3 tests/check.py         # live writers, checkpoints and random kills
tests/edges.sh                 # restore choices and refusals
python3 tests/litestream.py    # each tool restores the other's copies
python3 tests/s3.py check      # check.py with copies in a bucket
python3 tests/s3.py litestream # litestream.py with copies in a bucket
python3 tests/s3.py faults     # dropped connections, a stopped server, refusals
python3 tests/consumer.py      # a separate project that uses the last commit
python3 tests/measure.py       # delay, CPU, memory and cost to the writer
```

The last run was on 2026-12-28 on a busy Mac with macOS 27.2.

## License

[MIT](LICENSE). The rules for choosing files follow Litestream's; no code was copied from it.
