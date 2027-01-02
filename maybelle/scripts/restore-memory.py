#!/usr/bin/env python3
"""Restore the memory database from either kind of dump backup-postgres.sh makes.

    magenta_memory_<block>.nomedia.dump   every table but the media table's rows, which are in
    magenta_memory_<block>.media.csv      (each row but its bytes) and the media mirror, files named by
                                          their sha256 (media-mirror.py; /mnt/persist/magenta/media)
    magenta_memory_<block>.dump           whole, media and all: made when the mirror wasn't complete

    restore-memory.py --dump <a dump> [--rows <its .media.csv>] [--media DIR]

The database ends as the dump has it: the dump's own schema, indexes and constraints, then its data with
triggers off, then (from a .nomedia.dump) the media rows, each blob checked against its name first. Tables
memory-lane's migrations already made (maybelle chapter 1 migrates, then restores) are dropped first, never
with a message or a picture in them. They can't be filled instead: a dump is older than the code that
restores it, so a column added since has nothing to go in it, and the dump's list of migrations would say
the newer ones never ran. So run memory-lane's migrations after this. Chapter 1 does.

Every blob the rows list names is read and checked before the database is touched, so a missing or damaged
one stops this at the start, not halfway. If anything fails after that, what was put in is dropped again: a
half-restored memory has messages in it, and the next deploy would take it for a whole one. Last, every
foreign key in the database is checked; a row whose media was taken back between the dump and its rows list
(retract.py) goes the way Django sends it when the media goes: a nullable reference becomes null, a row that
can't be without it is removed. Then it says what it restored and exits 0, or says what's wrong and exits 1.

Reaches Postgres as backup-postgres.sh does, through docker exec; standard library only.
"""

import argparse
import csv
import hashlib
import os
import subprocess
import sys
from pathlib import Path

HEX = set('0123456789abcdef')


class Stop(Exception):
    pass


def say(text):
    print(f'restore-memory: {text}', flush=True)


class Db:
    def __init__(self, container, user, db):
        self.container, self.user, self.db = container, user, db

    def exec(self, *cmd, stdin=None, check=True):
        done = subprocess.run(['docker', 'exec', '-i', self.container, *cmd], stdin=stdin,
                              capture_output=True)
        if check and done.returncode != 0:
            raise Stop(f'{cmd[0]} failed ({done.returncode}): {done.stderr.decode(errors="replace").strip()[-800:]}')
        return done

    def sql(self, sql, *settings):
        args = ['psql', '-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1', '-U', self.user, '-d', self.db]
        for s in settings:
            args += ['-c', s]
        return self.exec(*args, '-c', sql).stdout.decode()

    def restore(self, dump, *flags):
        with open(dump, 'rb') as f:
            self.exec('pg_restore', '-U', self.user, '-d', self.db, '--no-owner', '--no-privileges',
                      '--exit-on-error', *flags, stdin=f)


def blob(media, sha):
    return Path(media) / sha[:2] / sha


def check_blobs(rows, at, media):
    """Read every blob the rows name, against its name, before anything is written."""
    for n, row in enumerate(rows, 1):
        sha = row[at]
        if len(sha) != 64 or not set(sha) <= HEX:
            raise Stop(f'row {n} of the rows list has no sha256: {sha!r}')
        path = blob(media, sha)
        if not path.is_file():
            raise Stop(f'no blob for media {sha} at {path}')
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        if h.hexdigest() != sha:
            raise Stop(f'{path} is damaged: its bytes hash to {h.hexdigest()}')


def media_copy(header, rows, at, media):
    """The rows with their bytes, as CSV for COPY, a row at a time: bytea as \\x<hex>, NULL as \\N."""
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(header + ['data'])
    yield buf.getvalue().encode()
    for row in rows:
        buf.seek(0)
        buf.truncate()
        w.writerow(row + ['\\x' + blob(media, row[at]).read_bytes().hex()])
        yield buf.getvalue().encode()


