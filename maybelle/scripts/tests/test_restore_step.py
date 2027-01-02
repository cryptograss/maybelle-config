"""maybelle.yml, "Restore from backup if database is empty": an empty memory stops the deploy unless it was asked for.

The step's tasks are taken from the playbook as it stands and run by ansible-playbook itself, with a stand-in
`docker` and restore-memory.py, a folder of dumps in place of /mnt/persist/magenta/backups, and a terminal to
answer the prompt on, the deploy's output going down a pipe as chapter 1's tee makes it. What this can't say:
how a real Postgres or maybelle's own ansible takes it. Nothing here has run in a rebuild (re, 2 Jan 2027).
"""

import fcntl
import gzip
import os
import pty
import re
import select
import shutil
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
PLAYBOOK = REPO / 'maybelle/ansible/maybelle.yml'
BACKUPS = '/mnt/persist/magenta/backups'
RESTORE_MEMORY = '/usr/local/bin/restore-memory.py'
STEP = ('Check if database has data', 'Say so when the memory starts empty on purpose',
        'Restore the memory from a dump, or stop')


def ansible_playbook():
    beside = Path(sys.executable).parent / 'ansible-playbook'
    return str(beside) if beside.exists() else shutil.which('ansible-playbook')


needs_ansible = pytest.mark.skipif(ansible_playbook() is None, reason='needs ansible-playbook (ci/test installs it)')


def step_tasks():
    tasks = yaml.safe_load(PLAYBOOK.read_text())[0]['tasks']
    found = [t for t in tasks if t.get('name') in STEP]
    assert [t['name'] for t in found] == list(STEP), 'the restore step is not the three tasks this reads, in order'
    return found


def inner(name):
    block = step_tasks()[2]['block']
    return next(t for t in block if t['name'] == name)


CUT_OFF = ('Was a restore of the memory cut off?', 'Stop when what a cut-off restore left is still in the database')


def test_a_cut_off_restore_is_looked_for_before_the_migrations_and_the_count():
    """A cut-off restore leaves messages (restore-memory.py says how it was tried). Chapter 1 looks for its
    mark with the script it has just installed, before migrating (which fails on half a schema) and before
    counting the messages (which would find some, and go on). It drops nothing."""
    tasks = yaml.safe_load(PLAYBOOK.read_text())[0]['tasks']
    names = [t.get('name') for t in tasks]
    order = ['Install the media mirror and the restore that reads it', *CUT_OFF, 'Run Django migrations',
             'Check if database has data']
    at = [names.index(n) for n in order]
    assert at == sorted(at) and at[2] == at[1] + 1, dict(zip(order, at))
    assert 'restore-memory.py' in tasks[at[0]]['loop']
    assert tasks[at[1]]['command'] == f'python3 {RESTORE_MEMORY} --unfinished'
    assert '--clear-unfinished' not in ' '.join(str(t.get('command', '')) + str(t.get('shell', '')) for t in tasks)


FAKE_DOCKER = '''#!/usr/bin/env python3
import sys
from pathlib import Path
state = Path({state!r})
args = sys.argv[1:]
def calls(line):
    with open(state / 'calls', 'a') as f:
        f.write(line + chr(10))
def restored():
    if not (state / 'restore-brings-nothing').exists():
        (state / 'count').write_text('4321')
if any('COUNT(*) FROM conversations_message' in a for a in args):
    if (state / 'count-fails').exists():
        sys.stderr.write('psql: error: connection to server failed' + chr(10)); sys.exit(2)
    print((state / 'count').read_text().strip()); sys.exit(0)
if 'migrate' in args:
    calls('migrate'); sys.exit(0)
if 'psql' in args and '-i' in args:
    calls('psql-stdin %d bytes' % len(sys.stdin.buffer.read())); restored(); sys.exit(0)
calls('unexpected ' + ' '.join(args)); sys.exit(3)
'''

