"""maybelle's own disks: check-maybelle-disk.sh, taken out of maybelle.yml, and the two cron-health stages that read
its log. df, mountpoint, docker and du are stand-ins on PATH, so a test says how full each disk is."""

import os
import subprocess

import pytest

from test_cron_health_stages import PLAYBOOK, iso, stage

TASKS = [task for play in PLAYBOOK for task in play.get('tasks', [])]


@pytest.fixture
def check(tmp_path):
    script = next(t for t in TASKS if t.get('name') == 'Maybelle disk check script')['copy']['content']
    log, bin_ = tmp_path / 'log', tmp_path / 'bin'
    (tmp_path / 'check.sh').write_text(script.replace('/var/log/maybelle-disk.log', str(log))
                                       .replace('/run/check-maybelle-disk.lock', str(tmp_path / 'lock')))
    bin_.mkdir()
    for name, body in {
        'df': 'case "$2" in /) p=$ROOT;; *) p=$VOLUME;; esac; echo "Filesystem Size Used Avail Capacity Mounted on"; '
              'echo "/dev/x 150G 1G 2G $p% $2"',
        'mountpoint': '[ "$2" = / ] || [ -n "$VOLUME" ]',
        'docker': 'echo "Images 40 9 60GB 50GB (83%)"',
        'du': 'printf "9G\\t/var/log\\n70G\\t/var/lib/docker\\n"',
    }.items():
        (bin_ / name).write_text(f'#!/bin/sh\n{body}\n')
        (bin_ / name).chmod(0o755)

    def run(root, volume=50, **env):
        before = log.read_text() if log.exists() else ''
        subprocess.run(['bash', str(tmp_path / 'check.sh')], check=False, env={
            **os.environ, 'PATH': f'{bin_}:{os.environ["PATH"]}', 'ROOT': str(root), 'VOLUME': str(volume), **env})
        return log.read_text()[len(before):].splitlines()

    return run


def state(lines, disk):
    return next(line.split()[1] for line in lines if f' disk={disk} ' in line)


def test_each_disk_gets_its_own_line(check):
    lines = check(50, 95)
    assert (state(lines, '/'), state(lines, '/mnt/persist')) == ('OK', 'RED')
    assert 'pct=95 used=1G avail=2G size=150G' in lines[1]


def test_red_at_90_and_ok_again_only_under_88(check):
    assert [state(check(pct), '/') for pct in (89, 90, 89, 88, 87, 89, 90)] == ['OK', 'RED', 'RED', 'RED', 'OK', 'OK', 'RED']


def test_one_disk_red_does_not_hold_the_other(check):
    check(95, 50)
    assert state(check(95, 89), '/mnt/persist') == 'OK'


def test_an_unmounted_volume_is_said_not_read_as_the_root_disk(check):
    lines = check(50, '')
    assert state(lines, '/mnt/persist') == 'UNREADABLE' and state(lines, '/') == 'OK'


def test_from_85_it_says_what_is_using_the_disk_once_an_hour(check):
    assert not any(' WHAT ' in line for line in check(84))
    said = [line for line in check(85) if ' WHAT ' in line]
    assert '60GB' in said[0] and '/var/lib/docker' in said[1] and '/var/log' in said[2]
    assert not any(' WHAT ' in line for line in check(86))


def test_the_deploy_takes_a_reading_only(check):
    assert not any(' WHAT ' in line for line in check(95, READING_ONLY='1'))


# --- the stages ---

def disk_stage(name, tmp_path, *lines):
    (tmp_path / 'log').write_text(''.join(line + '\n' for line in lines))
    return stage(name, '/var/log/maybelle-disk.log', tmp_path)


def test_stages_read_their_own_disk(tmp_path):
    lines = (f'{iso()} RED disk=/ pct=91 used=131G avail=14G size=150G', f'{iso()} OK disk=/mnt/persist pct=60 used=1G avail=2G size=79G')
    code, last = disk_stage('maybelle disk', tmp_path, *lines)
    assert code == 1 and 'pct=91' in last
    assert disk_stage('maybelle volume', tmp_path, *lines) == (0, 'OK')


@pytest.mark.parametrize('pct, code', [(91, 1), (95, 1), (96, 3), (100, 3)])
def test_nearly_full_cannot_wait_and_each_says_how_full(pct, code, tmp_path):
    for name, disk in (('maybelle disk', '/'), ('maybelle volume', '/mnt/persist')):
        assert disk_stage(name, tmp_path, f'{iso()} RED disk={disk} pct={pct} used=1G avail=2G size=9G')[0] == code
        assert (tmp_path / '.alarm' / name).read_text() == f'{code} {pct}% full, 2G free\n'


@pytest.mark.parametrize('name', ['maybelle disk', 'maybelle volume'])
def test_stages_red_when_the_check_stops_never_ran_or_cannot_read(name, tmp_path):
    disk = {'maybelle disk': '/', 'maybelle volume': '/mnt/persist'}[name]
    code, last = disk_stage(name, tmp_path, f'{iso(1)} OK disk={disk} pct=50 used=1G avail=2G size=9G')
    assert code == 1 and "hasn't run" in last
    code, last = disk_stage(name, tmp_path)
    assert code == 1 and 'never run' in last
    assert disk_stage(name, tmp_path, f'{iso()} UNREADABLE disk={disk} not mounted, or df gave nothing')[0] == 1


# --- the deploy ---

def test_old_images_go_before_the_first_build_and_after_the_last_container():
    names = [t.get('name') for t in TASKS]
    builds = [i for i, t in enumerate(TASKS) if 'docker_image' in t or 'community.docker.docker_compose_v2' in t]
    containers = [i for i, t in enumerate(TASKS) if 'docker_container' in t]
    assert names.index('Remove images earlier deploys left behind') < min(builds)
    assert names.index('Remove the images this deploy replaced') > max(builds + containers)
