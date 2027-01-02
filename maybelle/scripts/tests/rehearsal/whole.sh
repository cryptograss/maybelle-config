#!/bin/bash
# Dumps of both kinds, from today's memory-lane and from older code, restored into a database chapter 1 has
# migrated; then memory-lane's migrations, as chapter 1 runs them. What comes back is compared with what went in.
source "$(dirname "$0")/rig.sh" || exit 1
made() {       # made <name> <checkout> <block>: a memory made by that code, and both kinds of dump of it
  new_db; migrate "$2" >/dev/null; seed "${MESSAGES:-60000}" 24 "${KB:-2048}"
  prints > "$RR/prints-$1.txt"; [ "$1" = new ] && schema_of > "$RR/schema-new.sql"
  echo "made by $1 code: $(versions); $(head -2 "$RR/prints-$1.txt" | cut -d' ' -f1,2 | tr '\n' ' ')"; dumps "$RR/d-$1" "$3"
}
back() {       # back <what> <dump> <made by>: chapter 1's order, then the comparison
  new_db; migrate "$RR_NEW" >/dev/null
  restore "$2" | grep -E 'done:|STOPPED|^exit' | tr '\n' ' '; echo
  migrate "$RR_NEW" >/dev/null; again=$(migrate "$RR_NEW")
  prints > "$RR/prints-back.txt"; schema_of > "$RR/schema-back.sql"
  if diff -q "$RR/prints-$3.txt" "$RR/prints-back.txt" >/dev/null; then same="every row as it went in"; else same="ROWS DIFFER"; fi
  echo "$1: $same; $(versions); schema differs from today's own by $(diff "$RR/schema-new.sql" "$RR/schema-back.sql" | grep -c '^[<>]') lines; a second migrate: $again"
}
made new "$RR_NEW" 26765900
made old "$RR_OLD" 26700000
back "nomedia, same code" "$RR/d-new/magenta_memory_26765900.nomedia.dump" new
back "whole, same code" "$RR/d-new/magenta_memory_26765899.dump" new
back "nomedia, older code" "$RR/d-old/magenta_memory_26700000.nomedia.dump" old
back "whole, older code" "$RR/d-old/magenta_memory_26699999.dump" old

echo "== Whirly's database, by hand, as RESTORE.md gives it"
W() { RR_DB=magenta_whirly q "$@"; }
fresh_whirly() { docker exec -i magenta-postgres psql -q -U magent -d magenta_memory -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS magenta_whirly WITH (FORCE)" -c "CREATE DATABASE magenta_whirly OWNER magent" -c "REVOKE ALL ON DATABASE magenta_whirly FROM PUBLIC"; }
wm() { RR_CODE=$1 docker exec memory-lane python manage.py migrate --database whirly --noinput 2>&1 | tail -1; }
fresh_whirly; wm "$RR_OLD" >/dev/null
W -q -c "INSERT INTO whirly_tag (id, name) SELECT g, 'made-up tag ' || g FROM generate_series(101, 140) g" -c "SELECT setval(pg_get_serial_sequence('whirly_tag', 'id'), 140)" >/dev/null
mkdir -p "$RR/d-whirly"; docker exec magenta-postgres pg_dump -Fc -U magent magenta_whirly > "$RR/d-whirly/magenta_whirly_26700000.dump"
fresh_whirly; wm "$RR_NEW" >/dev/null     # where chapter 1 leaves it: made, migrated, empty
docker exec -i magenta-postgres pg_restore -U magent -d magenta_whirly --no-owner --no-privileges < "$RR/d-whirly/magenta_whirly_26700000.dump" 2>&1 | tail -1
W -c "SELECT 'into the database chapter 1 migrated: ' || count(*) FILTER (WHERE name LIKE 'made-up%') || ' of 40 made-up rows back' FROM whirly_tag"
fresh_whirly
docker exec -i magenta-postgres pg_restore -U magent -d magenta_whirly --no-owner --no-privileges --exit-on-error < "$RR/d-whirly/magenta_whirly_26700000.dump"; echo "pg_restore exit $?"
wm "$RR_NEW" >/dev/null
W -c "SELECT 'dropped and made again first: ' || count(*) FILTER (WHERE name LIKE 'made-up%') || ' of 40 made-up rows back; newest migration ' || (SELECT max(name) FROM django_migrations WHERE app = 'whirly') || '; PUBLIC may connect: ' || has_database_privilege('public', 'magenta_whirly', 'CONNECT') FROM whirly_tag"
