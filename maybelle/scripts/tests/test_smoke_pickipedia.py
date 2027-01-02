"""The wiki's smoke test after a deploy: smoke-pickipedia.sh writes a SMOKE line in the deploy log, and cron-health's
"pickipedia smoke" stage reads it. Run on a build directory of our own, with a stand-in smoke.py that prints what the
real one prints (a tally line, and a line for each failing page), and the stage's shell taken out of cron-health.groovy
as written there (Justin, #ramp, 11 Dec 2026: row 96 of the to-do party)."""

import os
import subprocess
import time
from pathlib import Path

import yaml

MAYBELLE = Path(__file__).resolve().parent.parent.parent
SCRIPT = MAYBELLE / 'scripts/smoke-pickipedia.sh'
GROOVY = (MAYBELLE / 'jobs/cron-health.groovy').read_text()
PLAYBOOK = yaml.safe_load((MAYBELLE / 'ansible/maybelle.yml').read_text())

PASSING = "print('  ✓ Song:August: a cut, 12 checks')\nprint()\nprint('342 checks: all passed.')\n"
FAILING = ("import sys\nprint('  ✓ Song:August: a cut, 12 checks')\n"
           "print('  ✗ Song:Victory: a cut, 9 checks, 2 FAILED')\nprint()\nprint('342 checks: 2 FAILED')\nsys.exit(1)\n")
CRASHING = "raise SystemExit('urllib.error.URLError: <urlopen error [Errno -3] Temporary failure in name resolution>')\n"


def build(tmp_path, smoke=PASSING, commit='abc1234'):
    """A staged build: build-info.php naming its commit, and the smoke test where the build puts it."""
    root = tmp_path / 'stage'
    tests = root / 'extensions/PickiPediaContent/tests'
    tests.mkdir(parents=True, exist_ok=True)
    (root / 'build-info.php').write_text(f"<?php\n$wgPickipediaBuildInfo = [\n    'commit' => '{commit}',\n];\n")
    if smoke is not None:
        (tests / 'smoke.py').write_text(smoke)
    elif (tests / 'smoke.py').exists():
        (tests / 'smoke.py').unlink()
    return root


def smoke(tmp_path, root, every=None):
    env = {**os.environ}
    if every is not None:
        env['SMOKE_EVERY_MINUTES'] = str(every)
    done = subprocess.run(['bash', str(SCRIPT), str(root), str(tmp_path / 'log'), str(tmp_path / 'state')],
                          env=env, capture_output=True, text=True)
    assert done.returncode == 0  # never fails the deploy
    log = tmp_path / 'log'
    return log.read_text().splitlines() if log.exists() else []


# --- the script ---

def test_a_passing_run_is_one_ok_line_with_the_commit_and_the_tally(tmp_path):
    lines = smoke(tmp_path, build(tmp_path))
    assert len(lines) == 1
    when, word, state, commit, tally = lines[0].split(' ', 4)
    assert (word, state, commit, tally) == ('SMOKE', 'OK', 'abc1234', '342 checks: all passed.')
    assert time.time() - time.mktime(time.strptime(when, '%Y-%m-%dT%H:%M:%SZ')) + time.timezone < 120


def test_a_failing_run_names_its_failing_pages_under_the_tally(tmp_path):
    lines = smoke(tmp_path, build(tmp_path, FAILING))
    assert lines[0].endswith('SMOKE FAILED abc1234 342 checks: 2 FAILED')
    assert lines[1:] == ['      ✗ Song:Victory: a cut, 9 checks, 2 FAILED']


def test_the_same_commit_is_not_smoked_again_within_the_hour_and_a_new_one_is(tmp_path):
    smoke(tmp_path, build(tmp_path))
    assert len(smoke(tmp_path, build(tmp_path))) == 1
    assert len(smoke(tmp_path, build(tmp_path, commit='def5678'))) == 2
    assert len(smoke(tmp_path, build(tmp_path, commit='def5678'), every=0)) == 3  # an hour on, as it were


def test_only_a_pass_earns_the_hour_a_run_that_did_not_pass_is_tried_again_at_the_next_deploy(tmp_path):
    assert ' COULD-NOT-RUN ' in smoke(tmp_path, build(tmp_path, CRASHING))[-1]
    assert ' FAILED ' in smoke(tmp_path, build(tmp_path, FAILING))[-2]
    assert ' OK ' in smoke(tmp_path, build(tmp_path))[-1]
    assert len(smoke(tmp_path, build(tmp_path, FAILING))) == 4  # rests: the same commit passed just now


def test_the_wiki_runs_the_code_on_disk_so_a_deploy_is_never_half_old_files():
    wiki = (MAYBELLE.parent / 'pickipedia-vps/ansible/roles/docker-wiki/templates/Dockerfile.j2').read_text()
    assert "echo 'opcache.validate_timestamps = 1'" in wiki and "echo 'opcache.revalidate_freq = 0'" in wiki


