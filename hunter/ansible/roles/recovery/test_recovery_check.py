"""recovery-check: each route asked through magenta-recovery itself, with a stand-in for each program, in a home of
our own. What turns it red reaches #ops, so its line carries no program's words."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

FILES = Path(__file__).resolve().parent / 'files'
KEY = 'command="/usr/local/bin/magenta-recovery --as {}",restrict,pty ssh-ed25519 AAAA {}\n'
GATES = {'openrouter': '.pi/agent/extensions/recovery-gate.ts', 'subscription': '.claude/settings.json'}


def program(path, script):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('#!/bin/bash\n' + script)
    path.chmod(0o755)


@pytest.fixture
def home(tmp_path):
    for d in ('.config/magenta', '.ssh', '.pi/agent/extensions', '.claude'):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / '.config/magenta/openrouter_key').write_text('or-secret')
    (tmp_path / '.config/magenta/claude_token').write_text('cc-secret')
    for gate in GATES.values():
        (tmp_path / gate).write_text('its permissions')
    (tmp_path / '.ssh/authorized_keys').write_text('# people\n' + KEY.format('a', 'a') + KEY.format('b', 'b'))
    says = 'printf "%s\\n" "$@" > "$HOME/{0}.args"; [ -n "${1}" ] || exit 9; echo READY\n'
    program(tmp_path / '.local/pi/bin/pi', says.format('pi', '{OPENROUTER_API_KEY:-}'))
    program(tmp_path / '.local/bin/claude', says.format('claude', '{CLAUDE_CODE_OAUTH_TOKEN:-}'))
    program(tmp_path / 'bin/tmux', 'exit 0\n')
    return tmp_path


def check(home, **env):
    done = subprocess.run(['bash', str(FILES / 'recovery-check')], capture_output=True, text=True, env={
        **os.environ, 'PATH': f'{home}/bin:{os.environ["PATH"]}', 'RECOVERY_HOME': str(home),
        'RECOVERY_SESSION': str(FILES / 'magenta-recovery'), 'RECOVERY_AGAIN': '0', **env})
    [line] = done.stdout.splitlines()
    assert 'secret' not in done.stdout + done.stderr
    return done.returncode, dict(part.split('=', 1) for part in line.split(' '))


def test_green_when_both_routes_and_the_terminal_answer(home):
    code, said = check(home)
    assert code == 0
    assert said == {'openrouter': 'ok', 'subscription': 'ok', 'tmux': 'ok', 'keys': '2', 'issue': 'off', 'log': 'off'}
    pi, claude = (home / 'pi.args').read_text().splitlines(), (home / 'claude.args').read_text().splitlines()
    assert '--no-session' in pi and '--no-tools' in pi and 'openrouter/anthropic/claude-opus-5.5' in pi
    assert '--no-session-persistence' in claude and claude[claude.index('--tools') + 1] == ''


@pytest.mark.parametrize('route, where', [('openrouter', '.local/pi/bin/pi'), ('subscription', '.local/bin/claude')])
@pytest.mark.parametrize('script, word', [
    ('echo "401 or-secret cc-secret"; exit 1\n', 'failed(exit-1)'), ('echo sorry\n', 'wrong-answer'),
    ('echo "Answer with the one word READY"\n', 'wrong-answer'),
    ('sleep 30\n', 'no-answer-in-1s')])
def test_red_when_a_route_does_not_answer_and_the_other_still_counts(home, route, where, script, word):
    program(home / where, script)
    code, said = check(home, RECOVERY_LIMIT='1')
    assert code == 1 and said.pop(route) == word
    assert [said[k] for k in ('openrouter', 'subscription') if k in said] == ['ok']


@pytest.mark.parametrize('route', GATES)
def test_red_when_a_route_has_lost_its_permissions_though_it_answers(home, route):
    (home / GATES[route]).unlink()
    code, said = check(home)
    assert code == 1 and said[route] == 'no-gate'
    assert [said[r] for r in GATES if r != route] == ['ok']


def test_the_gates_are_where_the_role_puts_them():
    tasks = (FILES.parent / 'tasks/main.yml').read_text()
    assert 'dest: extensions/recovery-gate.ts' in tasks and 'dest: settings.json' in tasks
    assert '/home/recovery/.pi/agent/{{ item.dest }}' in tasks and '/home/recovery/.claude/{{ item.dest }}' in tasks


def test_one_bad_minute_is_asked_again(home):
    program(home / '.local/pi/bin/pi', '[ -e "$HOME/tried" ] || { touch "$HOME/tried"; exit 1; }\necho READY\n')
    assert check(home)[0] == 0


def test_red_without_the_program_the_key_the_terminal_or_anyone_to_open_it(home):
    shutil.move(home / '.local/bin/claude', home / 'gone')
    assert check(home)[1]['subscription'] == 'failed(exit-127)'
    shutil.move(home / 'gone', home / '.local/bin/claude')
    (home / '.config/magenta/openrouter_key').unlink()
    assert check(home)[1]['openrouter'] == 'failed(exit-1)'
    (home / '.config/magenta/openrouter_key').write_text('or-secret')
    program(home / 'bin/tmux', 'exit 1\n')
    assert check(home)[1]['tmux'] == 'failed'
    program(home / 'bin/tmux', 'exit 0\n')
    (home / '.ssh/authorized_keys').write_text('# nobody\n')
    code, said = check(home)
    assert code == 1 and said['keys'] == '0'


def test_says_whether_an_issue_and_the_log_are_set_up(home):
    (home / '.config/magenta/alert_github_token').write_text('gh-secret')
    (home / '.config/magenta/log_kept').write_text('yes\n')
    code, said = check(home)
    assert code == 0 and said['issue'] == 'on' and said['log'] == 'on'


@pytest.mark.parametrize('asked', ['--check openrouter', 'check', 'openrouter --check'])
def test_a_login_cannot_ask_for_the_check(home, asked):
    """What a person's ssh carries is words, and none of them is this."""
    done = subprocess.run(['bash', str(FILES / 'magenta-recovery'), '--as', 'a'], capture_output=True, text=True,
                          env={**os.environ, 'HOME': str(home), 'SSH_ORIGINAL_COMMAND': asked})
    assert done.returncode == 2 and not (home / 'pi.args').exists()
