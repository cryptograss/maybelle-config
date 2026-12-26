"""mood-previews.py against a temporary /opt/magenta and /etc/caddy.

    python3 -m pytest hunter/ansible/roles/mood-previews/test_mood_previews.py
"""

import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('mood_previews', Path(__file__).parent / 'files' / 'mood-previews.py')
mp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mp)

DOMAIN = 'hunter.example'


@pytest.fixture
def dirs(tmp_path):
    base, caddy = tmp_path / 'opt', tmp_path / 'caddy'
    (base / 'moods').mkdir(parents=True)
    caddy.mkdir()
    return base, caddy


def mood(base, slug):
    path = base / 'moods' / slug
    path.mkdir()
    return path


def test_each_mood_gets_ten_ports_and_keeps_them(dirs):
    base, caddy = dirs
    mood(base, 'chartifacts')
    mood(base, 'emergence')
    assert mp.run(base, caddy, DOMAIN, address='172.19.0.9') == {'chartifacts': 15000, 'emergence': 15010}
    told = (base / 'moods/emergence/.previews').read_text()
    assert '15013 https://emergence3.hunter.example' in told
    # A new Mood that sorts first takes the next free block, not one already given.
    mood(base, 'aardvark')
    assert mp.run(base, caddy, DOMAIN, address='172.19.0.9') == {
        'aardvark': 15020, 'chartifacts': 15000, 'emergence': 15010}


def test_a_renamed_moods_directory_keeps_its_ports(dirs):
    base, caddy = dirs
    mood(base, 'old-name')
    mp.run(base, caddy, DOMAIN, address='172.19.0.9')
    (base / 'moods/old-name').rename(base / 'moods/new-name')
    assert mp.run(base, caddy, DOMAIN, address='172.19.0.9') == {'new-name': 15000}
    assert 'new-name0.hunter.example' in (caddy / 'moods.caddy').read_text()


def test_a_copied_previews_file_doesnt_share_a_block(dirs):
    base, caddy = dirs
    mood(base, 'a')
    mp.run(base, caddy, DOMAIN, address='172.19.0.9')
    (mood(base, 'b') / '.previews').write_text((base / 'moods/a/.previews').read_text())
    blocks = mp.run(base, caddy, DOMAIN, address='172.19.0.9')
    assert blocks['a'] != blocks['b']


def test_caddy_sends_each_hostname_to_workbench_and_asks_only_for_those(dirs):
    base, caddy = dirs
    mood(base, 'chartifacts')
    reloads = []
    mp.run(base, caddy, DOMAIN, address='172.19.0.9', reload=lambda: reloads.append(1))
    site = (caddy / 'moods.caddy').read_text()
    assert 'chartifacts7.hunter.example {' in site
    assert 'reverse_proxy 172.19.0.9:15007' in site
    assert 'on_demand' in site
    assert sorted(p.name for p in (caddy / 'moods-ask').iterdir()) == [
        f'chartifacts{n}.hunter.example' for n in range(10)]
    assert reloads == [1]
    # Nothing changed: no reload.
    mp.run(base, caddy, DOMAIN, address='172.19.0.9', reload=lambda: reloads.append(1))
    assert reloads == [1]
    # A Mood gone: its hostnames go, and Caddy reloads.
    (base / 'moods/chartifacts/.previews').unlink()
    (base / 'moods/chartifacts').rmdir()
    mp.run(base, caddy, DOMAIN, address='172.19.0.9', reload=lambda: reloads.append(1))
    assert list((caddy / 'moods-ask').iterdir()) == [] and reloads == [1, 1]


def test_workbench_moving_address_moves_the_previews(dirs):
    base, caddy = dirs
    mood(base, 'chartifacts')
    mp.run(base, caddy, DOMAIN, address='172.19.0.9')
    mp.run(base, caddy, DOMAIN, address='172.19.0.44')
    assert 'reverse_proxy 172.19.0.44:15000' in (caddy / 'moods.caddy').read_text()


def test_a_mood_named_like_a_container_waits_for_it_to_retire(dirs):
    base, caddy = dirs
    mood(base, 'uploads-and-embeds')
    (base / 'uploads-and-embeds').mkdir()
    (base / 'uploads-and-embeds/docker-compose.yml').write_text('services: {}\n')
    mp.run(base, caddy, DOMAIN, address='172.19.0.9')
    assert 'uploads-and-embeds0.hunter.example {' not in (caddy / 'moods.caddy').read_text()
    (base / 'uploads-and-embeds/docker-compose.yml').rename(base / 'uploads-and-embeds/docker-compose.retired.yml')
    mp.run(base, caddy, DOMAIN, address='172.19.0.9')
    assert 'uploads-and-embeds0.hunter.example {' in (caddy / 'moods.caddy').read_text()


def test_no_workbench_changes_nothing(dirs, monkeypatch):
    base, caddy = dirs
    mood(base, 'chartifacts')
    mp.run(base, caddy, DOMAIN, address='172.19.0.9')
    before = (caddy / 'moods.caddy').read_text()
    monkeypatch.setattr(mp, 'address_of', lambda container: None)
    mp.run(base, caddy, DOMAIN)
    assert (caddy / 'moods.caddy').read_text() == before


def test_only_plain_slugs(dirs):
    base, caddy = dirs
    mood(base, 'chartifacts')
    (base / 'moods' / '.hidden').mkdir()
    (base / 'moods' / 'Upper').mkdir()
    assert list(mp.run(base, caddy, DOMAIN, address='172.19.0.9')) == ['chartifacts']


