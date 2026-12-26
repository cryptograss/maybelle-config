#!/usr/bin/env python3
"""Which of maybelle's Jenkins jobs keep failing, or have stopped running: a status file for each, for report-alarm.sh.

    check-jenkins-jobs.py <status dir>

cron-health runs it (its "jenkins jobs" stage). Each job gets a file named "job <name>" holding 0, or 1 and why.
Until 26 Dec 2026 a job could fail for ever without a word: magenta-memory-uptime did, for 36 days.

Exit 0 when Jenkins could be asked, whatever it said: each job is its own alarm. 1 when it couldn't.
"""

import json
import os
import sys
import time
import urllib.request

URL = os.environ.get('JENKINS_ASK_URL', 'http://localhost:8080')
TREE = 'jobs[name,lastCompletedBuild[result,timestamp,duration],lastSuccessfulBuild[timestamp]]'
FAILING_HOURS = 1    # a failure with a success this recent is a bad build, not a broken job
# Jobs on a timer, and the longest one may go without finishing a run. A new timer job belongs here.
RUNS_WITHIN_HOURS = {
    'arthel-fetch-chain-data': 2,
    'arthel-fetch-pinata-data': 1,
    'arthel-production-build': 1,
    'magenta-memory-uptime': 2,
    'pickipedia-build': 1,
    'pickipedia-import-bluerailroad': 1,
    'pickipedia-uptime': 1,
}
SAY_THEIR_OWN = {'magenta-memory-uptime', 'pickipedia-uptime'}   # a failure is their own alarm; stopping is ours
# cron-health is this one (magenta notices its silence); the ramp shows a branch's tests; the deploy tells #ops itself.
NOT_OURS = {'cron-health', 'branch-tests', 'deploy-hunter'}


def ago(hours):
    return f'{hours:.0f} hours' if hours < 72 else f'{hours / 24:.0f} days'


def verdicts(jobs, now):
    """{job: why it's red, or ''}."""
    out, found = {}, {j['name']: j for j in jobs}
    for name in sorted((set(found) | set(RUNS_WITHIN_HOURS)) - NOT_OURS):
        job, why = found.get(name), ''
        if job is None:
            out[name] = "isn't in Jenkins any more"
            continue
        last, good = job.get('lastCompletedBuild'), job.get('lastSuccessfulBuild')
        limit = RUNS_WITHIN_HOURS.get(name)
        if last:
            since = (now - (last['timestamp'] + (last.get('duration') or 0)) / 1000) / 3600
            since_good = (now - good['timestamp'] / 1000) / 3600 if good else None
            if limit and since > limit:
                why = f"hasn't finished a run for {ago(since)}"
            elif (last.get('result') == 'FAILURE' and name not in SAY_THEIR_OWN
                  and (since_good is None or since_good > FAILING_HOURS)):
                why = f'failing, with no good run for {ago(since_good)}' if good else 'failing, and has never had a good run'
        out[name] = why
    return out


def main(status_dir):
    try:
        with urllib.request.urlopen(f'{URL}/api/json?tree={TREE}', timeout=30) as r:
            jobs = json.load(r)['jobs']
    except Exception as e:  # noqa: BLE001 -- whatever stopped it, the stage is red with it
        print(f"FAIL: couldn't ask Jenkins about its jobs: {e}")
        return 1
    os.makedirs(status_dir, exist_ok=True)
    for name, why in verdicts(jobs, time.time()).items():
        print(f"{'✗' if why else '✓'} {name}{': ' + why if why else ''}")
        with open(os.path.join(status_dir, f'job {name}'), 'w') as f:
            f.write(f'1 {why}\n' if why else '0\n')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
