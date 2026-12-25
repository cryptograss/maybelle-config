"""offsite-backup.sh sends what a cold start needs to a restic repository off maybelle, and ends every run with one
RESULT line that cron-health reads. Run here against stand-ins for restic, ssh, rsync and docker that write down
what they were asked, over a /mnt/persist of our own."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / 'offsite-backup.sh'

STAND_IN = '''#!/bin/bash
echo "$(basename "$0") $*" >> "$FAKE/calls"
case "$(basename "$0") $*" in
    restic*" cat config")  [ -e "$FAKE/repo" ]; exit ;;
    restic*" init")        touch "$FAKE/repo"; exit 0 ;;
    restic*" backup "*)    exit "${FAKE_BACKUP_RC:-0}" ;;
    restic*" forget "*)    exit "${FAKE_FORGET_RC:-0}" ;;
    restic*" check "*)     exit "${FAKE_CHECK_RC:-0}" ;;
    restic*" dump "*.sql.gz)
        if [ -n "${FAKE_CUT:-}" ]; then echo "a whole wiki" | gzip -c | head -c 12; else echo "a whole wiki" | gzip -c; fi
        exit "${FAKE_DUMP_RC:-0}" ;;
    restic*" dump "*)      echo PGDMP; exit "${FAKE_DUMP_RC:-0}" ;;
    ssh*)                  exit "${FAKE_SSH_RC:-0}" ;;
    rsync*)                exit "${FAKE_RSYNC_RC:-0}" ;;
    docker*pg_restore*)    cat > /dev/null; exit "${FAKE_PG_RESTORE_RC:-0}" ;;
    docker*)               [ "${FAKE_DOCKER_RC:-0}" = 0 ] && echo dump; exit "${FAKE_DOCKER_RC:-0}" ;;
esac
'''

# The one thing the script asks the clock that changes what it does: the weekday (it checks the repository on
# Sundays). A test names the day; every other question goes to the real clock. Without this the suite's answer
# depended on the day it ran: it failed every Sunday.
CLOCK = '''#!/bin/bash
[ "$*" = "-u +%u" ] && { echo "${FAKE_WEEKDAY:-3}"; exit 0; }
exec "$REAL_DATE" "$@"
'''


def aged(path, hours):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('x')
    then = time.time() - hours * 3600
    os.utime(path, (then, then))
    return path


@pytest.fixture
def maybelle(tmp_path):
    fake = tmp_path / 'fake'
    (fake / 'bin').mkdir(parents=True)
    for name in ('restic', 'ssh', 'rsync', 'docker'):
        (fake / 'bin' / name).write_text(STAND_IN)
        (fake / 'bin' / name).chmod(0o755)
    (fake / 'bin' / 'date').write_text(CLOCK)
    (fake / 'bin' / 'date').chmod(0o755)
    persist = tmp_path / 'persist'
    aged(persist / 'magenta/backups/daily/magenta_memory_100.dump', 30)
    aged(persist / 'magenta/backups/daily/magenta_memory_200.dump', 2)
    aged(persist / 'magenta/backups/whirly/daily/magenta_whirly_200.dump', 2)
    aged(persist / 'pickipedia/backups/pickipedia_20261113.sql.gz', 2)
    aged(persist / 'hunter-vcs/latest/manifest.json', 1)
    (persist / 'githouse/git').mkdir(parents=True)
    (tmp_path / 'password').write_text('not-a-real-one\n')
    env = {**os.environ, 'PATH': f"{fake / 'bin'}:{os.environ['PATH']}", 'FAKE': str(fake), 'REAL_DATE': shutil.which('date'),
           'OFFSITE_ENV': str(tmp_path / 'no-env-file'), 'OFFSITE_LOG': str(tmp_path / 'log'),
           'OFFSITE_PERSIST': str(persist), 'OFFSITE_PASSWORD_FILE': str(tmp_path / 'password'),
           'OFFSITE_REPO': 'sftp:root@box:/mnt/storage-box/offsite/restic', 'OFFSITE_BOX': 'root@box:/mnt/storage-box'}

    def run(**more):
        done = subprocess.run(['bash', str(SCRIPT)], env={**env, **more}, capture_output=True, text=True)
        calls = (fake / 'calls').read_text().splitlines() if (fake / 'calls').exists() else []
        results = [line for line in (tmp_path / 'log').read_text().splitlines() if ' RESULT ' in line]
        return done.returncode, results[-1].split(' RESULT ', 1)[1], calls

    return run, persist, tmp_path


def the(calls, start):
    return [call for call in calls if call.startswith(start)]


def test_everything_fresh_is_sent_and_ok(maybelle):
    run, persist, _ = maybelle
    code, result, calls = run()
    assert code == 0 and result.startswith('OK 7 parts sent')
    backup = the(calls, 'restic')[2]                       # after cat config and init
    assert ' backup --host maybelle --tag offsite ' in backup
    assert 'magenta_memory_200.dump' in backup and 'magenta_memory_100.dump' not in backup   # the newest only
    for part in ('magenta/backups/whirly/daily/magenta_whirly_200.dump', 'pickipedia/backups/pickipedia_20261113.sql.gz', 'pickipedia/files', 'offsite-staging/glitchtip.dump', 'githouse/git',
                 'hunter-vcs/latest'):
        assert str(persist / part) in backup
    assert (persist / 'offsite-staging/glitchtip.dump').read_text() == 'dump\n'


def test_the_box_is_asked_first_and_restic_goes_through_it(maybelle):
    run, _, _ = maybelle
    _, _, calls = run()
    assert calls[0] == 'ssh -o BatchMode=yes -o ConnectTimeout=20 root@box mountpoint -q /mnt/storage-box'
    assert all('sftp.command=ssh -o BatchMode=yes -o ConnectTimeout=20 root@box -s sftp' in call
               for call in the(calls, 'restic'))


def test_no_box_named_means_no_mount_check(maybelle):
    run, _, _ = maybelle
    code, _, calls = run(OFFSITE_BOX='', OFFSITE_REPO='b2:bucket:offsite')
    assert code == 0 and not [call for call in the(calls, 'ssh') if 'mountpoint' in call]
    assert not [call for call in the(calls, 'restic') if 'sftp.command' in call]


def test_a_repository_is_made_once(maybelle):
    run, _, _ = maybelle
    _, _, calls = run()
    assert len([call for call in the(calls, 'restic') if ' dump ' not in call]) == 4 and ' init' in the(calls, 'restic')[1]
    _, _, calls = run()
    assert len([call for call in the(calls, 'restic') if call.endswith(' init')]) == 1


def test_the_repository_is_checked_on_sundays(maybelle):
    run, _, _ = maybelle
    _, _, calls = run(FAKE_WEEKDAY='6')
    assert not [call for call in the(calls, 'restic') if ' check ' in call]
    _, _, calls = run(FAKE_WEEKDAY='7')
    assert len([call for call in the(calls, 'restic') if ' check ' in call]) == 1


def test_old_snapshots_are_trimmed_as_one_group(maybelle):
    run, _, _ = maybelle
    _, _, calls = run()
    forget = [call for call in calls if ' forget ' in call][0]
    assert '--group-by host --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune' in forget


def test_no_password_fails_before_anything_is_touched(maybelle):
    run, _, tmp_path = maybelle
    (tmp_path / 'password').unlink()
    code, result, calls = run()
    assert code == 1 and result.startswith('FAILED no restic password') and 'offsite_restic_password' in result
    assert calls == []


def test_box_not_mounted_fails_and_restic_never_runs(maybelle):
    run, _, _ = maybelle
    code, result, calls = run(FAKE_SSH_RC='1')
    assert code == 1 and result.startswith('FAILED /mnt/storage-box is not mounted on root@box')
    assert not the(calls, 'restic') and not the(calls, 'rsync')


def test_a_stale_dump_is_sent_and_said(maybelle):
    run, persist, _ = maybelle
    aged(persist / 'magenta/backups/daily/magenta_memory_200.dump', 40)
    aged(persist / 'magenta/backups/daily/magenta_memory_100.dump', 64)
    code, result, calls = run()
    assert code == 1 and result.startswith('DEGRADED sent to') and 'magenta database: newest is 40 hours old' in result
    assert [call for call in calls if ' backup ' in call]


def test_a_missing_part_does_not_stop_the_rest(maybelle):
    run, persist, _ = maybelle
    (persist / 'pickipedia/backups/pickipedia_20261113.sql.gz').unlink()
    aged(persist / 'hunter-vcs/latest/manifest.json', 9)
    code, result, calls = run(FAKE_RSYNC_RC='12', FAKE_DOCKER_RC='1')
    assert code == 1 and result.startswith('DEGRADED')
    for said in ('PickiPedia database: no pickipedia_*.sql.gz', 'PickiPedia files: the copy from', 'GlitchTip: pg_dump failed',
                 "hunter's unpushed work: last pulled copy is 9 hours old"):
        assert said in result
    backup = [call for call in calls if ' backup ' in call][0]
    assert 'magenta_memory_200.dump' in backup and 'glitchtip.dump' not in backup
    assert not (persist / 'offsite-staging/glitchtip.dump.tmp').exists()


def test_a_failed_backup_is_failed_not_degraded(maybelle):
    run, _, _ = maybelle
    code, result, calls = run(FAKE_BACKUP_RC='1')
    assert code == 1 and result.startswith('FAILED restic backup failed')
    assert not [call for call in calls if ' forget ' in call]


def test_a_failed_trim_or_check_is_degraded(maybelle):
    run, _, _ = maybelle
    code, result, calls = run(FAKE_FORGET_RC='1', FAKE_CHECK_RC='1', OFFSITE_CHECK_NOW='1')
    assert code == 1 and 'restic forget failed' in result and 'restic check failed' in result
    assert [call for call in calls if ' check --read-data-subset=10%' in call]


def test_the_log_trims_itself_in_place(maybelle):
    run, _, tmp_path = maybelle
    log = tmp_path / 'log'
    log.write_text(''.join(f'line {n}\n' for n in range(7000)))
    inode = log.stat().st_ino
    run()
    lines = log.read_text().splitlines()
    assert lines[0] == 'line 3000' and ' RESULT OK ' in lines[-1] and log.stat().st_ino == inode


# --- the restore test ---

def restored(calls):
    """The dumps the last run took back out of the repository (the calls pile up across runs; each run asks the box first)."""
    last = max(n for n, call in enumerate(calls) if ' mountpoint -q ' in call)
    return [call.rsplit('/', 1)[1] for call in the(calls[last:], 'restic') if ' dump ' in call]


def test_the_first_run_restores_every_dump_and_reads_it_through(maybelle):
    run, _, tmp_path = maybelle
    code, result, calls = run()
    assert code == 0 and result.startswith('OK')
    assert restored(calls) == ['magenta_memory_200.dump', 'magenta_whirly_200.dump', 'pickipedia_20261113.sql.gz']
    assert all(' dump --host maybelle --tag offsite latest ' in call for call in the(calls, 'restic') if ' dump ' in call)
    assert len([call for call in calls if 'docker exec -i magenta-postgres pg_restore -f /dev/null' in call]) == 2
    said = [line for line in (tmp_path / 'log').read_text().splitlines() if ' restore test OK' in line]
    assert said and 'magenta_memory_200.dump magenta_whirly_200.dump pickipedia_20261113.sql.gz' in said[0]


def test_then_once_a_week_on_the_same_weekday(maybelle):
    run, _, tmp_path = maybelle
    log = tmp_path / 'log'
    run()
    _, _, calls = run()
    assert restored(calls) == []                               # the next day: not due
    for hours, due in ((144, False), (159, False), (167, True)):    # Saturday's run, a week less 8 hours, Sunday's
        then = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - hours * 3600))
        log.write_text(f'{then} restore test OK: magenta_memory_100.dump, out of the repository and read to the end\n')
        _, _, calls = run()
        assert bool(restored(calls)) == due, hours


def test_it_can_be_asked_for_now(maybelle):
    run, _, _ = maybelle
    run()
    _, _, calls = run(OFFSITE_RESTORE_NOW='1')
    assert len(restored(calls)) == 3


def test_a_cut_off_dump_is_degraded_and_tried_again_the_next_day(maybelle):
    run, _, tmp_path = maybelle
    code, result, _ = run(FAKE_CUT='1')
    assert code == 1 and result.startswith('DEGRADED')
    assert "restore test: pickipedia_20261113.sql.gz didn't come back whole" in result
    assert ' restore test OK' not in (tmp_path / 'log').read_text()
    code, result, calls = run()
    assert code == 0 and len(restored(calls)) == 3


def test_a_dump_pg_restore_cant_read_is_degraded(maybelle):
    run, _, _ = maybelle
    code, result, _ = run(FAKE_PG_RESTORE_RC='1')
    assert code == 1 and 'restore test: magenta_memory_200.dump magenta_whirly_200.dump didn' in result


def test_a_dump_restic_cant_give_back_is_degraded(maybelle):
    run, _, _ = maybelle
    code, result, _ = run(FAKE_DUMP_RC='1')
    assert code == 1 and 'restore test: magenta_memory_200.dump magenta_whirly_200.dump pickipedia_20261113.sql.gz didn' in result


def test_a_failed_backup_tests_no_restore(maybelle):
    run, _, _ = maybelle
    _, result, calls = run(FAKE_BACKUP_RC='1')
    assert result.startswith('FAILED') and restored(calls) == []
