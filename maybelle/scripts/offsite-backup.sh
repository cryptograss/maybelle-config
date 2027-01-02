#!/bin/bash
# The offsite backup: everything a cold start needs, in one restic repository off maybelle.
# (Justin, #backups, 12-13 Nov 2026. What a cold start needs, and why each thing is here:
# Cryptograss:Backups on PickiPedia. How to restore: RESTORE.md at the top of this repository,
# which a cold start can still read when the wiki is the thing being restored.)
#
# Daily, from root's cron on maybelle. One snapshot holds:
#   - the newest daily dump of the magenta database (backup-postgres.sh makes it at 03:00), and when it is a
#     .nomedia.dump, its .media.csv and the media mirror that hold the media table (restore-memory.py)
#   - the newest daily dump of Whirly's database, booking's private half (the same script, the same hour)
#   - the newest dump of PickiPedia's database (backup-pickipedia.sh, 03:30)
#   - PickiPedia's uploaded files, all of them, mirrored here from the wiki's server first
#   - a dump of GlitchTip's database, made here
#   - githouse's repositories, with its merge log (/srv/git/.merges)
#   - our Radicle seed's key, the IDs of our repositories there, and what it has signed
#   - hunter's unpushed git work (pull-hunter-vcs.sh brings it hourly)
#
# Where it goes is OFFSITE_REPO, any restic repository. Until there is a store outside Hetzner
# that is the Storage Box, reached through delivery-kid (OFFSITE_BOX names that host and mount,
# and the run stops if the box isn't mounted there, rather than fill delivery-kid's own disk).
# Moving it is a new OFFSITE_REPO and that store's keys in /etc/offsite-backup.env.
#
# restic encrypts before anything leaves. Its password is the vault's offsite_restic_password;
# a person puts it there, and without it this fails and says so.
#
# Kept: 7 daily, 4 weekly, 12 monthly. Sundays, restic also reads back a part of the repository.
#
# The restore test, once a week (Justin, #backups, 20 Dec 2026): the dumps in the snapshot just sent
# come back out of the repository and are read to the end, streamed, so nothing lands on maybelle's
# disk: the magenta and Whirly dumps through pg_restore, PickiPedia's through gzip -t. A truncated
# or unreadable dump makes the run DEGRADED. It's due when the log's last "restore test OK" is
# OFFSITE_RESTORE_HOURS old (160, so it keeps to the same weekday), so after a failure, or a
# missed run, it tries again the next day.
#
# Every run ends with one line in the log, which cron-health's "offsite backup" stage reads:
#   <time> RESULT OK ...         everything was fresh and was sent
#   <time> RESULT DEGRADED ...   a snapshot was sent, but something in it is stale or missing
#   <time> RESULT FAILED ...     nothing was sent
# A part that can't be gathered doesn't stop the rest: a snapshot short one part beats none.

set -uo pipefail

[ -r "${OFFSITE_ENV:-/etc/offsite-backup.env}" ] && . "${OFFSITE_ENV:-/etc/offsite-backup.env}"

LOG="${OFFSITE_LOG:-/var/log/offsite-backup.log}"
PERSIST="${OFFSITE_PERSIST:-/mnt/persist}"
REPO="${OFFSITE_REPO:-}"
BOX="${OFFSITE_BOX:-}"                      # host:mountpoint that must be mounted, or empty
PASSWORD_FILE="${OFFSITE_PASSWORD_FILE:-/root/.offsite-restic-password}"
WIKI_HOST="${OFFSITE_WIKI_HOST:-root@5.78.112.39}"
WIKI_FILES="${OFFSITE_WIKI_FILES:-/var/www/pickipedia/images}"
WIKI_KEY="${OFFSITE_WIKI_KEY:-/root/.ssh/id_ed25519_hunter}"
FRESH_HOURS="${OFFSITE_FRESH_HOURS:-26}"    # the dumps are daily
VCS_FRESH_HOURS="${OFFSITE_VCS_FRESH_HOURS:-3}"   # hunter's work is pulled hourly
RESTORE_HOURS="${OFFSITE_RESTORE_HOURS:-160}"     # the restore test: weekly, on the same weekday

MEDIA="${OFFSITE_MEDIA:-$PERSIST/magenta/media}"   # the memory database's media, a file a row (media-mirror.py)
MIRROR_SCRIPT="${OFFSITE_MIRROR_SCRIPT:-/usr/local/bin/media-mirror.py}"
MEDIA_ROWS=""   # the rows list sent with a .nomedia.dump: the restore test reads the mirror back against it

STAGE="$PERSIST/offsite-staging"
FILES_MIRROR="$PERSIST/pickipedia/files"

now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
log() { echo "$(now) $*" >> "$LOG"; }
finish() { log "RESULT $*"; [ "$1" = "OK" ]; exit; }

PROBLEMS=()
problem() { PROBLEMS+=("$1"); log "problem: $1"; }

hours_old() { echo $(( ($(date +%s) - $(stat -c %Y "$1")) / 3600 )); }

