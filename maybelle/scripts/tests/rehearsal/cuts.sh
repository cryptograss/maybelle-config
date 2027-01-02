#!/bin/bash
# A restore cut off partway: what is left in the database, and what chapter 1 makes of it next time.
# Each case stops the restore at the same point: the dump's tables and data are in (so, every message),
# and the media rows are about to be loaded. cuts.sh [case...]
source "$(dirname "$0")/rig.sh" || exit 1
D=${D:-$RR/d-new/magenta_memory_26765900.nomedia.dump}
PGB=$PGBIN
state() {
  q -c "SELECT 'left: ' || (SELECT count(*) FROM pg_tables WHERE schemaname='public') || ' tables'" 2>&1 | tail -1
  q -c "SELECT '      ' || (SELECT count(*) FROM conversations_message) || ' messages, ' || (SELECT count(*) FROM media) || ' media rows'" 2>&1 | tail -1
}
next_deploy() {   # chapter 1's own steps: look for a cut-off restore (where the script can), migrate, count the messages
  local R=$RESTORE_MEMORY
  if grep -q -e --unfinished $R; then
    said=$(python3 -I $R --unfinished 2>&1); rc=$?
    if [ $rc = 3 ]; then
      echo "next deploy: stops before its migrations: ${said:0:230}"
      echo "a person:    $(python3 -I $R --clear-unfinished 2>&1 | cut -c1-200)"
      echo "the deploy after that:"
    elif [ $rc != 0 ]; then echo "next deploy: the look itself fails ($rc): $said"; return; fi
  fi
  went=$(RR_CODE=$RR_NEW docker exec memory-lane python manage.py migrate --noinput 2>&1) || { echo "next deploy: its migrations fail: $(echo "$went" | tail -1 | cut -c1-200)"; return; }
  n=$(q -c "SELECT COUNT(*) FROM conversations_message;" 2>&1 | tail -1)
  m=$(q -c "SELECT COUNT(*) FROM media;" 2>&1 | tail -1)
  if [ "$n" -gt 0 ] 2>/dev/null; then echo "next deploy: finds $n messages and $m of 24 media rows, restores nothing, and goes on"
  else echo "next deploy: finds $n messages, and asks which dump to restore"; fi
}
start() {         # the restore in a session of its own, paused before the media rows
  new_db; migrate $RR_NEW >/dev/null; rm -f $RR/paused $RR/out
  RR_PAUSE_ON="${PAUSE_ON:-COPY media}" RR_PAUSE=${PAUSE:-6} setsid env --default-signal=INT,HUP,TERM python3 -I "$RESTORE_MEMORY" --dump $D > $RR/out 2>&1 &
  PY=$!
  for i in $(seq 100); do [ -e $RR/paused ] && break; sleep 0.2; done
  [ -e $RR/paused ] || { echo "never reached the media rows"; cat $RR/out; }
}
finish() { wait $PY; echo "exit $?"; sleep ${1:-1}; grep -v -E 'checking the|tables already|schema, its|data, with|media rows, with' $RR/out | cut -c1-400; }

for c in ${@:-cutdump int hup kill9 backend stop schema again marked}; do case $c in
cutdump) echo "== C1. a dump cut off in the middle"
  new_db; migrate $RR_NEW >/dev/null; mkdir -p $RR/d-cut; cp $RR/d-new/magenta_memory_26765900.media.csv $RR/d-cut/
  head -c 2000000 $D > $RR/d-cut/magenta_memory_26765900.nomedia.dump
  restore $RR/d-cut/magenta_memory_26765900.nomedia.dump 2>&1 | grep -v -E 'checking the|tables already|schema, its|data, with' | cut -c1-300; state; next_deploy ;;
int) echo "== C2. Ctrl-C: SIGINT to the restore and everything it started"
  start; kill -INT -- -$PY; finish 2; state; next_deploy ;;
hup) echo "== C3. the terminal goes (tmux kill-session): SIGHUP to the restore and everything it started"
  start; kill -HUP -- -$PY; finish 8; state; next_deploy ;;
term) echo "== C3b. SIGTERM to the restore alone"
  start; kill -TERM $PY; finish 8; state; next_deploy ;;
kill9) echo "== C4. the restore itself is killed outright (SIGKILL, as the kernel does when memory runs out)"
  start; kill -KILL $PY; finish 8; state; next_deploy ;;
backend) echo "== C5. a Postgres backend is killed outright while the media rows load: Postgres restarts itself"
  PAUSE=2 start; sleep 2.3
  b=$(q -c "SELECT pid FROM pg_stat_activity WHERE query LIKE 'COPY media%' AND pid <> pg_backend_pid() LIMIT 1")
  [ -n "$b" ] && kill -KILL $b || { echo "(no COPY backend found; killing any backend)"; kill -KILL $(q -c "SELECT pid FROM pg_stat_activity WHERE backend_type = 'client backend' AND pid <> pg_backend_pid() LIMIT 1"); }
  finish 6; state; next_deploy ;;
schema) echo "== C7. killed outright earlier: the dump's tables are in, none of its data"
  PAUSE_ON="--data-only" start; kill -KILL -- -$PY; finish 1; state; next_deploy ;;
again) echo "== C8. killed outright, then restored again by hand with no deploy between"
  start; kill -KILL $PY; finish 8; state; restore $D 2>&1 | grep -E 'cut off|STOPPED|done|exit' | cut -c1-260; state
  python3 -I "$RESTORE_MEMORY" --clear-unfinished | cut -c1-200; restore $D 2>&1 | grep -E 'cut off|STOPPED|done|exit'
  prints > $RR/prints-again.txt; diff $RR/prints-new.txt $RR/prints-again.txt && echo SAME-CONTENT ;;
marked) echo "== C9. a dump taken from a database whose restore never finished"
  start; kill -KILL $PY; sleep 8; mkdir -p $RR/d-marked
  docker exec magenta-postgres pg_dump -Fc -U magent magenta_memory > $RR/d-marked/magenta_memory_26765950.dump
  python3 -I "$RESTORE_MEMORY" --clear-unfinished >/dev/null; migrate $RR_NEW >/dev/null
  restore $RR/d-marked/magenta_memory_26765950.dump 2>&1 | cut -c1-330; state ;;
stop) echo "== C6. Postgres is restarted while the restore waits to load the media rows"
  start; $PGB/pg_ctl -D "$RR/pg" -m fast -w stop >/dev/null; finish 1; pg_up >/dev/null; sleep 1; state; next_deploy ;;
esac; done
