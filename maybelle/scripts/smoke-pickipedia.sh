#!/bin/bash
# After a wiki deploy: PickiPedia's smoke test against the live wiki, its tally a line in the deploy log.
#
#   smoke-pickipedia.sh <build dir> <deploy log> [<state dir>]
#
# deploy-pickipedia-to-vps.sh calls this once a deploy has gone out (Justin, #ramp, 11 Dec 2026: "all three of those
# are a go", on re's pick for row 96 of the to-do party). smoke.py is the build's own copy
# (extensions/PickiPediaContent/tests/smoke.py), so the checks are the ones for the code just deployed. It only reads:
# GET requests, no sign-in, about 18 seconds and 340 checks on 11 Dec.
#
# The wiki is rebuilt and deployed every few minutes, mostly with nothing new in it, so the smoke runs when the
# deploy carries a commit it hasn't passed yet, or when its last pass is an hour old (SMOKE_EVERY_MINUTES): pages
# people edit change what the wiki shows without any commit, and an hour is how long that can go unread. Only a pass
# earns the hour's rest: after a run that failed or couldn't run, the next deploy, minutes later, tries again, so one
# passing hiccup isn't an hour's red (28 Dec 2026) and a fix shows as soon as it's out.
#
# One line in the log for each run, which cron-health's "pickipedia smoke" stage reads, and which says so in #ops
# (report-alarm.sh) when it turns red or green again:
#
#   <UTC time> SMOKE OK <commit> 342 checks: all passed.
#   <UTC time> SMOKE FAILED <commit> 342 checks: 3 FAILED      then each failing page's own line
#   <UTC time> SMOKE COULD-NOT-RUN <commit> <why>
#
# Never fails the deploy: whatever happens here, it exits 0.

BUILD_DIR="$1"
LOG="$2"
STATE_DIR="${3:-/var/lib/pickipedia-smoke}"
EVERY_MINUTES="${SMOKE_EVERY_MINUTES:-60}"
SMOKE="$BUILD_DIR/extensions/PickiPediaContent/tests/smoke.py"
WIKI="${SMOKE_WIKI:-https://pickipedia.xyz}"

if [ -z "$BUILD_DIR" ] || [ -z "$LOG" ]; then
    echo "usage: smoke-pickipedia.sh <build dir> <deploy log> [<state dir>]" >&2
    exit 0
fi
mkdir -p "$STATE_DIR" || exit 0

say() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) SMOKE $*" >> "$LOG"; }

# The commit the deploy carried, as build-info.php has it.
COMMIT=$(grep -o "'commit' => '[0-9a-f]*'" "$BUILD_DIR/build-info.php" 2>/dev/null | grep -o "[0-9a-f]\{7,\}" | head -1)
COMMIT="${COMMIT:-unknown}"

# One at a time: a deploy every two minutes must not start a second run beside a slow one.
exec 9> "$STATE_DIR/lock"
flock -n 9 || exit 0

NOW=$(date +%s)
read -r LAST_COMMIT LAST_AT < "$STATE_DIR/last" 2>/dev/null
if [ "$LAST_COMMIT" = "$COMMIT" ] && [ $(( NOW - ${LAST_AT:-0} )) -lt $(( EVERY_MINUTES * 60 )) ]; then
    exit 0
fi

if [ ! -f "$SMOKE" ]; then
    say "COULD-NOT-RUN $COMMIT no smoke.py in this build, at $SMOKE"
    exit 0
fi

OUT=$(timeout 240 python3 -I "$SMOKE" --wiki "$WIKI" 2>&1)
CODE=$?
TALLY=$(printf '%s\n' "$OUT" | grep -E '^[0-9]+ checks: ' | tail -1)

if [ "$CODE" = 0 ] && [ -n "$TALLY" ]; then
    say "OK $COMMIT $TALLY"
    echo "$COMMIT $NOW" > "$STATE_DIR/last"
elif [ "$CODE" = 1 ] && [ -n "$TALLY" ]; then
    say "FAILED $COMMIT $TALLY"
    printf '%s\n' "$OUT" | grep 'FAILED' | grep -v -E '^[0-9]+ checks: ' | head -20 | sed 's/^/    /' >> "$LOG"
elif [ "$CODE" = 124 ]; then
    say "COULD-NOT-RUN $COMMIT stopped after 240 seconds"
else
    say "COULD-NOT-RUN $COMMIT exit $CODE: $(printf '%s\n' "$OUT" | tail -1 | cut -c1-200)"
fi
exit 0
