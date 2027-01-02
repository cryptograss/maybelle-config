"""Media out of the dumps: media-mirror.py, restore-memory.py's checks, and backup-postgres.sh's choice.

No Postgres here: a fake `docker` on PATH answers the queries these make, from a table kept in a JSON file.
The whole thing, against a real Postgres 16 and memory-lane's real schema, was rehearsed by hand before the
merge was asked for (the branch's commit message says how it went). So was the mark of an unfinished restore,
against a real Postgres 18, with the restore cut off nine ways (re, 2 Jan 2027): a fake can't be killed under
a restore, so what is tested here is what the script asks for, and in which order. That rehearsal is kept in
rehearsal/, beside this file, to be run by hand: Jenkins has no Postgres to run it on.
"""

import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
MIRROR = SCRIPTS / 'media-mirror.py'
RESTORE = SCRIPTS / 'restore-memory.py'
BACKUP = SCRIPTS / 'backup-postgres.sh'

FAKE_DOCKER = r'''#!/usr/bin/env python3
import json, os, re, sys
state = json.load(open(os.environ['FAKE_TABLE']))
args = sys.argv[1:]
with open(os.environ['FAKE_TABLE'] + '.calls', 'a') as log:
    log.write(' '.join(args)[:700] + '\n')
if 'pg_dump' in args:
    sys.stdout.write('DUMP ' + ' '.join(args)); sys.exit(state.get('dump_rc', 0))
if 'pg_restore' in args:
    sys.stdin.buffer.read()
    if args[-1] == '-l' and state.get('dump_marked'):  # a dump taken while a restore was under way
        print('215; 1259 16389 TABLE public restore_memory_unfinished magent')
    sys.exit(state.get('restore_rc', {}).get(args[-1], 0))
sql = args[-1]
if 'restoring' in state:  # restore-memory.py's own questions
    if 'DROP SCHEMA' in sql:  # drops: how many of them Postgres is still there for
        asked = open(os.environ['FAKE_TABLE'] + '.calls').read().count('DROP SCHEMA')
        if asked > state['restoring'].get('drops', 99):
            sys.stderr.write('psql: error: FATAL:  the database system is in recovery mode' + chr(10)); sys.exit(2)
    answers = [("to_regclass('public.restore_memory_unfinished')", 't' if state['restoring'].get('marked') else 'f'),
               ("to_regclass('public.conversations_message')", 't'),
               ('information_schema.tables', state['restoring']['tables']), ('+ (SELECT count(*) FROM media)', state['restoring']['held']),
               ('DROP SCHEMA', ''), ('DROP TABLE', ''), ('pg_constraint', ''), ('ANALYZE', ''), ('<> sha256', 0),
               ('count(*) FROM media', len(state['rows'])), ('FROM conversations_message', 500)]
    for asked, said in answers:
        if asked in sql:
            sys.stdout.write(f'{said}' + chr(10) if said != '' else ''); sys.exit(0)
rows = state['rows']
if 'pg_database' in sql:
    print('1' if state.get('whirly') else ''); sys.exit(0)
if 'information_schema.columns' in sql:
    print('\n'.join(state['columns'])); sys.exit(0)
m = re.search(r"WHERE sha256 IN \((.*?)\)", sql)
if m:
    for sha in re.findall(r"'([0-9a-f]{64})'", m.group(1)):
        if sha in rows and sha not in state.get('vanish', []):
            sys.stdout.write(sha + '\t\\\\x' + rows[sha]['hex'] + '\n')
    sys.exit(0)
if 'COPY (SELECT' in sql and 'FORMAT csv' in sql:
    cols = [c for c in state['columns'] if c != 'data']
    print(','.join(cols))
    for sha in sorted(rows):
        print(','.join(rows[sha].get(c, sha if c == 'sha256' else '\\N') for c in cols))
    sys.exit(0)
sys.exit(3)
'''


def blob(data):
    return {'hex': data.hex(), 'mime': 'image/png', 'size': str(len(data))}


