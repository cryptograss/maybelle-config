#!/bin/bash
# The whole rehearsal, on a Postgres of its own that is made first and removed after. About seven minutes.
#   RR_NEW=<magenta checkout> RR_OLD=<an older one> [ANSIBLE_PLAYBOOK=... ANSIBLE_PYTHON=...] run-all.sh
here=$(dirname "$0")
source "$here/rig.sh" || exit 1
setup || exit 1
trap teardown EXIT
bash "$here/whole.sh"
bash "$here/guard.sh"
bash "$here/cuts.sh" 2>&1 | grep -v -E ' (Killed|Hangup) '
if command -v "${ANSIBLE_PLAYBOOK:-ansible-playbook}" >/dev/null; then bash "$here/look.sh" 2>&1 | grep -v ' Killed '; else echo "== no ansible-playbook: chapter 1's own two tasks not run"; fi
