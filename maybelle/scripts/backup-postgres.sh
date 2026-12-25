#!/bin/bash
# The memory database's dump, every two hours (cron, odd hours; maybelle.yml), named by Ethereum block height.
#
# Media out of the dumps (Justin, #ramp, 11 Dec 2026). The media table holds every picture, memo, clip and
# reading aloud, bytes and all, and every dump carried all of it again. So each run now:
#   1. dumps every table but the media table's rows:   magenta_memory_<block>.nomedia.dump
#   2. syncs the media mirror (media-mirror.py): every row of the media table but its bytes into
#      magenta_memory_<block>.media.csv, and each row's bytes, once, as a file named by its sha256
#   3. keeps that pair only if the sync says every row it listed has its blob, checked by hash. Otherwise
#      it makes a whole dump as before, magenta_memory_<block>.dump, and says why in backup.log.
# The pair restores with restore-memory.py (README: Restore from Backup). The dump is taken before the list,
# so every media row the dump's other tables refer to is in the list, unless it was taken back between.
#
# Paths, the container and the block can be set from the environment, for the tests; the defaults are maybelle's.

BACKUP_DIR="${BACKUP_DIR:-/mnt/persist/magenta/backups}"
DAILY_DIR="$BACKUP_DIR/daily"
PG_CONTAINER="${PG_CONTAINER:-magenta-postgres}"
PG_DB="${PG_DB:-magenta_memory}"
MEDIA_MIRROR="${MEDIA_MIRROR:-/mnt/persist/magenta/media}"
MIRROR_SCRIPT="${MIRROR_SCRIPT:-/usr/local/bin/media-mirror.py}"
LOG="$BACKUP_DIR/backup.log"
export PG_CONTAINER PG_DB MEDIA_MIRROR

mkdir -p "$DAILY_DIR"