@pytest.fixture
def world(tmp_path):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    docker = bin_dir / 'docker'
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    table = tmp_path / 'table.json'
    datas = [b'one picture', b'a memo, read aloud', b'\x00\xffclip']
    rows = {hashlib.sha256(d).hexdigest(): blob(d) for d in datas}
    state = {'columns': ['sha256', 'mime', 'data', 'size'], 'rows': rows}
    table.write_text(json.dumps(state))
    env = dict(os.environ, PATH=f'{bin_dir}:{os.environ["PATH"]}', FAKE_TABLE=str(table),
               MEDIA_MIRROR=str(tmp_path / 'media'))

    class World:
        pass
    w = World()
    w.tmp, w.env, w.table, w.state, w.datas, w.mirror = tmp_path, env, table, state, datas, tmp_path / 'media'

    def save():
        table.write_text(json.dumps(w.state))
    w.save = save

    def run(script, *args, **kw):
        return subprocess.run([sys.executable, str(script), *args] if script.suffix == '.py' else ['bash', str(script), *args],
                              env={**env, **kw}, capture_output=True, text=True, timeout=60)
    w.run = run
    return w


def blob_file(w, data):
    sha = hashlib.sha256(data).hexdigest()
    return w.mirror / sha[:2] / sha


def test_sync_lists_the_rows_and_keeps_each_blob_once_read_only(world):
    rows = world.tmp / 'x.media.csv'
    done = world.run(MIRROR, 'sync', '--rows', str(rows))
    assert done.returncode == 0, done.stderr
    assert '3 rows listed' in done.stdout and '3 new blobs' in done.stdout
    lines = rows.read_text().splitlines()
    assert lines[0] == 'sha256,mime,size' and len(lines) == 4
    for data in world.datas:
        path = blob_file(world, data)
        assert path.read_bytes() == data
        assert not (path.stat().st_mode & stat.S_IWUSR)
    again = world.run(MIRROR, 'sync', '--rows', str(rows))
    assert again.returncode == 0 and '0 new blobs' in again.stdout


def test_bytes_that_are_not_their_key_fail_the_sync_and_leave_no_list(world):
    sha = next(iter(world.state['rows']))
    world.state['rows'][sha]['hex'] = b'something else'.hex()
    world.save()
    rows = world.tmp / 'x.media.csv'
    done = world.run(MIRROR, 'sync', '--rows', str(rows))
    assert done.returncode == 1 and 'hash to' in done.stderr
    assert not rows.exists() and not rows.with_name(rows.name + '.part').exists()


def test_a_row_taken_back_before_its_bytes_were_fetched_leaves_the_list(world):
    gone = hashlib.sha256(world.datas[0]).hexdigest()
    world.state['vanish'] = [gone]
    world.save()
    rows = world.tmp / 'x.media.csv'
    done = world.run(MIRROR, 'sync', '--rows', str(rows))
    assert done.returncode == 0, done.stderr
    assert '1 taken back meanwhile' in done.stdout
    assert gone not in rows.read_text() and len(rows.read_text().splitlines()) == 3


def test_gc_removes_only_blobs_no_list_names(world):
    keep_dir = world.tmp / 'backups'
    keep_dir.mkdir()
    assert world.run(MIRROR, 'sync', '--rows', str(keep_dir / 'a.media.csv')).returncode == 0
    gone = hashlib.sha256(world.datas[1]).hexdigest()
    del world.state['rows'][gone]
    world.save()
    assert world.run(MIRROR, 'sync', '--rows', str(keep_dir / 'b.media.csv')).returncode == 0
    done = world.run(MIRROR, 'gc', str(keep_dir))
    assert 'removed 0' in done.stdout  # a.media.csv still names it
    (keep_dir / 'a.media.csv').unlink()
    done = world.run(MIRROR, 'gc', str(keep_dir))
    assert 'removed 1' in done.stdout
    assert not blob_file(world, world.datas[1]).exists() and blob_file(world, world.datas[0]).exists()


def test_gc_removes_nothing_without_a_list_or_with_one_it_cannot_read(world):
    keep_dir = world.tmp / 'backups'
    keep_dir.mkdir()
    assert world.run(MIRROR, 'sync', '--rows', str(world.tmp / 'elsewhere.media.csv')).returncode == 0
    assert 'removed nothing' in world.run(MIRROR, 'gc', str(keep_dir)).stdout
    (keep_dir / 'bad.media.csv').write_text('sha256,mime\nnot-a-hash,x\n')
    done = world.run(MIRROR, 'gc', str(keep_dir))
    assert done.returncode == 1
    assert all(blob_file(world, d).exists() for d in world.datas)


def test_verify_finds_a_damaged_blob(world):
    assert world.run(MIRROR, 'sync', '--rows', str(world.tmp / 'x.media.csv')).returncode == 0
    path = blob_file(world, world.datas[0])
    path.chmod(0o644)
    path.write_bytes(b'rot')
    done = world.run(MIRROR, 'verify')
    assert done.returncode == 1 and '1 not what their names say' in done.stdout


