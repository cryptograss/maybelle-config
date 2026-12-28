#!/bin/bash
# Tell magenta when one of a Jenkins job's checks turns red, or green again. What #ops
# hears of it, and who is woken, is magenta's to say (memory-lane's services/alarms.py).
#
#   report-alarm.sh <job> <status dir>
#
# Each stage of the job leaves a file in <status dir>, named for the stage, holding
# its shell's exit code (cron-health.groovy's `trap ... EXIT`) and, if it has one, why
# in a few words after it ("1 14G free on hunter"). 0 is green, 3 is red and can't wait,
# anything else is red. This compares each with what was last said for that stage and
# posts to memory-lane's /api/alarms/ only on a change: red when a check starts failing,
# red again when it comes to be one that can't wait, green when it recovers. Never once
# per run: cron-health runs every five minutes. A stage nothing has been said of yet
# counts as green, so a check that's already red is said once, the first time.
#
# After them, cron-health's round ends with a beat: "I'm here". It is the check on every
# other, so magenta takes half an hour without one as an alarm (Jenkins down, or stuck).
#
# What was said is kept in $JENKINS_HOME/alarm-state/<job>/, and changes only
# when memory-lane took the post (201): an alarm it couldn't take is tried
# again next run. Without the key (vault: memory_lane_alarm_key, as
# MOOD_ALARM_KEY in Jenkins' environment) it says so and does nothing.
# Never fails the build.

JOB="$1"
STATUS_DIR="$2"
STATE_DIR="${JENKINS_HOME:-/var/jenkins_home}/alarm-state/$JOB"
URL="${MEMORY_LANE_URL:-https://memory-lane.maybelle.pickipedia.xyz}/api/alarms/"

if [ -z "$JOB" ] || [ ! -d "$STATUS_DIR" ]; then
    echo "report-alarm: no job, or no status dir at $STATUS_DIR"
    exit 0
fi
if [ -z "${MOOD_ALARM_KEY:-}" ]; then
    echo "⚠ No MOOD_ALARM_KEY; not telling magenta"
    exit 0
fi
mkdir -p "$STATE_DIR"

for f in "$STATUS_DIR"/*; do
    [ -f "$f" ] || continue
    stage=$(basename "$f")
    code= why=
    read -r code why < "$f"
    case "$code" in 0) now=green ;; 3) now=urgent ;; *) now=red ;; esac
    was=$(cat "$STATE_DIR/$stage" 2>/dev/null || echo green)
    [ "$now" = "$was" ] && continue
    # Urgent till it's green: a disk that hovers about the line isn't news each time.
    [ "$was" = urgent ] && [ "$now" = red ] && continue
    body=$(python3 -c '
import json, sys
job, stage, now, url, why = sys.argv[1:]
print(json.dumps({"job": job, "stage": stage, "state": "red" if now == "urgent" else now, "url": url, "note": why,
                  "urgent": now == "urgent"}))' "$JOB" "$stage" "$now" "${BUILD_URL:-}" "$why")
    # The key goes in as a header file, never on curl's command line, where ps would show it.
    code=$(curl -s -o /dev/null -w "%{http_code}" -m 10 -X POST \
        -H "Content-Type: application/json" \
        -H @<(printf 'Authorization: Bearer %s\n' "$MOOD_ALARM_KEY") \
        --data "$body" "$URL" 2>/dev/null)
    if [ "$code" = "201" ]; then
        echo "$now" > "$STATE_DIR/$stage"
        echo "✓ Told magenta: $JOB · $stage is $now"
    else
        echo "⚠ Could not tell magenta ($JOB · $stage $now: HTTP $code); trying again next run"
    fi
done
if [ "$JOB" = cron-health ]; then
    curl -s -o /dev/null -m 10 -X POST -H "Content-Type: application/json" \
        -H @<(printf 'Authorization: Bearer %s\n' "$MOOD_ALARM_KEY") \
        --data "{\"job\": \"$JOB\", \"state\": \"beat\"}" "$URL" 2>/dev/null
fi
exit 0
