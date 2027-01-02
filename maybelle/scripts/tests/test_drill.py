"""A drill (shared/ansible/drill.yml): what it leaves out stays complete as the playbooks grow, and the scripts
that start one can't be pointed at a live server."""

import os
import re
import subprocess
from pathlib import Path

import jinja2
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
DRILL = yaml.safe_load((ROOT / 'shared/ansible/drill.yml').read_text())
FENCE = ROOT / 'shared/ansible/roles/drill-fence'
PLAYBOOK = (ROOT / 'maybelle/ansible/maybelle.yml').read_text()

# --- every secret is emptied, or kept for a reason ---

KEPT = {
    # Only ever used on the box itself, or between the drill's own two
    'memory_lane_postgres_password', 'postgres_password', 'memory_lane_preview_db_password',
    'memory_lane_django_secret_key', 'memory_lane_recovery_public_key', 'memory_lane_merge_key',
    'ingest_api_key', 'jenkins_admin_password', 'jenkins_reporter_password', 'code_server_password',
    'glitchtip_postgres_password', 'glitchtip_secret_key', 'glitchtip_admin_password',
    'glitchtip_dsn_fetch_password', 'glitchtip_dsn_password_hash_result', 'glitchtip_dsn_fetch_password_hashed',
    'magent_runner_key', 're_runner_key', 'blu_runner_key', 'faces_api_key', 'recovery_log_private_key',
    'recovery_log_public_key', 'githouse_device_signer_key',
    # maybelle's way to the drill's hunter; the live boxes that take it are behind the fence
    'hunter_root_ssh_key',
    # Written into the wiki's settings for a build; the wiki's server is behind the fence
    'pickipedia_secret_key', 'pickipedia_upgrade_key', 'pickipedia_oauth_secret_key', 'pickipedia_db_password',
    # Models: an emergent has to answer one wake for the drill to pass. They write nowhere
    'model_openrouter_api_key', 'magent_openrouter_api_key', 'whirly_openrouter_api_key',
    'recovery_openrouter_api_key', 'claude_code_oauth_token', 'magent_claude_code_oauth_token',
    'recovery_claude_code_oauth_token',
    # Reading the chain
    'ALCHEMY_API_KEY', 'INFURA_API_KEY',
    # Not secrets: made in the play, or a name that only looks like one
    'magent_key', 'whirly_model_key', 'openrouter_key', 'subscription_token', 'memory_lane_merge_key_file',
    'ssh_announce_key_group', 'ssh_announce_machine_key', 'githouse_key', 'scrubber_secrets_file',
    'memory_lane_env', 'whirly_mail_env', 'ssl_key_path', 'keys_only',
}
SECRET = re.compile(r'key|token|password|secret|jwt|_env$|client_id|telnyx|fastmail', re.I)


def sources():
    for where in ('maybelle/ansible', 'hunter/ansible', 'shared/ansible/roles'):
        for path in sorted((ROOT / where).rglob('*')):
            if path.is_file() and path.suffix in ('.yml', '.j2') and 'tests' not in path.parts and path.name != 'vault.yml':
                yield path


def asked_for():
    """{name: file} of every variable named like a secret that the playbooks, roles and templates ask for."""
    found = {}
    for path in sources():
        text = path.read_text()
        said = re.findall(r'\{\{.*?\}\}|\{%.*?%\}', text, re.S)
        said += ['{{ %s }}' % line for line in re.findall(r'^\s*when: ([^"\'>|].*)$', text, re.M)]
        for piece in said:
            try:
                tokens = [t for t in jinja2.Environment().lex(piece) if t[1] != 'whitespace']
            except jinja2.TemplateSyntaxError:
                continue    # a shell's own braces
            for before, (_, kind, name), after in zip([(0, '', '')] + tokens, tokens, tokens[1:]):
                if kind == 'name' and before[2] not in ('.', '|', 'set', 'for') and after[2] != '=' and SECRET.search(name):
                    found.setdefault(name, str(path.relative_to(ROOT)))
    return found


def test_every_secret_the_playbooks_ask_for_is_emptied_or_kept_for_a_reason():
    unsaid = {n: f for n, f in asked_for().items() if n not in DRILL and n not in KEPT}
    assert not unsaid, f'neither in shared/ansible/drill.yml nor in KEPT here: {unsaid}'


def test_the_ones_that_matter_are_seen_at_all():
    assert {'nfs_ssh_key', 'jenkins_github_ssh_key', 'pinata_jwt', 'maybelle_env', 'DISCORD_BOT_TOKEN',
            'memory_lane_webpush_vapid_key', 'PICKIPEDIA_BOT_PASSWORD'} <= set(asked_for())


