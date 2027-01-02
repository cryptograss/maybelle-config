"""backup-to-nfs.sh: it sends every night, and deletes at NearlyFreeSpeech only when what's here could stand in
for what's there. Run as it is, with a stand-in rsync that mirrors between directories of our own."""

import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / 'backup-to-nfs.sh'

# What the script asks of rsync, and no more: -r --list-only <dir>, and [-avz|-az] [--delete] <from>/ <to>.
RSYNC = '''#!/usr/bin/env python3
import os, shutil, sys
from pathlib import Path
args = [a for a in sys.argv[1:] if not a.startswith('-')]
files = lambda root: {p.relative_to(root): p for p in Path(root).rglob('*') if p.is_file()}
if os.environ.get('FAR_SIDE_DOWN'):
    sys.exit(255)
if '--list-only' in sys.argv:
    if not Path(args[0]).is_dir():
        sys.exit(23)
    print('drwxr-xr-x          4,096 2027/01/02 04:00:00 .')
    for name, path in sorted(files(args[0]).items()):
        print(f'-rw-r--r-- {path.stat().st_size:>14,} 2027/01/02 03:00:12 {name}')
    sys.exit(0)
here, there = files(args[0]), Path(args[1])
for name, path in here.items():
    (there / name).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, there / name)
if '--delete' in sys.argv:
    for name, path in files(there).items():
        if name not in here:
            path.unlink()
if any(a.startswith('-av') for a in sys.argv):
    print('total size is 1,000  speedup is 1.00')
'''


@pytest.fixture
def box(tmp_path):
    (tmp_path / 'bin').mkdir()
    (tmp_path / 'bin/rsync').write_text(RSYNC)
    (tmp_path / 'bin/rsync').chmod(0o755)
    for d in ('daily', 'media', 'far/backups', 'far/media'):
        (tmp_path / d).mkdir(parents=True)
    return tmp_path


def dumps(where, blocks, size, kind='.nomedia.dump'):
    for i, block in enumerate(blocks):
        path = where / f'magenta_memory_{block}{kind}'
        path.write_bytes(b'x' * size)
        os.utime(path, (time.time() - (len(blocks) - i) * 86400,) * 2)


def blobs(where, count):
    for i in range(count):
        (where / f'{i:02x}').mkdir(exist_ok=True)
        (where / f'{i:02x}/blob').write_bytes(b'b')


def run(box, **env):
    done = subprocess.run(['bash', str(SCRIPT)], capture_output=True, text=True, env={
        **os.environ, 'PATH': f'{box}/bin:{os.environ["PATH"]}', 'NFS_LOG': str(box / 'log'),
        'NFS_BACKUP_DIR': str(box / 'daily'), 'NFS_MEDIA_DIR': str(box / 'media'),
        'NFS_TARGET': f'{box}/far/backups/', 'NFS_MEDIA_TARGET': f'{box}/far/media/', **env})
    log = (box / 'log').read_text()
    said = [line.split(': ', 1)[1] for line in log.splitlines() if ': deletion ' in line]
    return done.returncode, said[-1] if said else '', log


def far(box):
    return sorted(int(p.name.split('_')[2].split('.')[0]) for p in (box / 'far/backups').glob('*.dump'))


def test_an_ordinary_night_drops_the_oldest(box):
    dumps(box / 'far/backups', range(1, 9), 1000)
    dumps(box / 'daily', range(2, 10), 1010)
    blobs(box / 'media', 9)
    blobs(box / 'far/media', 10)
    code, said, log = run(box)
    assert (code, said) == (0, 'deletion allowed')
    assert far(box) == list(range(2, 10))
    assert len(list((box / 'far/media').rglob('blob'))) == 9
    assert log.rstrip().endswith('Offsite backup sync successful')


def test_an_empty_memory_never_takes_the_real_dumps_or_media_away(box):
    """The one this is for: a maybelle that came up empty, for as many nights as nobody notices."""
    dumps(box / 'far/backups', range(1, 8), 1000)
    blobs(box / 'far/media', 20)
    for night in range(1, 12):
        for old in (box / 'daily').glob('*.dump'):
            old.unlink()
        dumps(box / 'daily', range(100 + max(1, night - 7), 101 + night), 10)
        code, said, _ = run(box)
        assert code == 0 and said.startswith('deletion refused'), said
        assert set(range(1, 8)) <= set(far(box))
        assert len(list((box / 'far/media').rglob('blob'))) == 20


def test_a_restored_maybelle_sends_at_once_and_catches_up_by_itself(box):
    dumps(box / 'far/backups', range(1, 8), 1000)
    blobs(box / 'far/media', 20)
    blobs(box / 'media', 20)
    for night in range(1, 5):
        dumps(box / 'daily', range(101, 101 + night), 1000)
        code, said, _ = run(box)
        assert code == 0 and said.startswith('deletion kept'), said
        assert far(box) == [*range(1, 8), *range(101, 101 + night)]
    dumps(box / 'daily', range(101, 106), 1000)
    assert run(box)[1] == 'deletion allowed'
    assert far(box) == list(range(101, 106))


def test_a_whole_dump_there_is_not_the_measure_of_one_without_media(box):
    """One night's mirror failed and a whole dump went, twice the size: the next nights aren't refused for it."""
    dumps(box / 'far/backups', range(1, 8), 1000)
    dumps(box / 'far/backups', [8], 2500, '.dump')
    dumps(box / 'daily', range(2, 8), 1000)
    dumps(box / 'daily', [9], 1000)
    assert run(box)[1] == 'deletion allowed'


def test_media_gone_from_here_stays_there(box):
    dumps(box / 'far/backups', range(1, 8), 1000)
    dumps(box / 'daily', range(2, 9), 1000)
    blobs(box / 'far/media', 20)
    blobs(box / 'media', 3)
    code, said, _ = run(box)
    assert code == 0 and said == 'deletion refused: 3 media files here, 20 there'
    assert len(list((box / 'far/media').rglob('blob'))) == 20


def test_a_person_can_say_delete_anyway(box):
    dumps(box / 'far/backups', range(1, 8), 1000)
    dumps(box / 'daily', range(101, 108), 10)
    assert run(box, NFS_DELETE_ANYWAY='1')[1].startswith('deletion allowed by hand')
    assert far(box) == list(range(101, 108))


def test_the_far_side_down_is_a_failure(box):
    dumps(box / 'daily', range(1, 8), 1000)
    code, said, log = run(box, FAR_SIDE_DOWN='1')
    assert code == 1 and said.startswith('deletion kept') and log.rstrip().endswith('Offsite backup sync FAILED')


def test_the_first_sync_of_all(box):
    (box / 'far/backups').rmdir()
    dumps(box / 'daily', [1], 1000)
    assert run(box)[0] == 0 and far(box) == [1]
