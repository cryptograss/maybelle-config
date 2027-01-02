#!/usr/bin/env python3
"""The memory database's media, kept once as files named by their sha256, so its dumps can leave them out.

Speech read aloud, voice memos, pictures and clips are rows of the media table (memory-lane's Media), bytes
and all, and every dump carried every one of them: 2.1 GB a dump by 11 Dec 2026, most of it the same sound
over and over (Justin, #ramp, 11 Dec: back media up once, as files named by their hash, and leave their
bytes out of the dumps). A row's key is the sha256 of its bytes (services/media.py), so a row never
changes what it holds, and a file named by that key needs writing once.

    media-mirror.py sync --rows <dump>.media.csv   the table's rows, every column but the bytes, written to
                                                   --rows; then every blob they name that isn't here yet,
                                                   each checked against its name before it's kept
    media-mirror.py gc DIR [DIR...]                remove the blobs no *.media.csv in those directories names
    media-mirror.py verify                         read every blob back against its name
    media-mirror.py verify-tar --rows <csv> < tar  the same of a mirror given as a tar on stdin (restic dump of
                                                   the mirror, for the offsite restore test), and every blob
                                                   the rows list names is in it

sync exits 0 only when every row in the list it wrote has its blob here, checked: backup-postgres.sh keeps
a dump without the media table's data only then, and makes a whole dump otherwise.

gc is what keeps a taken-back picture (services/retract.py: "has to be able to go, for real") from staying
here for ever: a blob lives as long as the oldest kept dump whose rows list names it, which is as long as
it lived inside the dumps before this. No blob is removed when any rows list can't be read, or when there is
none at all.

The database is reached the way backup-postgres.sh reaches it: docker exec <container> psql. Nothing here
needs anything but Python's standard library and that.
"""

import argparse
import csv
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HEX64 = re.compile(r'[0-9a-f]{64}')
BATCH = 25          # rows fetched in one COPY
TMP_STALE = 3600    # seconds before a .tmp left by a killed run is swept


def psql(args, sql, stdin=None):
    """Run sql through docker exec psql; its stdout as bytes. Raises on any error."""
    cmd = ['docker', 'exec', '-i', args.container, 'psql', '-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1',
           '-U', args.user, '-d', args.db, '-c', sql]
    done = subprocess.run(cmd, input=stdin, capture_output=True)
    if done.returncode != 0:
        raise RuntimeError(f'psql failed ({done.returncode}): {done.stderr.decode(errors="replace").strip()[:500]}')
    return done.stdout


def columns(args):
    """The media table's columns, in order, but its bytes; checks the two this depends on are there."""
    got = psql(args, "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
                     "AND table_name = 'media' ORDER BY ordinal_position").decode().split()
    if 'sha256' not in got or 'data' not in got:
        raise RuntimeError(f'the media table has no sha256 or no data column: {got}')
    return [c for c in got if c != 'data']


def blob_path(mirror, sha):
    return Path(mirror) / sha[:2] / sha


def keep_blob(mirror, sha, data):
    """Write data as sha's blob, once: only if it hashes to sha. Read-only, and in place whole or not at all."""
    if hashlib.sha256(data).hexdigest() != sha:
        raise RuntimeError(f'media row {sha} holds bytes that hash to {hashlib.sha256(data).hexdigest()}')
    final = blob_path(mirror, sha)
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = final.with_name(f'.{sha}.{os.getpid()}.tmp')
    with open(tmp, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o444)
    os.replace(tmp, final)


def read_rows(path):
    """(header, rows) of a rows list; each row's sha256 checked as one."""
    with open(path, newline='') as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    at = header.index('sha256')
    for row in rows:
        if not HEX64.fullmatch(row[at]):
            raise RuntimeError(f'{path}: {row[at]!r} is no sha256')
    return header, rows


def fetch(args, shas):
    """{sha: bytes} for those of shas still in the table, by COPY in text form (bytea as \\\\x<hex>)."""
    got = {}
    for i in range(0, len(shas), BATCH):
        batch = shas[i:i + BATCH]
        names = ','.join(f"'{s}'" for s in batch)  # each matched HEX64 already: nothing else gets in here
        out = psql(args, f'COPY (SELECT sha256, data FROM media WHERE sha256 IN ({names})) TO STDOUT')
        for line in out.split(b'\n'):
            if not line:
                continue
            sha, _, value = line.partition(b'\t')
            if not value.startswith(b'\\\\x'):
                raise RuntimeError(f'media row {sha.decode()}: its bytes came back in a form this cannot read')
            got[sha.decode()] = bytes.fromhex(value[3:].decode())
    return got