def load_media(db, header, rows, at, media):
    """COPY the media rows in, with foreign keys unchecked (replica) as pg_restore --disable-triggers loads."""
    cols = ', '.join(f'"{c}"' for c in header + ['data'])
    proc = subprocess.Popen(['docker', 'exec', '-i', db.container, 'psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1',
                             '-U', db.user, '-d', db.db, '-c', 'SET session_replication_role = replica',
                             '-c', f"COPY media ({cols}) FROM STDIN WITH (FORMAT csv, HEADER, NULL '\\N')"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for chunk in media_copy(header, rows, at, media):
            proc.stdin.write(chunk)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode(errors='replace')
    if proc.wait() != 0:
        raise Stop(f'loading the media rows failed: {err.strip()[-800:]}')


FKS = """
SELECT c.conname, c.conrelid::regclass, c.confrelid::regclass,
       array_to_string(array(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY k(n, i)
                             JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.n ORDER BY k.i), ','),
       array_to_string(array(SELECT a.attname FROM unnest(c.confkey) WITH ORDINALITY k(n, i)
                             JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.n ORDER BY k.i), ','),
       bool_and(NOT a2.attnotnull)
FROM pg_constraint c JOIN pg_attribute a2 ON a2.attrelid = c.conrelid AND a2.attnum = ANY (c.conkey)
WHERE c.contype = 'f' GROUP BY c.oid, c.conname, c.conrelid, c.confrelid, c.conkey, c.confkey ORDER BY 1
"""


def foreign_keys(db):
    out = []
    for line in db.sql(FKS).splitlines():
        name, child, parent, cols, refs, nullable = line.split('|')
        out.append((name, child, parent, cols.split(','), refs.split(','), nullable == 't'))
    return out


def orphaned(cols, parent, refs):
    """The condition, on a row c of the child, that its reference points at nothing in parent."""
    present = ' AND '.join(f'c."{k}" IS NOT NULL' for k in cols)
    match = ' AND '.join(f'p."{r}" = c."{k}"' for k, r in zip(cols, refs))
    return f'{present} AND NOT EXISTS (SELECT 1 FROM {parent} p WHERE {match})'


def mend(db, fks):
    """Rows whose media is gone, left as Django leaves them when media goes: on foreign keys that touch media
    only, a nullable reference set to null, a row that can't be without it removed."""
    mended = []
    for name, child, parent, cols, refs, nullable in fks:
        if 'media' not in (child, parent):
            continue
        cond = orphaned(cols, parent, refs)
        n = int(db.sql(f'SELECT count(*) FROM {child} c WHERE {cond}').strip())
        if not n:
            continue
        if nullable:
            sets = ', '.join(f'"{k}" = NULL' for k in cols)
            db.sql(f'UPDATE {child} c SET {sets} WHERE {cond}')
            mended.append(f'{n} of {child}.{",".join(cols)} set to null: what they named was taken back')
        else:
            db.sql(f'DELETE FROM {child} c WHERE {cond}')
            mended.append(f'{n} rows of {child} removed: what they belonged to was taken back')
    return mended


def fresh_schema(db):
    """Nothing in it, and owned as a new database's is, so the next dump of it is no different."""
    db.sql('SET client_min_messages = warning; DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public; '
           'ALTER SCHEMA public OWNER TO pg_database_owner; GRANT USAGE ON SCHEMA public TO PUBLIC')


def fill(db, dump, listed, media):
    """The dump, and the media its rows list names (listed: header, rows, where sha256 is; None for a whole dump)."""
    say("the dump's schema, its indexes and constraints")
    db.restore(dump, '--section=pre-data')
    db.restore(dump, '--section=post-data')
    say('the data, with triggers off')
    db.restore(dump, '--data-only', '--disable-triggers')
    if listed:
        header, rows, at = listed
        say(f'the {len(rows)} media rows, with their bytes')
        load_media(db, header, rows, at, media)

    fks = foreign_keys(db)
    for line in mend(db, fks):
        say(line)
    broken = []
    for name, child, parent, cols, refs, nullable in fks:
        n = int(db.sql(f'SELECT count(*) FROM {child} c WHERE {orphaned(cols, parent, refs)}').strip())
        if n:
            broken.append(f'{name}: {n} rows of {child} point at nothing in {parent}')
    if broken:
        raise Stop('foreign keys broken after the restore: ' + '; '.join(broken))
    have = int(db.sql('SELECT count(*) FROM media').strip())
    bad = int(db.sql("SELECT count(*) FROM media WHERE encode(sha256(data), 'hex') <> sha256").strip())
    want = len(listed[1]) if listed else have
    if have != want or bad:
        raise Stop(f'media: {have} rows in the database for {want} listed; {bad} whose bytes are not their key')
    db.sql('ANALYZE')
    return have


def run(a):
    dump = Path(a.dump)
    if not dump.is_file():
        raise Stop(f'no dump at {dump}')
    listed = None
    if dump.name.endswith('.nomedia.dump'):
        rows_path = Path(a.rows) if a.rows else dump.with_name(dump.name.replace('.nomedia.dump', '.media.csv'))
        if not rows_path.is_file():
            raise Stop(f'no rows list at {rows_path}: a .nomedia.dump needs the .media.csv made with it')
        with open(rows_path, newline='') as f:
            reader = csv.reader(f)
            header = next(reader)
            rows = list(reader)
        if 'sha256' not in header:
            raise Stop(f'{rows_path} has no sha256 column: {header}')
        at = header.index('sha256')
        say(f'checking the {len(rows)} blobs {rows_path.name} names, in {a.media}')
        check_blobs(rows, at, a.media)
        listed = header, rows, at
    elif a.rows:
        raise Stop(f'{dump.name} is a whole dump, its media in it: --rows goes with a .nomedia.dump')

    db = Db(a.container, a.user, a.db)
    tables = int(db.sql("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'").strip())
    if tables:
        # Never with any of the record in it. A table this can't count is no empty database either: sql() stops.
        held = int(db.sql('SELECT (SELECT count(*) FROM conversations_message) + (SELECT count(*) FROM media)').strip())
        if held:
            raise Stop(f'the database already holds {held} messages and media rows: this restores into an empty one only')
        say(f"{tables} tables already, made by migrating, with no messages or media in them: dropped, for the dump's own")
    try:
        fresh_schema(db)
        have = fill(db, dump, listed, a.media)
    except BaseException:
        say('it did not finish, so what it put in is dropped: the database is left with no tables')
        fresh_schema(db)
        raise
    messages = db.sql('SELECT count(*) FROM conversations_message').strip()
    say(f'done: {messages} messages, {have} media rows, every blob checked, every foreign key whole')
    say("now memory-lane's migrations, for what the code has added since the dump (chapter 1 runs them next)")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--dump', required=True)
    p.add_argument('--rows', help='the .media.csv made with the dump (default: beside it, by name)')
    p.add_argument('--media', default=os.environ.get('MEDIA_MIRROR', '/mnt/persist/magenta/media'))
    p.add_argument('--container', default=os.environ.get('PG_CONTAINER', 'magenta-postgres'))
    p.add_argument('--user', default=os.environ.get('PG_USER', 'magent'))
    p.add_argument('--db', default=os.environ.get('PG_DB', 'magenta_memory'))
    a = p.parse_args(argv)
    try:
        return run(a)
    except (Stop, OSError, StopIteration, ValueError) as e:
        say(f'STOPPED: {e}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