# The newest file matching a pattern, added to PATHS (and DUMPS, for the restore test); a problem
# if there is none or it's stale.
PATHS=()
DUMPS=()
newest() {
    local what="$1" dir="$2" pattern="$3" file age
    file=$(find "$dir" -maxdepth 1 -type f -name "$pattern" -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -1 | cut -d' ' -f2-)
    if [ -z "$file" ]; then
        problem "$what: no $pattern in $dir"
        return
    fi
    age=$(hours_old "$file")
    [ "$age" -le "$FRESH_HOURS" ] || problem "$what: newest is $age hours old ($(basename "$file"))"
    PATHS+=("$file")
    DUMPS+=("$file")
    log "$what: $(basename "$file"), $(stat -c %s "$file") bytes, $age hours old"
}

# Trims its own log, in place: Jenkins is given this one file, and reads the last RESULT from it.
if [ -f "$LOG" ] && [ "$(wc -l < "$LOG")" -gt 6000 ]; then
    tail -n 4000 "$LOG" > "$LOG.tmp" && cat "$LOG.tmp" > "$LOG"
    rm -f "$LOG.tmp"
fi

log "start"

[ -n "$REPO" ] || finish FAILED "no OFFSITE_REPO"
[ -s "$PASSWORD_FILE" ] || finish FAILED "no restic password at $PASSWORD_FILE (the vault's offsite_restic_password; a person puts it there)"
command -v restic > /dev/null || finish FAILED "restic is not installed"

RESTIC=(restic --repo "$REPO" --password-file "$PASSWORD_FILE")
if [ -n "$BOX" ]; then
    BOX_HOST="${BOX%%:*}"
    BOX_MOUNT="${BOX#*:}"
    SSH_BOX=(ssh -o BatchMode=yes -o ConnectTimeout=20 "$BOX_HOST")
    "${SSH_BOX[@]}" mountpoint -q "$BOX_MOUNT" \
        || finish FAILED "$BOX_MOUNT is not mounted on $BOX_HOST, or $BOX_HOST can't be reached"
    RESTIC+=(-o "sftp.command=${SSH_BOX[*]} -s sftp")
fi

mkdir -p "$STAGE" "$FILES_MIRROR"

# --- gather ---

before=${#PATHS[@]}
newest "magenta database" "$PERSIST/magenta/backups/daily" 'magenta_memory_*.dump'
# A dump without the media table's data (backup-postgres.sh, from 12 Dec 2026) restores only with the rows
# list made with it and the media mirror: both go with it, or the run says what's missing.
if [ "${#PATHS[@]}" -gt "$before" ]; then
    dump="${PATHS[$((${#PATHS[@]} - 1))]}"
    case "$dump" in
        *.nomedia.dump)
            rows="${dump%.nomedia.dump}.media.csv"
            if [ -f "$rows" ]; then
                PATHS+=("$rows")
                DUMPS+=("$rows")
                MEDIA_ROWS="$rows"
            else
                problem "magenta database: $(basename "$dump") has no $(basename "$rows") beside it, and can't restore without"
            fi
            [ -d "$MEDIA" ] || problem "magenta media: no $MEDIA, which $(basename "$dump") needs"
            ;;
    esac
fi
if [ -d "$MEDIA" ]; then
    PATHS+=("$MEDIA")
    log "magenta media: $(find "$MEDIA" -type f | wc -l) files"
fi
newest "Whirly database" "$PERSIST/magenta/backups/whirly/daily" 'magenta_whirly_*.dump'
newest "PickiPedia database" "$PERSIST/pickipedia/backups" 'pickipedia_*.sql.gz'

# PickiPedia's uploads, whole. A mirror (--delete): the history is restic's. MediaWiki rebuilds thumb/.
if rsync -a --delete --exclude=/thumb/ --exclude=/temp/ --exclude=/lockdir/ --exclude='*.log' \
        -e "ssh -i $WIKI_KEY -o BatchMode=yes -o ConnectTimeout=20 -o StrictHostKeyChecking=accept-new" \
        "$WIKI_HOST:$WIKI_FILES/" "$FILES_MIRROR/" >> "$LOG" 2>&1; then
    log "PickiPedia files: $(find "$FILES_MIRROR" -type f | wc -l) files"
else
    problem "PickiPedia files: the copy from $WIKI_HOST failed; sending the last copy that worked"
fi
PATHS+=("$FILES_MIRROR")

# GlitchTip: error history only, and small. Whole or not at all.
if docker exec glitchtip-postgres pg_dump -Fc -U glitchtip glitchtip > "$STAGE/glitchtip.dump.tmp" 2>> "$LOG" \
        && [ -s "$STAGE/glitchtip.dump.tmp" ]; then
    mv "$STAGE/glitchtip.dump.tmp" "$STAGE/glitchtip.dump"
else
    rm -f "$STAGE/glitchtip.dump.tmp"
    problem "GlitchTip: pg_dump failed"
fi
[ -f "$STAGE/glitchtip.dump" ] && PATHS+=("$STAGE/glitchtip.dump")

if [ -d "$PERSIST/githouse/git" ]; then
    PATHS+=("$PERSIST/githouse/git")
else
    problem "githouse: no $PERSIST/githouse/git"
fi

