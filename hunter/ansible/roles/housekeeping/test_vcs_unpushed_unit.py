"""The unpushed-work job's sandbox, read from the deploy logic itself (tasks/main.yml, maybelle.yml).

The job runs as root over directories every container can write (re, docs-tests-qa, 28 Nov 2026), so
systemd holds it to reading anything and writing one directory (magent, 5 Dec). Three things must agree,
and nothing at run time would say so if they drifted apart:

* the unit lets it write its output's parent: it swaps a finished backup in by renaming backup.part to
  backup, which writes their parent, so a sandbox allowing only the output itself fails at the last step;
* that parent is its own, not /opt/magenta, which every home sits in;
* maybelle pulls from where the job writes.
"""

import importlib.util
import shlex
import subprocess
from pathlib import Path

import yaml

ROLE = Path(__file__).parent
REPO = ROLE.parents[3]
spec = importlib.util.spec_from_file_location('vcs_unpushed', ROLE / 'files' / 'vcs-unpushed.py')
vcs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vcs)


def tasks():
    return yaml.safe_load((ROLE / 'tasks' / 'main.yml').read_text())


def task(name):
    return next(t for t in tasks() if t.get('name') == name)


def service():
    """The unit's [Service] settings: {key: [each value given, in order]}."""
    found, section = {}, None
    for line in task('Unpushed-work service')['copy']['content'].splitlines():
        line = line.strip()
        if line.startswith('['):
            section = line
        elif section == '[Service]' and line and not line.startswith('#'):
            key, _, value = line.partition('=')
            found.setdefault(key, []).append(value)
    return found


def argument(name):
    args = shlex.split(service()['ExecStart'][0])
    return Path(args[args.index(name) + 1])


def test_it_may_write_only_its_outputs_parent():
    out, base = argument('--out'), argument('--base-dir')
    assert service()['ProtectSystem'] == ['strict']
    assert [Path(p) for v in service()['ReadWritePaths'] for p in v.split()] == [out.parent]
    assert out.parent != base, 'the swap would need /opt/magenta itself writable, where every home sits'


def test_its_own_directory_is_made_for_it_and_root_s_alone():
    made = task("The unpushed-work backup's own directory, root's alone")['file']
    assert (Path(made['path']), made['state'], made['owner'], made['mode']) == \
        (argument('--out').parent, 'directory', 'root', '0700')


def test_of_roots_powers_it_keeps_only_reading():
    unit = service()
    assert unit['CapabilityBoundingSet'] == ['CAP_DAC_READ_SEARCH']
    assert unit['NoNewPrivileges'] == ['yes']
    assert unit['PrivateNetwork'] == ['yes']
    assert unit['ProtectHome'] == ['yes']
    assert unit['PrivateTmp'] == ['yes']


def test_maybelle_pulls_from_where_it_writes():
    playbook = (REPO / 'maybelle' / 'ansible' / 'maybelle.yml').read_text()
    pulls = [line for line in playbook.splitlines() if 'rsync' in line and 'hunter.cryptograss.live:' in line
             and 'vcs' in line]
    assert len(pulls) == 1
    source = pulls[0].split('hunter.cryptograss.live:')[1].split()[0]
    assert source == f'{argument("--out")}/'


def test_its_own_directory_is_not_taken_for_a_home(tmp_path):
    """The job walks every directory under the base as a container. Its own directory sits there now:
    walking it would back the backup up."""
    base = tmp_path / 'opt'
    out = base / argument('--out').relative_to(argument('--base-dir'))
    (out / 'emergent-re' / 're' / 'workspace__red').mkdir(parents=True)
    (out.parent / (out.name + '.part')).mkdir()
    (base / 'justin' / 'home' / 'workspace').mkdir(parents=True)
    assert [h[0] for h in vcs.homes(base)] == ['justin']
    assert vcs.run(base, out) == {}


def committed_on_no_remote(repo):
    repo.mkdir(parents=True)
    for args in (['init', '-q', '-b', 'main'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q',
                                                '--allow-empty', '-m', 'only here']):
        subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True)


def test_a_container_named_like_the_output_is_still_kept(tmp_path):
    """Its own directory is skipped by where it is, not by its name: a container called "backup" is
    somebody's, and its work is kept (re, 5 Dec, who found the old by-name skip passing it over)."""
    base = tmp_path / 'opt'
    out = base / argument('--out').relative_to(argument('--base-dir'))
    for container in (out.name, out.name + '.part', 'justin'):
        committed_on_no_remote(base / container / 'home' / 'workspace' / 'r')
    found = vcs.run(base, out)
    assert sorted(found) == sorted(f'{c}/magent/workspace/r' for c in (out.name, out.name + '.part', 'justin'))


def test_an_output_beside_the_homes_is_still_not_walked(tmp_path):
    """The old layout, the output directly under the base, holding what looks like a home: still its own."""
    base = tmp_path / 'opt'
    committed_on_no_remote(base / 'justin' / 'home' / 'workspace' / 'r')
    out = base / 'vcs-backup'
    committed_on_no_remote(out / 'home' / 'workspace' / 'r')
    assert sorted(vcs.run(base, out)) == ['justin/magent/workspace/r']


def test_the_deploy_runs_it_once_and_checks_what_it_wrote():
    """A container could not stand in for the system-call filter or the namespaces: the deploy runs the job
    in its sandbox, after the unit is in place, and fails unless the manifest is new (re's review, 5 Dec)."""
    names = [t.get('name') for t in tasks()]
    run = names.index('The unpushed-work job, once, in its sandbox')
    assert names.index('Unpushed-work service') < names.index('Enable the housekeeping timers') < run
    assert tasks()[run]['command'] == 'systemctl start hunter-vcs-unpushed.service'
    check = tasks()[run + 1]
    assert check['stat']['path'] == str(argument('--out') / 'manifest.json')