def test_restore_stops_on_a_bad_blob_before_touching_the_database(world):
    rows = world.tmp / 'm_1.media.csv'
    assert world.run(MIRROR, 'sync', '--rows', str(rows)).returncode == 0
    dump = world.tmp / 'm_1.nomedia.dump'
    dump.write_bytes(b'dump')
    calls = Path(str(world.table) + '.calls')
    calls.unlink()
    path = blob_file(world, world.datas[2])
    path.chmod(0o644)
    path.write_bytes(b'rot')
    done = world.run(RESTORE, '--dump', str(dump))
    assert done.returncode == 1 and 'is damaged' in done.stdout
    assert not calls.exists()  # nothing was asked of the database
    path.unlink()
    done = world.run(RESTORE, '--dump', str(dump))
    assert done.returncode == 1 and 'no blob for media' in done.stdout


MARK = 'restore_memory_unfinished'
FILL = ['--section=pre-data', '--section=post-data', '--disable-triggers']


def did(world):
    """What was done to the database, in order: the drops (with the mark made, or without), the mark taken
    off, each pg_restore by its last word, and 'held?' where it was asked what the database holds."""
    out = []
    for c in Path(str(world.table) + '.calls').read_text().splitlines():
        if 'DROP SCHEMA' in c:
            out.append('drop+mark' if f'CREATE TABLE public.{MARK}' in c else 'drop')
        elif f'DROP TABLE public.{MARK}' in c:
            out.append('unmark')
        elif 'pg_restore' in c:
            out.append(c.split()[-1])
        elif '+ (SELECT count(*) FROM media)' in c:
            out.append('held?')
    return out


def restoring(world, tables, held=0, marked=False, drops=99, args=None, **state):
    world.state.update(restoring={'tables': tables, 'held': held, 'marked': marked, 'drops': drops}, **state)
    world.save()
    whole = world.tmp / 'm_1.dump'
    whole.write_bytes(b'dump')
    done = world.run(RESTORE, *(args or ['--dump', str(whole)]))
    return done, did(world)


def test_tables_made_by_migrating_go_before_the_dumps_own_come_in(world):
    done, did = restoring(world, tables=70)
    assert done.returncode == 0, done.stdout + done.stderr
    # the mark goes in with the drop, in one psql -c, and comes off after everything else
    assert did == ['-l', 'held?', 'drop+mark', *FILL, 'unmark']
    assert 'done: 500 messages, 3 media rows' in done.stdout


def test_a_database_with_any_of_the_record_in_it_is_never_dropped(world):
    done, did = restoring(world, tables=70, held=1)
    assert done.returncode == 1 and 'already holds 1 messages' in done.stdout
    assert did == ['-l', 'held?']


def test_a_restore_that_fails_partway_leaves_nothing_for_the_next_deploy_to_take_as_whole(world):
    done, did = restoring(world, tables=70, restore_rc={'--disable-triggers': 1})
    assert done.returncode == 1 and 'pg_restore failed' in done.stdout
    assert did == ['-l', 'held?', 'drop+mark', *FILL, 'drop']
    assert 'left with no tables' in done.stdout


def test_a_drop_that_cannot_be_done_is_not_called_done(world):
    """Postgres is what failed: the first drop went through, the data didn't, and the drop after it can't."""
    done, did = restoring(world, tables=70, drops=1, restore_rc={'--disable-triggers': 1})
    assert done.returncode == 1
    assert did == ['-l', 'held?', 'drop+mark', *FILL, 'drop']           # asked for, and refused
    assert 'could NOT be dropped' in done.stdout and 'recovery mode' in done.stdout
    assert 'left with no tables' not in done.stdout
    assert 'STOPPED: pg_restore failed' in done.stdout                   # what stopped the restore is still said
    assert 'the next deploy stops on it' in done.stdout and '--clear-unfinished' in done.stdout


def test_a_restore_into_what_a_cut_off_restore_left_is_refused_and_drops_nothing(world):
    done, did = restoring(world, tables=71, held=60000, marked=True)
    assert done.returncode == 1
    assert did == ['-l']                                                 # nothing dropped, nothing put in
    assert 'was cut off before it finished' in done.stdout and '(500 messages)' in done.stdout
    assert '--clear-unfinished' in done.stdout


