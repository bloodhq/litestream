#!/bin/zsh
# Copies to a small disk image that has no room for a second full copy. Changes have to be copied all the same. macOS only.
cd "${0:h}/.."
B=${BLITESTREAM:-$PWD/out/blitestream}; W=$PWD/out/bwriter; R=$PWD; T=$(mktemp -d "${BLITESTREAM_TEST_DIR:-$PWD/out}/full.XXXXXX"); cd $T
bad=0
expect() { if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: wanted '$3', got '$2'"; bad=1; fi }
hdiutil create -size 50m -fs APFS -volname blitestream-test disk.dmg >/dev/null 2>&1 && mkdir disk && hdiutil attach -nobrowse -mountpoint $T/disk disk.dmg >/dev/null 2>&1 || { echo "FAIL no disk image"; exit 1; }
sqlite3 a.db < $R/tests/schema.sql >/dev/null
sqlite3 a.db "CREATE TABLE filler(a); WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 25) INSERT INTO filler SELECT randomblob(1048576) FROM n;"
nohup $B replicate a.db disk/copy --merge-every 1s --full-copy-every 10s --keep 20s </dev/null > log 2>&1 & p=$!; sleep 0.4
$W a.db 2500 10000 2000 0 PASSIVE; sleep 2.5
expect "the copier is still running" "$(kill -0 $p 2>&1)" ""
expect "full copies failed" "$(( $(grep -c 'a full copy failed' log) > 1 ))" 1
sleep 1; kill $p; wait $p 2>/dev/null
$B restore disk/copy -o r.db 2>/dev/null
expect "every change was copied" "$(sqlite3 r.db 'PRAGMA integrity_check; SELECT n FROM totals')" $'ok\n2500'
expect "no unfinished full copy is left" "$(ls disk/copy/ltx/9 | grep -c tmp)" 0
hdiutil detach $T/disk >/dev/null 2>&1; rm disk.dmg
[[ $bad == 0 ]] || { echo "$T"; cat log; }
exit $bad
