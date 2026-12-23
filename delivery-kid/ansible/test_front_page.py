"""delivery-kid's front page goes to Rabbithole, and the rest of the host stays the service's.

The Caddyfile is the playbook's own (the "Configure Caddy" task), filled in as ansible fills it and
run by the Caddy the playbook installs (caddy_version). Nothing here reads the Caddyfile as text and
guesses what Caddy makes of it: the questions go to a running Caddy, as a browser's would.

    python -m pytest -q delivery-kid/ansible/test_front_page.py

Caddy is taken from PATH when it is there at that version; otherwise its release is fetched once
into ~/.cache/maybelle-config-tests, checked against the release's own SHA-512 list as the playbook
checks its .deb.
"""
import hashlib
import http.client
import io
import os
import shutil
import socket
import subprocess
import tarfile
import time
import urllib.request
from pathlib import Path

import jinja2
import pytest
import yaml

PLAYBOOK = Path(__file__).with_name('playbook.yml')
RELEASES = 'https://github.com/caddyserver/caddy/releases/download'
HOME = 'https://pickipedia.xyz/rabbithole/'
CID = 'bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi'


def play():
    return yaml.safe_load(PLAYBOOK.read_text())[0]


def caddy_binary(version):
    """A Caddy at the playbook's version: the one on PATH, or its release, fetched once and checked."""
    found = shutil.which('caddy')
    if found and f'v{version} ' in subprocess.run([found, 'version'], capture_output=True, text=True).stdout + ' ':
        return found
    cache = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache')) / 'maybelle-config-tests'
    binary = cache / f'caddy-{version}'
    if binary.exists():
        return str(binary)
    name = f'caddy_{version}_linux_amd64.tar.gz'
    sums = urllib.request.urlopen(f'{RELEASES}/v{version}/caddy_{version}_checksums.txt', timeout=60).read().decode()
    wanted = next(line.split()[0] for line in sums.splitlines() if line.split()[-1] == name)
    blob = urllib.request.urlopen(f'{RELEASES}/v{version}/{name}', timeout=300).read()
    assert hashlib.sha512(blob).hexdigest() == wanted, f'{name} is not what its release says it is'
    cache.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        member = tar.extractfile('caddy')
        partial = cache / f'.caddy-{version}.{os.getpid()}'
        partial.write_bytes(member.read())
    partial.chmod(0o755)
    partial.rename(binary)   # whole or not there: two runs at once mustn't meet half a file
    return str(binary)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@pytest.fixture(scope='module')
def host(tmp_path_factory):
    """The playbook's Caddy site, running here: 'host:port' of what is delivery-kid.pickipedia.xyz there."""
    the_play = play()
    version = the_play['vars']['caddy_version']
    caddy = caddy_binary(version)
    task = next(t for t in the_play['tasks'] if t.get('name') == 'Configure Caddy')
    site, gateway, admin = free_port(), free_port(), free_port()
    hashed = subprocess.run([caddy, 'hash-password', '--plaintext', 'not the password'],
                            capture_output=True, text=True, check=True).stdout.strip()
    # The names become plain-http addresses on this machine, so Caddy asks nobody for a certificate.
    # Everything else is the playbook's own.
    said = dict(the_play['vars'],
                domain_name=f'http://127.0.0.1:{site}', legacy_domain_name=f'http://localhost:{site}',
                ipfs_gateway_domain=f'http://127.0.0.1:{gateway}', legacy_ipfs_gateway_domain=f'http://localhost:{gateway}',
                ipfs_admin_domain=f'http://127.0.0.1:{admin}', ipfs_admin_password_hash=hashed)
    caddyfile = jinja2.Environment(undefined=jinja2.StrictUndefined).from_string(task['copy']['content']).render(said)
    where = tmp_path_factory.mktemp('caddy')
    (where / 'Caddyfile').write_text('{\n\tadmin off\n\tauto_https off\n}\n' + caddyfile)
    env = dict(os.environ, XDG_DATA_HOME=str(where / 'data'), XDG_CONFIG_HOME=str(where / 'config'))
    running = subprocess.Popen([caddy, 'run', '--config', str(where / 'Caddyfile'), '--adapter', 'caddyfile'],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(100):
            if running.poll() is not None:
                raise AssertionError('Caddy refused the playbook\'s Caddyfile:\n' + running.stdout.read())
            try:
                socket.create_connection(('127.0.0.1', site), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError('Caddy never listened')
        yield f'127.0.0.1:{site}'
    finally:
        running.terminate()
        running.wait(timeout=10)


def ask(host, path):
    """One GET, following nothing: (status, Location, body)."""
    conn = http.client.HTTPConnection(host, timeout=10)
    try:
        conn.request('GET', path)
        answer = conn.getresponse()
        return answer.status, answer.getheader('Location'), answer.read().decode()
    finally:
        conn.close()


@pytest.mark.parametrize('path, to', [
    ('/', HOME + '?feed'),
    ('/index.html', HOME + '?feed'),
    # A search has no address in Rabbithole yet: it lands on the front of the deliveries.
    ('/?q=reuben', HOME + '?feed'),
    ('/?shelf=video', HOME + '?feed=video'),
    ('/?shelf=blue-railroad', HOME + '?feed=blue-railroad'),
    (f'/?v={CID}', HOME + f'?v={CID}'),
    (f'/?v={CID}&t=1:05', HOME + f'?v={CID}&t=1:05'),
    # A release says more than a shelf, as it did on the old page.
    (f'/?shelf=video&v={CID}', HOME + f'?shelf=video&v={CID}'),
])
def test_the_front_page_is_rabbitholes(host, path, to):
    status, location, _ = ask(host, path)
    assert (status, location) == (302, to)


def test_the_front_page_goes_where_the_playbook_says():
    assert play()['vars']['rabbithole_home'] == HOME


@pytest.mark.parametrize('path', [
    '/health', '/download/' + CID + '/audio', '/peaks/' + CID, '/local-pins', '/releases',
    '/webseed/' + CID + '/a-record/01.flac',
    '/ticket-stubs/claim',
])
def test_the_service_keeps_its_paths(host, path):
    # Nothing is listening behind Caddy here, so a path that is still handed on answers 502.
    # A redirect, or Caddy's own plain line, would mean the front page's rule had taken it.
    status, location, _ = ask(host, path)
    assert (status, location) == (502, None)


@pytest.mark.parametrize('path', ['/app/main.js', '/vendor/hls.min.js', '/favicon.svg', '/anything-else', '/rabbithole/'])
def test_the_old_pages_files_are_nobodys(host, path):
    status, location, body = ask(host, path)
    assert (status, location, body) == (200, None, 'delivery-kid pinning service')


def test_the_audit_is_still_a_file(host):
    # /audit-latest.json is read from /var/lib/delivery-kid-audit, which isn't on this machine: 404, from
    # the file server and not from the front page's rule.
    status, location, _ = ask(host, '/audit-latest.json')
    assert (status, location) == (404, None)


def test_nothing_copies_a_front_end_to_the_box():
    the_play = play()
    assert not (PLAYBOOK.parent.parent / 'frontend').exists()
    assert '/var/www/delivery-kid' not in next(t for t in the_play['tasks'] if t.get('name') == 'Configure Caddy')['copy']['content']
    gone = [t for t in the_play['tasks'] if t.get('file', {}).get('path') == '/var/www/delivery-kid']
    assert [t['file']['state'] for t in gone] == ['absent']