def test_unfinished_says_whether_a_cut_off_restore_is_here_and_touches_nothing(world):
    done, did = restoring(world, tables=71, held=60000, marked=True, args=['--unfinished'])
    assert done.returncode == 3, done.stdout + done.stderr               # chapter 1 stops on 3
    assert did == [] and '(500 messages)' in done.stdout and '--clear-unfinished' in done.stdout
    Path(str(world.table) + '.calls').unlink()
    done, did = restoring(world, tables=70, held=60000, args=['--unfinished'])
    assert done.returncode == 0 and did == [] and 'no restore was cut off here' in done.stdout


def test_clear_unfinished_drops_what_a_cut_off_restore_left(world):
    done, did = restoring(world, tables=71, held=60000, marked=True, args=['--clear-unfinished'])
    assert done.returncode == 0, done.stdout + done.stderr
    assert did == ['drop']                                               # no mark made: nothing is going in
    assert 'What it left (500 messages) is dropped' in done.stdout


def test_clear_unfinished_leaves_a_database_with_no_mark_alone(world):
    done, did = restoring(world, tables=70, held=60000, args=['--clear-unfinished'])
    assert done.returncode == 0, done.stdout + done.stderr
    assert did == [] and 'nothing to clear' in done.stdout


def test_a_dump_of_an_unfinished_restore_is_refused_before_anything_is_dropped(world):
    done, did = restoring(world, tables=70, dump_marked=True)
    assert done.returncode == 1 and 'whose restore never finished' in done.stdout
    assert did == ['-l']


def test_restore_refuses_a_dump_without_its_list_and_a_list_with_a_whole_dump(world):
    whole = world.tmp / 'm_1.dump'
    whole.write_bytes(b'dump')
    assert 'whole dump' in world.run(RESTORE, '--dump', str(whole), '--rows', str(whole)).stdout
    lone = world.tmp / 'm_2.nomedia.dump'
    lone.write_bytes(b'dump')
    done = world.run(RESTORE, '--dump', str(lone))
    assert done.returncode == 1 and 'no rows list' in done.stdout


def backup(world, **env):
    backups = world.tmp / 'backups'
    env = {'DAILY_HOUR': '99', **env}
    return world.run(BACKUP, BACKUP_DIR=str(backups), MIRROR_SCRIPT=str(MIRROR), BLOCK_HEIGHT='7', **env), backups


def test_backup_keeps_the_dump_without_media_and_its_list_when_the_mirror_is_whole(world):
    done, backups = backup(world)
    assert done.returncode == 0, done.stderr
    names = sorted(p.name for p in backups.iterdir() if p.is_file())
    assert names == ['backup.log', 'magenta_memory_7.media.csv', 'magenta_memory_7.nomedia.dump']
    assert '--exclude-table-data=media' in (backups / 'magenta_memory_7.nomedia.dump').read_text()


def test_backup_makes_a_whole_dump_when_the_mirror_fails(world):
    done, backups = backup(world, MEDIA_MIRROR='/proc/no-mirror')
    assert done.returncode == 0, done.stderr
    names = sorted(p.name for p in backups.iterdir() if p.is_file())
    assert names == ['backup.log', 'magenta_memory_7.dump']
    assert 'exclude-table-data' not in (backups / 'magenta_memory_7.dump').read_text()
    assert 'whole dump instead' in (backups / 'backup.log').read_text()


def test_the_days_copy_takes_its_list_along(world):
    from datetime import datetime
    done, backups = backup(world, DAILY_HOUR=datetime.now().strftime('%H'))
    assert done.returncode == 0, done.stderr
    assert sorted(p.name for p in (backups / 'daily').iterdir()) == \
        ['magenta_memory_7.media.csv', 'magenta_memory_7.nomedia.dump']


def test_whirlys_database_gets_its_own_whole_dump_beside_magentas(world):
    world.state['whirly'] = True
    world.save()
    done, backups = backup(world)
    assert done.returncode == 0, done.stderr
    dump = backups / 'whirly/magenta_whirly_7.dump'
    assert 'magenta_whirly' in dump.read_text() and 'exclude-table-data' not in dump.read_text()
    assert oct(dump.stat().st_mode & 0o777) == '0o600' and oct((backups / 'whirly').stat().st_mode & 0o777) == '0o700'
    assert sorted(p.name for p in backups.iterdir() if p.is_file()) == \
        ['backup.log', 'magenta_memory_7.media.csv', 'magenta_memory_7.nomedia.dump']


def test_no_whirly_database_no_whirly_dump(world):
    done, backups = backup(world)
    assert done.returncode == 0 and not list((backups / 'whirly').glob('*.dump'))
