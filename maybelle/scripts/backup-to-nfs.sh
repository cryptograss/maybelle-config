#!/bin/bash
# The daily dumps of the magenta database, and the media mirror a .nomedia.dump needs, to NearlyFreeSpeech: the
# only copy of them outside Hetzner. 04:00 UTC, from root's cron on maybelle. Installed by maybelle.yml.
#
# It mirrors, and a mirror deletes. A maybelle that came up with an empty memory keeps one small dump a day, and
# `rsync --delete` from there would take the real ones away (magent, #docs-tests-qa, 2 Jan 2027). So each run
# sends first, and deletes there only when what's here could stand in for what's there:
#   - at least NFS_KEEP_MIN daily dumps are here (5: a few missed days are fine, a new box isn't)
#   - the newest here is at least half the size of the biggest there of its kind (.nomedia.dump or whole)
#   - for the media, at least half as many files here as there
# Otherwise everything is still sent, nothing is deleted, and the log says why in one line:
#   <date>: deletion allowed
#   <date>: deletion kept: <why>      a young box, or the far side couldn't be listed: it clears by itself
#   <date>: deletion refused: <why>   what's here looks emptied: cron-health goes red, and a person looks
# If it really did shrink, run it once by hand as: NFS_DELETE_ANYWAY=1 backup-to-nfs.sh

set -uo pipefail

LOG_FILE="${NFS_LOG:-/var/log/nfs-backup.log}"
BACKUP_DIR="${NFS_BACKUP_DIR:-/mnt/persist/magenta/backups/daily}"
MEDIA_DIR="${NFS_MEDIA_DIR:-/mnt/persist/magenta/media}"
TARGET="${NFS_TARGET:-jmyles_justinholmescom@ssh.nyc1.nearlyfreespeech.net:/home/private/backups/}"
MEDIA_TARGET="${NFS_MEDIA_TARGET:-jmyles_justinholmescom@ssh.nyc1.nearlyfreespeech.net:/home/private/backups-media/}"
KEEP_MIN="${NFS_KEEP_MIN:-5}"
export RSYNC_RSH="${NFS_RSH:-ssh -i /root/.ssh/id_ed25519_nfs -o StrictHostKeyChecking=no -o ConnectTimeout=30}"

say() { echo "$(date): $*" >> "$LOG_FILE"; }

STATE=allowed
WHY=""
hold() {   # hold kept|refused <why>: refused outlasts kept
    [ "$STATE" = refused ] || STATE="$1"
    WHY="${WHY:+$WHY; }$2"
}

# "<size> <name>" for each file at a target. rsync writes sizes with commas.
listing() { rsync -r --list-only "$1" 2>> "$LOG_FILE" | awk '$1 ~ /^-/ {gsub(/[^0-9]/, "", $2); print $2, $5}'; }
kind_of() { case "$1" in *.nomedia.dump) echo nomedia ;; *.dump) echo whole ;; esac; }

say "Starting offsite backup sync"

HERE=$(find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump' | wc -l)
NEWEST=$(find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump' -printf '%T@ %s %f\n' | sort -rn | head -1)
if [ "$HERE" -lt "$KEEP_MIN" ]; then
    hold kept "$HERE daily dumps here, and it takes $KEEP_MIN to delete any there"
fi
if ! THERE=$(listing "$TARGET"); then
    hold kept "couldn't list what's there"
elif [ -n "$NEWEST" ]; then
    read -r _ SIZE NAME <<< "$NEWEST"
    KIND=$(kind_of "$NAME")
    BIGGEST=0
    while read -r size name; do
        if [ "$(kind_of "${name:-}")" = "$KIND" ] && [ "$size" -gt "$BIGGEST" ]; then BIGGEST=$size; fi
    done <<< "$THERE"
    if [ $(( SIZE * 2 )) -lt "$BIGGEST" ]; then
        hold refused "the newest dump here ($NAME, $SIZE bytes) is under half the biggest there ($BIGGEST bytes)"
    fi
fi
if [ -d "$MEDIA_DIR" ]; then
    if ! MEDIA_THERE=$(listing "$MEDIA_TARGET" | wc -l); then
        hold kept "couldn't list the media there"
    else
        MEDIA_HERE=$(find "$MEDIA_DIR" -type f | wc -l)
        if [ $(( MEDIA_HERE * 2 )) -lt "$MEDIA_THERE" ]; then
            hold refused "$MEDIA_HERE media files here, $MEDIA_THERE there"
        fi
    fi
fi

DELETE=()
if [ "$STATE" = allowed ]; then
    DELETE=(--delete)
    say "deletion allowed"
elif [ -n "${NFS_DELETE_ANYWAY:-}" ]; then
    DELETE=(--delete)
    say "deletion allowed by hand, though: $WHY"
else
    say "deletion $STATE: $WHY"
fi

# The dumps with -v, the media without: cron-health reads the last "total size is" line, and it is the dumps'.
if rsync -avz "${DELETE[@]}" "$BACKUP_DIR"/ "$TARGET" >> "$LOG_FILE" 2>&1 \
        && { [ ! -d "$MEDIA_DIR" ] || rsync -az "${DELETE[@]}" "$MEDIA_DIR"/ "$MEDIA_TARGET" >> "$LOG_FILE" 2>&1; }; then
    say "Offsite backup sync successful"
else
    say "Offsite backup sync FAILED"
    exit 1
fi
