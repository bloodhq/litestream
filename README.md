# litestream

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
blood pkg add github:bloodhq/litestream@v0.2.2 --caps Clock,Fs,Net,Process,Random,Scheduler,Stdio
```

This adds the package to `package.blood` and records the exact commit in `package.lock`.

### By hand

Add this to `package.blood`, next to the `grants`:

```blood
deps: [
    Dep {
        name: "litestream"
        source: .Git {
            url: "https://github.com/bloodhq/litestream.git"
            tag: "v0.2.2"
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
to standard error and `NoLog` drops them. `replicate_to_folder` needs no HTTP client.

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

#### Merging and deleting

| `replicate` option | `Options` field | Default | Meaning |
|---|---|---|---|
| `--merge-every` | `merge_ms` | `30s` | Merge the files of each span this long into one |
| `--full-copy-every` | `full_copy_ms` | `24h` | Make another full copy if something changed |
| `--keep` | `keep_ms` | `24h` | How far back a restore can go |

Times are written like `30s`, `5m`, `24h` or `7d`. `--merge-every 0` merges and deletes nothing and makes only the first full copy.

With the defaults, the one-second files are merged into files of 30 seconds, those into files of 5 minutes, and those
into files of an hour. The one-second files are deleted 5 minutes after they were written. A restore to an earlier time than
that gives the end of a 30-second span, and `--txid` takes only transactions that a file ends at, which `list` shows.

Files older than `--keep` are deleted, except the newest full copy from before then and the changes after it, which a
restore to the oldest kept moment needs. With the defaults a copy therefore holds between one and two days of history.
A full copy is as large as the compressed database, and two or three of them are there at a time.

The copier goes on copying changes while it writes a full copy, and no checkpoint can move pages into the database file until
that is done, so the log grows meanwhile. If the writing program runs a FULL, RESTART or TRUNCATE checkpoint, the copier
gives up the full copy and tries again later. After five times in a row it finishes the copy, and the checkpoint has to wait for it.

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

Uploaded files stay in the queue until they are merged, so that they are not downloaded again, and a full copy is written there
before it is uploaded. The key needs permission to list, read, write and delete objects under the path.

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

## Speed and memory

Blitestream v0.2.2 and Litestream 0.5.21 copied to a folder on an Apple M1 Max on 2026-12-30. The database for the full copy and the restore has 215 MB
where no size is given. The numbers are medians, with the range of single rounds in parentheses.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="benchmarks/comparison-dark.svg">
  <img alt="Time and peak memory of both tools. Blitestream made the first full copy of 215 MB in 0.39 seconds and Litestream in 1.44. Blitestream restored it in 0.38 seconds and Litestream in 1.64. For 3 GB, the copy took 4.4 and 16.6 seconds and the restore 3.3 and 19.4. Blitestream used 3 to 55 MB of memory and Litestream 46 to 85 MB." src="benchmarks/comparison-light.svg">
</picture>

| | Blitestream compared with Litestream |
|---|---|
| Time, first full copy | 3.7x faster (3.1x to 4.4x) |
| Time, first full copy, 3 GB | 3.9x faster (3.6x to 3.9x) |
| Time, restore | 4.3x faster (4.2x to 4.5x) |
| Time, restore, 3 GB | 5.8x faster (4.7x to 6.5x) |
| CPU time, copying or restoring | 1.2x to 7.9x less, depending on the test |
| CPU time, idle database | 1.2x more (0.17% of one core) |

The transactions in the chart are small. This table shows peak memory as the work grows, measured with v0.2.2 on 2026-12-29. It leaves out
parts of files that the system can drop from memory at any time, such as the program's own file. The chart includes them.

| Peak memory | Blitestream | Litestream |
|---|---|---|
| Transaction of 1 MB | 5 MB | 21 MB |
| Transaction of 50 MB | 13 MB | 24 MB |
| Transaction of 200 MB | 15 MB | 28 MB |
| Transaction of 800 MB | 39 MB | 40 MB |
| First full copy, 200 MB database | 6 MB | 23 MB |
| First full copy, 3 GB database | 52 MB | 46 MB |
| Restore, 200 MB database | 3 MB | 30 MB |
| Restore, 3 GB database | 3 MB | 64 MB |

In v0.2.1 and earlier, a transaction needed about 2.3 times its size in memory: 1.8 GB for 800 MB.

The next table shows the speed of a writing program while each tool copies, compared with no copier.

| Writing program | Blitestream | Litestream |
|---|---|---|
| `bsqlite`, no pause | 0.78 (0.47 to 1.12) | 0.13 (0.10 to 0.20) |
| `bsqlite`, 4 ms pause | 0.99 (0.90 to 1.10) | 0.86 (0.73 to 0.94) |
| C SQLite, no pause | 0.95 (0.68 to 0.99) | 2.36 (2.14 to 2.56) |
| C SQLite, 4 ms pause | 0.98 (0.95 to 1.06) | 0.94 (0.92 to 0.98) |

[`benchmarks/`](benchmarks/README.md) has the measurements, the script that draws the chart, and how to run them again.

## Limits

- Nothing stops two databases from being copied to the same place. Each would delete the other's files.
- It has run only on macOS on Apple silicon, and with MinIO over `http://`. AWS, HTTPS, Linux and a power cut are untested.

## Files

Changes are in `ltx/0`, merged files in `ltx/1` to `ltx/3` and full copies in `ltx/9`; a bucket has `PATH/0000` to `PATH/0009`. The copier keeps its position in
`.<database>-blitestream/` beside the database. Changes past the first 4 MB that wait to be copied are in a file there too, so a large transaction
needs free disk space of about its own size.

| File | Contents |
|---|---|
| `follow.blood` | Following the log, holding the right lock, publishing |
| `locks.blood` | Attaching to a database and its locks |
| `wal.blood` | Reading the `-wal` and `-shm` files |
| `store.blood` | The destination folder and the position file |
| `remote.blood` | The upload queue and reading from a bucket |
| `tidy.blood` | Merging files and deleting old ones |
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
python3 tests/check.py --merge # the same while files are merged and deleted
python3 tests/history.py       # every kept moment restores, and the rest is deleted
tests/edges.sh                 # restore choices and refusals
tests/full_disk.sh             # no room for a second full copy; macOS only
python3 tests/litestream.py    # each tool restores the other's copies
python3 tests/s3.py check      # check.py with copies in a bucket
python3 tests/s3.py history    # history.py with copies in a bucket
python3 tests/s3.py litestream # litestream.py with copies in a bucket
python3 tests/s3.py faults     # dropped connections, a stopped server, refusals
python3 tests/consumer.py      # a separate project that uses the last commit
python3 tests/measure.py       # delay, CPU, memory and cost to the writer
```

The last run was on 2026-12-28 on a busy Mac with macOS 27.2.

## License

[MIT](LICENSE). The rules for choosing files follow Litestream's; no code was copied from it.
