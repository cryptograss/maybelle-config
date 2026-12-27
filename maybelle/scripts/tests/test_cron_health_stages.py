"""cron-health's "offsite backup" and "vault password sweep" stages, and the sweep itself. The stages' shell is taken
out of cron-health.groovy, and the sweep out of maybelle.yml, as written there, and run on logs of our own: what
turns each red is what posts to #ops."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
import yaml

MAYBELLE = Path(__file__).resolve().parent.parent.parent
GROOVY = (MAYBELLE / 'jobs/cron-health.groovy').read_text()
PLAYBOOK = yaml.safe_load((MAYBELLE / 'ansible/maybelle.yml').read_text())
PLAY = f'maybelle-test-{os.getpid()}'


def iso(hours_ago=0.0):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - hours_ago * 3600))


def stage(name, real_log, tmp_path, whole=False):
    """Run one stage's shell as Jenkins would (sh, a workspace), reading tmp_path/log; its exit code and last line
    (or, whole, every line)."""
    start = GROOVY.index('sh """', GROOVY.index(f"stage('{name}')")) + 6
    shell = GROOVY[start:GROOVY.index('"""', start)].replace('\\\\$', '$').replace(real_log, str(tmp_path / 'log'))
    done = subprocess.run(['sh', '-c', shell], env={**os.environ, 'WORKSPACE': str(tmp_path)}, capture_output=True, text=True)
    assert (tmp_path / '.alarm' / name).read_text().split()[0] == str(done.returncode)    # what report-alarm.sh reads
    out = done.stdout.strip().splitlines()
    return done.returncode, out if whole else out[-1]


# --- offsite backup ---

def offsite(tmp_path, *lines, whole=False):
    (tmp_path / 'log').write_text(''.join(line + '\n' for line in lines))
    return stage('offsite backup', '/var/log/offsite-backup.log', tmp_path, whole)


def test_offsite_green_on_a_fresh_ok(tmp_path):
    assert offsite(tmp_path, f'{iso(30)} RESULT FAILED old', f'{iso(2)} start', f'{iso(2)} RESULT OK 6 parts sent') == (0, 'OK')


def test_offsite_red_when_degraded_or_failed_and_says_why(tmp_path):
    code, _ = offsite(tmp_path, f'{iso(2)} problem: GlitchTip: pg_dump failed', f'{iso(2)} RESULT DEGRADED sent, but')
    assert code == 1
    code, last = offsite(tmp_path, f'{iso(2)} RESULT FAILED no restic password')
    assert code == 1 and 'FAILED' in last


def test_offsite_red_with_no_run_in_26_hours(tmp_path):
    code, last = offsite(tmp_path, f'{iso(27)} RESULT OK 6 parts sent')
    assert code == 1 and 'no run for 27 hours' in last


def test_offsite_pending_is_green_for_a_day_only(tmp_path):
    assert offsite(tmp_path, f'{iso(3)} RESULT PENDING installed')[0] == 0
    assert offsite(tmp_path, f'{iso(27)} RESULT PENDING installed')[0] == 1


def test_offsite_says_its_last_restore_test(tmp_path):
    def said(*lines):
        return [line for line in offsite(tmp_path, *lines, whole=True)[1] if line.startswith('Last restore test: ')]
    assert said(f'{iso(2)} RESULT OK 7 parts sent') == ['Last restore test: none yet']
    line = f'{iso(50)} restore test OK: magenta_memory_1.dump, out of the repository and read to the end'
    assert said(line, f'{iso(2)} RESULT OK 7 parts sent') == [f'Last restore test: {line}']


def test_offsite_red_when_it_has_never_run(tmp_path):
    code, last = offsite(tmp_path)
    assert code == 1 and 'never run' in last


# --- vault password sweep: the stage ---

def swept(tmp_path, *lines):
    (tmp_path / 'log').write_text(''.join(line + '\n' for line in lines))
    return stage('vault password sweep', '/var/log/vault-password-sweep.log', tmp_path)


def test_sweep_stage_green_when_absent(tmp_path):
    assert swept(tmp_path, f'{iso(0.05)} absent') == (0, 'OK')


