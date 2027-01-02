"""remove-agent-volumes.sh: of the unused Docker volumes, only the branches agent's go. docker is a stand-in on PATH,
its volumes folders under tmp_path, so nothing here touches a real one."""

import os
import subprocess
from pathlib import Path

import pytest

from test_cron_health_stages import PLAYBOOK

SCRIPT = Path(__file__).parent.parent / 'remove-agent-volumes.sh'
DOCKER = r'''#!/bin/bash
case "$1 $2" in
  "volume ls") [ "$*" = "volume ls -q --filter dangling=true" ] || exit 9; ls "$VOLS" ;;
  "volume inspect") v="${@: -1}"; [ "$v" = "$NO_MOUNTPOINT" ] || echo "$VOLS/$v/_data" ;;
  "volume rm") [ $# = 3 ] || exit 9; [ "$3" = "$IN_USE" ] && exit 1; rm -r "${VOLS:?}/$3" ;;
  *) echo "unexpected: $*" >> "$VOLS/../unexpected"; exit 9 ;;
esac
'''


@pytest.fixture
def vols(tmp_path):
    (tmp_path / 'bin').mkdir()
    (tmp_path / 'bin/docker').write_text(DOCKER)
    (tmp_path / 'bin/docker').chmod(0o755)
    (tmp_path / 'vols').mkdir()
    return tmp_path / 'vols'


def volume(vols, n, *holds, name=None):
    name = name or f'{n:064x}'
    (vols / name / '_data').mkdir(parents=True)
    for h in holds:
        (vols / name / '_data' / h).mkdir()
    return name


def run(vols, **env):
    done = subprocess.run([str(SCRIPT)], capture_output=True, text=True, check=True, env={
        **os.environ, 'PATH': f'{vols.parent}/bin:{os.environ["PATH"]}', 'VOLS': str(vols), **env})
    assert not (vols.parent / 'unexpected').exists()
    return done.stdout.strip(), sorted(p.name for p in vols.iterdir())


def test_what_maybelle_had_on_25_december(vols):
    n = iter(range(1, 999))
    for _ in range(109):
        volume(vols, next(n), 'cache')
    for _ in range(103):
        volume(vols, next(n), 'caches', 'workspace')
    for _ in range(6):
        volume(vols, next(n))
    keep = sorted([volume(vols, next(n), 'dump.rdb'),
                   volume(vols, next(n), 'config.xml', 'copy_reference_file.log', '.groovy', 'workspace'),
                   volume(vols, next(n), 'config.xml', 'copy_reference_file.log', '.gitconfig', '.groovy')])
    said, left = run(vols)
    assert left == keep
    assert said.startswith("Old agent volumes: 218 removed, 0 would not go, 3 unused ones that are not the agent's kept: ")
    assert run(vols)[0].startswith('Old agent volumes: 0 removed')


@pytest.mark.parametrize('holds', [('cache', 'secrets'), ('caches', 'workspace', 'jobs'), ('workspace',), ('.cache',),
                                   ('cache', '.hidden'), ('caches workspace',), ('caches',)])
def test_anything_more_or_other_stays(vols, holds):
    name = volume(vols, 1, *holds)
    assert run(vols)[1] == [name]


def test_a_named_volume_stays_even_empty(vols):
    names = sorted([volume(vols, 0, name='glitchtip_data'), volume(vols, 0, 'cache', name='builds')])
    assert run(vols)[1] == names


def test_one_that_cannot_be_read_is_not_empty(vols):
    gone, nowhere = volume(vols, 1), volume(vols, 2)
    (vols / gone / '_data').rmdir()
    assert run(vols, NO_MOUNTPOINT=nowhere)[1] == sorted([gone, nowhere])


def test_one_docker_will_not_let_go_is_said(vols):
    busy = volume(vols, 1, 'cache')
    said, left = run(vols, IN_USE=busy)
    assert left == [busy] and '0 removed, 1 would not go' in said


def test_none_at_all(vols):
    assert run(vols)[0] == "Old agent volumes: 0 removed, 0 would not go, 0 unused ones that are not the agent's kept"


def test_the_deploy_runs_it_last_and_the_agent_leaves_no_more():
    tasks = [t for play in PLAYBOOK for t in play.get('tasks', [])]
    names = [t.get('name') for t in tasks]
    assert names.index('Remove the volumes old branches agents left behind') > names.index('The branches agent')
    agent = tasks[names.index('The branches agent')]['docker_container']
    assert agent['keep_volumes'] is False