# A Mood's own preview server (inventory mood_servers): a container of its own for one of its ten.

@pytest.fixture
def told(tmp_path):
    """A mood-servers.json, as the inventory writes it."""
    def write(entries):
        path = tmp_path / 'mood-servers.json'
        path.write_text(json.dumps(entries))
        return path
    return write


def a_server(**over):
    return dict({'mood': 'connectome', 'name': 'connectome-graph', 'index': 0,
                 'dir': 'graph', 'command': ['python3', 'serve.py', '{port}']}, **over)


def test_a_moods_own_server_gets_a_compose_file_and_its_hostname(dirs, told, monkeypatch):
    base, caddy = dirs
    (mood(base, 'connectome') / 'graph').mkdir()
    monkeypatch.setattr(mp, 'running', lambda name: False)
    ups = []
    mp.run(base, caddy, DOMAIN, address='172.19.0.9', servers=told([a_server()]),
           up=ups.append, where=lambda name: '172.19.0.31')
    wrote = (base / 'mood-servers/connectome-graph/docker-compose.yml').read_text()
    assert 'container_name: connectome-graph' in wrote
    assert f'{base}/moods/connectome/graph:/serve:ro' in wrote
    assert 'restart: unless-stopped' in wrote
    # The command gets the Mood's own port, not one written twice.
    assert '["python3", "serve.py", "15000"]' in wrote
    assert len(ups) == 1
    site = (caddy / 'moods.caddy').read_text()
    assert 'reverse_proxy 172.19.0.31:15000' in site        # connectome0: its own container
    assert 'reverse_proxy 172.19.0.9:15001' in site         # connectome1: workbench, as before


def test_a_server_already_up_with_the_same_compose_file_is_left_alone(dirs, told, monkeypatch):
    base, caddy = dirs
    (mood(base, 'connectome') / 'graph').mkdir()
    monkeypatch.setattr(mp, 'running', lambda name: True)
    ups, servers = [], told([a_server()])
    mp.run(base, caddy, DOMAIN, address='172.19.0.9', servers=servers, up=ups.append, where=lambda n: '172.19.0.31')
    assert len(ups) == 1        # the compose file was new
    mp.run(base, caddy, DOMAIN, address='172.19.0.9', servers=servers, up=ups.append, where=lambda n: '172.19.0.31')
    assert len(ups) == 1
    # Down, though, and it is brought back: this is what survives a deploy recreating everything.
    monkeypatch.setattr(mp, 'running', lambda name: False)
    mp.run(base, caddy, DOMAIN, address='172.19.0.9', servers=servers, up=ups.append, where=lambda n: '172.19.0.31')
    assert len(ups) == 2


def test_a_server_with_no_address_leaves_its_hostname_at_workbench(dirs, told, monkeypatch):
    base, caddy = dirs
    (mood(base, 'connectome') / 'graph').mkdir()
    monkeypatch.setattr(mp, 'running', lambda name: True)
    mp.run(base, caddy, DOMAIN, address='172.19.0.9', servers=told([a_server()]),
           up=lambda path: None, where=lambda name: None)
    assert 'reverse_proxy 172.19.0.9:15000' in (caddy / 'moods.caddy').read_text()


def test_only_servers_the_inventory_declares_properly(told):
    assert mp.declared(told([a_server()])) == [dict(a_server(), image=mp.IMAGE)]
    assert mp.declared(told([a_server(name='../../etc')])) == []
    assert mp.declared(told([a_server(mood='Nope')])) == []
    assert mp.declared(told([a_server(index=10)])) == []
    assert mp.declared(told([a_server(index='0')])) == []
    assert mp.declared(told([a_server(command='python3 serve.py')])) == []
    assert mp.declared(told([a_server(command=[])])) == []
    assert mp.declared('/no/such/file') == []


def test_every_server_in_the_real_inventory_is_one_the_script_takes(told):
    """An entry the script doesn't like is only "left out", in a log on hunter: its hostname then
    answers from workbench, or not at all. So the inventory itself is read here."""
    yaml = pytest.importorskip('yaml')
    inventory = yaml.safe_load((Path(__file__).parents[2] / 'inventory.yml').read_text())
    wanted = inventory['all']['vars']['mood_servers']
    assert wanted, 'the inventory declares no Mood servers: has the key moved?'
    taken = mp.declared(told(wanted))
    assert [entry['name'] for entry in taken] == [entry['name'] for entry in wanted]
    # One container to a name, and one server to a hostname.
    assert len({entry['name'] for entry in wanted}) == len(wanted)
    assert len({(entry['mood'], entry['index']) for entry in wanted}) == len(wanted)
    for entry in wanted:
        # Under the Mood's own directory: nothing above it, and nothing absolute.
        served = Path(entry.get('dir') or '.')
        assert not served.is_absolute() and '..' not in served.parts, entry
        # It listens on the Mood's own port, which only the .previews file says.
        assert '{port}' in entry['command'], entry


def test_a_server_for_a_mood_with_no_directory_is_left_down(dirs, told, monkeypatch):
    base, caddy = dirs
    mood(base, 'chartifacts')
    monkeypatch.setattr(mp, 'running', lambda name: False)
    ups = []
    mp.run(base, caddy, DOMAIN, address='172.19.0.9', servers=told([a_server()]),
           up=ups.append, where=lambda name: '172.19.0.31')
    assert ups == []
    assert not (base / 'mood-servers').exists()
