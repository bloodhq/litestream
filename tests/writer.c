/* The same writer as tests/writer.blood, through C SQLite.
   writer DB COMMITS PAUSE_US BUSY_MS CHECKPOINT_EVERY MODE */
#include <sqlite3.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

static long long now_ns(void) { return (long long)clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
static int by_value(const void *a, const void *b) {
    long long x = *(const long long *)a, y = *(const long long *)b;
    return x < y ? -1 : x > y;
}

static int commit_one(sqlite3 *db, long long id) {
    char sql[1024];
    long long amount = id * 7919 % 1000, key = id * 31 % 500;
    int n = snprintf(sql, sizeof sql,
        "BEGIN IMMEDIATE; INSERT INTO ledger VALUES(%lld, %lld, 'entry %lld');"
        "UPDATE totals SET n = n + 1, total = total + %lld;", id, amount, id, amount);
    if (id % 5 == 0) snprintf(sql + n, sizeof sql - n, "DELETE FROM churn WHERE k = %lld; COMMIT", key);
    else snprintf(sql + n, sizeof sql - n,
        "INSERT OR REPLACE INTO churn VALUES(%lld, hex(zeroblob(%lld)) || '%lld'); COMMIT", key, id * 37 % 1500, id);
    return sqlite3_exec(db, sql, 0, 0, 0);
}

int main(int argc, char **argv) {
    if (argc < 7) return 2;
    long long commits = atoll(argv[2]), every = atoll(argv[5]), first = 1, busy = 0, refused = 0;
    int pause = atoi(argv[3]);
    sqlite3 *db; sqlite3_stmt *st;
    if (sqlite3_open(argv[1], &db)) return 1;
    sqlite3_busy_timeout(db, atoi(argv[4]));
    if (sqlite3_prepare_v2(db, "SELECT n FROM totals", -1, &st, 0)) { fprintf(stderr, "writer: %s\n", sqlite3_errmsg(db)); return 1; }
    if (sqlite3_step(st) == SQLITE_ROW) first = sqlite3_column_int64(st, 0) + 1;
    sqlite3_finalize(st);
    long long *times = malloc(sizeof *times * (commits + 1)), began = now_ns();
    char checkpoint[64];
    snprintf(checkpoint, sizeof checkpoint, "PRAGMA wal_checkpoint(%s)", argv[6]);
    for (long long id = first; id < first + commits; id++) {
        for (;;) {
            long long t = now_ns();
            int rc = commit_one(db, id);
            if (rc == SQLITE_OK) { times[id - first] = now_ns() - t; break; }
            if (rc != SQLITE_BUSY) { fprintf(stderr, "writer: %s\n", sqlite3_errmsg(db)); return 1; }
            busy++;
            sqlite3_exec(db, "ROLLBACK", 0, 0, 0);
        }
        if (every && id % every == 0) {
            if (sqlite3_prepare_v2(db, checkpoint, -1, &st, 0) || sqlite3_step(st) != SQLITE_ROW || sqlite3_column_int(st, 0)) refused++;
            sqlite3_finalize(st);
        }
        if (pause) usleep(pause);
    }
    long long ms = (now_ns() - began) / 1000000;
    qsort(times, commits, sizeof *times, by_value);
    printf("commits=%lld busy=%lld refused=%lld ms=%lld p50_us=%lld p99_us=%lld max_us=%lld\n", commits, busy, refused, ms,
           times[commits / 2] / 1000, times[commits * 99 / 100] / 1000, times[commits - 1] / 1000);
    sqlite3_close(db);
    return 0;
}
