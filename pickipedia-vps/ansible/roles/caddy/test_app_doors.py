"""The wiki's Caddy serves Rabbithole at its three doors, and everything else is still the wiki's.

/rabbithole/ is the app; /bacon is the app too (one shell); and /delivery-kid is the app at the deliveries
(Justin, #rabbithole, 15 Dec 2026: "let's also alias pickipedia.xyz/delivery-kid to it"). The Caddyfile is
the role's own ("Create Caddyfile"), filled in as ansible fills it and run by the Caddy the role installs
(caddy_version): the questions go to a running Caddy, as a browser's would.

    python -m pytest -q pickipedia-vps/ansible/roles/caddy/test_app_doors.py

Three things in it are this machine's and not the box's, each swapped for a stand-in after checking it is
there to swap: the app's build (/var/www/rabbithole/dist, here a folder with an index.html that says so),
the wiki's container (127.0.0.1:8080, here a port nobody listens on, so what is handed to the wiki answers
502), and the log's folder. Caddy itself comes as delivery-kid's front-page test fetches it.
"""
import http.client
import importlib.util
import os
import socket
import subprocess
import time
from pathlib import Path

import jinja2
import pytest
import yaml

ROLE = Path(__file__).parent
REPO = ROLE.parents[3]
APP = 'the app, as built'
CARD = "the app's card template, as built"
DELIVERIES_CARD = "the deliveries' card template, as built"


def caddy_binary(version):
    """The Caddy delivery-kid's front-page test fetches and checks: one way to get one, kept there."""
    spec = importlib.util.spec_from_file_location('dk_front_page', REPO / 'delivery-kid/ansible/test_front_page.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.caddy_binary(version)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def swap(text, was, now, least=1):
    assert text.count(was) >= least, f'the Caddyfile no longer says {was!r} {least} times: this test needs another look'
    return text.replace(was, now)


@pytest.fixture(scope='module')
def host(tmp_path_factory):
    """The role's Caddy site, running here: 'host:port' of what is pickipedia.xyz there."""
    version = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())['caddy_version']
    caddy = caddy_binary(version)
    task = next(t for t in yaml.safe_load((ROLE / 'tasks/main.yml').read_text()) if t.get('name') == 'Create Caddyfile')
    where = tmp_path_factory.mktemp('caddy')
    dist = where / 'dist'
    dist.mkdir()
    (dist / 'index.html').write_text(APP)
    (dist / 'rabbithole.html').write_text(CARD)
    (dist / 'delivery-kid.html').write_text(DELIVERIES_CARD)
    (dist / 'assets').mkdir()
    (dist / 'assets' / 'main.js').write_text('a file of the app')
    site, nobody = free_port(), free_port()
    # The names become plain-http addresses on this machine, so Caddy asks nobody for a certificate.
    said = dict(domain_name=f'http://127.0.0.1:{site}', www_domain=f'http://localhost:{site}', alias_domains=[],
                mediawiki_root=str(where / 'wiki'), sitemap_dir=str(where / 'sitemap'), status_dir=str(where / 'status'),
                firehose_dir=str(where / 'firehose'), firehose_file='firehose.xml')
    caddyfile = jinja2.Environment(undefined=jinja2.StrictUndefined).from_string(task['copy']['content']).render(said)
    caddyfile = swap(caddyfile, '/var/www/rabbithole/dist', str(dist), least=3)
    caddyfile = swap(caddyfile, '127.0.0.1:8080', f'127.0.0.1:{nobody}')
    caddyfile = swap(caddyfile, '/var/log/caddy', str(where / 'log'))
    (where / 'Caddyfile').write_text('{\n\tadmin off\n\tauto_https off\n}\n' + caddyfile)
    env = dict(os.environ, XDG_DATA_HOME=str(where / 'data'), XDG_CONFIG_HOME=str(where / 'config'))
    running = subprocess.Popen([caddy, 'run', '--config', str(where / 'Caddyfile'), '--adapter', 'caddyfile'],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(100):
            if running.poll() is not None:
                raise AssertionError("Caddy refused the role's Caddyfile:\n" + running.stdout.read())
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


def ask(host, path, agent=None):
    """One GET, following nothing, as `agent` says it is (http.client says nothing): (status, Location, body)."""
    conn = http.client.HTTPConnection(host, timeout=10)
    try:
        conn.request('GET', path, headers={'User-Agent': agent} if agent else {})
        answer = conn.getresponse()
        return answer.status, answer.getheader('Location'), answer.read().decode()
    finally:
        conn.close()


@pytest.mark.parametrize('path', [
    '/delivery-kid',
    '/delivery-kid/',
    '/delivery-kid?feed=video',
    '/delivery-kid?track=QmS3QEZFa1c7',
])
def test_the_deliveries_door_is_the_app_at_its_own_address(host, path):
    # The app itself, by its card template, which writes the deliveries' card into the app's head (Skyler,
    # #other-web, 16 Dec 2026), and no redirect: the address stays as typed.
    assert ask(host, path) == (200, None, DELIVERIES_CARD)



@pytest.mark.parametrize('path', [
    '/bacon',
    '/bacon?s=August&cut&track=QmS3QEZFa1c7',
    '/bacon/c0123456789',
    '/rabbithole/',
    '/rabbithole/?feed',
    '/rabbithole/?v=QmehWUaSJp8v',
])
def test_the_doors_there_already_are_as_they_were(host, path):
    assert ask(host, path) == (200, None, APP)


def test_the_apps_files_are_still_asked_for_under_rabbithole(host):
    assert ask(host, '/rabbithole/assets/main.js') == (200, None, 'a file of the app')


# What link previews say they are, as seen asking (Telegram, iMessage, Signal, Slack, Discord, Mastodon, Bluesky,
# Matrix's Synapse), and two that are people.
READERS = [
    'TelegramBot (like TwitterBot)',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_11_1) AppleWebKit/601.2.4 (KHTML, like Gecko) Version/9.0.1 '
    'Safari/601.2.4 facebookexternalhit/1.1 Facebot Twitterbot/1.0',
    'WhatsApp/2',
    'Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)',
    'Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)',
    'http.rb/5.2.0 (Mastodon/4.3.0; +https://mastodon.social/)',
    'Mozilla/5.0 (compatible; Bluesky Cardyb/1.1; +mailto:support@bsky.app)',
    'Synapse (bot; +https://github.com/matrix-org/synapse)',
]
PEOPLE = [
    'Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0',
    'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Brave Chrome/131.0 Mobile Safari/537.36',
]


