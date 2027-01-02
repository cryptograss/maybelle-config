#!/bin/bash
# Chapter 1's two tasks that look for a cut-off restore, run by ansible-playbook (maybelle's version, 2.16.3)
# against the scratch Postgres and the real restore-memory.py. $RR/look.yml is made from maybelle.yml.
source "$(dirname "$0")/rig.sh" || exit 1
"${ANSIBLE_PYTHON:-python3}" "$RIG/make-look.py" "$RR_MC" "$RR/look.yml"
D=$RR/d-new/magenta_memory_26765900.nomedia.dump
look() { ANSIBLE_NOCOLOR=1 ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_DEPRECATION_WARNINGS=False "${ANSIBLE_PLAYBOOK:-ansible-playbook}" -i localhost, -e ansible_python_interpreter="${ANSIBLE_PYTHON:-python3}" $RR/look.yml 2>&1 | grep -v -E '^$|^PLAY \[|\*\*\*$' | cut -c1-900; }
echo "== a restore that finished"
new_db; migrate $RR_NEW >/dev/null; restore $D | tail -1; look | tail -2
echo "== a restore killed outright"
new_db; migrate $RR_NEW >/dev/null; rm -f $RR/paused
RR_PAUSE_ON="COPY media" RR_PAUSE=6 setsid python3 -I "$RESTORE_MEMORY" --dump $D >/dev/null 2>&1 &
PY=$!
for i in $(seq 100); do [ -e $RR/paused ] && break; sleep 0.2; done
kill -KILL $PY; wait $PY 2>/dev/null; sleep 8
look | tail -3
q -c "select 'after the deploy stopped: ' || count(*) || ' messages still in the database, mark ' || (to_regclass('public.restore_memory_unfinished') is not null) from conversations_message"
