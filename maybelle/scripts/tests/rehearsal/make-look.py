"""look.yml (argv[2]): chapter 1's two tasks that look for a cut-off restore, from maybelle.yml in a checkout (argv[1])."""
import sys
from pathlib import Path

import yaml

tree = Path(sys.argv[1])
tasks = yaml.safe_load((tree / 'maybelle/ansible/maybelle.yml').read_text())[0]['tasks']
names = ('Was a restore of the memory cut off?', 'Stop when what a cut-off restore left is still in the database')
found = [t for t in tasks if t.get('name') in names]
assert len(found) == 2, [t.get('name') for t in found]
play = [{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
         'tasks': found + [{'name': 'The migrations, and the rest', 'debug': {'msg': 'went on'}}]}]
text = yaml.safe_dump(play, sort_keys=False, width=10000)
text = text.replace('python3 /usr/local/bin/restore-memory.py --unfinished', f'python3 -I {tree}/maybelle/scripts/restore-memory.py --unfinished')
Path(sys.argv[2]).write_text(text)