FAKE_RESTORE_MEMORY = '''import sys
from pathlib import Path
state = Path({state!r})
with open(state / 'calls', 'a') as f:
    f.write('restore-memory ' + ' '.join(sys.argv[1:]) + chr(10))
if '--unfinished' in sys.argv:
    if (state / 'unfinished').exists():
        print('restore-memory: what it left (60000 messages) is still here, under its mark'); sys.exit(3)
    if (state / 'unfinished-fails').exists():
        print('restore-memory: STOPPED: psql failed (2): connection to server failed'); sys.exit(1)
    print('restore-memory: no restore was cut off here'); sys.exit(0)
if not (state / 'restore-brings-nothing').exists():
    (state / 'count').write_text('4321')
'''


class World:
    def __init__(self, tmp, tasks=None):
        self.tmp = tmp
        self.state = tmp / 'state'
        self.backups = tmp / 'backups'
        self.bin = tmp / 'bin'
        for d in (self.state, self.backups / 'daily', self.bin, tmp / 'home'):
            d.mkdir(parents=True)
        (self.bin / 'docker').write_text(FAKE_DOCKER.format(state=str(self.state)))
        (self.bin / 'docker').chmod(0o755)
        (tmp / 'restore-memory.py').write_text(FAKE_RESTORE_MEMORY.format(state=str(self.state)))
        self.count(0)
        play = [{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                 'tasks': (tasks or step_tasks()) + [{'name': 'The rest of the playbook, the dump and sync crons in it',
                                           'copy': {'content': 'went on\n', 'dest': str(tmp / 'went-on')}}]}]
        text = yaml.safe_dump(play, sort_keys=False, width=10000)
        assert (BACKUPS in text or tasks) and RESTORE_MEMORY in text
        text = text.replace(BACKUPS, str(self.backups)).replace(RESTORE_MEMORY, str(tmp / 'restore-memory.py'))
        (tmp / 'play.yml').write_text(text)

    def count(self, n):
        (self.state / 'count').write_text(str(n))

    def dump(self, name, size=10, mtime=None, daily=False, content=None):
        path = (self.backups / 'daily' if daily else self.backups) / name
        path.write_bytes(content if content is not None else b'x' * size)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def calls(self):
        f = self.state / 'calls'
        return f.read_text().splitlines() if f.exists() else []

    def went_on(self):
        return (self.tmp / 'went-on').exists()

    def run(self, *extra, answer=None):
        """Run the step. With an answer, on a terminal of its own, the answer typed once the prompt's task is up."""
        env = {**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}', 'HOME': str(self.tmp / 'home'),
               'ANSIBLE_NOCOLOR': '1', 'ANSIBLE_LOCALHOST_WARNING': 'False', 'ANSIBLE_DEPRECATION_WARNINGS': 'False',
               'PYTHONWARNINGS': 'ignore'}
        cmd = [ansible_playbook(), '-i', 'localhost,', '-e', f'ansible_python_interpreter={sys.executable}',
               *extra, 'play.yml']
        if answer is None:
            done = subprocess.run(cmd, cwd=self.tmp, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=180)
            return done.returncode, done.stdout + done.stderr
        master, slave = pty.openpty()

        def own_terminal():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(cmd, cwd=self.tmp, env=env, stdin=slave, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, preexec_fn=own_terminal)
        os.close(slave)
        os.set_blocking(proc.stdout.fileno(), False)
        out, banner, typed, start = b'', b'TASK [Prompt for backup selection]', 0.0, time.time()
        try:
            while proc.poll() is None and time.time() - start < 180:
                if select.select([proc.stdout], [], [], 0.25)[0]:
                    out += proc.stdout.read() or b''
                at = out.find(banner)
                waiting = at >= 0 and b'TASK [' not in out[at + len(banner):] and b'PLAY RECAP' not in out[at:]
                # pause empties the terminal's typeahead as it starts, so type again until it has moved on
                if waiting and time.time() - typed > 1.5:
                    os.write(master, answer.encode() + b'\r')
                    typed = time.time()
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            out += proc.stdout.read() or b''
            os.close(master)
        return proc.returncode, out.decode(errors='replace')


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def the_dumps(w):
    """Dates that disagree with the block heights, and the biggest file the oldest: neither may decide the order."""
    now = int(time.time())
    w.dump('magenta_memory_26700000.nomedia.dump', size=5000, mtime=now)        # oldest block, newest date, biggest
    w.dump('magenta_memory_26700000.media.csv', size=3)                         # a rows list is not a dump
    w.dump('magenta_memory_26765300.nomedia.dump', size=40, mtime=now - 9000)   # the newest
    w.dump('magenta_memory_26758000.dump', size=300, mtime=now - 500, daily=True)
    w.dump('magenta_memory_26765300.nomedia.dump', size=40, daily=True)         # also in the folder above: once
    w.dump('magenta_memory_ts_20261230_030001.dump', size=7, mtime=now - 100)   # no block height
    w.dump('magenta_memory_26600000.sql.gz', mtime=now - 50, content=gzip.compress(b'\\restrict abc\nSELECT 1;\n'))
    w.dump('magenta_whirly_26765300.dump', size=9)                              # another database's
    return [str(w.backups / 'magenta_memory_26765300.nomedia.dump'),
            str(w.backups / 'daily/magenta_memory_26758000.dump'),
            str(w.backups / 'magenta_memory_26700000.nomedia.dump'),
            str(w.backups / 'magenta_memory_26600000.sql.gz'),
            str(w.backups / 'magenta_memory_ts_20261230_030001.dump')]