@pytest.mark.parametrize('agent', READERS + PEOPLE)
def test_the_deliveries_card_is_everyones(host, agent):
    # It asks nothing of anyone, so a person waits on nothing for it, and a reader of link previews sees it.
    assert ask(host, '/delivery-kid', agent) == (200, None, DELIVERIES_CARD)


@pytest.mark.parametrize('agent', READERS)
@pytest.mark.parametrize('path', ['/rabbithole/?track=QmehWUaSJp8v&v', '/rabbithole/?v=QmehWUaSJp8v', '/rabbithole/'])
def test_a_link_preview_reader_gets_the_card_template(host, path, agent):
    # Justin, #connectome, 16 Dec 2026: a shared link's card "oughta say the name of the vid and have an image
    # preview". The template asks the wiki which release it is; only a reader of link previews is sent there.
    assert ask(host, path, agent) == (200, None, CARD)


@pytest.mark.parametrize('agent', PEOPLE + [None])
@pytest.mark.parametrize('path', ['/rabbithole/?track=QmehWUaSJp8v&v', '/rabbithole/'])
def test_a_person_gets_the_app_with_nothing_asked_first(host, path, agent):
    assert ask(host, path, agent) == (200, None, APP)


@pytest.mark.parametrize('path, answer', [
    ('/rabbithole/assets/main.js', (200, None, 'a file of the app')),
    ('/bacon', (200, None, APP)),
])
def test_a_reader_asking_for_anything_else_gets_what_anyone_does(host, path, answer):
    assert ask(host, path, READERS[0]) == answer


def test_a_reader_asking_the_wiki_still_reaches_the_wiki(host):
    status, location, _ = ask(host, '/wiki/Main_Page', READERS[0])
    assert (status, location) == (502, None)


@pytest.mark.parametrize('path', [
    '/wiki/Main_Page',
    '/api.php?action=query',
    # A frame asks for the graph's own page by naming its host: the wiki's, not the app's.
    '/bacon?host=rabbithole&shell=1',
    # Nothing under the deliveries' door is the app's, nor anything that only begins like it.
    '/delivery-kid/else',
    '/delivery-kid.js',
    '/delivery-kids',
    '/wiki/Delivery-kid',
])
def test_everything_else_is_still_the_wikis(host, path):
    # Nobody listens where the wiki's container would be, so what is handed to it answers 502.
    status, location, _ = ask(host, path)
    assert (status, location) == (502, None)