if [ -z "${BLOCK_HEIGHT:-}" ]; then
    BLOCK_HEIGHT=$(curl -s --max-time 20 https://eth.blockscout.com/api/v2/stats | jq -r .total_blocks)
    if [ -z "$BLOCK_HEIGHT" ] || [ "$BLOCK_HEIGHT" = "null" ]; then
        BLOCK_HEIGHT="ts_$(date +%Y%m%d_%H%M%S)"
        echo "$(date): WARNING - Could not fetch block height, using timestamp" >> "$LOG"
    fi
fi

WHOLE="$BACKUP_DIR/magenta_memory_${BLOCK_HEIGHT}.dump"
NOMEDIA="$BACKUP_DIR/magenta_memory_${BLOCK_HEIGHT}.nomedia.dump"
ROWS="$BACKUP_DIR/magenta_memory_${BLOCK_HEIGHT}.media.csv"

# Don't dump into a full volume (2 Nov 2026: /mnt/persist hit 100%, and a dump
# written then is truncated). Need room for twice the last dump, or 2G with none.
LAST=$(ls -t "$BACKUP_DIR"/magenta_memory_*.dump 2>/dev/null | head -1)
NEED_KB=2097152
[ -n "$LAST" ] && NEED_KB=$(( $(stat -c%s "$LAST") / 512 ))
FREE_KB=$(df -Pk "$BACKUP_DIR" | awk 'NR==2 {print $4}')
if [ "$FREE_KB" -lt "$NEED_KB" ]; then
    echo "$(date): SKIPPED - ${FREE_KB}K free, need ${NEED_KB}K" >> "$LOG"
    exit 1
fi

# A dump that failed, or doesn't read back to the end, is truncated or broken: never kept, so it can't
# become the daily or the offsite copy. Reading it through to /dev/null catches a cut-off data section,
# which --list alone wouldn't.
dump() {
    local file="$1"; shift
    docker exec "$PG_CONTAINER" pg_dump -Fc -U magent "$@" "$PG_DB" > "$file" \
        && docker exec -i "$PG_CONTAINER" pg_restore -f /dev/null < "$file" > /dev/null 2>&1
}

BACKUP_FILE=""
if dump "$NOMEDIA" --exclude-table-data=media; then
    if SYNC=$(python3 "$MIRROR_SCRIPT" sync --rows "$ROWS" 2>&1); then
        BACKUP_FILE="$NOMEDIA"
        echo "$(date): $SYNC" >> "$LOG"
    else
        echo "$(date): media mirror incomplete, so a whole dump instead: $SYNC" >> "$LOG"
    fi
else
    echo "$(date): the dump without media's data failed, so a whole dump instead" >> "$LOG"
fi
if [ -z "$BACKUP_FILE" ]; then
    rm -f "$NOMEDIA" "$ROWS"
    if ! dump "$WHOLE"; then
        echo "$(date): FAILED - $WHOLE did not verify; removed" >> "$LOG"
        rm -f "$WHOLE"
        exit 1
    fi
    BACKUP_FILE="$WHOLE"
fi

echo "$(date): Backup created: $BACKUP_FILE ($(stat -c%s "$BACKUP_FILE") bytes)" >> "$LOG"

# Whirly's own database (booking, all private): its own dump, in its own folder, kept out of magenta's. Small,
# and no media table, so always whole; the same checks. A failure here is logged and doesn't stop magenta's
# dump being kept.
WHIRLY_DIR="$BACKUP_DIR/whirly"
mkdir -p "$WHIRLY_DIR/daily" && chmod 700 "$WHIRLY_DIR"
if docker exec "$PG_CONTAINER" psql -U magent -d "$PG_DB" -Atc "SELECT 1 FROM pg_database WHERE datname = 'magenta_whirly'" | grep -q 1; then
    WHIRLY_FILE="$WHIRLY_DIR/magenta_whirly_${BLOCK_HEIGHT}.dump"
    if docker exec "$PG_CONTAINER" pg_dump -Fc -U magent magenta_whirly > "$WHIRLY_FILE" \
        && docker exec -i "$PG_CONTAINER" pg_restore -f /dev/null < "$WHIRLY_FILE" > /dev/null 2>&1; then
        chmod 600 "$WHIRLY_FILE"
        echo "$(date): Whirly backup created: $WHIRLY_FILE ($(stat -c%s "$WHIRLY_FILE") bytes)" >> "$LOG"
        [ "$(date +%H)" = "${DAILY_HOUR:-03}" ] && cp -p "$WHIRLY_FILE" "$WHIRLY_DIR/daily/"
    else
        echo "$(date): FAILED - $WHIRLY_FILE did not verify; removed" >> "$LOG"
        rm -f "$WHIRLY_FILE"
    fi
    find "$WHIRLY_DIR" -maxdepth 1 -name "magenta_whirly_*.dump" -mmin +720 -delete
    find "$WHIRLY_DIR/daily" -name "magenta_whirly_*.dump" -mtime +7 -delete
fi

# The 03:00 dump is the day's, with its rows list when it has one.
if [ "$(date +%H)" = "${DAILY_HOUR:-03}" ]; then
    cp "$BACKUP_FILE" "$DAILY_DIR/"
    [ "$BACKUP_FILE" = "$NOMEDIA" ] && cp "$ROWS" "$DAILY_DIR/"
    echo "$(date): Daily backup saved to $DAILY_DIR" >> "$LOG"
fi

# Dailies 7 days (offsite backup handles long-term); bi-hourly 12 hours (~6 dumps). A rows list goes with
# its dump.
find "$DAILY_DIR" \( -name "magenta_memory_*.dump" -o -name "magenta_memory_*.media.csv" \) -mtime +7 -delete
find "$BACKUP_DIR" -maxdepth 1 \( -name "magenta_memory_*.dump" -o -name "magenta_memory_*.media.csv" \) -mmin +720 -delete
find "$BACKUP_DIR" -maxdepth 1 -name "magenta_memory_*.sql.gz" -mtime +0 -delete

# Blobs no kept rows list names go: a taken-back picture lasts as long as the oldest dump that held it.
if ! GC=$(python3 "$MIRROR_SCRIPT" gc "$BACKUP_DIR" "$DAILY_DIR" 2>&1); then
    echo "$(date): media mirror gc FAILED: $GC" >> "$LOG"
else
    echo "$(date): $GC" >> "$LOG"
fi