# ----- the list, as /bin/sh runs it

def shells():
    return [s for s in ('sh', 'dash', 'bash') if shutil.which(s)]


@pytest.mark.parametrize('shell', shells())
def test_the_list_is_newest_block_first_whatever_the_sizes_and_dates(world, shell):
    want = the_dumps(world)
    script = inner('List available backups, newest first')['shell'].replace(BACKUPS, str(world.backups))
    done = subprocess.run([shell, '-c', script], capture_output=True, text=True)
    assert done.returncode == 0 and done.stderr == '', done.stderr
    lines = done.stdout.splitlines()
    assert [line.split()[-1] for line in lines] == want
    assert [line.split()[0] for line in lines] == ['1)', '2)', '3)', '4)', '5)']
    assert lines[2].split()[1] == '4.9K'                                        # its size is shown, and doesn't sort it


@pytest.mark.parametrize('shell', shells())
def test_no_dumps_lists_nothing(world, shell):
    world.dump('magenta_memory_26765300.media.csv')
    script = inner('List available backups, newest first')['shell'].replace(BACKUPS, str(world.backups))
    done = subprocess.run([shell, '-c', script], capture_output=True, text=True)
    assert (done.returncode, done.stdout, done.stderr) == (0, '', '')


# ----- the restore's own shell, as /bin/sh runs it (dash, on Debian and Ubuntu: no [[ there)

@pytest.mark.parametrize('shell', shells())
@pytest.mark.parametrize('name, call', [
    ('magenta_memory_26765300.nomedia.dump', 'restore-memory --dump {backups}/magenta_memory_26765300.nomedia.dump'),
    ('magenta_memory_26758000.dump', 'restore-memory --dump {backups}/magenta_memory_26758000.dump'),
    ('daily/magenta_memory_26758000.dump', 'restore-memory --dump {backups}/daily/magenta_memory_26758000.dump'),
    ('magenta_memory_26600000.sql.gz', 'psql-stdin 10 bytes'),                  # the \restrict line taken out
])
def test_each_kind_of_dump_goes_to_its_own_restore(world, shell, name, call):
    the_dumps(world)
    world.dump('magenta_memory_26758000.dump')
    script = (inner('Restore from selected backup')['shell']
              .replace('{{ selected_backup }}', f'{BACKUPS}/{name}')
              .replace(BACKUPS, str(world.backups)).replace(RESTORE_MEMORY, str(world.tmp / 'restore-memory.py')))
    assert '{{' not in script
    done = subprocess.run([shell, '-c', script], capture_output=True, text=True,
                          env={**os.environ, 'PATH': f'{world.bin}:{os.environ["PATH"]}'})
    assert done.returncode == 0, done.stderr
    assert world.calls() == [call.format(backups=world.backups)]


