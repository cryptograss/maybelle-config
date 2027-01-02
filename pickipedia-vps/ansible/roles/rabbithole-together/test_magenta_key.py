"""The relay's key to magenta: made here as memory-lane makes it, and named in the unit only where it is written. And
the one folder the relay may write in, where it counts the names it has given."""

import hashlib
from pathlib import Path

import jinja2
import yaml

ROLE = Path(__file__).parent
TASKS = yaml.safe_load((ROLE / 'tasks/main.yml').read_text())
VARS = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())


def render(text, **more):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    env.filters['hash'] = lambda value, kind: hashlib.new(kind, value.encode()).hexdigest()
    return env.from_string(text).render(**{**VARS, 'domain_name': 'x', 'together_port': 8765, **more})


def test_it_is_the_key_memory_lane_expects():
    task = next(t for t in TASKS if t['name'] == "The relay's key to magenta")
    made = render(task['ansible.builtin.copy']['content'], memory_lane_wiki_hook_secret='s3cret')
    assert made == hashlib.sha256(b'digs:s3cret').hexdigest()      # memory_viewer/settings.py: DIG_KEY
    assert task['no_log'] is True and task['ansible.builtin.copy']['mode'] == '0600'


def test_the_unit_asks_for_a_key_only_where_there_is_one():
    unit = (ROLE / 'templates/rabbithole-together.service.j2').read_text()
    assert 'LoadCredential=magenta-key:/usr/local/lib/rabbithole-together/magenta-key\n' in render(unit, memory_lane_wiki_hook_secret='s')
    without = render(unit)
    assert 'LoadCredential' not in without and 'Environment=MAGENTA=https://magenta.pickipedia.xyz\n' in without


def test_the_relay_has_a_folder_that_outlives_it_to_count_names_in():
    unit = render((ROLE / 'templates/rabbithole-together.service.j2').read_text()).splitlines()
    assert 'StateDirectory=rabbithole-together' in unit and 'ProtectSystem=strict' in unit
