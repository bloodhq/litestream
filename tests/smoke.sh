#!/bin/zsh
# One copy with one writer: smoke.sh WRITER COMMITS PAUSE_US BUSY_MS CHECKPOINT_EVERY MODE
cd "${0:h}/.."
T=$(mktemp -d "$PWD/out/smoke.XXXXXX"); echo "$T"; sqlite3 $T/a.db < tests/schema.sql > /dev/null
nohup out/blitestream replicate $T/a.db $T/copy </dev/null > $T/copy.log 2>&1 & echo $! > $T/pid
sleep 0.5
perl -e 'alarm 60; exec @ARGV' out/$1 $T/a.db $2 $3 $4 $5 $6; echo "writer $?"
ls -l $T | awk '/a.db/{print $5,$9}'
sleep 1.6; head -12 $T/copy.log | cut -c1-150; echo "full copies: $(ls $T/copy/ltx/9 | wc -l)"; ps -o %cpu,rss,time -p $(cat $T/pid) | tail -1; kill $(cat $T/pid)
echo "files $(ls $T/copy/ltx/*/*.ltx | wc -l)"
out/blitestream restore $T/copy -o $T/r.db
for f in a r; do sqlite3 $T/$f.db "pragma integrity_check; select count(*),max(id),(select n from totals) from ledger;"; sqlite3 $T/$f.db .dump | md5; done