def test_each_emergents_wiki_password_is_emptied():
    """Looked up by name (<emergent>_pickipedia_bot_password), so the search above can't see them."""
    hunter = yaml.safe_load((ROOT / 'hunter/ansible/inventory.yml').read_text())['all']['vars']
    names = [e['name'] for u in hunter['users'] for e in u.get('emergents', [])]
    assert names and all(DRILL.get(f'{n}_pickipedia_bot_password') == '' for n in names), names


def test_what_it_empties_is_empty():
    assert DRILL.pop('drill') is True
    assert set(DRILL.values()) == {''}
    DRILL['drill'] = True


# --- every cron says whether it writes outside the box ---

STAYS_IN = {
    'pull hunter vcs backup', 'pull githouse keys from hunter', 'postgres bi-hourly backup',
    'memory-lane stamp blockheights', 'vault password sweep', 'check hunter disk', 'check maybelle disks',
}


def crons():
    for task in yaml.safe_load(PLAYBOOK)[0]['tasks']:
        for module in ('cron', 'ansible.builtin.cron'):
            if module in task and task[module].get('state') != 'absent':
                yield task[module]


def test_every_cron_on_maybelle_is_left_out_of_a_drill_or_known_to_stay_in():
    for cron in crons():
        assert cron.get('state') == '{{ writes_outside }}' or cron['name'] in STAYS_IN, \
            f"{cron['name']}: give it state writes_outside, or add it to STAYS_IN here if it stays on the box"


def test_the_ones_that_publish_and_back_up_are_left_out():
    left_out = {c['name'] for c in crons() if c.get('state') == '{{ writes_outside }}'}
    assert {'deploy to nfs', 'deploy pickipedia to vps', 'offsite backup to nfs', 'offsite backup',
            'memory-lane run due tasks', 'delivery-kid audit'} <= left_out


# --- the fence ---

@pytest.mark.parametrize('playbook,section', [('maybelle/ansible/maybelle.yml', 'pre_tasks'), ('hunter/ansible/playbook.yml', 'tasks')])
def test_the_fence_is_the_first_thing_a_drill_does(playbook, section):
    play = yaml.safe_load((ROOT / playbook).read_text())[0]
    assert play['vars']['drill'] is False
    first = play[section][0]
    assert first['include_role']['name'] == 'drill-fence' and first['when'] == 'drill | bool'


def test_the_fence_names_every_live_address():
    env = jinja2.Environment()
    env.tests['search'] = lambda value, pattern: re.search(pattern, value) is not None
    defaults = yaml.safe_load((FENCE / 'defaults/main.yml').read_text())
    text = env.from_string((FENCE / 'templates/drill-fence.nft.j2').read_text()).render(
        drill_fence_live=defaults['drill_fence_addresses'])
    four = re.search(r'set live4 \{.*?elements = \{(.*?)\}', text, re.S).group(1)
    assert {a.strip() for a in four.split(',')} == {a for a in defaults['drill_fence_addresses'] if ':' not in a}
    assert '2a01:4ff:1f0:9ea2::1' in text.split('set live6')[1]


# --- the scripts ---

def chapter_1(tmp_path, *args):
    (tmp_path / 'bin').mkdir(exist_ok=True)
    for name in ('ssh', 'mosh', 'scp'):
        (tmp_path / 'bin' / name).write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/called\nexit 1\n')
        (tmp_path / 'bin' / name).chmod(0o755)
    (tmp_path / 'pw').write_text('x')
    done = subprocess.run(['bash', str(ROOT / 'maybelle/scripts/maybelle-chapter-1.sh'), *args], capture_output=True, text=True,
                          env={**os.environ, 'PATH': f'{tmp_path}/bin:{os.environ["PATH"]}',
                               'ANSIBLE_VAULT_PASSWORD_FILE': str(tmp_path / 'pw')})
    called = tmp_path / 'called'
    return done, called.read_text() if called.exists() else ''


@pytest.mark.parametrize('args', [
    ('--drill', '192.0.2.7'),                               # no volume
    ('--volume', '105000000'),                              # no server
    ('--drill', 'maybelle.pickipedia.xyz', '--volume', '105000000'),   # a name, which could be the live one's
    ('--drill', '192.0.2.7', '--volume', '104062902'),      # the live volume
])
def test_a_drill_half_said_reaches_nothing(tmp_path, args):
    done, called = chapter_1(tmp_path, *args)
    assert done.returncode == 1 and called == '', done.stdout