@pytest.mark.parametrize('shell', shells())
def test_a_file_that_is_not_what_its_name_says_fails_the_restore(world, shell):
    world.dump('magenta_memory_26600000.sql.gz', content=b'not gzip at all')
    script = (inner('Restore from selected backup')['shell']
              .replace('{{ selected_backup }}', f'{BACKUPS}/magenta_memory_26600000.sql.gz')
              .replace(BACKUPS, str(world.backups)))
    done = subprocess.run([shell, '-c', script], capture_output=True, text=True,
                          env={**os.environ, 'PATH': f'{world.bin}:{os.environ["PATH"]}'})
    assert done.returncode != 0
    assert world.calls() == []


# [[ ]], here-strings, ${x//a/b}, ${x:0:3}, source, <( ), &>, PIPESTATUS, shopt, function: none of them dash's
BASH_ONLY = re.compile(r'\[\[|<<<|\$\{\w+(?://|:[0-9])|(?:^|\s)source\s|<\(|&>|PIPESTATUS|\bshopt\b|(?:^|\s)function\s')


def shell_tasks(node):
    if isinstance(node, list):
        for n in node:
            yield from shell_tasks(n)
    elif isinstance(node, dict):
        if 'shell' in node or 'ansible.builtin.shell' in node:
            yield node
        for key in ('tasks', 'pre_tasks', 'post_tasks', 'handlers', 'block', 'rescue', 'always'):
            if key in node:
                yield from shell_tasks(node[key])


def test_no_shell_task_needs_bash_without_naming_it():
    """ansible's shell module runs /bin/sh, which is dash on Debian and Ubuntu. The restore here used [[ ]]
    from Nov 2025 (9c7abb2f): under dash both tests are "not found" and every dump goes to the wrong branch."""
    seen, wrong = 0, []
    for path in sorted(REPO.glob('**/ansible/**/*.yml')):
        if 'vault' in path.name:
            continue
        for task in shell_tasks(yaml.safe_load(path.read_text())):
            seen += 1
            sh = task.get('shell') or task.get('ansible.builtin.shell')
            text = sh if isinstance(sh, str) else (sh or {}).get('cmd', '')
            names_bash = (task.get('args') or {}).get('executable') or (isinstance(sh, dict) and sh.get('executable'))
            if BASH_ONLY.search(text) and not names_bash:
                wrong.append(f'{path.relative_to(REPO)}: {task.get("name")}: {BASH_ONLY.search(text).group(0).strip()}')
    assert seen > 30, 'the playbooks were not read'
    assert wrong == []


# ----- the step, run by ansible

def skipped(out, task):
    """ansible names a task it skips, and says so under the name."""
    after = out.split(f'TASK [{task}]', 1)[1]
    return 'skipping: [localhost]' in after.split('TASK [', 1)[0]


def cut_off_world(tmp_path):
    tasks = yaml.safe_load(PLAYBOOK.read_text())[0]['tasks']
    return World(tmp_path, tasks=[t for t in tasks if t.get('name') in CUT_OFF])


@needs_ansible
def test_what_a_cut_off_restore_left_stops_the_deploy_and_says_how_to_drop_it(tmp_path):
    world = cut_off_world(tmp_path)
    (world.state / 'unfinished').touch()
    rc, out = world.run()
    said = ' '.join(out.split())
    assert rc != 0 and not world.went_on(), out
    assert world.calls() == ['restore-memory --unfinished']              # asked, and nothing dropped
    assert '60000 messages' in said and 'nothing has been dropped' in said
    assert 'restore-memory.py --clear-unfinished' in said and 'run chapter 1 again' in said


@needs_ansible
def test_with_no_cut_off_restore_the_deploy_goes_on(tmp_path):
    world = cut_off_world(tmp_path)
    rc, out = world.run()
    assert rc == 0 and world.went_on(), out
    assert skipped(out, CUT_OFF[1])


@needs_ansible
def test_a_look_for_a_cut_off_restore_that_fails_is_not_taken_for_none(tmp_path):
    world = cut_off_world(tmp_path)
    (world.state / 'unfinished-fails').touch()
    rc, out = world.run()
    assert rc != 0 and not world.went_on(), out
    assert 'connection to server failed' in out