def test_sweep_stage_red_for_a_day_after_a_removal(tmp_path):
    code, last = swept(tmp_path, f'{iso(5)} REMOVED: present 40 min, no deploy running', f'{iso(0.05)} absent')
    assert code == 1 and 'REMOVED' in last
    assert swept(tmp_path, f'{iso(25)} REMOVED: present 40 min, no deploy running', f'{iso(0.05)} absent')[0] == 0


def test_sweep_stage_red_when_the_sweep_stops_or_never_ran(tmp_path):
    assert swept(tmp_path, f'{iso(1)} absent')[0] == 1
    code, last = swept(tmp_path)
    assert code == 1 and 'never run' in last


# --- vault password sweep: the script ---

@pytest.fixture
def sweep(tmp_path):
    tasks = [task for play in PLAYBOOK for task in play.get('tasks', [])]
    script = next(task for task in tasks if task.get('name') == 'Vault password sweep script')['copy']['content']
    password, scrubber, log = tmp_path / 'vault-password', tmp_path / 'scrubber-secrets.json', tmp_path / 'log'
    # A playbook name of this test's own: pgrep -f reads every command line on the machine, and a shell that
    # merely mentions ansible-playbook and maybelle.yml would otherwise count as a deploy (it did, once, here).
    assert "'ansible-playbook.*maybelle\\.yml'" in script
    (tmp_path / 'sweep.sh').write_text(script.replace('/mnt/persist/.vault-password', str(password))
                                       .replace('/tmp/scrubber-secrets.json', str(scrubber))
                                       .replace('/var/log/vault-password-sweep.log', str(log))
                                       .replace('maybelle\\.yml', f'{PLAY}\\.yml'))

    def run(minutes_old=None, scrubber_only=False):
        if minutes_old is not None:
            target = scrubber if scrubber_only else password
            target.write_text('x')
            then = time.time() - minutes_old * 60
            os.utime(target, (then, then))
        subprocess.run(['bash', str(tmp_path / 'sweep.sh')])
        return (password.exists() or scrubber.exists()), log.read_text().splitlines()[-1]

    return run, log


def test_sweep_logs_absent(sweep):
    run, _ = sweep
    assert run() == (False, run()[1]) and run()[1].endswith(' absent')


def test_sweep_leaves_a_password_just_copied(sweep):
    run, _ = sweep
    there, said = run(minutes_old=5)
    assert there and 'left: copied for a deploy under 30 min ago' in said


def test_sweep_removes_one_with_no_deploy_running(sweep):
    run, _ = sweep
    there, said = run(minutes_old=40)
    assert not there and 'REMOVED: present 40 min, no deploy running' in said


def test_sweep_also_removes_stranded_scrubber_secrets(sweep):
    run, _ = sweep
    there, said = run(minutes_old=40, scrubber_only=True)
    assert not there and 'REMOVED: present 40 min, no deploy running' in said


@pytest.mark.skipif(shutil.which('pgrep') is None, reason='no pgrep here')
def test_sweep_waits_for_a_running_deploy_but_not_past_three_hours(sweep):
    run, _ = sweep
    deploy = subprocess.Popen(['bash', '-c', f"exec -a 'ansible-playbook -i localhost, {PLAY}.yml' sleep 30"])
    try:
        time.sleep(0.3)
        there, said = run(minutes_old=40)
        assert there and 'left: a deploy is running' in said
        there, said = run(minutes_old=200)
        assert not there and 'REMOVED: present 200 min, over 3 hours, deploy or not' in said
    finally:
        deploy.kill()


# --- githouse: the stage ---

def githouse_stage(tmp_path, branches_age_min=0, ssh_says='git@10.0.0.2: Permission denied (publickey).'):
    branches = tmp_path / 'branches.json'
    if branches_age_min is not None:
        branches.write_text('{}')
        then = time.time() - branches_age_min * 60
        os.utime(branches, (then, then))
    fake_bin = tmp_path / 'bin'
    fake_bin.mkdir(exist_ok=True)
    fake_ssh = fake_bin / 'ssh'
    fake_ssh.write_text(f'#!/bin/sh\nprintf "%s\\n" {ssh_says!r} >&2\nexit 255\n')
    fake_ssh.chmod(0o755)
    start = GROOVY.index('sh """', GROOVY.index("stage('githouse')")) + 6
    shell = (GROOVY[start:GROOVY.index('"""', start)]
             .replace('\\\\$', '$')
             .replace('/srv/git/branches.json', str(branches))
             .replace('/srv/git/githouse.log', str(tmp_path / 'githouse.log')))
    env = {**os.environ, 'WORKSPACE': str(tmp_path), 'PATH': f"{fake_bin}:{os.environ.get('PATH', '')}"}
    done = subprocess.run(['sh', '-c', shell], env=env, capture_output=True, text=True)
    assert (tmp_path / '.alarm' / 'githouse').read_text().strip() == str(done.returncode)
    return done.returncode, done.stdout.strip().splitlines()[-1]