def test_a_drill_goes_to_its_own_server_and_volume(tmp_path):
    done, called = chapter_1(tmp_path, '--ssh', '--drill', '192.0.2.7', '--volume', '105000000')
    assert 'root@192.0.2.7' in called and 'maybelle.pickipedia.xyz' not in called
    assert '/mnt/HC_Volume_105000000' in called and '104062902' not in called


def remote_half(tmp_path, drill, marker=False, jenkins=False):
    """The start of what chapter 1 runs on the server, up to the volume; (exit code, what it said, marked?)."""
    text = (ROOT / 'maybelle/scripts/maybelle-chapter-1.sh').read_text()
    body = text[text.index('DRILL="__DRILL__"'):text.index('# Mount volume if not already mounted\n')]
    mark, home = tmp_path / 'mark', tmp_path / 'jenkins_home'
    if marker:
        mark.write_text('')
    if jenkins:
        home.mkdir()
    body = (body.replace('__DRILL__', drill).replace('/etc/cryptograss-drill', str(mark))
            .replace('/var/jenkins_home', str(home)).replace('read -r _ 2>/dev/null </dev/tty', 'true'))
    done = subprocess.run(['bash', '-ec', 'cleanup_secrets() { echo cleaned; }\n' + body], capture_output=True, text=True)
    return done.returncode, done.stdout, mark.exists()


def test_a_new_server_is_marked_as_the_drills(tmp_path):
    assert remote_half(tmp_path, '192.0.2.7') == (0, '', True)


def test_a_drill_refuses_a_server_that_already_runs_jenkins(tmp_path):
    code, said, marked = remote_half(tmp_path, '192.0.2.7', jenkins=True)
    assert code == 1 and "isn't a drill's" in said and said.startswith('cleaned') and not marked


def test_a_drill_can_be_run_again_on_its_own_server(tmp_path):
    assert remote_half(tmp_path, '192.0.2.7', marker=True, jenkins=True)[0] == 0


def test_an_ordinary_deploy_refuses_a_drills_server(tmp_path):
    code, said, _ = remote_half(tmp_path, '', marker=True)
    assert code == 1 and "is a drill's" in said


def test_an_ordinary_deploy_marks_nothing(tmp_path):
    assert remote_half(tmp_path, '', jenkins=True) == (0, '', False)


def test_hunters_drill_goes_to_the_drills_maybelle_only(tmp_path):
    (tmp_path / 'ssh').write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/called\ncat > /dev/null\n')
    (tmp_path / 'ssh').chmod(0o755)
    env = {**os.environ, 'PATH': f'{tmp_path}:{os.environ["PATH"]}', 'ANSIBLE_VAULT_PASSWORD': 'x'}
    script = str(ROOT / 'maybelle/scripts/deploy-hunter-remote.py')
    subprocess.run(['python3', script, '--drill', '192.0.2.7'], input='y\n', text=True, env=env, capture_output=True, check=True)
    called = (tmp_path / 'called').read_text()
    assert 'root@192.0.2.7 test -e /etc/cryptograss-drill && ' in called and '--fresh-host' in called
    assert 'maybelle.pickipedia.xyz' not in called
    done = subprocess.run(['python3', script, '--drill'], input='y\n', text=True, env=env, capture_output=True)
    assert done.returncode != 0 and (tmp_path / 'called').read_text() == called


def test_a_drill_tells_magenta_and_pickipedia_nothing(tmp_path):
    (tmp_path / 'mark').write_text('')
    (tmp_path / 'curl').write_text(f'#!/bin/sh\ntouch {tmp_path}/called\n')
    (tmp_path / 'curl').chmod(0o755)
    env = {**os.environ, 'DRILL_MARKER': str(tmp_path / 'mark'), 'PATH': f'{tmp_path}:{os.environ["PATH"]}'}
    done = subprocess.run(['bash', str(ROOT / 'maybelle/scripts/report-deploy.sh'), 'maybelle', 'started'], env=env,
                          capture_output=True, text=True)
    assert done.returncode == 0 and 'A drill' in done.stdout and not (tmp_path / 'called').exists()
    done = subprocess.run(['python3', str(ROOT / 'maybelle/scripts/post-deploy-log.py'), 'maybelle', 'later', '/nonexistent',
                           '--vault-password-file', '/nonexistent'], env=env, capture_output=True, text=True)
    assert done.returncode == 0 and 'A drill' in done.stdout