@needs_ansible
def test_a_memory_with_messages_is_left_alone_and_the_deploy_goes_on(world):
    the_dumps(world)
    world.count(53012)
    rc, out = world.run()
    assert rc == 0, out
    assert world.went_on() and world.calls() == []
    assert skipped(out, 'List available backups, newest first') and skipped(out, 'Prompt for backup selection')
    assert skipped(out, 'Say so when the memory starts empty on purpose')


@needs_ansible
def test_no_messages_and_no_dump_stops_the_deploy(world):
    rc, out = world.run()
    assert rc != 0
    assert 'there is no dump to restore' in out and '--start-empty' in out
    assert not world.went_on() and world.calls() == []


@needs_ansible
def test_no_messages_and_no_dump_goes_on_when_told_to_start_empty(world):
    rc, out = world.run('-e', 'memory_start_empty=true')
    assert rc == 0, out
    assert 'starting empty, as asked' in out
    assert world.went_on() and world.calls() == []


@needs_ansible
def test_told_to_start_empty_nothing_is_listed_or_asked_even_with_dumps_there(world):
    the_dumps(world)
    rc, out = world.run('-e', 'memory_start_empty=true')
    assert rc == 0, out
    assert world.went_on() and world.calls() == []
    assert skipped(out, 'List available backups, newest first') and skipped(out, 'Prompt for backup selection')


@needs_ansible
def test_a_count_that_cannot_be_read_is_not_an_empty_memory(world):
    the_dumps(world)
    (world.state / 'count-fails').touch()
    rc, out = world.run('-e', 'memory_start_empty=true')
    assert rc != 0
    assert 'connection to server failed' in out
    assert not world.went_on() and world.calls() == []
    assert 'List available backups' not in out


@needs_ansible
def test_answering_1_restores_the_newest_dump(world):
    newest = the_dumps(world)[0]
    rc, out = world.run(answer='1')
    assert rc == 0, out
    assert world.calls() == [f'restore-memory --dump {newest}', 'migrate']    # then what the code has added since
    assert f'Restored 4321 messages from {newest}' in out
    assert world.went_on()
    assert 'type it and press Enter' in out.split('TASK [Prompt for backup selection]')[0]   # said before the prompt


@needs_ansible
def test_a_whole_dump_in_daily_is_restored_from_there(world):
    whole = the_dumps(world)[1]
    rc, out = world.run(answer='2')
    assert rc == 0, out
    assert world.calls() == [f'restore-memory --dump {whole}', 'migrate']
    assert world.went_on()


@needs_ansible
@pytest.mark.parametrize('answer', ['', 's', '9'])
def test_any_answer_that_is_not_a_listed_number_stops_the_deploy(world, answer):
    the_dumps(world)
    rc, out = world.run(answer=answer)
    assert rc != 0, out
    assert 'No dump was chosen' in out and 'from 1 to 5' in out
    assert not world.went_on() and world.calls() == []


@needs_ansible
def test_a_restore_that_brings_back_no_messages_stops_the_deploy(world):
    newest = the_dumps(world)[0]
    (world.state / 'restore-brings-nothing').touch()
    rc, out = world.run(answer='1')
    assert rc != 0, out
    assert world.calls() == [f'restore-memory --dump {newest}', 'migrate']
    assert 'still has no messages' in out.replace('\n', ' ')
    assert not world.went_on()


def test_the_stop_comes_before_the_dump_and_sync_crons():
    """What the stop is for: a playbook that ends at the restore step has not yet installed the cron that dumps
    the memory, nor the one that mirrors daily/ to NearlyFreeSpeech with --delete."""
    tasks = yaml.safe_load(PLAYBOOK.read_text())[0]['tasks']
    names = [t.get('name') for t in tasks]
    step = names.index('Restore the memory from a dump, or stop')

    def job(t):
        return str((t.get('cron') or t.get('ansible.builtin.cron') or {}).get('job', ''))

    dump_cron = next(i for i, t in enumerate(tasks) if 'backup-postgres.sh' in job(t))
    sync_cron = next(i for i, t in enumerate(tasks) if 'backup-to-nfs.sh' in job(t))
    assert step < dump_cron and step < sync_cron