def test_githouse_green_when_loop_fresh_and_sshd_reaches_auth(tmp_path):
    assert githouse_stage(tmp_path) == (0, 'OK')


def test_githouse_red_when_branches_json_stale_or_missing(tmp_path):
    assert githouse_stage(tmp_path, branches_age_min=None)[0] == 1
    code, last = githouse_stage(tmp_path, branches_age_min=8)
    assert code == 1 and 'stale' in last


def test_githouse_red_when_sshd_resets_during_kex(tmp_path):
    code, last = githouse_stage(tmp_path, ssh_says='Connection reset by 10.0.0.2 port 2222')
    assert code == 1 and 'Connection reset' in last


# --- hunter disk: the stage ---

def hunter_disk(tmp_path, *lines):
    (tmp_path / 'log').write_text(''.join(line + '\n' for line in lines))
    return stage('hunter disk', '/var/log/hunter-disk.log', tmp_path)


@pytest.mark.parametrize('avail', ['15G', '20G', '92G', '1.2T'])
def test_hunter_disk_green_with_room_for_a_rebuild(tmp_path, avail):
    assert hunter_disk(tmp_path, f'{iso(0.05)} OK pct=87 used=125G avail={avail} size=150G') == (0, 'OK')


@pytest.mark.parametrize('avail, code', [('14G', 1), ('9.5G', 1), ('5.0G', 1), ('4.9G', 3), ('512M', 3), ('0', 3), ('0B', 3)])
def test_hunter_disk_red_under_15g_free_and_cannot_wait_under_5(tmp_path, avail, code):
    got, last = hunter_disk(tmp_path, f'{iso(0.05)} OK pct=91 used=131G avail={avail} size=150G')
    assert got == code
    assert (tmp_path / '.alarm' / 'hunter disk').read_text() == f'{code} {avail} free on hunter\n'


def test_hunter_disk_red_on_a_line_it_cannot_read(tmp_path):
    for line in ('OK pct=91 used=131G', 'OK pct=91 avail=lots', 'OK pct=91 avail= size=150G'):
        code, last = hunter_disk(tmp_path, f'{iso(0.05)} {line}')
        assert code == 1 and 'malformed' in last


def test_hunter_disk_red_when_unreachable_stale_or_empty(tmp_path):
    code, last = hunter_disk(tmp_path, f'{iso(0.05)} UNREACHABLE ssh: connect to host hunter port 22: Operation timed out')
    assert code == 1 and 'unreachable' in last
    assert hunter_disk(tmp_path, f'{iso(0.5)} OK pct=70 used=100G avail=50G size=150G')[0] == 1
    code, last = hunter_disk(tmp_path)
    assert code == 1 and 'never run' in last


def test_sweep_trims_its_log_in_place(sweep):
    run, log = sweep
    log.write_text(''.join(f'line {n}\n' for n in range(3500)))
    inode = log.stat().st_ino
    run()
    lines = log.read_text().splitlines()
    assert lines[0] == 'line 1500' and lines[-1].endswith(' absent') and log.stat().st_ino == inode


# --- the two deploys: the stages ---

DEPLOYS = [('arthel rsync (NFS deploy)', '/var/log/nfs-deploy.log', 'Deploy'),
           ('pickipedia rsync (VPS deploy)', '/var/log/pickipedia-deploy.log', 'PickiPedia deploy')]