def sync(args):
    cols = columns(args)
    # NULL as \N, so a null and an empty string stay apart through Python's csv (restore-memory.py reads it so).
    out = psql(args, f'COPY (SELECT {", ".join(cols)} FROM media ORDER BY sha256) TO STDOUT '
                     "WITH (FORMAT csv, HEADER, NULL '\\N')")
    rows_path = Path(args.rows)
    part = rows_path.with_name(rows_path.name + '.part')
    part.write_bytes(out)
    try:
        header, rows = read_rows(part)
        at = header.index('sha256')
        missing = [r[at] for r in rows if not blob_path(args.mirror, r[at]).is_file()]
        got = fetch(args, missing)
        written = 0
        for sha in missing:
            if sha in got:
                keep_blob(args.mirror, sha, got[sha])
                written += len(got[sha])
        # A row taken back between the list and the fetch is gone from the table: it leaves the list too, so
        # a restore doesn't ask for bytes nobody kept (retract.py; restore-memory.py removes what depended on it).
        gone = {s for s in missing if s not in got}
        kept = [r for r in rows if r[at] not in gone]
        absent = [r[at] for r in kept if not blob_path(args.mirror, r[at]).is_file()]
        if absent:
            raise RuntimeError(f'{len(absent)} rows have no blob after the sync, {absent[0]} first')
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator='\n')
        writer.writerow(header)
        writer.writerows(kept)
        part.write_text(buf.getvalue())
        os.replace(part, rows_path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    print(f'media mirror: {len(kept)} rows listed in {rows_path.name}; {len(got)} new blobs, {written} bytes; '
          f'{len(gone)} taken back meanwhile')
    return 0


def blobs(mirror):
    for shard in sorted(Path(mirror).glob('[0-9a-f][0-9a-f]')):
        for path in sorted(shard.iterdir()):
            if HEX64.fullmatch(path.name):
                yield path


def gc(args):
    lists = sorted(p for d in args.dirs for p in Path(d).glob('*.media.csv'))
    if not lists:
        print('media mirror gc: no rows list anywhere; removed nothing')
        return 0
    named = set()
    for path in lists:
        header, rows = read_rows(path)  # one that can't be read stops this before anything goes
        at = header.index('sha256')
        named.update(r[at] for r in rows)
    removed = 0
    for path in blobs(args.mirror):
        if path.name not in named:
            path.unlink()
            removed += 1
    now = time.time()
    for shard in Path(args.mirror).glob('[0-9a-f][0-9a-f]'):
        for stale in shard.glob('.*.tmp'):
            if now - stale.stat().st_mtime > TMP_STALE:
                stale.unlink()
        if not any(shard.iterdir()):
            shard.rmdir()
    print(f'media mirror gc: {len(lists)} rows lists name {len(named)} blobs; removed {removed}')
    return 0


def verify(args):
    bad = []
    count = 0
    for path in blobs(args.mirror):
        count += 1
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        if h.hexdigest() != path.name:
            bad.append(path.name)
    print(f'media mirror verify: {count} blobs, {len(bad)} not what their names say' + (f': {bad[:5]}' if bad else ''))
    return 1 if bad else 0


def verify_tar(args):
    """A mirror as a tar stream (offsite-backup.sh's weekly restore test: restic dump of the mirror's directory),
    read through without writing it anywhere: each blob against its name, then every row of --rows has one."""
    header, rows = read_rows(args.rows)
    at = header.index('sha256')
    good, bad = set(), []
    with tarfile.open(fileobj=sys.stdin.buffer, mode='r|') as tar:
        for member in tar:
            name = member.name.rsplit('/', 1)[-1]
            if not (member.isfile() and HEX64.fullmatch(name)):
                continue
            h = hashlib.sha256()
            f = tar.extractfile(member)
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
            (good.add(name) if h.hexdigest() == name else bad.append(name))
    missing = sorted({r[at] for r in rows} - good)
    print(f'media mirror verify-tar: {len(good) + len(bad)} blobs, {len(bad)} not what their names say'
          + (f': {bad[:5]}' if bad else '')
          + f'; {len(missing)} of the {len(rows)} rows in {Path(args.rows).name} without one'
          + (f': {missing[:5]}' if missing else ''))
    return 1 if bad or missing else 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--container', default=os.environ.get('PG_CONTAINER', 'magenta-postgres'))
    p.add_argument('--user', default=os.environ.get('PG_USER', 'magent'))
    p.add_argument('--db', default=os.environ.get('PG_DB', 'magenta_memory'))
    p.add_argument('--mirror', default=os.environ.get('MEDIA_MIRROR', '/mnt/persist/magenta/media'))
    sub = p.add_subparsers(dest='command', required=True)
    s = sub.add_parser('sync')
    s.add_argument('--rows', required=True)
    g = sub.add_parser('gc')
    g.add_argument('dirs', nargs='+')
    sub.add_parser('verify')
    t = sub.add_parser('verify-tar')
    t.add_argument('--rows', required=True)
    args = p.parse_args(argv)
    try:
        if args.command == 'verify-tar':
            return verify_tar(args)
        Path(args.mirror).mkdir(parents=True, exist_ok=True)
        return {'sync': sync, 'gc': gc, 'verify': verify}[args.command](args)
    except (RuntimeError, OSError, ValueError, StopIteration, EOFError, tarfile.TarError) as e:
        print(f'media mirror {args.command}: FAILED: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