# Our Radicle seed's key, made on this machine and nowhere else (Justin, #radicle, 13 Nov 2026), and what it has
# signed. Without the key our repositories there can never be added to again. Not its map of the network (node/).
if [ -d "$PERSIST/radicle/data" ]; then
    if [ -s "$PERSIST/radicle/data/home/keys/radicle" ]; then
        for part in home/keys home/config.json home/storage rids.json; do
            [ -e "$PERSIST/radicle/data/$part" ] && PATHS+=("$PERSIST/radicle/data/$part")
        done
    else
        problem "Radicle: no key in $PERSIST/radicle/data/home/keys"
    fi
fi

VCS="$PERSIST/hunter-vcs/latest"
if [ -f "$VCS/manifest.json" ]; then
    age=$(hours_old "$VCS/manifest.json")
    [ "$age" -le "$VCS_FRESH_HOURS" ] || problem "hunter's unpushed work: last pulled copy is $age hours old"
    PATHS+=("$VCS")
else
    problem "hunter's unpushed work: no $VCS/manifest.json"
fi

# --- send ---

if ! "${RESTIC[@]}" cat config > /dev/null 2>&1; then
    log "no repository at $REPO yet: making one"
    "${RESTIC[@]}" init >> "$LOG" 2>&1 || finish FAILED "couldn't reach or make the repository at $REPO"
fi

"${RESTIC[@]}" backup --host maybelle --tag offsite "${PATHS[@]}" >> "$LOG" 2>&1 \
    || finish FAILED "restic backup failed (see above)"

# --group-by host: the dumps' names change daily, and restic's own grouping (by paths) would
# make every snapshot a group of one, which a keep rule never trims.
"${RESTIC[@]}" forget --host maybelle --tag offsite --group-by host \
        --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune >> "$LOG" 2>&1 \
    || problem "restic forget failed: the snapshot is there, old ones weren't trimmed"

if [ "$(date -u +%u)" = "7" ] || [ -n "${OFFSITE_CHECK_NOW:-}" ]; then
    "${RESTIC[@]}" check --read-data-subset=10% >> "$LOG" 2>&1 \
        || problem "restic check failed: the repository may be damaged"
fi

# --- the restore test ---

restore_due() {
    [ -n "${OFFSITE_RESTORE_NOW:-}" ] && return 0
    local last
    last=$(grep ' restore test OK' "$LOG" 2>/dev/null | tail -1 | cut -d' ' -f1)
    [ -z "$last" ] && return 0
    [ $(( ($(date +%s) - $(date -d "$last" +%s 2>/dev/null || echo 0)) / 3600 )) -ge "$RESTORE_HOURS" ]
}

# One dump, out of the newest snapshot and through a reader that fails on a cut-off or damaged file.
read_back() {
    local file="$1"
    case "$file" in
        *.dump)   "${RESTIC[@]}" dump --host maybelle --tag offsite latest "$file" 2>> "$LOG" \
                      | docker exec -i magenta-postgres pg_restore -f /dev/null > /dev/null 2>> "$LOG" ;;
        *.sql.gz) "${RESTIC[@]}" dump --host maybelle --tag offsite latest "$file" 2>> "$LOG" \
                      | gzip -t 2>> "$LOG" ;;
        # A rows list has no check of its own: it comes back byte for byte as it is here.
        *.media.csv) [ "$("${RESTIC[@]}" dump --host maybelle --tag offsite latest "$file" 2>> "$LOG" | sha256sum)" \
                         = "$(sha256sum < "$file")" ] ;;
        *)        return 1 ;;
    esac
}

if restore_due; then
    if [ "${#DUMPS[@]}" -eq 0 ]; then
        problem "restore test: no dump in this snapshot to restore"
    else
        BROKEN=()
        for file in "${DUMPS[@]}"; do
            read_back "$file" || BROKEN+=("$(basename "$file")")
        done
        # A .nomedia.dump's media is the mirror: out of the repository as one tar, never written down, each
        # blob read against its name, and every row of the list sent with the dump has one.
        TESTED=$(for file in "${DUMPS[@]}"; do basename "$file"; done | paste -sd' ')
        if [ -n "$MEDIA_ROWS" ]; then
            TESTED="$TESTED magenta/media"
            if said=$("${RESTIC[@]}" dump --host maybelle --tag offsite latest "$MEDIA" 2>> "$LOG" \
                    | python3 "$MIRROR_SCRIPT" verify-tar --rows "$MEDIA_ROWS" 2>&1); then   # pipefail: restic failing fails it too
                log "restore test: $said"
            else
                log "restore test: $said"
                BROKEN+=("magenta/media")
            fi
        fi
        if [ "${#BROKEN[@]}" -eq 0 ]; then
            log "restore test OK: $TESTED, out of the repository and read to the end"
        else
            problem "restore test: ${BROKEN[*]} didn't come back whole from the repository (see above)"
        fi
    fi
fi

if [ "${#PROBLEMS[@]}" -eq 0 ]; then
    finish OK "${#PATHS[@]} parts sent to $REPO"
fi
finish DEGRADED "sent to $REPO, but: $(IFS=';'; echo "${PROBLEMS[*]}")"