@pytest.mark.parametrize('name, real_log, says', DEPLOYS)
def test_deploys_red_when_stale_and_cannot_wait_after_two_failures(tmp_path, name, real_log, says):
    def at(minutes_ago):  # as `date` writes it there
        return time.strftime('%a %b %d %I:%M:%S %p UTC %Y', time.gmtime(time.time() - minutes_ago * 60))

    def run(*lines):
        (tmp_path / 'log').write_text(''.join(f'{at(m)}: {says} {how}\n' for m, how in lines))
        code, _ = stage(name, real_log, tmp_path)
        return code, (tmp_path / '.alarm' / name).read_text().split(' ', 1)[1].strip()
    assert run((3, 'successful')) == (0, '')
    assert run((5, 'successful'), (1, 'FAILED')) == (0, '')
    assert run((9, 'FAILED'), (7, 'FAILED'), (5, 'successful'), (1, 'FAILED')) == (0, '')
    assert run((5, 'successful'), (3, 'FAILED'), (1, 'FAILED')) == (3, '2 deploys in a row have failed')
    code, why = run((12, 'successful'))
    assert code == 1 and why.startswith('no deploy for 1')


# --- recovery opens: the stage, and the script on maybelle that asks hunter ---

GOOD = 'openrouter=ok subscription=ok tmux=ok keys=3 issue=off log=off'
BAD = GOOD.replace('subscription=ok', 'subscription=failed(exit-1)')


def recovery(tmp_path, *lines):
    (tmp_path / 'log').write_text(''.join(line + '\n' for line in lines))
    code, last = stage('recovery opens', '/var/log/recovery-check.log', tmp_path)
    return code, last, (tmp_path / '.alarm' / 'recovery opens').read_text().split(' ', 1)[1].strip()


def test_recovery_green_on_a_good_answer_a_day_old(tmp_path):
    assert recovery(tmp_path, f'{iso(30)} RED {BAD}', f'{iso(24)} OK {GOOD}') == (0, 'OK', '')


def test_recovery_red_says_which_route_or_that_nobody_looked(tmp_path):
    code, _, why = recovery(tmp_path, f'{iso(1)} RED {BAD}')
    assert code == 1 and why == BAD
    assert recovery(tmp_path, f'{iso(1)} UNREACHABLE no ssh from maybelle to hunter')[::2] == (1, 'no ssh from maybelle to hunter')
    assert recovery(tmp_path, f'{iso(27)} OK {GOOD}')[::2] == (1, 'not tried for 27 hours')
    assert recovery(tmp_path)[::2] == (1, 'check-recovery.sh has never run')


@pytest.fixture
def ask_hunter(tmp_path):
    [task] = [t for play in PLAYBOOK for t in play['tasks'] if t.get('name') == 'Recovery check script']
    log, script, ssh = tmp_path / 'log', tmp_path / 'check.sh', tmp_path / 'bin/ssh'
    script.write_text(task['copy']['content'].replace('/var/log/recovery-check.log', str(log)))
    ssh.parent.mkdir()

    def run(says, code):
        ssh.write_text(f'#!/bin/bash\ntouch {tmp_path}/asked\necho "{says}"\nexit {code}\n')
        ssh.chmod(0o755)
        (tmp_path / 'asked').unlink(missing_ok=True)
        subprocess.run(['bash', str(script)], check=True, env={**os.environ, 'PATH': f'{ssh.parent}:{os.environ["PATH"]}'})
        return (tmp_path / 'asked').exists(), log.read_text().splitlines()[-1].split(' ', 1)[1]
    return log, run


def test_check_recovery_writes_down_what_hunter_says(ask_hunter):
    log, run = ask_hunter
    log.write_text('')
    assert run(BAD, 1) == (True, f'RED {BAD}')
    assert run('', 127)[1].startswith('MISSING')
    assert run('', 255)[1].startswith('UNREACHABLE')
    assert run('error: token sk-or-abc', 1)[1] == 'UNKNOWN recovery-check ended 1 and said nothing'  # its words stay there
    assert run(GOOD, 0) == (True, f'OK {GOOD}')


def test_check_recovery_asks_once_a_day_but_again_each_hour_while_red(ask_hunter):
    log, run = ask_hunter
    log.write_text(f'{iso(22)} OK {GOOD}\n')
    assert run(GOOD, 0)[0] is False
    log.write_text(f'{iso(23.1)} OK {GOOD}\n')
    assert run(GOOD, 0)[0] is True
    log.write_text(f'{iso(0.9)} RED {BAD}\n')
    assert run(GOOD, 0) == (True, f'OK {GOOD}')