def test_a_build_without_the_smoke_test_says_so(tmp_path):
    lines = smoke(tmp_path, build(tmp_path, None))
    assert ' SMOKE COULD-NOT-RUN abc1234 no smoke.py in this build' in lines[0]


def test_a_smoke_test_that_cannot_reach_the_wiki_says_why(tmp_path):
    lines = smoke(tmp_path, build(tmp_path, CRASHING))
    assert ' SMOKE COULD-NOT-RUN abc1234 exit 1: urllib.error.URLError' in lines[0]


def test_the_deploy_installs_it_and_runs_it_after_a_deploy_that_went_out():
    tasks = PLAYBOOK[0]['tasks'] if 'tasks' in PLAYBOOK[0] else [t for p in PLAYBOOK for t in p.get('tasks', [])]
    install = next(t for t in tasks if t.get('name', '').startswith('The smoke test a wiki deploy runs'))
    assert install['copy']['dest'] == '/usr/local/bin/smoke-pickipedia.sh'
    deploy = next(t for t in tasks if t.get('name') == 'Create PickiPedia production deploy script')['copy']['content']
    assert deploy.index('PickiPedia deploy successful') < deploy.index('/usr/local/bin/smoke-pickipedia.sh "$BUILD_DIR" "$LOG_FILE"')
    assert deploy.index('/usr/local/bin/smoke-pickipedia.sh') < deploy.index('PickiPedia deploy FAILED')  # in the success branch


# --- cron-health's stage: what turns it red is what posts to #ops ---

def stage(tmp_path, *lines, paused=False):
    (tmp_path / 'log').write_text(''.join(line + '\n' for line in lines))
    if paused:
        (tmp_path / 'paused').write_text('holding')
    name = 'pickipedia smoke'
    start = GROOVY.index('sh """', GROOVY.index(f"stage('{name}')")) + 6
    shell = (GROOVY[start:GROOVY.index('"""', start)].replace('\\\\$', '$')
             .replace('/var/log/pickipedia-deploy.log', str(tmp_path / 'log'))
             .replace('/var/jenkins_home/.pickipedia-deploy-paused', str(tmp_path / 'paused')))
    done = subprocess.run(['sh', '-c', shell], env={**os.environ, 'WORKSPACE': str(tmp_path)}, capture_output=True, text=True)
    assert (tmp_path / '.alarm' / name).read_text().strip() == str(done.returncode)  # what report-alarm.sh reads
    return done.returncode, done.stdout.strip().splitlines()


def iso(hours_ago=0.0):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - hours_ago * 3600))


def test_stage_green_on_a_recent_pass_among_deploy_lines(tmp_path):
    code, out = stage(tmp_path, 'Fri Dec 11 17:00:01 UTC 2026: PickiPedia deploy successful',
                      f'{iso(5)} SMOKE FAILED abc1234 342 checks: 1 FAILED', '      ✗ Song:Victory: a cut, 9 checks, 1 FAILED',
                      f'{iso(0.2)} SMOKE OK def5678 342 checks: all passed.')
    assert (code, out[-1]) == (0, 'OK')


def test_stage_red_on_a_failure_and_shows_its_pages(tmp_path):
    code, out = stage(tmp_path, f'{iso(0.2)} SMOKE FAILED abc1234 342 checks: 2 FAILED',
                      '      ✗ Song:Victory: a cut, 9 checks, 2 FAILED', 'Fri Dec 11 17:02:01 UTC 2026: Starting PickiPedia deploy')
    assert code == 1
    assert 'FAIL: the last smoke run was FAILED' in out
    assert out[-1] == '      ✗ Song:Victory: a cut, 9 checks, 2 FAILED'


def test_stage_red_when_it_could_not_run(tmp_path):
    code, out = stage(tmp_path, f'{iso(0.2)} SMOKE COULD-NOT-RUN abc1234 no smoke.py in this build, at /x')
    assert code == 1 and out[-1] == 'FAIL: the last smoke run was COULD-NOT-RUN'


def test_stage_red_after_three_hours_without_a_run_unless_deploys_are_paused(tmp_path):
    code, out = stage(tmp_path, f'{iso(3.5)} SMOKE OK abc1234 342 checks: all passed.')
    assert code == 1 and out[-1] == 'FAIL: no smoke run for 3 hours'
    assert stage(tmp_path, f'{iso(3.5)} SMOKE OK abc1234 342 checks: all passed.', paused=True)[0] == 0


def test_stage_red_when_it_has_never_run(tmp_path):
    code, out = stage(tmp_path, 'Fri Dec 11 17:00:01 UTC 2026: PickiPedia deploy successful')
    assert code == 1 and 'never run' in out[-1]
