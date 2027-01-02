#!/bin/bash
# The restore, rehearsed against a real Postgres, with memory-lane's real schema and migrations.
# Sourced by the other scripts here; run-all.sh runs the lot. README.md says what it needs and what it is not.

RIG=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
export REPO=${REPO:-$(cd "$RIG/../../../.." && pwd)}                 # this maybelle-config checkout
export RR=${RR:-/tmp/restore-rehearsal}                              # everything this makes is under here
export PGBIN=${PGBIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)}
export RR_MC=${RR_MC:-$REPO}                                          # whose maybelle/scripts are rehearsed
export MEDIA_MIRROR=$RR/media
export PATH=$RR/bin:$PATH
: "${RR_NEW:?RR_NEW: a magenta checkout, memory-lane as the restoring code has it}"
: "${RR_OLD:?RR_OLD: a magenta checkout from before at least one memory-lane migration}"
[ -x "$PGBIN/initdb" ] || { echo "no initdb in PGBIN ($PGBIN): this needs a Postgres server's own programs" >&2; return 1 2>/dev/null || exit 1; }

RESTORE_MEMORY=$RR_MC/maybelle/scripts/restore-memory.py

q() { docker exec magenta-postgres psql -X -At -v ON_ERROR_STOP=1 -U magent -d "${RR_DB:-magenta_memory}" "$@"; }

pg_up() {
  "$PGBIN/pg_ctl" -D "$RR/pg" status >/dev/null 2>&1 ||
    "$PGBIN/pg_ctl" -D "$RR/pg" -o "-c listen_addresses='' -c unix_socket_directories=$RR/sock -c port=54329 -c fsync=off" -l "$RR/pg.log" -w start | tail -1
}

setup() {    # a Postgres of its own, magent its superuser as on maybelle, and the stand-in for docker
  mkdir -p "$RR/sock" "$RR/bin"
  cp "$RIG/docker-shim" "$RR/bin/docker" && chmod +x "$RR/bin/docker"
  [ -d "$RR/pg" ] || "$PGBIN/initdb" -D "$RR/pg" -U magent --auth=trust -E UTF8 --locale=C.UTF-8 >"$RR/initdb.log" 2>&1 || { tail -5 "$RR/initdb.log"; return 1; }
  pg_up
  q -d postgres -c "SELECT version()" | cut -c1-60
}

teardown() { "$PGBIN/pg_ctl" -D "$RR/pg" -m fast -w stop >/dev/null 2>&1; rm -rf "$RR"; }

new_db() {   # an empty magenta_memory, as Postgres makes one
  docker exec magenta-postgres psql -X -q -U magent -d postgres -c "DROP DATABASE IF EXISTS magenta_memory WITH (FORCE)" -c "CREATE DATABASE magenta_memory OWNER magent"
}

migrate() {  # migrate <magenta checkout> [lines of output to show]
  RR_CODE="$1" docker exec memory-lane python manage.py migrate --noinput 2>&1 | tail -"${2:-1}"
}

seed() {     # seed <messages> <media> <kB each>
  q -q -v n="$1" -v m="$2" -v chunks="$(( $3 * 1024 / 16 ))" -f "$RIG/seed.sql"
}

prints() {   # what is in the database, in a form two databases can be compared by
  q -c "SELECT 'messages ' || count(*) || ' ' || coalesce(md5(string_agg(id::text || content::text, '' ORDER BY id)), '-') FROM conversations_message" \
    -c "SELECT 'media ' || count(*) || ' ' || coalesce(md5(string_agg(sha256 || md5(data), '' ORDER BY sha256)), '-') FROM media" \
    -c "SELECT 'thoughts ' || count(*) FROM conversations_thought" \
    -c "SELECT 'moods ' || count(*) || ' participants ' || (SELECT count(*) FROM conversation_participants) || ' settings ' || (SELECT count(*) FROM settings) || ' clips ' || (SELECT count(*) FROM yarn_clips) FROM moods" 2>&1
}

versions() { q -c "SELECT 'tables ' || (SELECT count(*) FROM pg_tables WHERE schemaname = 'public') || ', migrations ' || count(*) || ', newest of conversations ' || (SELECT max(name) FROM django_migrations WHERE app = 'conversations') FROM django_migrations" 2>&1; }

dumps() {    # dumps <dir> <block>: both kinds, as backup-postgres.sh makes them
  mkdir -p "$1" "$MEDIA_MIRROR"
  docker exec magenta-postgres pg_dump -Fc -U magent --exclude-table-data=media magenta_memory > "$1/magenta_memory_$2.nomedia.dump"
  python3 -I "$RR_MC/maybelle/scripts/media-mirror.py" sync --rows "$1/magenta_memory_$2.media.csv" | tail -1
  docker exec magenta-postgres pg_dump -Fc -U magent magenta_memory > "$1/magenta_memory_$(( $2 - 1 )).dump"
}

restore() {  # restore <dump> [more arguments]: exit status on the last line
  python3 -I "$RESTORE_MEMORY" --dump "$@"; echo "exit $?"
}

schema_of() { docker exec magenta-postgres pg_dump -s -U magent --no-owner magenta_memory | grep -v -E '^(--|\\(un)?restrict|$)'; }
