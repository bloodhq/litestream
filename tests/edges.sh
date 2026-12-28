#!/bin/zsh
# Restore choices, refusals and one-shot copies. Each line printed is one check.
cd "${0:h}/.."
B=$PWD/out/blitestream; T=$(mktemp -d "${BLITESTREAM_TEST_DIR:-$PWD/out}/edges.XXXXXX"); cd $T
bad=0
expect() { if [[ "$2" == *"$3"* ]]; then echo "ok   $1"; else echo "FAIL $1: wanted '$3', got '$2'"; bad=1; fi }
new() { sqlite3 $1 "PRAGMA journal_mode=WAL; CREATE TABLE t(a); INSERT INTO t VALUES(1);" >/dev/null }

new a.db
expect "one-shot copy of a closed database" "$($B replicate a.db c --once 2>&1)" "full copy"
$B restore c -o r1.db 2>/dev/null; expect "it restores" "$(sqlite3 r1.db 'PRAGMA integrity_check; SELECT * FROM t')" $'ok\n1'
sleep 0.1; mid=$(python3 -c 'import datetime;print(datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00","Z"))'); sleep 0.1
sqlite3 a.db "INSERT INTO t VALUES(2)"; $B replicate a.db c --once 2>/dev/null
$B restore c -o r2.db 2>/dev/null; expect "second one-shot adds the change" "$(sqlite3 r2.db 'SELECT count(*) FROM t')" 2
$B restore c -o r3.db --timestamp $mid 2>/dev/null; expect "restore to a time between them" "$(sqlite3 r3.db 'SELECT count(*) FROM t')" 1
$B restore c -o r4.db --txid 1 2>/dev/null; expect "restore to a transaction" "$(sqlite3 r4.db 'SELECT count(*) FROM t')" 1
expect "refuses a time before the first copy" "$($B restore c -o r5.db --timestamp 2020-01-01T00:00:00Z 2>&1)" "nothing was copied before"
expect "refuses a transaction not copied yet" "$($B restore c -o r5.db --txid ff 2>&1)" "is missing"
expect "refuses to overwrite" "$($B restore c -o r4.db 2>&1)" "already exists"
expect "refuses an empty folder" "$($B restore nowhere -o r5.db 2>&1)" "no LTX files"
sqlite3 d.db "CREATE TABLE t(a)"; expect "refuses a database not in WAL mode" "$($B replicate d.db cd --once 2>&1)" "not in WAL mode"
echo "this is not a database, only a text file with enough bytes in it to be read as a header, one hundred of them" > e.db
expect "refuses a file that is not a database" "$($B replicate e.db ce --once 2>&1)" "not a SQLite database"
cp -R c broken; f=$(ls broken/ltx/9/*.ltx | tail -1); printf '\x55' | dd of=$f bs=1 seek=300 conv=notrunc 2>/dev/null
expect "reports a damaged file" "$($B restore broken -o r6.db 2>&1)" "blitestream: broken/ltx/9"
expect "leaves no database after damage" "$(ls r6.db 2>&1)" "No such file"

# The connection stays open, because closing the last one removes the log and each copy is then a full one.
new k.db; sleep 40 | sqlite3 -cmd "SELECT count(*) FROM t" k.db >/dev/null & sleep 0.5
for i in 2 3 4 5; do $B replicate k.db ck --once --merge-every 1s --full-copy-every 1s --keep 1s 2>/dev/null; sleep 1.2; sqlite3 k.db "INSERT INTO t VALUES($i)"; done
$B replicate k.db ck --once --merge-every 1s --full-copy-every 1s --keep 1s 2>/dev/null
expect "one-shot copies merge and delete too" "$(ls ck/ltx/9 | wc -l | tr -d ' ') $(ls ck/ltx/1 | wc -l | tr -d ' ')" "2 1"
$B restore ck -o rk.db 2>/dev/null; expect "and restore" "$(sqlite3 rk.db 'PRAGMA integrity_check; SELECT count(*) FROM t')" $'ok\n5'
expect "says that older points were deleted" "$($B restore ck -o r7.db --txid 1 2>&1)" "nothing was copied before"
expect "refuses a time without a unit" "$($B replicate k.db ck --once --keep 5 2>&1)" "not a time"
expect "refuses to merge all the time" "$($B replicate k.db ck --once --merge-every 5ms 2>&1)" "more often than once a second"
nohup $B replicate a.db c </dev/null > l1 2>&1 & p=$!; sleep 1.8
expect "a second copier is refused" "$($B replicate a.db c --once 2>&1)" "already copying"
kill $p
# A schema bsqlite cannot open can be followed while its own program has it open.
sqlite3 x.db "PRAGMA journal_mode=WAL; CREATE TABLE t(a); CREATE INDEX i ON t(a+1); INSERT INTO t VALUES(1);" >/dev/null
nohup $B replicate x.db cx </dev/null > l2 2>&1 & p=$!
for _ in $(seq 1 100); do grep -q waiting l2 && break; sleep 0.2; done
expect "says why it is waiting" "$(cat l2)" "bsqlite cannot open it"
(echo "INSERT INTO t VALUES(2);"; sleep 2; echo "INSERT INTO t VALUES(3);"; sleep 2) | sqlite3 x.db
sleep 1.3; kill $p
$B restore cx -o rx.db 2>/dev/null; expect "follows it once the program opens it" "$(sqlite3 rx.db 'PRAGMA integrity_check; SELECT count(*) FROM t')" $'ok\n3'
# The database is replaced by another file while it is being followed.
new g.db; nohup $B replicate g.db cg </dev/null > l3 2>&1 & p=$!; sleep 1.8
new h.db; sqlite3 h.db "INSERT INTO t VALUES(7),(8),(9); PRAGMA wal_checkpoint(TRUNCATE)" >/dev/null
rm -f g.db-wal g.db-shm; mv h.db g.db; sleep 3.5; kill $p
$B restore cg -o rg.db 2>/dev/null; expect "follows a replaced database" "$(sqlite3 rg.db 'SELECT count(*) FROM t')" 4
exit $bad
